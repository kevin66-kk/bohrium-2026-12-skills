"""Deterministic cleaning of transcribed aggregate tables. Python 3.9+, stdlib."""
import argparse
import csv
import hashlib
import io
import json
import os
import platform
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from pathlib import Path

from profile_raw import read_table, repair_mojibake, normalize_key

VERSION = "1.0.0"
SCRIPTS = ("profile_raw.py", "clean_pipeline.py", "verify_consistency.py")
LOG = "row field original value state source_unit unit converted flags disposition basis ratio".split()
REVIEW = "row disposition issues raw_json".split()
MISSING = ("MISSING_ENTRY", "UNMEASURED", "BELOW_LOD", "INVALID_SOURCE")
ANOMALY = {"BELOW_MIN", "ABOVE_MAX", "IQR", "MAD"}
SENTINELS = {
    "MISSING_ENTRY": ("", "NA", "N/A", "NULL", "NAN", "—", "–", "-", "缺失"),
    "UNMEASURED": ("ND", "N.D.", "未检测", "未测", "未测量"),
    "BELOW_LOD": ("<LOD", "≤LOD", "BLOD", "低于检出限"),
    "INVALID_SOURCE": ("-999", "INVALID", "非法"),
}
NUMBER = r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
WIDTH = str.maketrans({**{i: i - 65248 for i in range(65281, 65375)}, 12288: 32})
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\ufeff]")
UNITS = {}


def group(dimension, scales):
    for name, scale in scales.items():
        UNITS[name] = (dimension, Decimal(str(scale)), Decimal(0))


group("mass_concentration", {"g/L": 1, "mg/L": "1e-3", "μg/mL": "1e-3",
                             "ng/mL": "1e-6", "μg/L": "1e-6", "mg/mL": 1, "ng/L": "1e-9"})
group("molarity", {"mol/L": 1, "mmol/L": "1e-3", "μmol/L": "1e-6", "nmol/L": "1e-9"})
group("mass", {"kg": 1000, "g": 1, "mg": "1e-3", "μg": "1e-6", "ng": "1e-9"})
group("length", {"m": 1, "cm": "1e-2", "mm": "1e-3", "μm": "1e-6", "nm": "1e-9"})
group("time", {"h": 3600, "min": 60, "s": 1, "ms": "1e-3"})
group("temperature", {"K": 1})
UNITS["°C"] = ("temperature", Decimal(1), Decimal("273.15"))
group("ratio", {"fraction": 1, "%": "1e-2", "ppm": "1e-6", "ppb": "1e-9"})
group("energy", {"J": 1, "kJ": 1000, "mJ": "1e-3", "Wh": 3600, "kWh": 3600000,
                 "eV": "1.602176634e-19", "meV": "1.602176634e-22"})
group("molar_energy", {"J/mol": 1, "kJ/mol": 1000, "kcal/mol": 4184})
group("voltage", {"V": 1, "mV": "1e-3", "μV": "1e-6"})
group("current", {"A": 1, "mA": "1e-3", "μA": "1e-6", "nA": "1e-9"})
group("charge", {"C": 1, "Ah": 3600, "mAh": "3.6"})
group("capacity", {"mAh/g": 1, "Ah/kg": 1, "Ah/g": 1000})
group("current_density", {"A/m2": 1, "mA/cm2": 10, "A/cm2": 10000, "μA/cm2": "0.01"})
group("power", {"W": 1, "mW": "1e-3", "kW": 1000})
ALIAS = {"sec": "s", "hr": "h", "hours": "h", "minutes": "min", "seconds": "s",
         "degC": "°C", "Celsius": "°C", "percent": "%", "1": "fraction",
         "M": "mol/L", "mM": "mmol/L", "μM": "μmol/L", "nM": "nmol/L"}


def unit(s):
    s = unicodedata.normalize("NFKC", s).replace("−", "-").replace("⁄", "/")
    s = re.sub(r"\s+", "", s).replace("µ", "μ")
    s = re.sub(r"(^|/)u(?=[gmAV])", r"\1μ", s)
    s = re.sub(r"[·⋅*]?(m?[lL]|mol|kg|g)\^?-1$", r"/\1", s)
    s = re.sub(
        r"[·⋅*]?(cm|m)\^?-2$", r"/\g<1>2", s)
    s = s.replace("^2", "2")
    s = re.sub(r"/(m?)l$", r"/\1L", s)
    return ALIAS.get(s, s)


def decimal(s):
    # Bound expanded output and arithmetic cost. Never accept NaN/Inf/underscores.
    s = str(s).strip()
    if len(s) > 500 or not re.fullmatch(NUMBER, s):
        raise ValueError("invalid numeric literal")
    d = Decimal(s.replace(",", ""))
    if abs(d.as_tuple().exponent) > 500:
        raise ValueError("exponent outside supported range")
    return d


def factors(src, dst, rule):
    """Return source scale, offset and target scale, offset in one dimension."""
    if not src or not dst:
        raise ValueError("UNKNOWN_UNIT")
    if "allowed_units" in rule and src not in {unit(i) for i in rule["allowed_units"]}:
        raise ValueError("DISALLOWED_UNIT")
    if src == dst:
        return Decimal(1), Decimal(0), Decimal(1), Decimal(0)
    for label, mapping in rule.get("conversions", {}).items():
        if unit(label) == src:
            return (decimal(mapping["factor"]), decimal(mapping.get("offset", 0)),
                    Decimal(1), Decimal(0))
    if src not in UNITS or dst not in UNITS:
        raise ValueError("UNKNOWN_UNIT")
    a, b = UNITS[src], UNITS[dst]
    if a[0] != b[0]:
        raise ValueError("UNIT_DIMENSION")
    return a[1], a[2], b[1], b[2]


def convert(d, src, dst, rule):
    a, b, c, e = factors(src, dst, rule)
    with localcontext() as ctx:
        ctx.prec = 4096
        ctx.traps[Inexact] = True
        numerator = d * a
        if b != e:
            numerator += b - e
        exact = Fraction(numerator) / Fraction(c)
        try:
            return numerator / c, str(exact), False
        except Inexact:
            ctx.traps[Inexact] = False
            ctx.prec = 50
            return numerator / c, str(exact), True


def strict_pairs(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate JSON key: " + k)
        obj[k] = v
    return obj


def reject_constant(name):
    raise ValueError("non-finite JSON: " + name)


def read_json(path, rules=False):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=strict_pairs,
                      parse_float=str if rules else float, parse_constant=reject_constant)


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def write(path, data):
    """Atomically replace only a generated file, keeping temp files in its directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = data.encode("utf-8") if isinstance(data, str) else data
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
        except BaseException:
            stream.close()
            tmp.unlink()
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_csv(path, names, rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=names, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    write(path, buf.getvalue())


def fingerprint(path):
    digest, size = hashlib.sha256(), 0
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"sha256": digest.hexdigest(), "bytes": size}


def arguments(doc, allow_register=False):
    p = argparse.ArgumentParser(description=doc)
    if allow_register:
        p.add_argument("--register", action="store_true",
                       help="inventory --input-root and save partial result before mapping fields")
    for key in ("input", "rules", "out", "case", "input-root"):
        p.add_argument("--" + key, type=Path, required=key == "out")
    args = p.parse_args()
    if getattr(args, "register", False):
        if not args.case or not args.input_root:
            p.error("--register requires --case and --input-root")
    elif not args.input or not args.rules:
        p.error("--input and --rules are required")
    args.out = args.out.resolve()
    if args.input_root is None and Path("/input").is_dir() and Path("/input").resolve() in args.input.resolve().parents:
        args.input_root = Path("/input")
    protected = [args.input, args.rules, args.case, args.input_root, Path("/input")]
    for path in protected:
        if path is None:
            continue
        path = path.resolve()
        if path == args.out or args.out in path.parents or (path.is_dir() and path in args.out.parents):
            raise ValueError("output must be separate from inputs: " + str(path))
    for dest in (args.out, args.out / "replay"):
        if dest.is_symlink() or dest.resolve() != dest:
            raise ValueError("linked output directory: " + str(dest))
    if args.out == Path(__file__).resolve().parent or args.out / "replay" == Path(__file__).resolve().parent:
        raise ValueError("output would replace running scripts")
    return args


def inventory(args):
    files = [p for p in (args.input, args.rules) if p]
    if args.case:
        files.append(args.case)
    if args.input_root:
        if not args.input_root.is_dir():
            raise ValueError("input-root is not a directory")
        files.extend(f for f in args.input_root.rglob("*") if f.is_file())
    return {str(p): fingerprint(p) for p in sorted({x.resolve() for x in files})}


def extra_keys(obj, allowed):
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    extra = set(obj) - set(allowed.split())
    if extra:
        raise ValueError("unknown rule keys: " + repr(sorted(extra)))


def validate(rules, header, official):
    extra_keys(rules, "case_id encoding delimiter primary_key drop_exact basis fields repair_mojibake "
                      "strip_controls result_fields uncertainties export")
    keys = rules.get("primary_key", [])
    if not isinstance(keys, list) or len(set(keys)) != len(keys):
        raise ValueError("primary_key must be a list of distinct column names")
    declared = rules.get("fields", {})
    if not isinstance(declared, dict):
        raise ValueError("fields must be a mapping")
    if not all(h.strip() for h in header) or len(set(columns(header))) != len(columns(header)):
        raise ValueError("empty/duplicate header or generated column collision")
    if any(h not in header for h in keys + list(declared)):
        raise ValueError("unknown columns: " + repr((set(keys) | set(declared)) - set(header)))
    if not isinstance(rules.get("result_fields", {}), dict):
        raise ValueError("result_fields must be a mapping")
    if "export" in rules:
        export = rules["export"]
        extra_keys(export, "file columns")
        name = export["file"]
        if (not re.fullmatch(r"[\w.-]+\.csv", name) or name.startswith(".")
                or name.lower() in ARTIFACTS):
            raise ValueError("export.file needs a distinct plain CSV filename")
        if (not isinstance(export["columns"], dict) or not export["columns"]
                or any(not k.strip() or v not in columns(header) for k, v in export["columns"].items())):
            raise ValueError("export.columns maps nonempty destination names to cleaned_data columns")
    if not isinstance(rules.get("uncertainties", []), list):
        raise ValueError("uncertainties must be a list")
    for name in ("drop_exact", "repair_mojibake", "strip_controls"):
        if name in rules and type(rules[name]) is not bool:
            raise ValueError("expected boolean: " + name)
    if not str(rules.get("basis") or "").strip() and (declared or rules.get("drop_exact")):
        raise ValueError("supply basis with workorder/dictionary references")
    for name, field in declared.items():
        allowed = ("type basis missing use_defaults target_unit source_unit unit_column allowed_units "
                   "conversions min max distribution formats repair_mojibake strip_controls "
                   "impute thousands inline_unit normalize")
        extra_keys(field, allowed + " by metrics")
        if ("by" in field) != ("metrics" in field) or ("by" in field and
                (field["by"] not in header or not isinstance(field["metrics"], dict) or not field["metrics"])):
            raise ValueError("by + nonempty metrics required for " + name)
        for patch in field.get("metrics", {"": {}}).values():
            extra_keys(patch, allowed)
            f = {**field, **patch}
            kind = f.get("type", "text")
            if kind not in ("text", "number", "date"):
                raise ValueError("unknown type for " + name)
            for option in "distribution repair_mojibake strip_controls thousands inline_unit normalize use_defaults".split():
                if option in f and type(f[option]) is not bool:
                    raise ValueError("expected boolean: " + option)
            if "unit_column" in f and f["unit_column"] not in header:
                raise ValueError("unknown unit_column for " + name)
            if "unit_column" in f and "source_unit" in f:
                raise ValueError("choose unit_column or source_unit, not both: " + name)
            for key in ("target_unit", "source_unit", "basis"):
                if key in f and (not isinstance(f[key], str) or not f[key].strip()):
                    raise ValueError("empty " + key + " for " + name)
            if any(k in f for k in ("unit_column", "source_unit", "conversions", "allowed_units", "inline_unit")) and not f.get("target_unit"):
                raise ValueError("target_unit required for " + name)
            if kind != "number" and set(f) & {"target_unit", "min", "max", "distribution", "thousands", "impute"}:
                raise ValueError("numeric rules require type=number: " + name)
            if "allowed_units" in f and not isinstance(f["allowed_units"], list):
                raise ValueError("allowed_units must be a list")
            if "formats" in f and (not isinstance(f["formats"], list) or not f["formats"]):
                raise ValueError("formats must be a nonempty list")
            if set(f.get("missing", {}).values()) - set(MISSING):
                raise ValueError("invalid missing state for " + name)
            lo, hi = [decimal(f[k]) if k in f else None for k in ("min", "max")]
            if lo is not None and hi is not None and lo > hi:
                raise ValueError("min > max: " + name)
            for mapping in f.get("conversions", {}).values():
                extra_keys(mapping, "factor offset basis")
                if not decimal(mapping["factor"]) or not str(mapping.get("basis") or "").strip():
                    raise ValueError("conversion needs nonzero factor and basis")
                decimal(mapping.get("offset", 0))
            if "impute" in f:
                imp = f["impute"]
                extra_keys(imp, "authorized basis value")
                if official or imp.get("authorized") is not True or not str(imp.get("basis") or "").strip():
                    raise ValueError("imputation forbidden in cases and without explicit authorization + basis")
                decimal(imp["value"])


def columns(header):
    return ["__row", "__issues"] + header + [h + s for h in header
                                              for s in ("__state", "__unit", "__flags")]


def normalized(raw, f, rules, flags):
    s = raw
    if f.get("repair_mojibake", rules.get("repair_mojibake", False)):
        s = repair_mojibake(s)
        if s != raw:
            flags.append("MOJIBAKE")
    if f.get("strip_controls", rules.get("strip_controls", False)) and CONTROL.search(s):
        s = CONTROL.sub("", s)
        flags.append("STRIP_CONTROL")
    if f.get("normalize", True):
        revised = s.translate(WIDTH).strip()
        if revised != s:
            flags.append("NORMALIZED")
        s = revised
    return s


def field_rule(name, data, rules):
    base = rules.get("fields", {}).get(name, {"normalize": False, "strip_controls": False,
                                             "repair_mojibake": False})
    if "by" not in base:
        return base, ""
    key = normalized(data[base["by"]], rules["fields"].get(base["by"], {"normalize": False}), rules, [])
    patch = base["metrics"].get(key)
    if patch is None:
        return None, key
    merged = {**base, **patch}
    merged["missing"] = {**base.get("missing", {}), **patch.get("missing", {})}
    return merged, key


def classify(s, f):
    kind = f.get("type", "text")
    folded = s.casefold()
    for k, state in f.get("missing", {}).items():
        if k.casefold() == folded:
            return state
    if not s:
        return "MISSING_ENTRY"
    if f.get("use_defaults", kind != "text"):
        for state, codes in SENTINELS.items():
            if any(c.casefold() == folded for c in codes):
                return state
        if re.fullmatch(r"(?:<|≤)\s*(?:lo[dq]|dl|" + NUMBER + ")", s, re.I):
            return "BELOW_LOD"
    return None


def iso_date(s, f):
    found = set()
    for fmt in f.get("formats", ["%Y-%m-%d"]):
        try:
            t = datetime.strptime(s, fmt)
        except ValueError:
            continue
        found.add(t.isoformat() if any(x in fmt for x in ("%H", "%I", "%M", "%S", "%z"))
                  else t.date().isoformat())
    if len(found) != 1:
        raise ValueError("AMBIGUOUS_DATE" if found else "INVALID_DATE")
    return found.pop()


def cell(i, name, data, f, rules):
    """Make one trace row. Numeric missing stays blank, including censored bounds."""
    raw = data[name]
    entry = dict(row=str(i), field=name, original=raw, value="", state="VALID",
                 source_unit="", unit="", converted="0", flags=[], ratio="",
                 basis=(f or {}).get("basis", rules.get("basis", "verbatim")))
    flags = entry["flags"]

    def invalid(reason):
        entry["state"] = "INVALID_SOURCE"
        flags.append(reason)
        return entry

    if f is None:
        return invalid("UNKNOWN_METRIC")
    s = normalized(raw, f, rules, flags)
    kind = f.get("type", "text")
    if kind == "number":
        s = s.replace("−", "-")
    if CONTROL.search(s) or "\ufffd" in s:
        return invalid("ENCODING_DAMAGE")
    dst = unit(f.get("target_unit", ""))
    if "unit_column" in f:
        src_raw = normalized(data[f["unit_column"]], f, rules, [])
    else:
        src_raw = f.get("source_unit", "" if f.get("inline_unit") else dst)
    entry["source_unit"] = src_raw
    state = classify(s, f)
    if state:
        entry["state"] = state
        if state != "MISSING_ENTRY" or "impute" not in f:
            return entry
        imp = f["impute"]
        entry.update(value=format(decimal(imp["value"]), "f"), unit=dst, basis=imp["basis"])
        flags.append("AUTHORIZED_IMPUTATION")
        return entry
    if kind == "text":
        entry["value"] = s
        return entry
    if kind == "date":
        try:
            entry["value"] = iso_date(s, f)
        except ValueError as exc:
            return invalid(str(exc))
        if entry["value"] != s:
            flags.append("DATE_ISO")
        return entry
    if f.get("inline_unit"):
        m = re.fullmatch("(" + NUMBER + r")\s*([^\d\s.,+-].*)?", s)
        if m and m[2]:
            if src_raw and unit(src_raw) != unit(m[2]):
                return invalid("UNIT_CONFLICT")
            s, src_raw = m[1], m[2]
            entry["source_unit"] = src_raw
            flags.append("INLINE_UNIT")
            marker = classify(s, f)
            if marker:
                entry["state"] = marker
                return entry
    if "," in s and not f.get("thousands", True):
        return invalid("AMBIGUOUS_SEPARATOR")
    try:
        d = decimal(s)
    except (ValueError, ArithmeticError):
        return invalid("INVALID_NUMBER")
    if "," in s or "e" in s.lower():
        flags.append("NUMERIC_FORMAT")
    entry["state"] = "TRUE_ZERO" if d == 0 else "VALID"
    if dst:
        src = unit(src_raw)
        if src_raw != src:
            flags.append("UNIT_ALIAS")
        try:
            d, entry["ratio"], rounded = convert(d, src, dst, f)
        except ValueError as exc:
            return invalid(str(exc))
        if rounded:
            flags.append("ROUND_50SIG")
        entry["unit"] = dst
        if src != dst:
            flags.append("UNIT_CONVERSION")
            entry["converted"] = "1"
    entry["value"] = format(d, "f")
    if "min" in f and d < decimal(f["min"]):
        flags.append("BELOW_MIN")
    if "max" in f and d > decimal(f["max"]):
        flags.append("ABOVE_MAX")
    return entry


def quantile(sorted_values, p):
    x = (len(sorted_values) - 1) * p
    j = int(x)
    frac = x - j
    return sorted_values[j] if not frac else sorted_values[j] * (1 - frac) + sorted_values[j + 1] * frac


def diagnose(bucket):
    """Exact rational interpolation on comparable, retained entries only."""
    values = sorted(Fraction(c["value"]) for c in bucket)
    if len(values) < 5:
        return {"n": len(values), "skipped": "n<5"}
    low, med, high = [quantile(values, Fraction(k, 4)) for k in (1, 2, 3)]
    width = (high - low) * Fraction(3, 2)
    mad = quantile(sorted(abs(x - med) for x in values), Fraction(1, 2))
    for c in bucket:
        x = Fraction(c["value"])
        if x < low - width or x > high + width:
            c["flags"].append("IQR")
        if mad and abs(x - med) * Fraction("0.6745") > Fraction("3.5") * mad:
            c["flags"].append("MAD")
    return {"n": len(values), "q1": str(low), "q3": str(high), "median": str(med),
            "mad": str(mad), "mad_applicable": bool(mad)}


def key_of(cells, keys):
    if not keys or any(cells[k]["state"] in MISSING for k in keys):
        return ()
    return tuple(normalize_key(cells[k]["value"]) for k in keys)


def payload(cells, keys):
    # Conservative: retain even ambiguous source-unit or text differences.
    return tuple((c["state"], c["unit"], c["original"] if c["state"] in MISSING else c["value"])
                 for k, c in cells.items() if k not in keys)


def process(header, rows, rules):
    records, kept, seen = {}, {}, {}
    reasons, status = defaultdict(list), {}
    groups, dist = defaultdict(list), defaultdict(list)
    keys = rules.get("primary_key", [])
    for i, row in enumerate(rows, 1):
        if len(row) != len(header) or not header:
            reasons[i].append("WRONG_WIDTH")
            status[i] = "QUARANTINED"
            continue
        data = dict(zip(header, row))
        cells = records[i] = {}
        for h in header:
            f, metric = field_rule(h, data, rules)
            cells[h] = cell(i, h, data, f, rules)
        first = seen.setdefault(tuple(row), i)
        if first != i and rules.get("drop_exact", False):
            status[i] = "EXACT_DUP_REMOVED"
            reasons[i].append("DUP_OF_" + str(first))
            continue
        status[i] = "KEPT"
        kept[i] = cells
        if first != i:
            if "EXACT_DUPLICATE" not in reasons[first]:
                reasons[first].insert(0, "EXACT_DUPLICATE")
            reasons[i].append("EXACT_DUPLICATE")
        if keys:
            key = key_of(cells, keys)
            if key and all(key):
                groups[key].append(i)
            else:
                reasons[i].append("MISSING_KEY")
        for h, c in cells.items():
            f, metric = field_rule(h, data, rules)
            if f and f.get("distribution"):
                bucket = dist[h, metric]
                if c["state"] not in MISSING:
                    bucket.append(c)
    duplicates = []
    for key, ids in groups.items():
        if len(ids) > 1:
            reason = "KEY_CONFLICT" if len({payload(kept[i], keys) for i in ids}) > 1 else "NEAR_DUPLICATE"
            duplicates.append({"key": list(key), "rows": ids, "action": reason})
            for i in ids:
                reasons[i].append(reason)
    diagnostics = [{"field": h, "metric": m, **diagnose(group)} for (h, m), group in dist.items()]
    clean, log, review = [], [], []
    for i, row in enumerate(rows, 1):
        cells = records.get(i, {})
        dest = {"__row": str(i)}
        for h, c in cells.items():
            if c["state"] == "INVALID_SOURCE" or set(c["flags"]) & ANOMALY:
                reasons[i].append(h + ":" + (c["state"] if c["state"] == "INVALID_SOURCE" else "OUTLIER"))
            c.update(flags="|".join(c["flags"]), disposition=status[i])
            log.append(c)
            dest[h] = c["value"]
            for attr in ("state", "unit", "flags"):
                dest[h + "__" + attr] = c[attr]
        dest["__issues"] = "|".join(reasons[i])
        if i in kept:
            clean.append(dest)
        if reasons[i] and status[i] != "EXACT_DUP_REMOVED":
            review.append(dict(row=str(i), disposition=status[i], issues=dest["__issues"],
                               raw_json=json.dumps(row, ensure_ascii=False)))
        elif status[i] == "EXACT_DUP_REMOVED":
            for c in cells.values():
                c["flags"] = "|".join(filter(None, [c["flags"], reasons[i][0]]))
    return clean, log, review, duplicates, diagnostics


def summarize(header, rows, clean, log, review, duplicates, diagnostics, rules, meta):
    n = len(clean)
    counts = {h: Counter() for h in header}
    flags = {h: Counter() for h in header}
    states = {h: Counter() for h in header}
    for c in log:
        if c["disposition"] != "KEPT":
            continue
        h = c["field"]
        marks = set(filter(None, c["flags"].split("|")))
        states[h][c["state"]] += 1
        flags[h].update(sorted(marks))
        t = counts[h]
        t["missing"] += int(c["state"] in MISSING)
        t["blank"] += int(c["value"] == "")
        t["changed"] += int(c["original"] != c["value"])
        t["conversions"] += int(c["converted"])
        t["anomalies"] += bool(marks & ANOMALY)
        t["imputations"] += "AUTHORIZED_IMPUTATION" in marks
    fields = {}
    for h in header:
        t = counts[h]
        stats = {k: t[k] for k in "missing blank changed conversions anomalies imputations".split()}
        fields[h] = dict(**stats, states=dict(states[h]), flags=dict(flags[h]),
                         missing_rate=f"{t['missing']}/{n}" if n else None)
    q = sum(r["disposition"] == "QUARANTINED" for r in review)
    return dict(raw_rows=len(rows), cleaned_rows=n, quarantined_rows=q, exact_dup_removed=len(rows)-n-q,
                review_kept=len(review)-q, fields=fields, duplicate_groups=duplicates,
                distribution=diagnostics, source=meta, basis=rules.get("basis", "verbatim"),
                primary_key=rules.get("primary_key", []), rules_file="rules.json",
                unconfigured=[h for h in header if h not in rules.get("fields", {})])


def markdown(r):
    def escape(s):
        return str(s).replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    lines = ["# 汇总表转录质量报告", "", "依据为 " + escape(r["basis"]) + "。逐指标规则见 rules.json。",
             f"源表 SHA-256 为 {r['source']['sha256']}，解码采用 {r['source']['encoding']}。",
             "", "原始 {raw_rows} 行 = 净表 {cleaned_rows} 行 + 移出重复 {exact_dup_removed} 行 + 隔离 {quarantined_rows} 行。".format(**r),
             f"另有 {r['review_kept']} 行保留并复核。规范键重复组 {len(r['duplicate_groups'])} 组，键字段为 " +
             (escape(", ".join(r["primary_key"])) or "未指定") + "。", "",
             "|字段|缺失数|缺失率|空值|未测|低于限值|录入缺失|源无效|真零|异常|换算|变值|填补|",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for h, t in r["fields"].items():
        values = [escape(h), t["missing"], t["missing_rate"] or "无分母", t["blank"]]
        values += [t["states"].get(k, 0) for k in ("UNMEASURED", "BELOW_LOD", "MISSING_ENTRY", "INVALID_SOURCE", "TRUE_ZERO")]
        values += [t[k] for k in ("anomalies", "conversions", "changed", "imputations")]
        lines.append("|" + "|".join(map(str, values)) + "|")
    lines += ["", "按净表逐列统计。缺失含四种源状态。异常按单元格去重，越界和分布标志可重叠。"
              "真零指换算前为零的有效源数。变值指字符串发生变化。",
              "仅在明确开启时对同一指标做分布诊断，不推断总体。详见 quality_report.json 的 distribution。",
              "按 __row（从 1 起的表头后逻辑记录号）关联 change_log.csv 和 quarantine_or_conflicts.csv。",
              "待核冲突、异常及隔离记录需按工单确认。净表数值配套读取 __unit 和 __state。",
              "", "## 读取警告及未配置列", ""]
    warnings = list(r["source"]["warnings"]) + ["未单独配置 " + h for h in r["unconfigured"]]
    lines.extend("- " + escape(w) for w in (warnings or ["未发现读取警告或未配置列。"]))
    return "\n".join(lines) + "\n"


# Contract adapters never guess values for fields that require case-specific reasoning.
def contract_spec(contract):
    if isinstance(contract, list):
        spec = {}
        for item in contract:
            name = item if isinstance(item, str) else item.get("name", item.get("field", item.get("key")))
            if not isinstance(name, str) or not name:
                raise ValueError("unrecognized contract field descriptor")
            spec[name] = item
        return spec
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            props = dict(contract["properties"])
            for name in contract.get("required", []):
                props.setdefault(name, {})
            return props
        for key in ("required_fields", "required_result_fields", "fields", "required"):
            if isinstance(contract.get(key), (list, dict)):
                return contract_spec(contract[key])
        return contract
    raise ValueError("inspect output_contract structure and adapt in a working copy")


def case_info(args, rules):
    case = read_json(args.case) if args.case else {}
    if args.case and ("case_id" not in case or "output_contract" not in case):
        raise ValueError("case.json requires case_id and output_contract")
    ident = case.get("case_id", rules.get("case_id", args.input.stem if args.input else None))
    if not isinstance(ident, (int, str)) or isinstance(ident, bool) or not str(ident).strip():
        raise ValueError("invalid case_id")
    if args.case and rules.get("case_id", ident) != ident:
        raise ValueError("case_id mismatch")
    return ident, contract_spec(case.get("output_contract", {}))


ARTIFACTS = ("cleaned_data.csv", "change_log.csv", "quarantine_or_conflicts.csv",
             "quality_report.json", "quality_report.md", "rules.json", "input_inventory.json")
ARTIFACTS += tuple("replay/" + name for name in SCRIPTS)


def artifacts(rules):
    return ARTIFACTS + ((rules["export"]["file"],) if "export" in rules else ())


def register(args):
    inputs = inventory(args)
    ident, spec = case_info(args, {})
    out = args.out
    if (out / "run_manifest.json").exists():
        raise ValueError("register in a new directory, or rerun cleaning directly")
    write(out / "input_inventory.json", dumps(inputs))
    result = dict.fromkeys(spec)
    result.update(case_id=ident, status="partial", evidence=["input_inventory.json"],
                  uncertainties=["Input inventory only. Cleaning and verification pending."],
                  sha256={"inputs": {k: v["sha256"] for k, v in inputs.items()}})
    write(out / "result.json", dumps(result))
    print(dumps(dict(status="partial", case_id=ident, files=len(inputs), contract=list(spec))).strip())


def make_result(args, rules, report, inputs, outputs):
    ident, contract = case_info(args, rules)
    refs = {k.split(".")[0]: k for k in ARTIFACTS if k.endswith((".json", ".csv"))}
    counts = {k: report[k] for k in ("raw_rows", "cleaned_rows", "exact_dup_removed", "quarantined_rows", "review_kept")}
    notes = list(rules.get("uncertainties", [])) + report["source"]["warnings"]
    if report["review_kept"]:
        notes.append("Review retained records and reasons in quarantine_or_conflicts.csv.")
    if report["unconfigured"]:
        notes.append("Check columns without explicit rules: " + repr(report["unconfigured"]))
    if not report["cleaned_rows"]:
        notes.append("No retained data; verify the source and schema.")
    hashes = {key: {k: obj["sha256"] for k, obj in entries.items()}
              for key, entries in [("inputs", inputs), ("outputs", outputs)]}
    result = dict(case_id=ident, status="success", evidence=[str(args.input.resolve()), "change_log.csv",
                  "quality_report.json", "quarantine_or_conflicts.csv", "rules.json"],
                  uncertainties=notes, sha256=hashes, summary=counts, **refs)
    if "export" in rules:
        result["export"] = rules["export"]["file"]
    for k, value in rules.get("result_fields", {}).items():
        if k in ("case_id", "status", "evidence", "uncertainties", "sha256", "summary", "unresolved"):
            raise ValueError("reserved result field: " + k)
        if value in ("$report", "$summary", "$fields"):
            value = {"$report": report, "$summary": counts, "$fields": report["fields"]}[value]
        elif value in ("$cleaned", "$review", "$log", "$export"):
            name = {"$cleaned": "cleaned_data.csv", "$review": "quarantine_or_conflicts.csv",
                    "$log": "change_log.csv", "$export": result.get("export")}[value]
            if not name or name not in outputs:
                raise ValueError("result_fields references unavailable table")
            with (args.out / name).open(encoding="utf-8", newline="") as f:
                value = list(csv.DictReader(f, strict=True))
        result[k] = value
    unresolved = []
    for name in contract:
        if result.setdefault(name, None) is None:
            unresolved.append(name)
    if unresolved:
        notes.append("Unresolved output_contract fields: " + repr(unresolved))
        result["unresolved"] = unresolved
    if (unresolved or not counts["cleaned_rows"] or report["unconfigured"] or
            any(t["flags"].get("UNKNOWN_METRIC") for t in report["fields"].values())):
        result["status"] = "partial"
    return result


def run(args):
    if args.register:
        return register(args)
    out = args.out
    # Invalidate a previous green audit before any operation that can fail.
    write(out / "consistency_audit.json", dumps({"passed": False, "errors": ["verification pending"]}))
    inputs = inventory(args)
    if (out / "input_inventory.json").exists() and not (out / "run_manifest.json").exists():
        for source, recorded in read_json(out / "input_inventory.json").items():
            if inputs.get(source) != recorded:
                raise ValueError("registered source changed or missing: " + source)
    rules = read_json(args.rules, rules=True)
    case_info(args, rules)
    header, rows, meta = read_table(args.input, rules.get("encoding", "auto"), rules.get("delimiter", "auto"))
    validate(rules, header, args.case is not None or Path("/input").resolve() in args.input.resolve().parents)
    clean, log, review, dup, dist = process(header, rows, rules)
    report = summarize(header, rows, clean, log, review, dup, dist, rules, meta)
    if inventory(args) != inputs:
        raise ValueError("input changed during cleaning")
    write(out / "input_inventory.json", dumps(inputs))
    for name in SCRIPTS:
        write(out / "replay" / name, Path(__file__).with_name(name).read_bytes())
    write(out / "rules.json", args.rules.read_bytes())
    write_csv(out / "cleaned_data.csv", columns(header), clean)
    if "export" in rules:
        view = rules["export"]
        write_csv(out / view["file"], list(view["columns"]),
                  ({k: row[v] for k, v in view["columns"].items()} for row in clean))
    write_csv(out / "change_log.csv", LOG, log)
    write_csv(out / "quarantine_or_conflicts.csv", REVIEW, review)
    write(out / "quality_report.json", dumps(report))
    write(out / "quality_report.md", markdown(report))
    outputs = {name: fingerprint(out / name) for name in artifacts(rules)}
    result = make_result(args, rules, report, inputs, outputs)
    write(out / "result.json", dumps(result))
    outputs["result.json"] = fingerprint(out / "result.json")
    manifest = dict(version=VERSION, python=platform.python_version(), timestamp=datetime.now(timezone.utc).isoformat(),
                    random_seed=None, inputs=inputs, outputs=outputs, rules=rules,
                    input=str(args.input.resolve()), case=str(args.case.resolve()) if args.case else None,
                    input_root=str(args.input_root.resolve()) if args.input_root else None)
    write(out / "run_manifest.json", dumps(manifest))
    print(dumps(dict(status=result["status"], **result["summary"], unresolved=result.get("unresolved", []))).strip())


if __name__ == "__main__":
    try:
        run(arguments(__doc__, allow_register=True))
    except Exception as exc:
        print(f"cleaning failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
