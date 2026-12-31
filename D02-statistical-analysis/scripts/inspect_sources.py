"""Read-only registration and field diagnostics. Row locators are 1-based data records."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
import statistics
from contextlib import closing
from decimal import Decimal
from pathlib import Path

DB = {".db", ".sqlite", ".sqlite3"}
DATA = DB | {".csv", ".tsv", ".json", ".jsonl", ".ndjson"}
NA = {"", "na", "n/a", "#n/a", "nan", "null", "none", "<na>", "?"}
NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
UNIT = re.compile(NUM + r"\s*([A-Za-z%‰°μµΩ\u4e00-\u9fff][\w°%‰μµΩ·/^.*\- ]{0,25})$")


def is_missing(value, missing=()):
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return True
    s = str(value).strip().casefold()
    if isinstance(missing, str):
        missing = [missing]
    if s in NA:
        return True
    for m in missing or ():
        code = str(m).strip().casefold()
        if s == code:
            return True
        # SQLite REAL and text exports often spell the same sentinel differently.
        if re.fullmatch(NUM, s) and re.fullmatch(NUM, code) and Decimal(s) == Decimal(code):
            return True
    return False


def number(value, missing=()):
    if isinstance(value, bool) or is_missing(value, missing):
        return None
    s = str(value).strip()
    if not re.fullmatch(NUM, s):
        return None
    x = float(s)
    return x if math.isfinite(x) else None


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def field_names(names, notes):
    result, used = [], set()
    for i, raw in enumerate(names, 1):
        name = base = str(raw) or f"_col_{i}"
        j = 1
        while name in used:
            j += 1
            name = f"{base}__{j}"
        if name != raw:
            notes.append(f"空或重名字段 #{i} {raw!r} → {name!r}")
        result.append(name)
        used.add(name)
    return result


def rectangular(header, records, notes):
    width = max([len(header)] + [len(r) for r in records])
    names = field_names([*header, *([""] * (width - len(header)))], notes)
    odd = [i for i, r in enumerate(records, 1) if len(r) != len(header)]
    if odd:
        notes.append(f"{len(odd)} 行宽度不符，短行补 null，额外字段保留；记录示例 {odd[:10]}")
    return [dict(zip(names, [*r, *([None] * (width - len(r)))])) for r in records], names


def text_rows(path, m):
    notes, ext = m["warnings"], path.suffix.lower()
    blob = path.read_bytes()
    enc = "utf-16" if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = blob.decode(enc)
    except UnicodeDecodeError:
        enc = "gb18030"
        text = blob.decode(enc)
        notes.append("按 GB18030 解码，请核对表头")
    m["encoding"] = enc
    if not text.strip():
        return [], []
    if ext in {".csv", ".tsv"}:
        delim = "\t" if ext == ".tsv" else ","
        if ext == ".csv":
            try:
                delim = csv.Sniffer().sniff(text[:8192], delimiters=",\t;|").delimiter
            except csv.Error:
                first = text.lstrip("\r\n").splitlines()[0]
                delim = max(",\t;|", key=first.count)
        m["delimiter"] = delim
        records = []
        blanks = 0
        for record in csv.reader(io.StringIO(text, newline=""), delimiter=delim):
            if record:
                records.append(record)
            else:
                blanks += 1
        if blanks:
            notes.append(f"{blanks} 个无字段空行不计入记录；含分隔符的全空行保留")
        return rectangular(records[0], records[1:], notes) if records else ([], [])
    if ext in {".ndjson", ".jsonl"}:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        data = json.loads(text)
    if isinstance(data, dict):
        arrays = {k: v for k, v in data.items() if isinstance(v, list)}
        nested = [k for k, v in arrays.items() if v and isinstance(v[0], dict)]
        if nested:
            m["json_key"] = max(nested, key=lambda k: len(arrays[k]))
            if len(data) > 1:
                notes.append(f"只分析数组 {m['json_key']!r}，请核对其他键与字典")
            data = arrays[m["json_key"]]
        elif arrays and len(arrays) == len(data):
            if len(set(map(len, arrays.values()))) > 1:
                notes.append("JSON 各列长度不同，末尾空缺按缺失记录")
            names = list(arrays)
            return [{k: v[i] if i < len(v) else None for k, v in arrays.items()}
                    for i in range(max(map(len, arrays.values())))], names
        else:
            data = [data] if data else []
    if not isinstance(data, list):
        raise ValueError("JSON 须为记录或数组")
    if data and all(isinstance(x, list) for x in data):
        if data[0] and all(isinstance(x, str) for x in data[0]):
            notes.append("JSON 二维数组首行按字段名解释，请核实")
            return rectangular(data[0], data[1:], notes)
        return rectangular([""] * len(data[0]), data, notes)
    if any(not isinstance(x, dict) for x in data):
        data = [x if isinstance(x, dict) else {"_value": x} for x in data]
        notes.append("非对象记录保留在 _value 中")
    names = list(dict.fromkeys(k for r in data for k in r))
    return [{k: r.get(k) for k in names} for r in data], names


def permit(op, name, func, db, origin):
    if op in {sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE}:
        return sqlite3.SQLITE_OK
    if op == sqlite3.SQLITE_FUNCTION and (func or "").lower() not in {
        "load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"
    }:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def db_rows(path, m):
    # Immutable snapshots avoid creating lock, journal or shared memory files in /input.
    for suffix in ("-wal", "-journal"):
        side = Path(str(path) + suffix)
        if side.exists() and side.stat().st_size:
            raise ValueError(f"存在非空 {suffix}，需已提交的一致快照")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if hasattr(db, "setlimit"):
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16 << 20)
        tables = m["tables"]
        for name, kind in db.execute(
            "SELECT name,type FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT GLOB 'sqlite_*' ORDER BY name"
        ):
            q = '"' + name.replace('"', '""') + '"'
            d = tables[name] = {"kind": kind, "n_rows": None}
            try:
                db.set_progress_handler(lambda: 1, 20_000_000)
                info = list(db.execute(f"PRAGMA table_xinfo({q})"))
                d["columns"] = {r[1]: {"type": r[2], "not_null": bool(r[3]), "pk": r[5],
                                       "hidden": r[6]} for r in info}
                d["primary_key"] = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
                d["foreign_keys"] = [dict(target=t, column=c, ref=k)
                                     for _, _, t, c, k, *_ in db.execute(f"PRAGMA foreign_key_list({q})")]
                d["n_rows"] = db.execute(f"SELECT count(*) FROM {q}").fetchone()[0]
            except sqlite3.Error as e:
                d["error"] = str(e)
                m["warnings"].append(f"{name!r} schema/count: {e}")
        table, query = m["table"], m["sql"]
        if query is None:
            if table is None:
                viable = [k for k in tables if tables[k]["n_rows"] is not None]
                if not viable:
                    raise ValueError("无可读表")
                table = max(viable, key=lambda k: tables[k]["n_rows"])
                if len(tables) > 1:
                    m["warnings"].append(f"多表默认选行数最多的 {table!r}，须核实，或用 --table 指定")
            if table not in tables:
                raise ValueError(f"未知表 {table!r}")
            m["table"] = table
            m["sql"] = 'SELECT * FROM "' + table.replace('"', '""') + '"'
        elif table is not None or not re.match(r"(?is)^\s*(select|with)\b", query):
            raise ValueError("仅允许 SELECT / WITH，只选 --sql 或 --table 之一")
        db.set_authorizer(permit)
        db.set_progress_handler(lambda: 1, 50_000_000)
        cur = db.execute(m["sql"])
        names = field_names([x[0] for x in cur.description], m["warnings"])
        rows = []
        binary = 0
        for record in cur:
            row = {}
            for k, v in zip(names, record):
                if isinstance(v, bytes):
                    binary += 1
                    v = "hex:" + v.hex()
                row[k] = v
            rows.append(row)
        if binary:
            m["warnings"].append(f"{binary} 个 BLOB 以 hex: 编码，不作数值解析")
        return rows, names


def profile(rows, names, m, missing):
    m["n_rows"] = n = len(rows)
    seen, extra = {}, []
    for i, r in enumerate(rows, 1):
        key = json.dumps(r, ensure_ascii=False, sort_keys=True)
        if key in seen:
            extra.append([seen[key], i])
        else:
            seen[key] = i
    m["duplicates"], m["duplicate_examples"] = len(extra), extra[:10]
    if extra:
        m["warnings"].append(f"完全重复多出 {len(extra)} 行，核对独立重复测量与导出重复")
    if not n:
        m["warnings"].append("空表")
    # Compare like-named fields across exports independent of row order, retaining multiplicity.
    def canonical(value):
        if is_missing(value, missing):
            return None
        if number(value, missing) is None:
            return ["text", str(value)]
        decimal = Decimal(str(value).strip())
        if not decimal:
            return ["number", 0]
        sign, digits, exponent = decimal.as_tuple()
        compact = ''.join(map(str, digits)).rstrip("0")
        return ["number", sign, compact, len(digits) + exponent]
    keys = sorted(names)
    row_hashes = []
    for r in rows:
        normalized = [canonical(r.get(k)) for k in keys]
        row_hashes.append(hashlib.sha256(json.dumps(normalized).encode()).digest())
    m["rows_sha256"] = hashlib.sha256(json.dumps(keys).encode() + b"".join(sorted(row_hashes))).hexdigest()
    for name in names:
        miss, values, suffixes, other = [], [], set(), []
        unique = set()
        dates = 0
        for i, row in enumerate(rows, 1):
            v = row.get(name)
            if is_missing(v, missing):
                miss.append(i)
                continue
            unique.add(json.dumps(v, ensure_ascii=False, sort_keys=True))
            x = number(v, missing)
            if x is not None:
                values.append((i, x))
            else:
                other.append(i)
                s = str(v).strip()
                unit = UNIT.fullmatch(s)
                if unit:
                    suffixes.add(unit[1])
                if re.match(r"^\d{1,4}[-/年]\d{1,2}[-/月]\d{1,4}", s):
                    dates += 1
        vals = [x for _, x in values]
        out, fences = [], None
        if len(vals) >= 4:
            a, _, b = statistics.quantiles(vals, n=4, method="inclusive")
            lo, hi = a - 1.5 * (b - a), b + 1.5 * (b - a)
            if math.isfinite(lo) and math.isfinite(hi):
                fences = [lo, hi]
                out = [i for i, x in values if x < lo or x > hi]
        hints = re.findall(r"[\[（(]([^\]）)]{1,32})[\]）)]", name)
        kind = "missing" if not unique else "numeric" if not other else (
            "mixed" if vals else "date?" if dates == len(other) else "text")
        m["columns"][name] = dict(
            inferred=kind, missing=len(miss), missing_examples=miss[:10],
            numeric=len(vals), non_numeric=len(other), non_numeric_examples=other[:10],
            unique=len(unique), zero_variance=bool(vals) and min(vals) == max(vals),
            zeros=vals.count(0), unit_hints=sorted(set(hints) | suffixes)[:12],
            outliers=len(out), outlier_examples=out[:10], fences=fences,
        )
        if n and len(unique) == n:
            m["key_candidates"].append(name)
        if suffixes or kind == "mixed":
            m["warnings"].append(f"{name!r} 存在单位候选或混合类型，未剥离单位或换算")
        if n and len(miss) == n:
            m["warnings"].append(f"{name!r} 全缺失")
        if vals and min(vals) == max(vals):
            m["warnings"].append(f"{name!r} 数值部分无变异")


def load_source(path, table=None, sql=None, missing=()):
    path = Path(path).resolve()
    if isinstance(missing, str):
        missing = [missing]
    m = dict(path=str(path), sha256=None, table=table, sql=sql, columns={}, n_rows=0,
             duplicates=0, warnings=[], tables={}, key_candidates=[],
             missing_codes=sorted(NA | {str(s).strip().casefold() for s in (missing or ())}))
    try:
        m["sha256"] = digest(path)
        ext = path.suffix.lower()
        if ext in DB:
            rows, names = db_rows(path, m)
        elif ext not in DATA:
            m["warnings"].append("仅登记文件摘要，请另读字典/说明")
            return [], m
        elif table is not None or sql is not None:
            raise ValueError("--table / --sql 仅用于 SQLite")
        else:
            rows, names = text_rows(path, m)
        profile(rows, names, m, missing)
        return rows, m
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, csv.Error, sqlite3.Error) as e:
        m["error"] = f"{type(e).__name__}: {e}"
        m["warnings"].append(m["error"])
        return [], m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--table")
    ap.add_argument("--sql")
    ap.add_argument("--missing", action="append", default=[])
    args = ap.parse_args()
    target = (args.out / "inspection.json").resolve()
    src = args.input.resolve()
    if (Path("/input").resolve() in target.parents or target == src or src in target.parents
            or (args.out / "inspection.json").is_symlink() or (target.exists() and target.stat().st_nlink > 1)):
        ap.error("--out 必须在输入目录外")
    files = sorted(p for p in src.rglob("*") if p.is_file()) if src.is_dir() else [src]
    sources = []
    for path in files:
        tab, sql = (args.table, args.sql) if path.suffix.lower() in DB else (None, None)
        m = load_source(path, tab, sql, args.missing)[1]
        sources.append(m)
        if not tab and not sql and m["table"] is not None:
            for k in m["tables"]:
                if k != m["table"]:
                    sources.append(load_source(path, k, missing=args.missing)[1])
    comparisons = []
    for j, b in enumerate(sources):
        for i, a in enumerate(sources[:j]):
            if a["columns"] and a["columns"].keys() == b["columns"].keys() and not (a.get("error") or b.get("error")):
                comparisons.append(dict(source_indices=[i,j], row_delta=b["n_rows"]-a["n_rows"],
                                        same_normalized_rows=a["rows_sha256"] == b["rows_sha256"]))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"sources": sources, "comparisons": comparisons}, ensure_ascii=False, allow_nan=False,
                                 indent=2) + "\n", encoding="utf-8")
    print(f"{target} | sources={len(sources)} errors={sum('error' in m for m in sources)}")


if __name__ == "__main__":
    main()
