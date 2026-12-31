"""Read one table without changing it. Infer provisional roles and rank chart choices."""
import argparse
import csv
import io
import json
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


NULLS = {"", "na", "n/a", "nan", "null", "none", "?", "inf", "+inf", "-inf", "infinity",
         "+infinity", "-infinity"}
IDENT = re.compile(r"(?i)(?:^|[\W_])(?:id|uuid|identifier|index|rowid)(?:[\W_]|$)|编号|序号|标识符")
LEVEL = re.compile(r"(?i)(?:^|[\W_])(?:category|class|type|group|level|label|arm|cluster|code)(?:[\W_]|$)|类别|分组|类型|组别|等级|组$")
TIME = re.compile(r"(?i)(?:^|[\W_])(?:time|date|timestamp|year|month|week|day|hour)(?:[\W_]|$)|时间|日期|年份|时点")


def missing(v):
    return (v is None or (isinstance(v, str) and v.strip().casefold() in NULLS)
            or (isinstance(v, float) and not math.isfinite(v)))


def number(v):
    """Only accept unambiguous finite numbers. Do not strip units or impute."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        if "_" in v:
            return None
        v = v.strip().replace("−", "-")
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, OverflowError, TypeError):
        return None


def date_value(v):
    """Recognise year-first dates only. Normalise aware instants to naive UTC."""
    if not isinstance(v, str):
        return None
    s = v.strip().replace("年", "-").replace("日", "")
    s = s[:-1] if s.endswith("月") else s.replace("月", "-")
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?([T ].+)?", s)
    if not m:
        return None
    year, month, day, rest = m.groups()
    stamp = f"{year}-{month.zfill(2)}-{(day or '1').zfill(2)}" + (rest or "")
    try:
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return dt if dt.tzinfo is None else dt.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return None


def _records(header, data, meta):
    names, reserved = [], set(header)
    for i, name in enumerate(header, 1):
        alias = name
        if not name.strip() or name in names:
            alias = (name.strip() or "column") + f"__{i}"
            while alias in reserved:
                alias += "_"
            reserved.add(alias)
            meta["warnings"].append(f"Header {i}: {name!r} mapped to {alias!r}")
        names.append(alias)
    rows, padded = [], 0
    for i, record in enumerate(data, 1):
        if not isinstance(record, list):
            raise ValueError(f"Expected an array at row {i}")
        if not record:
            continue
        k = len(names) - len(record)
        if k < 0:
            raise ValueError(f"Record {i} longer than header. Check delimiter and quoting")
        padded += int(k > 0)
        rows.append(dict(zip(names, record + [None] * k)))
    if padded:
        meta["warnings"].append(f"{padded} short records, absent trailing cells marked missing")
    return rows


def _json_table(text, meta):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate JSON keys")
        return dict(pairs)

    def parse(s):
        return json.loads(s, object_pairs_hook=unique, parse_constant=str)

    try:
        obj = parse(text)
    except json.JSONDecodeError:
        obj = [parse(s) for s in text.splitlines() if s.strip()]
        meta["format"] = "jsonl"
    if isinstance(obj, dict):
        for key in ("rows", "records", "data"):
            values = obj.get(key)
            if isinstance(values, list) and (not values or isinstance(values[0], (dict, list))):
                if values and isinstance(values[0], list):
                    names = obj.get("columns") or obj.get("fields")
                    if not isinstance(names, list) or not names or not all(isinstance(s, str) for s in names):
                        raise ValueError("Array rows need named columns")
                    values = _records(names, values, meta)
                meta["array"] = key
                obj = values
                break
    if isinstance(obj, dict) and obj and all(isinstance(v, list) for v in obj.values()):
        if len({len(v) for v in obj.values()}) != 1:
            raise ValueError("Unequal JSON column lengths")
        obj = [dict(zip(obj, r)) for r in zip(*obj.values())]
    if isinstance(obj, dict):
        obj = [obj]
    if isinstance(obj, list) and obj and isinstance(obj[0], list):
        if not all(isinstance(v, str) for v in obj[0]):
            raise ValueError("First JSON row must supply field names")
        obj = _records(obj[0], obj[1:], meta)
    if not isinstance(obj, list) or not all(isinstance(r, dict) for r in obj):
        raise ValueError("Expected JSON records, columns or a header and data rows")
    keys = dict.fromkeys(k for row in obj for k in row)
    if any(isinstance(v, (list, dict)) for row in obj for v in row.values()):
        raise ValueError("Nested JSON cells require explicit flattening")
    if any(len(row) != len(keys) for row in obj):
        meta["warnings"].append("Heterogeneous JSON records. Absent keys marked missing")
        return [{k: row.get(k) for k in keys} for row in obj]
    return obj


def _sqlite(path, table, meta):
    tables, scores = {}, {}
    meta.update(format="sqlite", tables=tables)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        schema = db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                            "AND name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
        for name, ddl in schema:
            q = '"' + name.replace('"', '""') + '"'
            info = tables[name] = {"sql": ddl, "query": f"SELECT * FROM {q}"}
            try:
                cols = db.execute(f"PRAGMA table_xinfo({q})").fetchall()
                info["columns"] = [dict(name=c[1], declared=c[2], pk=c[5]) for c in cols if c[6] != 1]
                n = info["rows"] = db.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0]
                if not n or (table is not None and name != table):
                    continue
                sample = db.execute(info["query"] + " LIMIT 128").fetchall()
                measures, present = 0, False
                for col, values in zip(info["columns"], zip(*sample)):
                    present |= any(not missing(x) for x in values)
                    if not col["pk"] and not IDENT.search(col["name"]):
                        measures += int(any(number(x) is not None for x in values))
                scores[name] = (present, bool(measures), math.log1p(n) * (1 + math.log1p(measures)), n)
            except sqlite3.Error as exc:
                info["error"] = str(exc)
                if name == table:
                    raise
                meta["warnings"].append(f"Cannot inspect table {name!r}: {exc}")
        if table is not None and table not in tables:
            raise ValueError(f"Unknown table {table!r}. Available: {list(tables)}")
        if not scores:
            raise ValueError(f"Empty or unreadable SQLite table(s): {table or list(tables)}")
        selected = table if table is not None else max(scores, key=scores.get)
        if table is None and len(tables) > 1:
            meta["warnings"].append(f"Auto table {selected!r} by usable values, measures and row count. "
                                    "Verify schema, keys and scope with --table. No join performed")
        meta.update(table=selected, query=tables[selected]["query"])
        cursor = db.execute(meta["query"])
        names = [d[0] for d in cursor.description]
        rows = [dict(zip(names, row)) for row in cursor]
        if any(isinstance(v, bytes) for row in rows for v in row.values()):
            raise ValueError("BLOB cells require a documented projection to scalar fields")
        return rows


def load(path, table=None):
    path = Path(path)
    meta = {"table": None, "warnings": []}
    with path.open("rb") as f:
        magic = f.read(16)
    if magic == b"SQLite format 3\x00" or path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        rows = _sqlite(path, table, meta)
    else:
        if table is not None:
            raise ValueError("--table is for SQLite")
        data = path.read_bytes()
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            encoding = "gb18030"
            text = data.decode(encoding)
            meta["warnings"].append("Verify fallback GB18030 encoding")
        meta["encoding"] = encoding
        suffix = path.suffix.lower()
        if suffix in (".json", ".jsonl", ".ndjson") or (
                suffix not in (".csv", ".tsv") and text.lstrip().startswith(("[", "{"))):
            meta["format"] = "json"
            rows = _json_table(text, meta)
        else:
            if suffix == ".tsv":
                delim = "\t"
            else:
                try:
                    delim = csv.Sniffer().sniff(text[:65536], delimiters=",\t;|").delimiter
                except csv.Error:
                    delim = "\t" if "\t" in text.partition("\n")[0] else ","
            meta.update(format="tsv" if delim == "\t" else "csv", delimiter=delim)
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
            header = next((row for row in reader if row), [])
            rows = _records(header, reader, meta)
    if not rows or not any(rows):
        raise ValueError("Empty table. No data rows or fields")
    return rows, meta


def _stats(xs):
    xs = sorted(xs)
    n = len(xs)

    def quantile(p):
        k = (n - 1) * p
        lo = int(k)
        w = k - lo
        return xs[lo] * (1 - w) + xs[math.ceil(k)] * w

    q1, median, q3 = map(quantile, (.25, .5, .75))
    margin = 1.5 * (q3 - q1)
    outliers = sum(x < q1 - margin or x > q3 + margin for x in xs)
    scale = max(abs(xs[0]), abs(xs[-1])) or 1
    z = [v / scale for v in xs]
    avg = math.fsum(z) / n
    sd = math.sqrt(math.fsum((v - avg) ** 2 for v in z) / n)
    skew = math.fsum(((v - avg) / sd) ** 3 for v in z) / n if n >= 3 and sd else None
    return dict(min=xs[0], q1=q1, median=median, q3=q3, max=xs[-1], mean=avg * scale,
                skewness=skew, outliers_iqr=outliers, nonpositive=sum(x <= 0 for x in xs))


def _column(key, rows, warnings, primary=False):
    values = [r.get(key) for r in rows if not missing(r.get(key))]
    freq = Counter(values)
    n, levels = len(values), len(freq)
    numeric = [x for x in map(number, values) if x is not None]
    dates = [x for x in map(date_value, values) if x is not None] if len(numeric) < n else []
    unit = re.search(r"[\[（(]([^\]）()]{1,32})[\]）)]\s*$", key)
    col = dict(missing=len(rows) - n, cardinality=levels, finite=len(numeric),
               unit=unit.group(1).strip() if unit else None)
    if col["missing"]:
        warnings.append(f"{key}: {col['missing']} missing" if n else f"{key}: all missing")
    if not n:
        return dict(col, type="empty")
    if IDENT.search(key) or (primary and not dates and not TIME.search(key)):
        kind = "id"
        if primary:
            warnings.append(f"{key}: primary key, excluded from automatic measures")
        if levels < n:
            warnings.append(f"{key}: repeated identifier candidates. Verify independent units")
    elif len(dates) == n:
        kind = "date"
        col.update(start=min(dates).isoformat(), end=max(dates).isoformat())
    elif len(numeric) == n:
        kind = "category" if LEVEL.search(key) and levels <= max(20, n // 5) else "numeric"
        if kind == "numeric" and TIME.search(key):
            col["ordered_time_candidate"] = True
    elif max(len(numeric), len(dates)) >= .5 * n:
        kind = "mixed"
        warnings.append(f"{key}: mixed formats. Verify dates, decimal separator, units and exclusions")
    else:
        kind = "category" if levels < n or levels <= 20 or LEVEL.search(key) else "text"
    if kind in ("numeric", "mixed") and numeric:
        col.update(_stats(numeric))
        if col["outliers_iqr"]:
            warnings.append(f"{key}: {col['outliers_iqr']} beyond 1.5 IQR fences. Retained")
        if abs(col["skewness"] or 0) > 1:
            warnings.append(f"{key}: skewed. Inspect distribution before fitting")
        if kind == "numeric" and 1 < levels <= min(8, n // 3) and all(x.is_integer() for x in numeric):
            col["possible_factor"] = True
            warnings.append(f"{key}: check if integer levels encode groups")
    if kind in ("category", "text", "id") or col.get("possible_factor"):
        col.update(group_sizes_top12=[list(pair) for pair in freq.most_common(12)], min_group=min(freq.values()),
                   max_group=max(freq.values()), singletons=sum(k == 1 for k in freq.values()))
        if levels > 12 and kind != "id":
            warnings.append(f"{key}: high cardinality ({levels}). 分面 or justified Top-K with omitted n")
        elif kind == "category" and col["min_group"] < 2:
            warnings.append(f"{key}: singleton levels. No within-group variance estimate")
    if levels == 1:
        warnings.append(f"{key}: constant among observed values")
    return dict(col, type=kind)


def _choices(cols, rows, warnings):
    rec = []

    def offer(kind, why, avoid, **roles):
        rec.append({"panel": dict(kind=kind, **roles), "why": why, "avoid": avoid})

    def fields(*types):
        return [k for k, c in cols.items() if c["type"] in types]

    def usable(x, y, parse):
        return sum(parse(r.get(x)) is not None and number(r.get(y)) is not None for r in rows)

    times = fields("date") + [k for k in fields("numeric") if cols[k].get("ordered_time_candidate")]
    nums = [k for k in fields("numeric") if k not in times]
    nums.sort(key=lambda k: (cols[k]["min"] == cols[k]["max"], cols[k].get("possible_factor", False),
                             cols[k]["missing"]))
    cats = sorted(fields("category"), key=lambda k: (not 2 <= cols[k]["cardinality"] <= 8,
                                                     cols[k]["missing"], cols[k]["cardinality"]))
    for t in times:
        parse = number if cols[t]["type"] == "numeric" else date_value
        y = next((j for j in nums if len({parse(r[t]) for r in rows if parse(r.get(t)) is not None
                                          and number(r.get(j)) is not None}) >= 2), None)
        if y is not None:
            roles = dict(x=t, y=y)
            for c in cats:
                if not 2 <= cols[c]["cardinality"] <= 4 or cols[c]["missing"]:
                    continue
                visits = {}
                for row in rows:
                    time = parse(row.get(t))
                    if time is not None and number(row.get(y)) is not None:
                        visits.setdefault(row[c], set()).add(time)
                if len(visits) >= 2 and min(map(len, visits.values())) >= 2:
                    roles["group"] = c
                    break
            if cols[t]["cardinality"] < len(rows) - cols[t]["missing"]:
                warnings.append(f"{t}: repeated time points. Check grouping and longitudinal dependence")
            offer("trend", "Ordered time positions preserve intervals. Verify gaps and repeated measures",
                  "Grouped bars obscure spacing. Never join unordered categories", **roles)
            break
    for c in cats:
        if not 2 <= cols[c]["cardinality"] <= 12:
            continue
        for y in nums:
            paired = Counter(r[c] for r in rows if not missing(r.get(c)) and number(r.get(y)) is not None)
            if len(paired) < 2:
                continue
            if max(paired.values()) > 1:
                offer("group", "Replicated categories. Compare spread, raw observations and group n",
                      "Pie angles hide variability. A line would imply ordered levels", x=c, y=y)
            else:
                offer("bar", "One value per category. Rank on a common zero baseline",
                      "No pie, truncated baseline or within-group error from singletons", x=c, y=y)
            break
        else:
            continue
        break
    varying = [k for k in nums if cols[k]["min"] != cols[k]["max"]]
    if len(varying) >= 2:
        first = varying[0]
        other = next((j for j in varying[1:] if usable(first, j, number) >= 3), None)
        if other:
            offer("scatter", "Paired continuous positions reveal form and outliers. Check fit assumptions",
                  "Connecting rows invents order. Association does not establish causation", x=first, y=other)
    if nums or any(cols[t]["type"] == "numeric" for t in times):
        x = (nums or [t for t in times if cols[t]["type"] == "numeric"])[0]
        offer("distribution", "Inspect frequency, spread and tails without assuming symmetry",
              "A single mean bar hides skew and multiple modes", x=x)
    if cats or fields("text"):
        x = (cats or fields("text"))[0]
        offer("bar", "Compare category counts by length from zero. Verify possible identifiers",
              "Avoid pie and unordered line. Split many levels or disclose Top-K omissions", x=x)
    if len(varying) >= 3:
        subset = varying[:5]
        if sum(all(number(r.get(k)) is not None for k in subset) for r in rows) >= 3:
            offer("heatmap", "Summarise associations among several variables, annotate coefficients",
                  "No rainbow. No raw measurements of different dimensions on one scale", columns=subset)
            offer("pca", "Explore standardised multivariate structure. Report loadings and explained variance",
                  "No dual axes or causal interpretation of components", columns=subset)
    if not rec and any(cols[k]["finite"] for k in fields("mixed")):
        x = max(fields("mixed"), key=lambda k: cols[k]["finite"])
        offer("distribution", "Explore only parseable finite values. Check excluded records before use",
              "Do not silently coerce failed values to zero", x=x)
    if not rec:
        raise ValueError("No unambiguous measure or category. Check all-missing, ID, date or mixed fields")
    return rec


def profile(rows, meta):
    if not rows:
        raise ValueError("Empty table")
    keys = dict.fromkeys(k for row in rows for k in row)
    warnings = list(meta.get("warnings", []))
    duplicates = len(rows) - len({tuple(r.get(k) for k in keys) for r in rows})
    if duplicates:
        warnings.append(f"{duplicates} duplicate rows beyond first. Verify observation key before removal")
    if len(rows) < 3:
        warnings.append("Fewer than three rows. Descriptive use only")
    table = meta.get("tables", {}).get(meta.get("table"), {})
    pk = [c["name"] for c in table.get("columns", []) if c["pk"]]
    cols = {k: _column(k, rows, warnings, pk == [k]) for k in keys}
    rec = _choices(cols, rows, warnings)
    return dict(rows=len(rows), meta=meta, columns=cols, duplicates=duplicates,
                warnings=warnings, recommendations=rec, auto=rec[0]["panel"],
                assumptions=dict(null_strings=sorted(NULLS), unit="Bracketed suffix candidate. Check dictionary",
                                 dates="Year-first, timezone offsets converted to UTC",
                                 duplicates="Repeated complete raw rows, retained",
                                 cardinality="Non-missing values before numeric conversion"))


def contract_fields(case):
    """Collect top-level result keys from field lists, maps or a JSON Schema."""
    def fields(obj):
        if isinstance(obj, str):
            return [s.strip() for s in re.split("[,，\n]", obj) if s.strip()]
        if isinstance(obj, list):
            result = []
            for item in obj:
                if isinstance(item, dict):
                    key = next((item[k] for k in ("field", "name", "key", "field_name")
                                if isinstance(item.get(k), str)), None)
                    if key:
                        result.append(key)
                        continue
                result.extend(fields(item))
            return result
        if not isinstance(obj, dict):
            return []
        for wrapper in ("result.json", "result_json", "result_schema", "json_schema", "schema"):
            if isinstance(obj.get(wrapper), (dict, list)):
                return fields(obj[wrapper])
        descriptors = ("required_fields", "required_keys", "required", "fields", "properties")
        containers = [obj[k] for k in descriptors if isinstance(obj.get(k), (dict, list))]
        if containers:
            keys = []
            for child in containers:
                keys.extend(list(child) if isinstance(child, dict) else fields(child))
            return keys
        return list(obj)
    return list(dict.fromkeys(fields(case.get("output_contract"))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--table", help="Exact SQLite table name")
    parser.add_argument("--out", type=Path, help="Save full JSON and print a short summary")
    args = parser.parse_args()
    try:
        result = profile(*load(args.input, args.table))
        if args.out:
            if args.out.resolve() == args.input.resolve() or (args.out.exists() and args.out.samefile(args.input)):
                raise ValueError("Output must differ from input")
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
            result = dict(rows=result["rows"], table=result["meta"]["table"], auto=result["auto"],
                          duplicates=result["duplicates"], warnings=result["warnings"][:8], profile=str(args.out))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, TypeError, csv.Error, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
