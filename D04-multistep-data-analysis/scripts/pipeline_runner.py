#!/usr/bin/env python3
# ---------- Stages 1 and 2. Source record numbers start at 1 (header excluded). ----------
import csv
import io
import json
import math
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
import numpy as np


def _cell_text(v):
    if v is None:
        return ""
    if isinstance(v, bytes):
        return "hex:" + v.hex()
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return str(v)


def _source_text(path, cfg):
    raw = path.read_bytes()
    if cfg.get("encoding"):
        codings = [cfg["encoding"]]
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        codings = ["utf-16"]
    else:
        codings = ["utf-8-sig", "gb18030"]
    for enc in codings:
        try:
            s = raw.decode(enc).lstrip("\ufeff")
        except UnicodeDecodeError:
            continue
        if "\0" in s:
            raise ValueError("NUL bytes; specify encoding or check file type")
        return s, enc
    raise ValueError(f"decode failed ({codings}); set ingest.encoding explicitly")


def _json_objects(text, path):
    if path.suffix.lower() in (".jsonl", ".ndjson"):
        obj = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        obj = json.loads(text)
    if isinstance(obj, dict):
        arrays = {k: v for k, v in obj.items() if isinstance(v, list)}
        nested = [(k, v) for k, v in arrays.items() if v and all(isinstance(r, dict) for r in v)]
        if nested:
            yield from nested
            return
        if arrays and len(arrays) == len(obj):
            if len(set(map(len, obj.values()))) > 1:
                raise ValueError("unequal JSON column lengths")
            obj = [dict(zip(obj, vs)) for vs in zip(*obj.values())]
        else:
            obj = [obj]
    if not isinstance(obj, list) or any(not isinstance(r, dict) for r in obj):
        raise ValueError("expected JSON records (objects) or parallel columns")
    yield "", obj


def _flat_tables(path, cfg, notes):
    text, enc = _source_text(path, cfg)
    ext = path.suffix.lower()
    meta = {"encoding": enc, "format": ext[1:]}
    if enc not in ("utf-8-sig", "utf-8") and not cfg.get("encoding"):
        notes.append(f"{path.name}: detected {enc}; verify characters")
    if ext in (".json", ".jsonl", ".ndjson"):
        for name, objects in _json_objects(text, path):
            header = list(dict.fromkeys(k for row in objects for k in row))
            data = [[r.get(k) for k in header] for r in objects]
            yield name, header, data, meta.copy()
        return
    sep = cfg.get("delimiter")
    if not sep:
        try:
            sep = csv.Sniffer().sniff(text[:65536], delimiters=",\t;|").delimiter
        except csv.Error:
            first = next((s for s in text.splitlines() if s.strip()), "")
            sep = max(("\t" if ext == ".tsv" else ",", ",", "\t", ";", "|"),
                      key=lambda c: len(next(csv.reader([first], delimiter=c))))
    records = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
    header = next((r for r in records if r), [])
    data = [r for r in records if r]
    width = max([len(header)] + list(map(len, data)))
    ragged = [i for i, r in enumerate(data, 1) if len(r) != len(header)]
    if ragged:
        notes.append(f"{path.name}: {len(ragged)} ragged records; padded, retained extra columns")
    meta.update(delimiter=sep, ragged=ragged, header=header.copy())
    header.extend([""] * (width - len(header)))
    yield "", header, data, meta


def _sql_ident(s):
    return '"' + s.replace('"', '""') + '"'


def _db_tables(path, notes):
    # A read transaction keeps schema inspection and rows on a single snapshot.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        enc = db.execute("PRAGMA encoding").fetchone()[0]
        master = ("SELECT name, sql FROM sqlite_master WHERE type='table' "
                  "AND substr(name,1,7) != 'sqlite_' ORDER BY name")
        for name, ddl in db.execute(master).fetchall():
            ident = _sql_ident(name)
            info = f"PRAGMA table_info({ident})"
            fk = f"PRAGMA foreign_key_list({ident})"
            try:
                if re.match(r"CREATE\s+VIRTUAL\s+", ddl or "", re.I):
                    raise ValueError("virtual tables unsupported")
                columns = [dict(zip(("cid","name","type","notnull","default","pk"), r))
                           for r in db.execute(info)]
                refs = [dict(zip(("id","seq","table","from","to","on_update","on_delete","match"), r))
                        for r in db.execute(fk)]
                pk = [c["name"] for c in sorted(columns, key=lambda c: c["pk"]) if c["pk"]]
                order = ",".join(map(_sql_ident, pk))
                query = f"SELECT * FROM {ident}" + (f" ORDER BY {order}" if order else "")
                cur = db.execute(query)
                header = [c[0] for c in cur.description]
                data = cur.fetchall()
                yield name, header, data, dict(format="sqlite", encoding=enc, ddl=ddl, schema=columns,
                                              foreign_keys=refs, sql=[master, info, fk, query])
            except (sqlite3.Error, ValueError) as exc:
                notes.append(f"{path.name}::{name}: {exc}")


def _field_names(header, label, notes):
    fields = []
    for j, old in enumerate(header, 1):
        name = str(old).strip() or f"column_{j}"
        base, i = name, 1
        while name in fields:
            i += 1
            name = f"{base}_{i}"
        if name != old:
            notes.append(f"{label}: column {j} {old!r} mapped to {name!r}")
        fields.append(name)
    return fields


def _choose_table(pool, label):
    if not label:
        return max(pool, key=lambda t: (len(t["rows"]) * len(t["fields"]),
                                        len(t["fields"]), t["format"] == "sqlite"))
    matches = [t for t in pool if label in (t["id"], t["name"], t["file"], t["path"])]
    if len(matches) != 1:
        raise ValueError(f"missing or ambiguous table {label!r}; choices {[t['id'] for t in pool]}")
    return matches[0]


def _field_list(v):
    return [v] if isinstance(v, str) else list(v)


def _check_columns(wanted, fields):
    absent = sorted(set(wanted) - set(fields))
    if absent:
        raise ValueError(f"missing columns {absent}; available {fields}")


_NA_CODES = ["", "NA", "N/A", "NULL", "NaN", "?"]


def _join_table(rows, fields, origins, right, spec, notes):
    left_keys = _field_list(spec.get("left_on", spec.get("on", [])))
    right_keys = _field_list(spec.get("right_on", left_keys))
    how = spec.get("how", "left")
    if not left_keys or len(left_keys) != len(right_keys) or how not in ("left", "inner"):
        raise ValueError("join requires corresponding keys and how=left or inner")
    _check_columns(left_keys, fields)
    _check_columns(right_keys, right["fields"])
    nulls = {str(c).strip().casefold() for c in spec.get("missing", _NA_CODES)} | {""}

    def key(row, names):
        parts = tuple(row[k].strip() for k in names)
        if not any(v.casefold() in nulls for v in parts):
            return parts

    right_map = defaultdict(list)
    for j, r in enumerate(right["rows"], 1):
        k = key(r, right_keys)
        if k is not None:
            right_map[k].append((j, r))
    multi = sum(len(g) > 1 for g in right_map.values())
    if multi and spec.get("allow_many") is not True:
        raise ValueError(f"{right['id']}: {multi} nonunique right keys; specify allow_many only after review")
    add = {}
    for f in right["fields"]:
        if f in right_keys and f == left_keys[right_keys.index(f)]:
            continue
        new = spec.get("prefix", "") + f
        if new in fields and "prefix" not in spec:
            new = right["name"] + "." + f
        if new in fields or new in add.values():
            raise ValueError(f"join column collision: {new!r}, specify prefix")
        add[f] = new
    joined, indexes, misses, used = [], [], [], set()
    for i, row in enumerate(rows):
        pairs = right_map.get(key(row, left_keys))
        if not pairs:
            misses.append(i+1)
            if how == "inner":
                continue
            pairs = [(None, {})]
        for j, r in pairs:
            if j is not None:
                used.add(j)
            joined.append({**row, **{dest:r.get(f, "") for f, dest in add.items()}})
            indexes.append(origins[i] + [j])
    orphan = [j for j in range(1, len(right["rows"])+1) if j not in used]
    dropped = len(misses) if how == "inner" else 0
    extra = len(joined) - (len(rows) - dropped)
    if misses or orphan or extra or multi:
        notes.append(f"{right['id']}: unmatched left={len(misses)}, unused right={len(orphan)}, "
                     f"lost={dropped}, expanded={extra}, repeated right keys={multi}")
    if not joined:
        raise ValueError(f"{right['id']}: no rows after join")
    summary = dict(table=right["id"], left_on=left_keys, right_on=right_keys, how=how, mapping=add,
                   n_before=len(rows), n_after=len(joined), n_right=len(right["rows"]), right_duplicates=multi,
                   unmatched_left=misses, unused_right=orphan, dropped=dropped, expanded=extra,
                   key_rule="trimmed, case sensitive, nulls never match", null_codes=sorted(nulls))
    return joined, fields + list(add.values()), indexes, summary


def _same_rows(a, b):
    def canonical(value):
        if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value):
            try:
                return Decimal(value)
            except ArithmeticError:
                pass
        return value

    def bag(table):
        return Counter(tuple(canonical(r[f]) for f in a["fields"]) for r in table["rows"])

    return (set(a["fields"]) == set(b["fields"]) and len(a["rows"]) == len(b["rows"])
            and bag(a) == bag(b))


def ingest(paths, cfg):
    notes, tables = [], []
    names = Counter(p.name for p in paths)
    for path in paths:
        try:
            sqlite = path.suffix.lower() in (".sqlite", ".db", ".sqlite3", ".db3")
            if not sqlite:
                with path.open("rb") as stream:
                    sqlite = stream.read(16) == b"SQLite format 3\x00"
            reader = _db_tables(path, notes) if sqlite else _flat_tables(path, cfg, notes)
            seen = False
            for name, header, records, meta in reader:
                seen = True
                file_id = path.name if names[path.name] == 1 else str(path)
                label = file_id + ("::" + name if name else "")
                fields = _field_names(header, label, notes)
                rows = [dict(zip(fields, map(_cell_text, r))) | {f:"" for f in fields[len(r):]}
                        for r in records]
                if not fields or not rows:
                    notes.append(f"{label}: empty table")
                tables.append(dict(meta, id=label, name=name or path.stem, file=path.name, path=str(path),
                                   fields=fields, rows=rows, n_rows=len(rows), raw_fields=header))
            if not seen:
                notes.append(f"{path.name}: no accessible tables")
        except (OSError, sqlite3.Error, csv.Error, ValueError, LookupError) as exc:
            notes.append(f"{path.name}: {exc}")
    pool = [t for t in tables if t["fields"] and t["rows"]]
    if not pool:
        raise ValueError("no usable source: " + " | ".join(notes))
    base = _choose_table(pool, cfg.get("table"))
    rename = cfg.get("rename", {})
    _check_columns(rename, base["fields"])
    mapping = {k: rename.get(k, k) for k in base["fields"]}
    fields = list(mapping.values())
    if len(set(fields)) != len(fields) or not all(isinstance(k, str) and k.strip() for k in fields):
        raise ValueError("rename produced empty or duplicate fields")
    rows = [{mapping[k]:v for k,v in r.items()} for r in base["rows"]]
    origins = [[i] for i in range(1, len(rows)+1)]
    joins = []
    for spec in cfg.get("joins", []):
        right = _choose_table(pool, spec["table"])
        rows, fields, origins, item = _join_table(rows, fields, origins, right, spec, notes)
        joins.append(item)
    others = [t for t in pool if t is not base and t["id"] not in [j["table"] for j in joins]]
    for t in others:
        same = _same_rows(base, t)
        t["mirror_by_value"] = same
        if not same:
            notes.append(f"{t['id']} not used (not an equivalent snapshot); verify table or set explicit joins")
    audit = dict(selected=base["id"], selection_rule="explicit" if cfg.get("table") else
                 "most cells, then width, then SQLite, then first; no implicit joins",
                 mirror_rule="equal field sets and row multisets, decimal strings compared numerically",
                 mapping=mapping, fields=fields, joins=joins, n_rows=len(rows), row_sources=origins,
                 sources=[{k:v for k,v in t.items() if k != "rows"} for t in tables], warnings=notes)
    return rows, fields, audit


_DECIMAL_TEXT = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _parsed_number(s):
    s = s.strip().replace("−", "-")
    if not _DECIMAL_TEXT.fullmatch(s):
        return None
    try:
        value = Decimal(s)
        as_float = float(value)
        if math.isfinite(as_float) and (as_float or not value):
            return value
    except (ValueError, ArithmeticError):
        pass
    return None


def _numeric_cell(s, spec):
    suffix = spec.get("suffix", "")
    if suffix and s.endswith(suffix):
        s = s[:-len(suffix)].rstrip()
    v = _parsed_number(s)
    if v is None:
        return ""
    if spec:
        v = v * Decimal(str(spec.get("factor", 1))) + Decimal(str(spec.get("offset", 0)))
        if _parsed_number(str(v)) is None:
            return ""
    return str(v)


def _distribution(items, fields, numeric):
    summary = {}
    for f in fields:
        vals = [r[f] for _,r in items if r[f]]
        out = dict(n=len(vals), blank=len(items)-len(vals), distinct=len(set(vals)))
        if f in numeric:
            x = [float(v) for s in vals if (v := _parsed_number(s)) is not None]
            out.update(n_numeric=len(x))
            if x:
                m = math.fsum(v/len(x) for v in x)
                out.update(min=min(x), mean=m, max=max(x))
        elif vals:
            out["top"] = Counter(vals).most_common(5)
        summary[f] = out
    return summary


def _duplicates(items, fields, numeric, keys):
    raw, approx, grouped = {}, {}, {}
    exact, near, conflicts, incomplete = {}, {}, {}, []
    for i, r in items:
        values = tuple(r[f] for f in fields)
        first = raw.setdefault(values, i)
        if first != i:
            exact.setdefault(first, []).append(i)
        signature = []
        for f in fields:
            s = unicodedata.normalize("NFKC", r[f]).strip().casefold()
            number = _parsed_number(s) if f in numeric else None
            signature.append(format(float(number), ".5g") if number is not None else " ".join(s.split()))
        other = approx.setdefault(tuple(signature), first)
        if first == i and other != first:
            near.setdefault(other, []).append(i)
        if keys:
            key = tuple(r[k].strip() for k in keys)
            if not all(key):
                incomplete.append(i)
            else:
                ref = grouped.setdefault(key, first)
                if ref != first and first == i:
                    conflicts.setdefault(ref, []).append(i)
    return dict(exact=exact, near=near, conflicting_keys=conflicts, incomplete_keys=incomplete,
                rule="stage 1 full string tuples; near uses NFKC/casefold/whitespace & numeric 5 sig figs. "
                     "Map from first stage 1 row to subsequent rows. Only exact excess eligible for removal.")


def _screen(items, numeric, bounds):
    flags, limits = [], {}
    for f in numeric:
        pairs = [(i,float(r[f])) for i,r in items if r[f]]
        lo, hi = bounds.get(f, [None,None])
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"reversed bounds: {f}")
        iqr_lo = iqr_hi = median = mad = None
        if len(pairs) >= 4:
            a = np.array([v for _,v in pairs], dtype=float)
            q1, median, q3 = map(float, np.percentile(a, [25,50,75]))
            mad = float(np.median(np.abs(a - median)))
            iqr_lo, iqr_hi = q1 - 1.5*(q3-q1), q3 + 1.5*(q3-q1)
        limits[f] = dict(n=len(pairs), bounds=[lo,hi], fences=[iqr_lo,iqr_hi], median=median, mad=mad)
        for i, v in pairs:
            why = []
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                why.append("bounds")
            if iqr_lo is not None and not iqr_lo <= v <= iqr_hi:
                why.append("IQR")
            if mad and 0.67448975 * abs(v - median) > 3.5 * mad:
                why.append("MAD")
            if why:
                flags.append(dict(row=i, field=f, value=v, rules=why))
    return dict(flags=flags, thresholds=limits,
                rule="Retain. Inclusive physical bounds; n>=4 for 1.5 IQR fences and |modified Z|>3.5 (MAD>0).")


def clean(rows, fields, cfg):
    if not rows or not fields:
        raise ValueError("empty stage 1 table")
    units = cfg.get("units", {})
    bounds = cfg.get("bounds", {})
    codes = cfg.get("missing_by_field", {})
    force = set(_field_list(cfg.get("numeric", []))) | set(units) | set(bounds)
    text = set(_field_list(cfg.get("text", [])))
    keys = _field_list(cfg.get("keys", []))
    required = _field_list(cfg.get("drop_missing", []))
    _check_columns(force | text | set(keys) | set(required) | set(codes), fields)
    if text & force:
        raise ValueError("conflicting text and numeric directives")
    dedup = cfg.get("dedup", False)
    if dedup not in (False, True, "exact"):
        raise ValueError("clean.dedup expects true, false or 'exact'")
    base = _field_list(cfg.get("missing", _NA_CODES))
    missing = {f: {str(v).strip().casefold() for v in base + _field_list(codes.get(f, []))} | {""}
               for f in fields}
    notes, numeric, profile, changes = [], [], {}, []
    for f in fields:
        vals = [r[f].strip() for r in rows if r[f].strip().casefold() not in missing[f]]
        ok = sum(_parsed_number(s) is not None for s in vals)
        zero_prefix = any(re.fullmatch("0[0-9]+", s) for s in vals)
        infer = bool(vals) and 3 * ok >= 2 * len(vals) and not zero_prefix
        if f in force or (f not in text and infer):
            numeric.append(f)
        elif ok and ok < len(vals) and f not in text:
            notes.append(f"{f}: mixed values kept as text; review clean.numeric")
        profile[f] = dict(type="numeric" if f in numeric else "text", parseable=ok, candidates=len(vals),
                          override=f in force or f in text, leading_zero=zero_prefix)
    items = list(enumerate(rows, 1))
    duplicates = _duplicates(items, fields, numeric, keys)
    excess = {i for group in duplicates["exact"].values() for i in group}
    steps = []

    def record(rule, data, removed=()):
        steps.append(dict(rule=rule, n_before=steps[-1]["n_after"] if steps else len(rows),
                          n_after=len(data), removed=sorted(removed),
                          distribution=_distribution(data, fields, numeric)))

    record("input", items)
    normalized = []
    missing_input, invalid = Counter(), Counter()
    for i, row in items:
        clean_row = {}
        for f, raw in row.items():
            value = raw.strip()
            reason = "trim"
            if value.casefold() in missing[f]:
                missing_input[f] += 1
                reason, value = "missing", ""
            elif f in numeric:
                value = _numeric_cell(value, units.get(f, {}))
                reason = "unit" if f in units else "numeric"
                if not value:
                    invalid[f] += 1
                    reason = "unparseable"
            if value != raw:
                changes.append(dict(row=i, field=f, before=raw, after=value, rule=reason))
            clean_row[f] = value
        normalized.append((i, clean_row))
    record("trim, missing codes, type and unit conversion", normalized)
    retained = [(i,r) for i,r in normalized if not (dedup and i in excess)]
    record("drop exact excess" if dedup else "retain duplicates", retained, excess if dedup else [])
    dropped = {i for i,r in retained if any(not r[k] for k in required)}
    final = [(i,r) for i,r in retained if i not in dropped]
    record("require nonmissing in specified fields only", final, dropped)
    if not final:
        raise ValueError("all rows removed; review clean.drop_missing and numeric rules")
    outliers = _screen(final, numeric, bounds)
    retained_missing = {f:sum(not r[f] for _,r in final) for f in fields}
    if invalid:
        notes.append(f"unparseable numeric cells made missing, raw values logged: {dict(invalid)}")
    if excess and not dedup:
        notes.append(f"{len(excess)} repeated records retained; verify independent units")
    if duplicates["near"] or duplicates["conflicting_keys"] or duplicates["incomplete_keys"]:
        notes.append("near duplicates, conflicting or missing keys: review duplicates; no conflict merge")
    if outliers["flags"]:
        notes.append("flagged cells retained; review outliers and assess sensitivity")
    ledger = dict(n_before=len(rows), n_after=len(final), numeric=numeric, types=profile,
                  type_rule=">=2/3 finite decimal and no zero-padded integer; explicit rules override",
                  units={f:spec.get("unit","") for f,spec in units.items()}, conversions=units,
                  source_rows=[i for i,_ in final], steps=steps, changes=changes, warnings=notes,
                  missing_codes={f:sorted(c) for f,c in missing.items()}, input_missing=dict(missing_input),
                  invalid_numeric=dict(invalid), missing_by_field=retained_missing,
                  missing_count=sum(retained_missing.values()), duplicate_count=len(excess),
                  duplicates=duplicates, outlier_count=len(outliers["flags"]), outliers=outliers)
    return [r for _,r in final], fields.copy(), ledger



def visualize(rows, fields, stats, cfg, out):
    """Render only complete observations for each panel, recording the exact subset."""
    import hashlib
    import math
    import unicodedata
    from collections import Counter
    import numpy as np
    import matplotlib as mpl
    from matplotlib import font_manager as fm, ticker
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    sel = stats.get("selection", {})
    desc = stats.get("descriptive", {})
    x, y, g, c = [sel.get(k) for k in ("x", "y", "group", "categorical")]
    units, labels = cfg.get("units", {}), cfg.get("labels", {})
    plots, notes, aliases = [], [], {}
    # Choose a local TrueType font. Keep machine-readable keys if glyphs are absent.
    family = "DejaVu Sans"
    sample = list(fields) + list(units.values()) + list(labels.values())
    sample += [r[k] for r in rows[:50] for k in (g, c) if k in fields]
    if any(not str(s).isascii() for s in sample):
        installed = {f.name for f in fm.fontManager.ttflist if f.fname.lower().endswith(".ttf")}
        family = next((f for f in ("DengXian", "Noto Sans SC", "SimHei", "Arial Unicode MS")
                       if f in installed), family)
    glyphs = fm.get_font(fm.findfont(family)).get_charmap()
    ink, muted, blue, ochre = "#182F42", "#466072", "#006FA0", "#C55300"
    style = {"pdf.fonttype": 42, "font.family": family, "font.size": 10,
             "axes.unicode_minus": False, "axes.labelcolor": ink, "axes.edgecolor": "#8397A2",
             "text.color": ink, "xtick.color": muted, "ytick.color": muted,
             "axes.spines.right": False, "axes.spines.top": False, "axes.axisbelow": True}
    if "text.parse_math" in mpl.rcParams:
        style["text.parse_math"] = False

    def label(value, key, limit=22):
        s = " ".join(str(value).split())
        width = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)
        if (not s or width > limit or not all(ord(ch) in glyphs for ch in s)
                or "$" in s or s in aliases):
            aliases[key] = str(value)
            return key
        return s

    def axis(k):
        code = f"F{fields.index(k)+1:02}"
        name = label(labels.get(k, k), code, 32)
        return name + " [" + label(units[k], code+"U", 15) + "]" if units.get(k) else name

    def number(v):
        try:
            return math.isfinite(float(v))
        except (ValueError, TypeError, OverflowError):
            return False

    def subset(kind, cols, numeric, why):
        ids = [i for i, r in enumerate(rows, 1) if kind == "completeness" or all(
            number(r[k]) if k in numeric else bool(r[k]) for k in cols)]
        data = [rows[i-1] for i in ids]
        name = "figure_" + kind
        item = dict(kind=kind, columns=cols, numeric=numeric, n=len(ids), excluded=len(rows)-len(ids),
                    row_sha256=hashlib.sha256(",".join(map(str, ids)).encode("ascii")).hexdigest(),
                    rationale=why, png=name+".png", pdf=name+".pdf",
                    units={k: units.get(k) for k in numeric})
        return data, item

    def panel(item, title, note, lines=0):
        h = max(4.4, 1.95+lines*.50)
        fig = Figure(figsize=(7.4, h))
        FigureCanvasAgg(fig)
        left = .24 if lines else .13
        ax = fig.add_axes([left, .65/h, .96-left, 1-1.70/h])
        fig.text(.035, 1-.30/h, title, fontsize=15, weight="bold")
        fig.text(.96, 1-.30/h, f"n={item['n']}", ha="right", fontsize=12, color=blue, weight="bold")
        fig.text(.035, 1-.59/h, note, fontsize=9.5, color=muted)
        ax.tick_params(length=0, pad=7, labelsize=9.5)
        ax.grid(axis="x" if lines else "y", color="#DFE8EC", lw=.75)
        ax.xaxis.set_major_locator(ticker.MaxNLocator(nbins=6))
        ax.yaxis.set_major_locator(ticker.MaxNLocator(nbins=6))
        for direction in (ax.xaxis, ax.yaxis):
            direction.set_major_formatter(ticker.FuncFormatter(lambda v, pos: f"{v:.5g}"))
        item.update(title=title, encoding=note, dpi=320)
        return ax

    def save(ax, item):
        item.update(xlabel=ax.get_xlabel(), ylabel=ax.get_ylabel())
        for ext in ("png", "pdf"):
            meta = {"CreationDate": None, "ModDate": None} if ext == "pdf" else {}
            ax.figure.savefig(out / item[ext], dpi=320, bbox_inches="tight",
                              pad_inches=.18, facecolor="white", metadata=meta)
        plots.append(item)
        ax.figure.clear()

    def span(a):
        low, high = min(0., float(min(a))), max(0., float(max(a)))
        pad = (high-low)*.055 or .5
        return low-pad, high+pad

    def scale(item, k, a):
        lo, hi = float(min(a)), float(max(a))
        name, offset = axis(k), 0.
        if 0 < hi-lo < .05*max(abs(lo), abs(hi)):
            offset = round((hi+lo)/2, -math.floor(math.log10(hi-lo)))
            item.setdefault("axis_offsets", {})[k] = offset
            item["rationale"] += f"{k} 跨度窄，坐标为原值减去 {offset}，全部观测保留。"
            name += f" - ({offset})"
        return name, offset

    # Limit checks use whole columns so the chart never drops an extreme observation.
    for field in (x, y):
        if not field:
            continue
        peak = max((abs(float(r[field])) for r in rows if number(r[field])), default=0.)
        if peak and not 1e-280 <= peak <= 1e280:
            notes.append(f"{field}: 数值超出安全绘图范围，省略相关数值图，请先显式转换单位。")
            if field == x:
                x = None
            if field == y:
                y = None

    with mpl.rc_context(style):
        if g and y:
            data, item = subset("group", [g, y], [y], "比较组内原始观测、中心和四分位距，保留极端值。")
            groups = {}
            for r in data:
                groups.setdefault(r[g], []).append(float(r[y]))
            if 1 <= len(groups) <= 16:
                ax = panel(item, "Group profiles", "Dots show observations. Diamonds mark medians and thick lines span Q1 to Q3.", len(groups))
                rng, ticks, summaries = np.random.default_rng(0), [], {}
                vals = np.array([float(r[y]) for r in data])
                xlabel, offset = scale(item, y, vals)
                for i, (key, a) in enumerate(sorted(groups.items())):
                    rec = stats.get("group_summary", {}).get(key)
                    if rec and rec["n"] != len(a):
                        raise ValueError("group size differs from analysis")
                    if rec and all(rec.get(k) is not None for k in ("q1","median","q3")):
                        q1, med, q3 = rec["q1"], rec["median"], rec["q3"]
                    else:
                        q1, med, q3 = map(float, np.percentile(a, [25,50,75]))
                    summaries[key] = dict(n=len(a), q1=q1, median=med, q3=q3)
                    ticks.append(label(key, f"G{i+1:02}", 14)+f"\nn={len(a)}")
                    ax.scatter(np.asarray(a)-offset, i+rng.uniform(-.22,.22,len(a)), s=17, c=blue,
                               alpha=.43, linewidths=0, rasterized=len(a)>2000)
                    ax.plot([q1-offset,q3-offset], [i,i], c=ink, lw=4, solid_capstyle="round")
                    ax.plot(med-offset, i, "D", color=ochre, markeredgecolor="white", markersize=7)
                ax.set_yticks(range(len(ticks)), labels=ticks)
                ax.set(ylim=(len(ticks)-.5, -.5), xlim=span(vals-offset),
                       xlabel=xlabel, ylabel=axis(g))
                item.update(groups=summaries, jitter_seed=0)
                save(ax, item)
            else:
                notes.append("组别超过 16 或无可用观测，省略组间图。")

        if x and y and x != y:
            data, item = subset("scatter", [x,y], [x,y], "展示成对有效测量的关联形状及离群点，避免假定线性。")
            if data:
                a, b = [np.array([float(r[k]) for r in data]) for k in (x,y)]
                xlabel, ox = scale(item, x, a)
                ylabel, oy = scale(item, y, b)
                a, b = a-ox, b-oy
                ax = panel(item, "Paired measurements", "One point per complete pair. Darker regions indicate overlapping observations.")
                ax.scatter(a, b, c=blue, linewidths=0, alpha=.58 if len(a)<500 else .32,
                           s=22 if len(a)<500 else 11, rasterized=len(a)>2000)
                ax.set(xlim=span(a), ylim=span(b), xlabel=xlabel, ylabel=ylabel)
                save(ax, item)
            else:
                notes.append("无完整数值对，省略散点图。")

        if y:
            data, item = subset("histogram", [y], [y], "区间频数展示数值分布与尾部，虚线指示中位数。")
            if data:
                vals = [float(r[y]) for r in data]
                rec = desc.get(y, {})
                if rec and rec["n"] != len(vals):
                    raise ValueError("histogram size differs from analysis")
                med = rec.get("median")
                if med is None:
                    med = float(np.median(vals))
                ax = panel(item, "Observed distribution", "Bars show counts by interval. The dashed line marks the median.")
                if min(vals) == max(vals):
                    half = abs(vals[0])*.04 or .5
                    bins = [vals[0]-half, vals[0]+half]
                else:
                    k = min(math.ceil(math.log2(len(vals)))+1, len(set(vals)))
                    bins = np.unique(np.linspace(min(vals),max(vals),k+1))
                counts, edges = np.histogram(vals, bins=bins)
                xlabel, offset = scale(item, y, edges)
                ax.bar(edges[:-1]-offset, counts, width=np.diff(edges), align="edge",
                       color=blue, edgecolor="white", linewidth=.7)
                ax.axvline(med-offset, color=ochre, ls="--", lw=1.9)
                ax.yaxis.set_major_locator(ticker.MaxNLocator(integer=True, nbins=6))
                ax.set(xlabel=xlabel, ylabel="Observations", xlim=span(edges-offset), ylim=(0,max(counts)*1.10))
                item.update(counts=counts.tolist(), edges=edges.tolist(), median=med)
                save(ax, item)

        if g and c and g != c:
            data, item = subset("contingency", [g,c], [], "以带数字的色阶矩阵展示分类变量联合频数及稀疏单元。")
            a, b = [sorted({r[k] for r in data}) for k in (g,c)]
            if data and len(a) <= 14 and len(b) <= 9:
                freq = Counter((r[g],r[c]) for r in data)
                cells = [[freq[i,j] for j in b] for i in a]
                ax = panel(item, "Joint frequencies", "Each cell contains a count. Darker cells indicate more observations.", len(a))
                ax.grid(False)
                vmax = max(freq.values())
                ax.imshow(cells, aspect="auto", cmap="Blues", vmin=0, vmax=vmax)
                for i, row in enumerate(cells):
                    for j, n in enumerate(row):
                        ax.text(j,i,str(n),ha="center",va="center",color="white" if n>.6*vmax else ink)
                ax.set_yticks(range(len(a)), labels=[label(s,f"G{i+1:02}",14) for i,s in enumerate(a)])
                ax.set_xticks(range(len(b)), labels=[label(s,f"C{i+1:02}",7) for i,s in enumerate(b)], rotation=30, ha="right")
                ax.set(xlabel=axis(c), ylabel=axis(g))
                item.update(levels=[a,b], counts=cells)
                save(ax, item)
            else:
                notes.append("联合频数矩阵过大或无有效配对，省略热图。")

        if not plots:
            key = g or c or min(fields, key=lambda k: len({r[k] for r in rows if r[k]}) or math.inf)
            data, item = subset("counts", [key], [], "分类观测逐类计数。")
            freq = Counter(r[key] for r in data)
            if 1 <= len(freq) <= 16:
                title, note = "Category frequencies", "Bars count non-missing records in each category."
                ticks = [label(s, f"L{i+1:02}",14) for i,s in enumerate(freq)]
                ylabel = axis(key)
            else:
                cols = fields[:16]
                data, item = subset("completeness", cols, [], "无适宜展示的低基数列或数值观测，改绘字段完整度。")
                freq = {k:sum(bool(r[k]) for r in rows) for k in cols}
                title, note = "Field coverage", "Bars count non-missing records by field, in source order (up to 16 fields)."
                ticks = [label(k, f"F{i+1:02}",14) for i,k in enumerate(cols)]
                ylabel = "Field"
                notes.append(item["rationale"])
            ax = panel(item, title, note, len(freq))
            ax.barh(range(len(freq)), list(freq.values()), height=.56, color=blue)
            ax.set_yticks(range(len(freq)), labels=ticks)
            ax.xaxis.set_major_locator(ticker.MaxNLocator(integer=True, nbins=6))
            ax.set(xlabel="Observations", ylabel=ylabel, xlim=(0, max(1,max(freq.values())*1.1)))
            ax.invert_yaxis()
            item.update(counts=dict(freq))
            save(ax, item)
    if aliases:
        notes.append("受字体或长度限制，图中短标签的原文见 aliases。")
    return dict(figures=plots, aliases=aliases, warnings=notes, font=family)



# --- Workflow, evidence and report ---
import argparse
import datetime
import hashlib
import importlib.metadata
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import traceback

STAGES = ['ingest', 'clean', 'analyze', 'visualize', 'report']
HERE = Path(__file__).resolve().parent
CODE = ['pipeline_runner.py', 'science.py', 'verify_pipeline.py']
DATA_EXT = {'.csv', '.tsv', '.json', '.jsonl', '.ndjson', '.sqlite', '.sqlite3', '.db', '.db3'}


def _convert(obj):
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "tolist"):
        return obj.tolist()
    raise TypeError(type(obj).__name__)


def _dump(value, pretty=False):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=_convert,
                      indent=2 if pretty else None, sort_keys=False)


def _digest(value):
    return hashlib.sha256(_dump(value).encode()).hexdigest()


def _hash(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def _read(path):
    def bad(value):
        raise ValueError('nonfinite JSON number ' + value)
    return json.loads(path.read_text(encoding='utf-8-sig'), parse_constant=bad)


def _write(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    text = obj if isinstance(obj, str) else _dump(obj, True) + '\n'
    temp = path.with_name('.' + path.name + '.writing')
    temp.write_bytes(text.encode('utf-8'))
    temp.replace(path)


def _copy(src, dst):
    dst.parent.mkdir(exist_ok=True, parents=True)
    temp = dst.with_name('.' + dst.name + '.copying')
    shutil.copyfile(src, temp)
    temp.replace(dst)


def _table(path):
    with path.open('r', encoding='utf8', newline='') as f:
        reader = csv.DictReader(f)
        return list(reader), reader.fieldnames


def _save_table(path, rows, fields):
    if not fields or not rows:
        raise ValueError('no records left after this stage')
    with path.open('w', encoding='utf8', newline='') as f:
        writer = csv.DictWriter(f, fields, lineterminator='\r\n')
        writer.writeheader()
        writer.writerows(rows)


def _stage(i):
    return 'stage_%02d' % i


def _checkpoint(i):
    return 'checkpoints/' + _stage(i) + '.json'


def _env():
    versions = {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version}
    for lib in ('numpy', 'scipy', 'matplotlib', 'Pillow'):
        try:
            versions[lib] = importlib.metadata.version(lib)
        except importlib.metadata.PackageNotFoundError:
            versions[lib] = None
    return versions


def _discover(src, excluded, work, out):
    if not src.exists():
        raise FileNotFoundError(str(src))
    paths = [src] if src.is_file() else sorted(
        p for p in src.rglob('*') if p.is_file() and not p.is_symlink()
        and p.suffix.lower() in DATA_EXT and p.resolve() not in excluded
        and p.name.lower() not in {'case.json', 'pipeline_config.json'}
        and out not in p.parents and (work not in p.parents or work in src.parents))
    if not paths:
        raise ValueError('no CSV/TSV/JSON/SQLite found in ' + str(src))
    for p in paths:
        if out in p.parents or work in p.parents and any(
                (work / d) in p.parents for d in ('checkpoints', 'history')):
            raise ValueError('input overlaps managed output or checkpoints')
        for suffix in ['-wal', '-journal']:
            journal = p.with_name(p.name + suffix)
            if journal.exists() and journal.stat().st_size:
                raise ValueError('active journal, supply a consistent SQLite snapshot: ' + str(p))
    return paths


def _sources(paths):
    return [dict(path=str(p), snapshot='raw/%03d/%s' % (i, p.name),
                 bytes=p.stat().st_size, sha256=_hash(p)) for i, p in enumerate(paths, 1)]


def _dependencies(i, cfg, raw, code, env, case):
    sections = {
        1: [raw, cfg.get('ingest', {}), env['sqlite']],
        2: [cfg.get('clean', {})],
        3: [cfg.get('analysis', {}), env['scipy'], code['science.py']],
        4: [cfg.get('plot', {}), env['matplotlib'], env['Pillow']],
        5: [case, cfg, code, env]
    }
    return _digest([i, code['pipeline_runner.py'], env['python'], env['numpy'], *sections[i]])


def _proof(out, checkpoints):
    return {_stage(i): {'status': cp['status'], 'path': _checkpoint(i),
                        'sha256': _hash(out / _checkpoint(i))}
            for i, cp in enumerate(checkpoints, 1)}


# Template variables are resolved in one substitution pass. Values never become instructions.
REPORT_TEMPLATE = """# {{title}}

{{scope}}

## 样本流与字段核对

{{source}}

{{flow}}

## 描述统计

{{descriptive}}

{{groups}}

## 检验、估计与解释

{{inference}}

{{assumptions}}

## 图件与数据口径

{{figures}}

## 局限与复核

{{limits}}

{{audit}}
"""


def _cell(x):
    if x is None:
        return '—'
    if isinstance(x, (dict, list)):
        x = _dump(x)
    return (str(x).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            .replace('|', '&#124;').replace('\r', ' ').replace('\n', ' ').replace('`', '&#96;'))


def _grid(head, body):
    def line(vals):
        return '| ' + ' | '.join(_cell(v) for v in vals) + ' |'
    return '\n'.join([line(head), line(['---']*len(head))] + [line(row) for row in body])


def _bullet(value):
    if isinstance(value, dict):
        return '\n'.join('- ' + _cell(k) + ' · ' + _cell(v) for k,v in value.items())
    return '\n'.join('- ' + _cell(x) for x in value)


def _metrics(a, l, stats):
    return dict(n_raw=a['n_rows'], n_clean=l['n_after'], n_removed=l['n_before']-l['n_after'],
                missing_count=l['missing_count'], duplicate_count=l['duplicate_count'],
                outlier_count=l['outlier_count'], tests=len(stats['tests']))


def render_report(a, l, s, v, result, cfg):
    m, sel = result['metrics'], s['selection']
    title = _cell(cfg.get('title') or '科研数据分析报告')
    scope = ('案例 ' + _cell(result['case_id']) + ' · ' + _cell(result['status']) +
             '\n\n' + _cell(cfg.get('question', '探索数据分布与变量关系，未指定研究假设。')))
    if result.get('interpretation'):
        scope += '\n\n' + _cell(result['interpretation'])
    roles = dict(y='响应', x='成对测量', group='分组', categorical='第二分类变量', predictors='回归解释变量')
    scope += '\n\n' + '，'.join(label + '为 ' + _cell(sel[k]) for k,label in roles.items() if sel.get(k))
    source = ('主表 ' + _cell(a['selected']) + '。原件、字段、编码、键与读取记录见 [导入审计](ingest.json)。\n\n' +
              _grid(['原始快照', 'SHA-256'], [(r['snapshot'], r['sha256']) for r in a['raw_files']]))
    flow = ('对齐后 {n_raw} 行，清洗后 {n_clean} 行，移除 {n_removed} 行。'
            '清洗表缺失 {missing_count} 个单元格，清洗前完全重复的多余记录 {duplicate_count} 行，'
            '清洗后标记异常 {outlier_count} 个单元格。重复和异常标记本身不构成排除依据。').format(**m)
    flow += '\n\n' + _grid(['指标', '实测值'], m.items())
    flags = Counter(f['field'] for f in l['outliers']['flags'])
    flow += '\n\n' + _grid(['字段','类型','原缺失','解析失败','最终缺失','保留异常','单位'],
             [[k,d['type'],l['input_missing'].get(k,0),l['invalid_numeric'].get(k,0),
               l['missing_by_field'][k],flags[k],l['units'].get(k)] for k,d in l['types'].items()])
    flow += ('\n\n按缺失码与字段类型规范值，不插补。完全重复按对齐表原字符串判断，'
             '近似或键冲突仅标记。物理界限按配置，样本足够时同时检查四分位距与中位绝对偏差。'
             '清洗配置 ' + _cell(cfg.get('clean', {})) + '。逐步影响与原始记录定位见 [清洗账本](cleaning_ledger.json)。')
    def describe(data, label):
        keys = ['n', 'missing', 'mean', 'sd', 'median', 'q1', 'q3', 'min', 'max', 'ci95']
        return _grid([label, *keys], [[k, *[d.get(key) for key in keys]] for k, d in data.items()])
    descriptive = describe(s['descriptive'], '字段') if s['descriptive'] else '无适用数值字段。'
    descriptive += '\n\nsd 为样本标准差，ci95 为均值的 t 区间。未注明的单位沿用原记录。频数及完整精度见 [统计结果](statistics.json)。'
    groups = describe(s['group_summary'], '组别') if s.get('group_summary') else ''
    for name,q in s.get('queries',{}).items():
        groups += '\n\n### ' + _cell(name) + '\n\n'
        if 'rows' in q:
            groups += _grid(q['columns'],[row.values() for row in q['rows'][:20]])
            groups += '\n\n输出 ' + str(q['n']) + ' 行，正文最多显示前 20 行。SQL 与完整查询结果见 statistics.json。'
        else:
            groups += '查询失败，' + _cell(q.get('error'))
    tests = s['tests']
    cols = ['method', 'variables', 'contrast', 'n', 'statistic', 'p', 'p_adjusted', 'effect_name', 'effect', 'ci95', 'ci_method']
    inference = '无可支持的推断。样本、测量层级及方差条件请见下文。'
    if tests:
        inference = ('共 {tests} 项检验或估计。区间为对应效应的 95% 区间，— 表示不适用或不可估。'.format(**m) +
                     '主检验与事后两两比较分族进行 ' + _cell(s.get('correction')) + ' 校正。')
        if any(t['kind'] in ('group','pairwise') for t in tests):
            inference += '两组差值按列出的前组减后组，秩检验考察分布。'
        if any(t['method']=='Fisher exact' for t in tests):
            inference += 'Fisher 统计列为左上格频数。'
        if any(t.get('p')==0 for t in tests):
            inference += '浮点下溢可使极小概率显示为零。'
        if any('bootstrap' in t['ci_method'] for t in tests):
            inference += '重抽样区间未作多重校正，与检验的构造方法不同，尤其在小样本中可能给出不同判断。'
        inference += '\n\n'+_grid(cols, [[t.get(k) for k in cols] for t in tests])
        lines = []
        for t in tests:
            p = t.get('p_adjusted')
            if p is None:
                continue
            verdict = '有反对原假设的证据' if p < 0.05 else '证据不足以拒绝原假设，不能据此断言等效'
            contrast = t.get('contrast') or t.get('variables', [])
            lines.append('%s（%s）的 %s 为 %s，校正后 p = %s，%s。' % (
                t['method'], '、'.join(map(str, contrast)),
                t.get('effect_name'), t.get('effect'), p, verdict))
        if lines:
            inference += '\n\n按 0.05 阈值作探索性解读，方向遵循表中变量与对照顺序。\n\n' + _bullet(lines)
    if s.get('ols'):
        fit = s['ols']
        inference += ('\n\n回归使用 ' + str(fit['n']) + ' 条完整记录，截距为 ' + str(fit['intercept']) +
                      '，决定系数为 ' + str(fit['r2']) + '，调整后为 ' + str(fit['adjusted_r2']) + '。')
    assumptions = '### 前提与选择\n\n' + _bullet(s.get('assumptions', {}))
    panels = []
    for f in v['figures']:
        panels.append('![%s](%s)\n\n[%s · PDF](%s) · n=%s · %s\n\n%s' % (
            f['kind'], f['png'], f['kind'], f['pdf'], f['n'], _cell(f['columns']), _cell(f['rationale'])))
    figures = '\n\n'.join(panels)
    if v.get('aliases'):
        figures += '\n\n图中短标签与原文字段对应如下。\n\n' + _grid(['标签','原文'],v['aliases'].items())
    limits = _bullet(result['uncertainties'])
    audit = ('清洗表 SHA-256 ' + s['clean_sha256'] +
             '。检查 [字段与图例](figures.json)、[复现记录](reproduction.json) 和 [逐段证据](checkpoints/)。'
             '执行 python -B code/replay.py 以原始快照重算。')
    parts = locals()
    return re.sub(r'\{\{(\w+)\}\}', lambda x: parts[x[1]], REPORT_TEMPLATE)



def contract_fields(contract):
    """Return name -> schema for map, JSON Schema and list forms of output_contract."""
    specs = {}
    def add(items):
        if isinstance(items, str):
            specs.setdefault(items, {})
        elif isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    name = item.get('name') or item.get('field') or item.get('key')
                    if name:
                        specs[str(name)] = item
                    else:
                        add(item)
                else:
                    add(item)
        elif isinstance(items, dict):
            for name, spec in items.items():
                specs[name] = spec if isinstance(spec, dict) else {'type': spec}
        elif items is not None:
            raise ValueError('unsupported output_contract')
    if isinstance(contract, dict):
        wrappers = ('required', 'required_fields', 'fields', 'properties', 'required_keys')
        if any(isinstance(contract.get(k), (dict, list)) for k in wrappers):
            for k in wrappers:
                add(contract.get(k))
        else:
            add(contract)
    else:
        add(contract)
    return specs


def _find(doc, pointer):
    if isinstance(pointer, list):
        return [_find(doc, p) for p in pointer]
    if isinstance(pointer, dict):
        return {key:_find(doc, p) for key,p in pointer.items()}
    if not isinstance(pointer, str):
        raise ValueError('bindings must contain evidence paths')
    obj = doc
    keys = pointer[1:].split('/') if pointer.startswith('/') else pointer.split('.')
    for key in keys:
        key = key.replace('~1','/').replace('~0','~')
        obj = obj[int(key)] if isinstance(obj, list) else obj[key]
    return obj


def _fits(value, spec):
    types = dict(number=(float, int), integer=int, string=str, array=list, object=dict, boolean=bool,
                 **{'null':type(None)})
    kind = spec.get('type')
    if isinstance(kind, list):
        return any(_fits(value, dict(spec, type=t)) for t in kind)
    if isinstance(kind, str) and kind in types:
        if not isinstance(value, types[kind]) or (type(value) is bool and kind in ('number','integer')):
            return False
    if 'enum' in spec and value not in spec['enum']:
        return False
    if isinstance(value, dict):
        if isinstance(spec.get('required'),list) and any(k not in value for k in spec['required'] if isinstance(k,str)):
            return False
        return all(_fits(value[k], child) for k,child in spec.get('properties', {}).items()
                   if k in value and isinstance(child,dict))
    if isinstance(value,list) and isinstance(spec.get('items'),dict):
        return all(_fits(x,spec['items']) for x in value)
    return value is not None or kind == 'null'


def build_result(case, cfg, proof, a, l, s, v):
    metrics = _metrics(a, l, s)
    issues = [msg for obj in [a,l,s,v] for msg in obj['warnings']]
    limits = list(dict.fromkeys(issues + [
        '独立性、抽样机制与测量单位须由研究设计确认。自动选列仅供探索，关联不推出因果。',
        '按各分析所需变量取有效记录。缺失机制与被标记值的真实成因无法从表内确定。']))
    if cfg.get('limitations'):
        limits.extend(cfg['limitations'])
    proof = {**proof, 'stage_05':dict(status='ok', path=_checkpoint(5))}
    files = dict(cleaned_table='cleaned.csv', statistics='statistics.json',
                 report='analysis_report.md', figures=[f[k] for f in v['figures'] for k in ['png','pdf']],
                 raw_table='aligned.csv', ledger='cleaning_ledger.json', source='ingest.json',
                 code='code/replay.py', run_log='reproduction.json', audit='verification.json')
    summary = dict(metrics, selection=s['selection'], descriptive=s['descriptive'],
                   group_summary=s.get('group_summary',{}), tests=s['tests'])
    res = dict(case_id=case.get('case_id', cfg.get('case_id','local')), status='completed_with_warnings' if issues else 'completed',
               metrics=metrics, main_results=summary, sources=a['raw_files'], uncertainties=limits,
               checkpoints=proof, artifacts=files, change_records=l.get('steps',[]),
               evidence=dict(clean_sha256=s['clean_sha256'], statistics_sha256=v['statistics_sha256'],
                             input='ingest.json', changes='cleaning_ledger.json', figures='figures.json',
                             verification='verification.json'))
    context = {**res, **metrics, **summary, **files, 'ingest':a, 'cleaning':l, 'statistics':s, 'plots':v,
               'queries':s.get('queries'), 'query_results':s.get('queries'),
               'answer':summary,'result':summary,'uncertainty':limits,'run_status':res['status'],
               'methods':s['assumptions'],'source_files':a['raw_files'],'cleaning_log':l,
               'field_mapping':a['mapping'],'database_fields':a['sources'],'figures_manifest':v,
               'cleaning_ledger':l, 'results':summary, 'summary':summary, 'analysis':s, 'figures':v['figures'],
               'visualizations':v['figures'], 'assumptions':s['assumptions'], 'limitations':limits,
               'provenance':res['evidence'], 'n':metrics['n_clean'], 'row_count':metrics['n_clean'],
               'cleaned_data':files['cleaned_table'], 'statistical_results':s, 'analysis_report':files['report'],
               'warnings':issues, 'quality_checks':dict(missing=l['missing_count'], outliers=l['outlier_count'],
                    duplicates=l['duplicate_count'], assumptions=s['assumptions'], chart_selection=v['figures'],
                    execution=files['run_log'], database='ingest.json')}
    res['quality_checks'] = context['quality_checks']
    if cfg.get('interpretation'):
        def interpolate(match):
            val = _find(context,match[1].strip())
            if val is None:
                raise ValueError('undefined report value ' + match[1])
            return _dump(val) if isinstance(val,(dict,list)) else str(val)
        res['interpretation'] = context['interpretation'] = re.sub(
            r'\{\{([^{}]+)\}\}', interpolate, cfg['interpretation'])
        context['answer'] = res['interpretation']
    specs = contract_fields(case.get('output_contract'))
    pending = []
    bindings = cfg.get('bindings', {})
    for key in dict.fromkeys([*specs, *bindings]):
        spec = specs.get(key,{})
        if key in res:
            if key in bindings:
                raise ValueError('reserved result field: ' + key)
        else:
            try:
                pointer = bindings.get(key)
                res[key] = _find(context, pointer) if pointer is not None else context.get(key)
                if spec.get('type')=='string' and key in files and key not in bindings and isinstance(files[key],str):
                    res[key] = files[key]
            except (IndexError, ValueError, KeyError, TypeError):
                res[key] = None
        if not _fits(res[key], spec):
            pending.append(key)
    res['unresolved_fields'] = pending
    failed_queries = [name for name in cfg.get('analysis',{}).get('queries',{})
                      if s.get('queries',{}).get(name,{}).get('status')!='ok']
    if pending or failed_queries:
        res['status'] = 'partial'
        proof['stage_05']['status'] = 'degraded'
        if pending:
            limits.append('待按任务语义绑定或类型不符的契约字段 ' + ', '.join(pending))
        if failed_queries:
            limits.append('未成功执行的补充查询 ' + ', '.join(failed_queries))
    return res


REPLAY = '''"""Recompute from archived bytes in a fresh directory adjacent to this delivery."""
import sys
import subprocess
import tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
target = Path(tempfile.mkdtemp(prefix="replay-", dir=root.parent))
print("replay", target, flush=True)
subprocess.check_call([sys.executable, "-B", str(root/"code/pipeline_runner.py"),
    "run-all", "--input", str(root/"raw"), "--work", str(target/"work"),
    "--out", str(target/"output"), "--config", str(root/"pipeline_config.json"),
    "--case", str(root/"case.json")])
'''

REPLOT = '''"""Regenerate figures without the original database or the work directory."""
import sys
sys.dont_write_bytecode = True
import pipeline_runner as r
root = r.HERE.parent
rows, fields = r._table(root/"cleaned.csv")
s = r._read(root/"statistics.json")
if r._hash(root/"cleaned.csv") != s["clean_sha256"]:
    raise ValueError("clean SHA-256 mismatch")
dest = root.parent/"replotted"
dest.mkdir(exist_ok=True)
cfg = r._read(root/"pipeline_config.json")
plot = dict(cfg.get("plot", {}))
plot['units'] = {**r._read(root/"cleaning_ledger.json").get("units", {}), **plot.get('units',{})}
print(r.visualize(rows, fields, s, plot, dest))
'''


def _execute(i, tmp, out, cfg, paths, raw, case, cps, env, code):
    if i == 1:
        for p, f in zip(paths, raw):
            _copy(p, tmp / f['snapshot'])
            if _hash(tmp / f['snapshot']) != f['sha256']:
                raise ValueError('source changed during snapshot')
        rows, fields, doc = ingest(paths, cfg.get('ingest', {}))
        if _sources(paths) != raw:
            raise ValueError('source changed during ingest')
        doc.update(raw_files=raw, fields=fields, n_rows=len(rows))
        _save_table(tmp/'aligned.csv', rows, fields)
        doc['aligned_sha256'] = _hash(tmp/'aligned.csv')
        name = 'ingest.json'
    elif i == 2:
        rows, fields = _table(out/'aligned.csv')
        rows, fields, doc = clean(rows, fields, cfg.get('clean', {}))
        _save_table(tmp/'cleaned.csv', rows, fields)
        doc.update(aligned_sha256=_hash(out/'aligned.csv'), clean_sha256=_hash(tmp/'cleaned.csv'))
        name = 'cleaning_ledger.json'
    elif i in [3, 4]:
        ledger = _read(out/'cleaning_ledger.json')
        sha = _hash(out/'cleaned.csv')
        if sha != ledger['clean_sha256']:
            raise ValueError('Stage 2 clean SHA-256 drift')
        rows, fields = _table(out/'cleaned.csv')
        if i == 3:
            from science import analyze
            doc = analyze(rows, fields, dict(cfg.get('analysis', {}), numeric=ledger['numeric']))
            name = 'statistics.json'
        else:
            s = _read(out/'statistics.json')
            if s['clean_sha256'] != sha:
                raise ValueError('statistics used another clean table')
            options = dict(cfg.get('plot',{}))
            options['units'] = {**ledger.get('units',{}), **options.get('units',{})}
            doc = visualize(rows, fields, s, options, tmp)
            doc['statistics_sha256'] = _hash(out/'statistics.json')
            name = 'figures.json'
            _write(tmp/'code/replot.py', REPLOT)
        doc.update(clean_sha256=sha, n_rows=len(rows))
    else:
        a, l, s, v = [_read(out / n) for n in ('ingest.json','cleaning_ledger.json','statistics.json','figures.json')]
        proof = _proof(out,cps)
        doc = build_result(case, cfg, proof, a,l,s,v)
        for fn in CODE:
            _copy(HERE/fn, tmp/'code'/fn)
        _write(tmp/'code/replay.py', REPLAY)
        _write(tmp/'case.json', case)
        _write(tmp/'pipeline_config.json', cfg)
        _write(tmp/'report_template.md', REPORT_TEMPLATE)
        _write(tmp/'reproduction.json', dict(versions=env, script_sha256=code, seed=s.get('seed'),
               backend=s.get('backend'), checkpoints=proof, config='pipeline_config.json',
               replay='python -B code/replay.py', plot='python -B code/replot.py',
               verify='python -B code/verify_pipeline.py --out .', case_sha256=_digest(case)))
        _write(tmp/'analysis_report.md', render_report(a,l,s,v,doc,cfg))
        _write(tmp/'result.json', doc)
        return (doc['uncertainties'] if doc['status']=='partial' else []), doc['metrics']['n_clean']
    doc.setdefault('warnings', [])
    _write(tmp/name, doc)
    return doc['warnings'], len(rows)



def _time():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _safe(root, name):
    p = (root / name).resolve()
    if root not in p.parents:
        raise ValueError('unsafe artifact path')
    return p


def _reusable(i, work, out, signature, parent):
    try:
        path = _checkpoint(i)
        cp = _read(work/path)
        if (cp['status'] not in ('ok','degraded') or cp['signature'] != signature or
                cp['parent_sha256'] != parent or cp['stage'] != i or _hash(work/path) != _hash(out/path)):
            return None
        if all(_hash(_safe(out, f)) == h for f,h in cp['files'].items()):
            return cp
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _archive(work, out, start):
    # Preserve old checkpoints and the corresponding products on every invalidation.
    history = work/'history'/datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    stale = {'result.json', 'verification.json', 'failure.json'}
    for i in range(start, 6):
        rel = _checkpoint(i)
        for directory, version in [(work,'work'),(out,'out')]:
            if (directory/rel).is_file():
                try:
                    stale.update(_read(directory/rel)['files'])
                except (ValueError, TypeError, KeyError):
                    pass
                _copy(directory/rel, history/version/rel)
                (directory/rel).unlink()
    for name in sorted(stale):
        p = _safe(out, name)
        if p.is_file():
            _copy(p, history/'out'/p.relative_to(out))
            p.unlink()


def _event(work, out, i, action, **values):
    event = dict(utc=_time(), stage=i, action=action, **values)
    for parent in (work,out):
        with (parent/'run.jsonl').open('a',encoding='utf8') as log:
            log.write(_dump(event)+'\n')
    print(_dump(event),flush=True)


def _commit(work, out, cp):
    name = _checkpoint(cp['stage'])
    if (work/name).exists() or (out/name).exists():
        raise FileExistsError('checkpoint already committed: ' + name)
    _write(work/name,cp)
    _copy(work/name, out/name)


def _progress(out, cps, case, raw, error=None):
    complete = len([cp for cp in cps if cp['status'] != 'failed'])
    notes = [s for cp in cps for s in cp['warnings']]
    result = {'case_id':case.get('case_id','local'), 'status':'partial', 'completed_stages':complete,
              'checkpoints':_proof(out,cps), 'sources':raw, 'uncertainties':notes,
              'artifacts':[name for cp in cps for name in cp['files']]}
    if error:
        result['failure'] = error
    else:
        notes.append('remaining stages pending')
    if complete >= 2:
        l = _read(out/'cleaning_ledger.json')
        result['metrics'] = {k:l[k] for k in ('n_before','n_after','missing_count','outlier_count','duplicate_count')}
    if complete >= 3:
        result['main_results'] = _read(out/'statistics.json')
    for k in contract_fields(case.get('output_contract')):
        result.setdefault(k,None)
    _write(out/'result.json',result)


def _settings(args, work, out):
    session = work/'session.json'
    previous = _read(session) if session.exists() and (args.resume or args.action not in ('run-all','ingest')) else {}
    src = Path(args.input or previous.get('input') or '/input').resolve()
    cp = args.case or previous.get('case')
    if cp is None and (src if src.is_dir() else src.parent).joinpath('case.json').is_file():
        cp = (src if src.is_dir() else src.parent)/'case.json'
    cp = Path(cp).resolve() if cp else None
    fp = args.config or previous.get('config')
    fp = Path(fp).resolve() if fp else None
    case = _read(cp) if cp else {}
    cfg = _read(fp) if fp else previous.get('settings', {})
    if not isinstance(case,dict) or not isinstance(cfg,dict):
        raise ValueError('case and config must be JSON objects')
    overrides = {} if args.config else previous.get('overrides',{})
    for key, value in [('table',args.table), ('y',args.y), ('x',args.x), ('group',args.group)]:
        if value is not None:
            overrides.setdefault('ingest' if key=='table' else 'analysis', {})[key] = value
    for spec in args.bind:
        key,sep,pointer = spec.partition('=')
        if not key or not sep:
            raise ValueError('--bind FIELD=PATH required')
        overrides.setdefault('bindings', {})[key]=pointer
    for section, values in overrides.items():
        cfg.setdefault(section,{}).update(values)
    _write(session, dict(input=str(src), config=fp, case=cp, settings=cfg, overrides=overrides, out=out))
    return src, cp, fp, cfg, case


def run(args):
    work, out = args.work.resolve(), args.out.resolve()
    if out == work or out in work.parents:
        raise ValueError('choose a dedicated output directory')
    work.mkdir(exist_ok=True, parents=True)
    out.mkdir(exist_ok=True, parents=True)
    os.environ.setdefault('MPLCONFIGDIR', str(work/'mplconfig'))
    command = args.action
    target = 5 if command == 'run-all' else STAGES.index(command)+1
    i, cps, case, raw, cfg, parent, signature = 1, [], {}, [], {}, None, None
    started = _time()
    refreshed = False
    try:
        src, cp, fp, cfg, case = _settings(args,work,out)
        paths = _discover(src, {fp,cp},work,out)
        raw = _sources(paths)
        code = {name:_hash(HERE/name) for name in CODE}
        env = _env()
        for i in range(1, target+1):
            started = _time()
            signature = _dependencies(i,cfg,raw,code,env,case)
            if not refreshed and (args.resume or command != 'run-all' and i < target):
                prior = _reusable(i, work,out,signature,parent)
                if prior:
                    cps.append(prior)
                    parent = _hash(work/_checkpoint(i))
                    _event(work,out,i,'reuse',sha256=parent)
                    continue
            if not refreshed:
                _archive(work,out,i)
                refreshed = True
            _event(work,out,i,'start',step=STAGES[i-1], signature=signature)
            with tempfile.TemporaryDirectory(prefix='stage_',dir=work) as folder:
                tmp = Path(folder)
                warnings, count = _execute(i,tmp,out,cfg,paths,raw,case,cps,env,code)
                files = {}
                for p in sorted(tmp.rglob('*')):
                    if p.is_file():
                        name = p.relative_to(tmp).as_posix()
                        files[name] = _hash(p)
                        _copy(p,_safe(out,name))
            cp = dict(stage=i, step=STAGES[i-1], status='degraded' if warnings else 'ok',
                      started=started, ended=_time(), signature=signature, parent_sha256=parent,
                      n_rows=count, warnings=warnings, files=files)
            _commit(work,out,cp)
            cps.append(cp)
            parent = _hash(work/_checkpoint(i))
            _event(work,out,i,cp['status'],sha256=parent,rows=count,warnings=len(warnings))
            if i < 5:
                _progress(out,cps,case,raw)
    except Exception as exc:
        if not refreshed:
            _archive(work,out,i)
        message = type(exc).__name__ + ': ' + str(exc)
        failure = dict(stage=i,step=STAGES[i-1],error=message,traceback=traceback.format_exc(),
                       utc=_time(), config=cfg, recovery='correct input or settings and use run-all --resume')
        _write(out/'failure.json',failure)
        if len(cps) < i:
            cp = dict(stage=i,step=STAGES[i-1],status='failed',started=started,ended=_time(),
                      signature=signature,parent_sha256=parent,warnings=[message],
                      files={'failure.json':_hash(out/'failure.json')})
            _commit(work,out,cp)
            cps.append(cp)
        _progress(out,cps,case,raw,failure)
        _event(work,out,i,'failed',error=message)
        return 2
    if target==5:
        from verify_pipeline import verify
        audit = verify(out,work,case)
        _write(out/'verification.json',audit)
        print(_dump(audit))
        return 0 if audit['status']=='PASS' else 1
    return 0


def main():
    p = argparse.ArgumentParser(description='Checkpointed analysis of tabular data. Use dedicated work/output directories.')
    p.add_argument('action', choices=STAGES+['run-all'])
    p.add_argument('--input', type=Path, help='CSV, TSV, JSON, SQLite or directory')
    p.add_argument('--case', type=Path)
    p.add_argument('--config',type=Path)
    p.add_argument('--work', type=Path, default=Path('/app/work'))
    p.add_argument('--out', type=Path, default=Path('/app/output'))
    p.add_argument('--resume', action='store_true')
    for key in ['table','y','x','group']:
        p.add_argument('--'+key)
    p.add_argument('--bind', action='append', default=[], metavar='FIELD=PATH')
    return run(p.parse_args())


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.modules['pipeline_runner'] = sys.modules['__main__']
    raise SystemExit(main())

