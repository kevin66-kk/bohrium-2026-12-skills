"""Read-only experiment inventory and shared, source-indexed table readers."""
import argparse
import csv
import hashlib
import io
import json
import math
import posixpath
import re
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath


DELIMITED = {".csv", ".tsv", ".txt", ".dat", ".asc"}
WORKBOOK = {".xlsx", ".xlsm"}
TEXT = {".m", ".py", ".md", ".json", ".r", ".log", ".yaml", ".yml"}
EMPTY = {"", "na", "n/a", "nan", "null", "none", "missing", "#n/a", "缺失"}
NUMERIC = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][+-]?\d+)?")
UNIT = re.compile(
    r"(?:^|[\s\[(（])(?:%|°[CF]|[kcmnµμuM]?(?:s|g|m|L|l|V|A|Hz|N|Pa|mol|M|J|W)"
    r"|min|sec|h|mmol|MPa|GPa|rpm|a\.?u\.?)(?:[/·*][a-zA-Zµμ]+)?(?:$|[\s,\])）;])")
METHOD = re.compile(
    r"单位|阈值|浓度|范围|精度|斜率|公式|样本|重复|对照|方法|舍入|量程|判据|截断|"
    r"unit|threshold|cut[- ]?off|limit|scale|method|protocol|criterion|baseline|"
    r"calibr|accuracy|control|replic|sample|batch|slope|offset|strain|stress|peak|"
    r"range|standard|tolerance|fold|split|estimator|random_state|seed|fit\(|"
    r"polyfit|readtable|load\(|csvread|mean\(|std\(|max\(|min\(|trapz|smooth|"
    r"^\s*[\w.]+(?:\([^)]*\))?\s*=[^=]", re.I)
UNCLEAR = re.compile(
    r"未[明知给定列注说提标报]|不[明确详清]|不一致|缺失|歧义|待[定核查确认]|存疑|"
    r"unknown|unspecif|unclear|uncertain|undefined|ambig|missing|conflict|"
    r"inconsisten|discrepan|not\s+(?:stated|specif|given|clear|defined|reported|provided)|"
    r"\?|？|(?:单位|阈值|方法|units?|threshold|method)\s*[:=：]\s*(?:n/?a|none|null|$)", re.I)
SAT = re.compile(r"饱和|超量程|溢出|saturat|overload|over.?range|overflow|clippe?d|"
                 r"(?<!\w)OVR?(?!\w)|^[<>≤≥]\s*[-+.]?\d", re.I)
IDENTIFIER = re.compile(r"(?:sample|specimen|group|batch|condition|subject|channel|well|plate|"
                        r"split|estimator|id|time|样本|样品|设备|批次|分组|编号|时间|通道|孔位)"
                        r"(?:[ _-]*(?:id|number|no\.?|编号|号))?", re.I)


def sources(root):
    root = Path(root).resolve(strict=True)
    if root.is_file():
        yield root, root.name
        return
    for p in sorted(root.rglob("*"), key=lambda x: x.as_posix()):
        if not p.is_symlink() and p.is_file():
            yield p, p.relative_to(root).as_posix()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def write_work_json(directory, name, data, *, indent=None, output=None):
    """Write only a work artifact. Replace the entry without following links to other files."""
    directory = directory.resolve()
    protected = [Path("/app/output").resolve(), Path("/input").resolve()]
    if output is not None:
        protected.append(output.resolve())
    dest = directory / name
    if any(directory.is_relative_to(p) or dest.resolve().is_relative_to(p) for p in protected):
        raise ValueError("工作目录须与输入和交付目录分开")
    if output is not None and dest == (output / "result.json").resolve():
        raise ValueError("体检记录与 result.json 指向同一路径")
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, default=str, indent=indent,
                         separators=(",", ": " if indent else ":"))
    with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as f:
        tmp = Path(f.name)
        try:
            f.write(payload + "\n")
        except OSError:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def field_map(entries):
    """Field names, descriptors, or a name-to-description mapping."""
    if isinstance(entries, dict):
        return dict(entries)
    result = {}
    for item in entries if isinstance(entries, list) else []:
        if isinstance(item, str):
            result[item] = {}
        elif isinstance(item, dict):
            name = item.get("name") or item.get("field") or item.get("key")
            if isinstance(name, str):
                result[name] = item
            else:
                result.update(item)
    return result


def contract_fields(contract):
    """Share one reading of the case between inventory and delivery check.

    Plain lists/maps are deliverable fields. JSON Schema properties are optional
    unless required. A separate required list must not erase a type or enum.
    """
    obj = contract if isinstance(contract, dict) else {}
    required_keys = ("required", "required_fields", "required_keys", "required_top_level_fields")
    containers = ("properties", "fields", "output_fields", "optional_fields")
    wrapped = {k: field_map(obj[k]) for k in (*containers, *required_keys)
               if isinstance(obj.get(k), (dict, list))}
    if not wrapped:
        specs = field_map(contract)
        if obj.get("type") == "object" and set(obj) <= {"type", "description", "additionalProperties", "$schema"}:
            specs = {}
        required = set(specs)
    else:
        specs, required = {}, set()
        for key, entries in wrapped.items():
            for name, spec in entries.items():
                if name not in specs or not specs[name]:
                    specs[name] = spec
            if key in required_keys:
                required.update(entries)
        if not any(k in wrapped for k in required_keys):
            for k in ("fields", "output_fields"):
                required.update(wrapped.get(k, {}))
    for name, spec in specs.items():
        if isinstance(spec, dict):
            if spec.get("required") is True:
                required.add(name)
            elif spec.get("required") is False or spec.get("optional") is True:
                required.discard(name)
    return specs, [k for k in specs if k in required]


def family(rel):
    p = PurePosixPath(rel)
    return str(p.with_name(re.sub(r"\d+", "#", p.stem) + p.suffix.lower()))


def number(v):
    """No clipping, zero imputation, percent conversion or censored-value parsing."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.strip()
        if not NUMERIC.fullmatch(v):
            return None
        v = v.replace("D", "e").replace("d", "e")
    try:
        value = float(v)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def decode(path):
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    for codec in ("utf-16-le", "utf-16-be"):
        offset = int(codec.endswith("le"))
        if raw[offset:256:2].count(0) > min(256, len(raw)) / 4:
            return raw.decode(codec), codec
    for codec in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            return raw.decode(codec), codec
        except UnicodeDecodeError:
            pass
    raise ValueError("无法无损识别文本编码")


def unique(names):
    columns, seen = [], set()
    for j, v in enumerate(names, 1):
        base = str(v).strip() if v is not None and str(v).strip() else f"col{j}"
        name, n = base, 1
        while name in seen:
            n += 1
            name = f"{base}#{n}"
        columns.append(name)
        seen.add(name)
    return columns


def unit_row(vals):
    labels = [str(v).strip() for v in vals if v not in ("", None, "-", "—")]
    return bool(labels) and all(UNIT.fullmatch(t.strip("[]()（） ")) for t in labels)


def data_like(vs):
    first = str(vs[0]).strip()
    if first.startswith(("#", "%")):
        return False
    if len(vs) == 2 and re.fullmatch(
            r"(?:sample|batch|serial|specimen|id|rate|date|test|批次|样本|编号)"
            r"(?:[ _-]*(?:id|number|no\.?|speed|rate|编号))?\s*[:=]?", first, re.I):
        return False
    return any(number(c) is not None or (isinstance(c, str) and (
        c.startswith("=") or (c.strip() and c.strip().lower() in EMPTY)
        or SAT.fullmatch(c.strip()) or re.match(r"^[<>≤≥]\s*[-+.]?\d", c))) for c in vs)


def numeric_heading(sample, i):
    """Restrict numeric header inference to a labelled axis or a corner over text IDs."""
    values = sample[i][1]
    if len(values) < 2 or not all(number(c) is not None for c in values[1:]):
        return False
    return IDENTIFIER.fullmatch(str(values[0]).strip()) or (
        values[0] in (None, "") and i + 1 < len(sample) and
        sample[i + 1][1][0] not in (None, "") and number(sample[i + 1][1][0]) is None)


def matrix(records, sheet=None, state="visible", **info):
    """Heuristic header only. Preserve physical indices, gaps, labels and preamble."""
    height = records[-1][0] if records else 0
    records = [(r, row) for r, row in records if any(c not in ("", None) for c in row)]
    raw_width = max((len(row) for _, row in records), default=0)
    issues = info.setdefault("warnings", [])
    meta, meta_rows, units = [], [], []
    header, skip = 0, 0
    names = []
    if records:
        sample = records[:256]
        lengths = Counter(len(v) for _, v in sample if data_like(v)) or Counter(len(v) for _, v in sample)
        modal = max(lengths, key=lambda w: (w > 1, lengths[w], w))
        body = next((i for i, (_, vs) in enumerate(sample)
                     if len(vs) >= modal and data_like(vs)), len(sample))
        # Some instrument exports start with a two-column key/value list, including
        # numeric settings. Retain it as metadata only before a credible signal header.
        if info.get("delimiter") and modal >= 2:
            for j in range(body, min(len(sample)-1, 96)):
                fields = sample[j][1]
                nums = sum(number(v) is not None for v in fields)
                if nums >= 2:
                    break
                if nums or len(fields) != modal or not re.match(
                        r"^[#%\s]*(?:time|elapsed|displacement|distance|extension|deflection|"
                        r"strain|load|force|wavelength|时间|位移|挠度|伸长|应变|力|波长)",
                        str(fields[0]), re.I):
                    continue
                k = j + 1 + int(unit_row(sample[j+1][1]))
                if k < len(sample) and sum(number(v) is not None for v in sample[k][1]) >= 2:
                    body = j + 1
                    issues.append("数值设置行位于观测表头之前，已保留在 meta")
                    break
        # A textual specimen ID followed by missing values must stay in the data.
        # Recognize a header before such rows even if the first number occurs later.
        for j in range(body - 1, -1, -1):
            fields = sample[j][1]
            if (len(fields) == modal and IDENTIFIER.fullmatch(str(fields[0]).strip())
                    and not any(number(c) is not None for c in fields)
                    and sum(c not in ("", None) for c in fields) >= min(2, modal)):
                body = j + 1
                break
        numeric_header = body < len(sample) and numeric_heading(sample, body)
        if numeric_header:
            body += 1
            issues.append("疑似数值表头，核对首行和轴标签")
        elif body == len(sample):
            # Text-only sheets and empty tables still need an inventory.
            body = next((i + 1 for i, (_, vs) in enumerate(sample)
                         if len(vs) == modal and sum(c not in ("", None) for c in vs) >= min(2, modal)), 1)
        for i in range(body - 1, -1, -1):
            r, vs = records[i]
            if numeric_header:
                header, names, skip = r, list(vs), i + 1
                break
            if (len(vs) < modal or sum(c not in ("", None) for c in vs) < min(2, modal)
                    or any(number(c) is not None for c in vs)
                    or all(c is None or str(c).strip().lower() in EMPTY for c in vs)):
                continue
            if unit_row(vs):
                units = vs
                continue
            if len(vs) == 1 and str(vs[0]).startswith(("#", "%")):
                continue
            header, names, skip = r, list(vs), i + 1
            break
        if not header:
            skip = body
            issues.append("未确认表头，列名按原列序生成")
        if skip < len(records) and unit_row(records[skip][1]):
            units = records[skip][1]
            skip += 1
        meta_rows = [r for r, _ in records[:skip] if r != header]
        meta = [" | ".join(str(v) if v is not None else "" for v in row).strip()
                for r, row in records[:skip] if r != header]
        if names and len(names) != len({str(v).strip() for v in names}):
            issues.append("表头重名，见列索引及 # 后缀")
        if names and any(v in (None, "") for v in names):
            issues.append("表头有空位，核对上层标题和合并范围")
        if len({len(v) for _, v in records[skip:]}) > 1:
            issues.append("行宽不一，短行仅补空位")
    else:
        issues.append("空表")
    width = max((len(row) for _, row in records[skip:]), default=len(names))
    width = max(width, len(names))
    columns = unique(names + [None] * (width - len(names)))
    repeated = [r for r, row in records[skip:] if names and row == names]
    if repeated:
        issues.append(f"表头重复于 {repeated}，按原始分段核查，勿默认拼接")
    excluded = set(repeated)
    data = [(r, row + [None] * (width - len(row))) for r, row in records[skip:] if r not in excluded]
    if not data and records:
        issues.append("无数据行")
    return dict(sheet=sheet, state=state, dimensions=[height, raw_width], header_row=header,
                columns=columns, rows=data, meta=meta, meta_rows=meta_rows, units=units,
                repeated_headers=repeated, **info)


def delimited(text, suffix):
    lines = text.splitlines()
    probe = [x for x in lines if x.strip()][:256]

    def score(sep):
        widths = Counter()
        for line in probe:
            fields = line.split() if sep == " " else next(csv.reader([line], delimiter=sep))
            if len(fields) > 1:
                widths[len(fields)] += 1
        return max(widths.values(), default=0)

    choices = ["\t", ";", ",", "|"]
    if suffix == ".csv":
        choices = [",", "\t", ";", "|"]
    sep = max(choices, key=score)
    if suffix not in (".csv", ".tsv") and score(" ") > 2 * score(sep):
        sep = " "
    if sep == " ":
        rows = []
        for i, line in enumerate(lines, 1):
            pieces = line.split()
            if not unit_row(pieces):
                pieces = re.split(r"\s+(?![\[(（])", line.strip())
            rows.append((i, pieces))
    else:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
        rows, start = [], 1
        for row in reader:
            rows.append((start, row))
            start = reader.line_num + 1
    table = matrix(rows, delimiter=sep)
    if suffix in (".txt", ".dat", ".asc") and not any(
            number(v) is not None for _, row in table["rows"][:100] for v in row):
        return None
    if any(re.fullmatch(r"[+-]?\d+,\d+", v.strip()) for _, vs in rows[:128] for v in vs):
        table["warnings"].append("逗号数值可能为小数或千位，未自动转换")
    return table


def json_tables(obj, key=None):
    """JSON record ordinals are one-based within the indicated container."""
    names = []
    if isinstance(obj, dict):
        if isinstance(obj.get("columns"), list) and isinstance(obj.get("data"), list):
            names, obj = obj["columns"], obj["data"]
        elif obj and all(isinstance(v, list) and all(
                not isinstance(c, (list, dict)) for c in v) for v in obj.values()
                ) and len({len(v) for v in obj.values()}) == 1:
            names, obj = list(obj), [list(row) for row in zip(*obj.values())]
        else:
            for k, value in obj.items():
                if isinstance(value, (list, dict)):
                    yield from json_tables(value, str(k) if key is None else f"{key}/{k}")
            return
    if not isinstance(obj, list):
        return
    if obj and all(isinstance(v, dict) for v in obj):
        names = list(dict.fromkeys(k for row in obj for k in row))
        obj = [[row.get(k) for k in names] for row in obj]
    if not all(isinstance(v, list) for v in obj):
        return
    if not names:
        yield matrix(list(enumerate(obj, 1)), sheet=key)
        return
    width = max([len(names)] + [len(row) for row in obj])
    yield dict(sheet=key, state="visible", dimensions=[len(obj), width],
               columns=unique(names + [None] * (width - len(names))), header_row=0,
               meta=[], units=[], warnings=[] if obj else ["空表"],
               rows=[(n, row + [None] * (width - len(row))) for n, row in enumerate(obj, 1)])


def open_sheets(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=False, keep_links=False)
    cache = None
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            if not hasattr(ws, "iter_rows"):
                yield matrix([], name, ws.sheet_state, warnings=["非数据工作表"])
                continue
            if ws.max_column * ws.max_row > 5000000:
                raise ValueError("工作表网格稀疏")
            rows, formulas, issues = [], {}, []
            for i, cells in enumerate(ws.iter_rows(), 1):
                vals = []
                for cell in cells:
                    value = cell.value
                    if cell.data_type == "f":
                        if cache is None:
                            cache = openpyxl.load_workbook(path, data_only=True, keep_links=False)
                        formulas[cell.coordinate] = str(value)
                        value = cache[name][cell.coordinate].value
                        if value is None:
                            issues.append(f"{cell.coordinate} 公式无缓存")
                            value = formulas[cell.coordinate]
                    if hasattr(value, "isoformat"):
                        value = value.isoformat()
                    vals.append(value)
                rows.append((i, vals))
            yield matrix(rows, name, ws.sheet_state, engine="openpyxl", warnings=issues,
                         formulas=formulas, merges=sorted(map(str, ws.merged_cells.ranges)))
    finally:
        wb.close()
        if cache:
            cache.close()


def xml_sheets(path):
    """Fallback for standard OOXML cell values. Never run formulas or follow external links."""
    with zipfile.ZipFile(path) as book:
        def xml(member):
            return ET.fromstring(book.read(member))

        def rich(item):
            return "".join(t.text or "" for t in item.iterfind(".//{*}t"))

        shared = [rich(si) for si in xml("xl/sharedStrings.xml")] if (
            "xl/sharedStrings.xml" in book.namelist()) else []
        rels = {rel.get("Id"): rel.get("Target") for rel in xml("xl/_rels/workbook.xml.rels")
                if rel.get("TargetMode") != "External"}
        for sh in xml("xl/workbook.xml").iterfind(".//{*}sheet"):
            name, state = sh.get("name"), sh.get("state", "visible")
            rows, formulas, merges = [], {}, []
            issues = ["XML 读取原始存储值，未应用日期、百分比等显示格式"]
            try:
                ref = next(v for k, v in sh.attrib.items() if k.endswith("}id"))
                member = posixpath.normpath(posixpath.join("xl", rels[ref])).lstrip("/")
                root = xml(member)
                merges = [m.get("ref") for m in root.iterfind(".//{*}mergeCell")]
                for r in root.iterfind(".//{*}sheetData/{*}row"):
                    index = int(r.get("r", len(rows) + 1))
                    vals = []
                    for c in r.iterfind("{*}c"):
                        coord, kind = c.get("r", ""), c.get("t", "n")
                        col = 0
                        for char in re.match("[A-Z]*", coord.upper()).group():
                            col = col * 26 + ord(char) - 64
                        col = col or len(vals) + 1
                        if col > 16384:
                            raise ValueError("超出列上限")
                        vals.extend([None] * (col - len(vals)))
                        value = c.findtext("{*}v")
                        if kind == "inlineStr":
                            value = rich(c)
                        elif kind == "s" and value is not None:
                            value = shared[int(value)]
                        elif kind == "b":
                            value = value == "1"
                        elif kind == "n" and number(value) is not None:
                            value = int(value) if re.fullmatch(r"-?\d+", value) else float(value)
                        if c.find("{*}f") is not None:
                            formulas[coord] = "=" + (c.findtext("{*}f") or "")
                            if value in ("", None):
                                issues.append(f"{coord} 公式无缓存")
                                value = formulas[coord]
                        vals[col - 1] = value
                    rows.append((index, vals))
            except Exception as exc:
                issues.append(f"工作表不完整 {type(exc).__name__}: {exc}")
            yield matrix(rows, name, state, engine="xml", warnings=issues,
                         formulas=formulas, merges=merges)


def tables(path, text=None):
    path = Path(path)
    ext = path.suffix.lower()
    if ext in WORKBOOK:
        try:
            sheets = list(open_sheets(path))
        except Exception as exc:
            sheets = list(xml_sheets(path))
            for tab in sheets:
                tab["warnings"].append("openpyxl 回退 XML " + type(exc).__name__)
        yield from sheets
    elif ext in DELIMITED or (ext == ".json" and path.name.lower() != "case.json"):
        if text is None:
            text, _ = decode(path)
        if ext == ".json":
            yield from json_tables(json.loads(text, parse_constant=str,
                                              parse_float=lambda v: number(v) if number(v) is not None else v))
        else:
            tab = delimited(text, ext)
            if tab is not None:
                yield tab


def pdf_pages(path):
    """Extract searchable lines by page, without OCR or network services."""
    try:
        try:
            import pymupdf
        except ImportError:
            import fitz as pymupdf
        with pymupdf.open(str(path)) as pdf:
            return [(i, p.get_text()) for i, p in enumerate(pdf, 1)]
    except Exception as first:
        try:
            from pypdf import PdfReader
            return [(i, p.extract_text() or "") for i, p in enumerate(PdfReader(path).pages, 1)]
        except Exception as second:
            raise ValueError(f"PDF 文本提取失败 {first} / {second}") from second


def collect(entry, ambiguities, lines, **where):
    """Keep navigable excerpts, never interpret methods or unknown units as facts."""
    for lineno, text in lines:
        s = text.strip()
        if not s or re.fullmatch(r"[\d.,\s|;+eEdD-]+", s):
            continue
        method = METHOD.search(s) or UNIT.search(s)
        if not method and not SAT.search(s):
            continue
        if method and UNCLEAR.search(s):
            suffix = " ".join(f"{k}={v}" for k, v in where.items() if v is not None)
            ambiguities.append(f"{entry['path']} {suffix} L{lineno} {s}")
        if len(entry["clues"]) < 48:
            entry["clues"].append(dict(**where, line=lineno, text=s[:320]))
        else:
            entry["clues_truncated"] = True


def summarize(table):
    rows = table["rows"]
    result = {k: v for k, v in table.items() if k != "rows"}
    result.update(n_rows=len(rows), first_row=rows[0][0] if rows else None,
                  last_row=rows[-1][0] if rows else None, preview=rows[:2], ranges={},
                  missing={}, duplicate_count=0, duplicate_rows=[], saturation=[])
    seen = {}
    for r, row in rows:
        key = tuple(map(str, row))
        if key in seen:
            result["duplicate_count"] += 1
            if len(result["duplicate_rows"]) < 8:
                result["duplicate_rows"].append([seen[key], r])
        else:
            seen[key] = r
        for col, raw in zip(table["columns"], row):
            n = number(raw)
            if n is not None:
                limits = result["ranges"].setdefault(col, [n, n])
                limits[0], limits[1] = min(limits[0], n), max(limits[1], n)
            elif raw is None or str(raw).strip().lower() in EMPTY:
                result["missing"][col] = result["missing"].get(col, 0) + 1
            elif SAT.search(str(raw)) and len(result["saturation"]) < 12:
                result["saturation"].append(dict(row=r, column=col, raw=raw))
    return result


def group_families(files):
    groups = defaultdict(list)
    for f in files:
        if PurePosixPath(f["path"]).suffix.lower() in DELIMITED:
            groups[family(f["path"])].append(f)
    for key, entries in groups.items():
        if len(entries) < 2:
            continue
        signatures = set()
        lengths, bounds, incomplete = [], {}, []
        for e in entries:
            if not e["tables"] or not e["tables"][0]["ranges"]:
                incomplete.append(e["path"])
                continue
            t = e["tables"][0]
            lengths.append(t["n_rows"])
            if t["n_rows"] < 3:
                incomplete.append(e["path"])
            signatures.add((tuple(t["columns"]), tuple(map(str, t["units"])),
                            tuple(s for s in t["meta"] if re.search(r"单位|units?\b", s, re.I))))
            for col, (lo, hi) in t["ranges"].items():
                prev = bounds.setdefault(col, [lo, hi])
                bounds[col] = [min(lo, prev[0]), max(hi, prev[1])]
        if bounds:
            yield dict(family=key, count=len(entries), members=[f["path"] for f in entries],
                       incomplete=incomplete, rows_total=sum(lengths), row_range=[min(lengths), max(lengths)],
                       distinct_layouts=len(signatures), ranges=bounds if len(signatures) == 1 else {})


def scan(root):
    root = Path(root).resolve(strict=True)
    files, ambiguities = [], []
    case_info = {}
    hashes = defaultdict(list)
    for path, rel in sources(root):
        ext = path.suffix.lower()
        entry = dict(path=rel, tables=[], clues=[])
        files.append(entry)
        try:
            entry.update(bytes=path.stat().st_size, sha256=sha256(path))
            hashes[entry["sha256"]].append(rel)
            text = None
            if ext == ".pdf":
                pages = pdf_pages(path)
                entry["pages"] = len(pages)
                entry["empty_pages"] = [n for n, t in pages if not t.strip()]
                for page, content in pages:
                    collect(entry, ambiguities, enumerate(content.splitlines(), 1), page=page)
            elif ext in DELIMITED | TEXT:
                text, entry["encoding"] = decode(path)
                lines = text.splitlines()
                entry["lines"] = len(lines)
                if rel.lower() == "case.json":
                    case = json.loads(text)
                    contract = case.get("output_contract", {})
                    specs, required = contract_fields(contract)
                    case_info.update(case_id=case.get("case_id"), output_contract=contract,
                                     contract_fields=list(specs), required_fields=required)
                elif path.name.lower() != "case.json":
                    collect(entry, ambiguities, enumerate(lines, 1))
            elif ext not in WORKBOOK:
                entry["warning"] = "只登记指纹，未解析此格式"
            for tab in tables(path, text):
                entry["tables"].append(summarize(tab))
                if ext in WORKBOOK:
                    early = list(zip(tab["meta_rows"], tab["meta"]))
                    if tab["header_row"]:
                        early.append((tab["header_row"], " | ".join(tab["columns"])))
                    collect(entry, ambiguities, early, sheet=tab["sheet"])
                    collect(entry, ambiguities,
                            ((n, " | ".join(str(v) for v in row if v is not None))
                             for n, row in tab["rows"]), sheet=tab["sheet"])
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
    return dict(root=str(root if root.is_dir() else root.parent), files=files, script_sha256=sha256(__file__),
                families=list(group_families(files)), duplicate_files=[v for v in hashes.values() if len(v)>1],
                ambiguities=list(dict.fromkeys(ambiguities)), **case_info)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    inv = scan(args.input)
    dest = write_work_json(args.out, "experiment_inventory.json", inv, indent=2)
    print(json.dumps(dict(inventory=str(dest), files=len(inv["files"]),
                          case_id=inv.get("case_id"), contract_fields=inv.get("contract_fields", []),
                          required_fields=inv.get("required_fields", []),
                          tables=sum(len(f["tables"]) for f in inv["files"]),
                          families=len(inv["families"]), ambiguities=len(inv["ambiguities"]),
                          errors=[f["path"] for f in inv["files"] if "error" in f]), ensure_ascii=False))


if __name__ == "__main__":
    main()
