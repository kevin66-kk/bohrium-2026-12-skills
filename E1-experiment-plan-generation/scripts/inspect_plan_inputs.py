"""Index the original files for planning. Text and anchors stay together in plan_inputs.json."""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from posixpath import dirname, join, normpath
from xml.etree import ElementTree as ET


def contract_fields(contract):
    """Read result keys, including flat maps, descriptor lists and JSON Schema."""
    wrappers = {"required", "fields", "required_fields", "output_fields", "result_fields",
                "required_keys", "required_output_fields", "required_result_fields",
                "result_json_fields", "result_json_required_fields", "required_result_keys"}
    schemas = {"schema", "result.json", "result_json", "json_schema", "result_schema"}
    metadata = {"$schema", "$id", "title", "type", "description", "version", "format",
                "properties", "additionalProperties", "path", "files", "required_files",
                "artifacts", "required_artifacts", "notes", "instructions", "optional"}

    def names(x):
        if isinstance(x, dict):
            if isinstance(x.get("properties"), dict):
                yield from x["properties"]
                if isinstance(x.get("required"), list):
                    yield from names(x["required"])
                return
            lists = {k for k, v in x.items() if k in wrappers and isinstance(v, (dict, list))}
            nested = {k for k, v in x.items() if k in schemas and isinstance(v, (dict, list))}
            for k, v in x.items():
                if k in nested or k in lists:
                    yield from names(v)
                elif not (lists or nested) or k not in metadata:
                    yield k
        elif isinstance(x, list):
            for item in x:
                if isinstance(item, dict):
                    key = next((item[k] for k in ("field", "name", "key", "field_name", "id")
                                if isinstance(item.get(k), str)), None)
                    if key:
                        yield key
                        continue
                yield from names(item)
        elif isinstance(x, str):
            if x.lstrip().startswith(("[", "{")):
                try:
                    yield from names(json.loads(x))
                    return
                except ValueError:
                    pass
            for part in re.split(r"[,，、;；\n]", x):
                key = part.strip(" \t\r`")
                if key:
                    yield key
    return list(dict.fromkeys(names(contract)))


def _pages(data):
    # Retry with a second engine when text extraction fails, even for just one page.
    pages, errors, engines = {}, [], []
    for engine in ("pymupdf", "pypdf"):
        doc = None
        try:
            if engine == "pymupdf":
                try:
                    import pymupdf as fitz
                except ImportError:
                    import fitz
                doc = fitz.open(stream=data, filetype="pdf")
                if doc.needs_pass:
                    raise ValueError("encrypted")
                count = len(doc)
            else:
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(data))
                count = len(reader.pages)
            if not count:
                raise ValueError("empty")
            engines.append(engine)
            for i in range(count):
                previous = pages.setdefault(i, ("", True))
                if not previous[1]:
                    continue
                try:
                    if doc is not None:
                        page = doc[i]
                        text = page.get_text("text")
                        sparse_image = len(text.strip()) < 40 and bool(page.get_images())
                    else:
                        page = reader.pages[i]
                        text = page.extract_text() or ""
                        sparse_image = len(text.strip()) < 40 and bool(page.images)
                    clean = re.sub(r"[\s\W_\ufffd]", "", text)
                    suspect = not clean or sparse_image or text.count("\ufffd") > len(clean) / 5
                    if not suspect or len(text) > len(previous[0]):
                        pages[i] = text, suspect
                except Exception as exc:
                    errors.append(f"{engine} p:{i+1} {type(exc).__name__}")
            if all(not sparse for _, sparse in pages.values()):
                break
        except Exception as exc:
            errors.append(f"{engine} {type(exc).__name__}")
        finally:
            if doc is not None:
                doc.close()
    parts = [{"loc": f"p:{i+1}", "text": s} for i, (s, _) in sorted(pages.items())]
    missing = [f"p:{i+1}" for i, (_, bad) in sorted(pages.items()) if bad]
    warnings = []
    if not parts:
        warnings.append("PDF 无法解析，核对解析器、加密或文件完整性")
    if missing:
        warnings.append("疑似扫描件、空白页或文字损坏，需核对原页或 OCR：" + ",".join(missing))
    return parts, "+".join(engines), warnings + (errors if warnings else [])


def _cell(value, cached=None, formula=False):
    if formula:
        return f"{getattr(value, 'text', value)} [cache={cached if cached is not None else '?'}]"
    return "" if value is None else str(value)


def _workbook(data):
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False)
    values = None
    try:
        for sheet in book.worksheets:
            # Declared worksheet dimensions are sometimes stale. Read the actual rows.
            sheet.reset_dimensions()
            cache = None
            for n, row in enumerate(sheet.rows, 1):
                if any(c.data_type == "f" for c in row):
                    if values is None:
                        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True,
                                               keep_links=False)
                    if cache is None:
                        tab = values[sheet.title]
                        tab.reset_dimensions()
                        cache = iter(enumerate(tab.values, 1))
                    cells = next(r for k, r in cache if k == n)
                else:
                    cells = [None] * len(row)
                yield sheet.title, n, [_cell(c.value, v, c.data_type == "f")
                                       for c, v in zip(row, cells)]
    finally:
        book.close()
        if values is not None:
            values.close()


def _xml_rows(data):
    """Read sparse rows in workbook order, including rich shared and inline strings."""
    def rich(node):
        return "".join(t.text or "" for t in node.findall(".//{*}t"))

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        def root(name):
            return ET.fromstring(z.read(name))

        book = "xl/workbook.xml"
        paths = {r.get("Id"): normpath(join(dirname(book), r.get("Target"))).lstrip("/")
                 for r in root("xl/_rels/workbook.xml.rels") if r.get("TargetMode") != "External"}
        shared = [rich(si) for si in root("xl/sharedStrings.xml")] if (
            "xl/sharedStrings.xml" in z.namelist()) else []
        for sheet in root(book).findall(".//{*}sheet"):
            rel = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
            for n, row in enumerate(root(paths[rel]).findall(".//{*}row"), 1):
                cells = []
                for c in row.findall("{*}c"):
                    col = 0
                    for letter in re.findall("[A-Z]", c.get("r", "").upper()):
                        col = col * 26 + ord(letter) - 64
                    if col > 16384:
                        raise ValueError("XLSX column outside sheet")
                    cells.extend([""] * (col - len(cells) - 1))
                    typ, v = c.get("t"), c.findtext("{*}v")
                    if typ == "s":
                        v = shared[int(v)]
                    elif typ == "inlineStr":
                        v = rich(c)
                    elif typ == "b":
                        v = v == "1"
                    f = c.find("{*}f")
                    cells.append(_cell("=" + (f.text or ""), v or None, True) if f is not None
                                 else _cell(v))
                yield sheet.get("name"), int(row.get("r", n)), cells


def _xlsx(data):
    for reader in (_workbook, _xml_rows):
        parts, warnings = [], []
        try:
            for sheet, n, cells in reader(data):
                loc = f"{sheet}!{n}"
                if any(cells):
                    text = "\t".join(cells)
                    parts.append({"loc": loc, "text": text})
                    if "[cache=?]" in text:
                        warnings.append(f"{loc} 公式没有缓存值，需独立复算")
            return parts, "openpyxl" if reader == _workbook else "xlsx-xml", warnings
        except Exception:
            if reader == _xml_rows:
                raise


def _extract(data, ext):
    if ext == ".pdf":
        return _pages(data)
    if ext == ".xlsx":
        return _xlsx(data)
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding = "gb18030"
        text = data.decode(encoding)
    if "\x00" in text:
        raise ValueError("binary data")
    parts = [{"loc": "file", "text": text}]
    warnings = []
    try:
        if ext == ".json":
            json.loads(text)
        if ext in {".csv", ".tsv"}:
            stream = io.StringIO(text, newline="")
            csv.field_size_limit(max(csv.field_size_limit(), len(text)))
            rows = csv.reader(stream, delimiter="," if ext == ".csv" else "\t", strict=True)
            records, start = [], 0
            for n, _ in enumerate(rows, 1):
                end = stream.tell()
                records.append({"loc": f"row:{n}", "text": text[start:end].rstrip("\r\n")})
                start = end
            parts = records
    except (csv.Error, ValueError):
        warnings.append(f"{ext} 结构无效，已保留全文")
    return parts, encoding, warnings


def read_sources(root):
    root = Path(root).resolve()
    paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
    if root == Path("/input").resolve() and "task.md" not in paths:
        for p in (Path("/app/task.md"), Path("task.md"), root.parent / "task.md"):
            if p.is_file():
                paths["task.md"] = p
                break
    sources = {}
    for name, path in sorted(paths.items()):
        src = sources[name] = {"sha256": None, "parts": [], "warnings": []}
        try:
            if path.is_symlink():
                raise ValueError("symlink")
            data = path.read_bytes()
            src["sha256"] = hashlib.sha256(data).hexdigest()
            src["parts"], src["reader"], src["warnings"] = _extract(data, path.suffix.lower())
            if not src["warnings"] and not any(p["text"].strip() for p in src["parts"]):
                src["warnings"].append("文件无可读内容")
        except Exception as exc:
            src["warnings"].append(f"读取失败 {type(exc).__name__}，请核对原文件、格式与可选依赖")
    return sources


HINTS = {
    "resource": r"resource|stock|material|instrument|capacity|inventory|reagent|available|device|equipment|设备|仪器|资源|库存|耗材|试剂|样本",
    "price": r"price|cost|budget|rate|fee|currency|usd|cny|价格|单价|成本|费用|预算|元[/／]",
    "booking": r"book|window|slot|deadline|duration|schedul|hour|minute|预约|排期|机时|工期|窗口|时长|截止",
    "domain": r"domain|param|range|allowed|values|options|levels|bounds?|minimum|maximum|units?|参数|量程|范围|取值|区间|梯度|单位|可选",
    "requirements": r"constraint|required|control|replicate|validation|threshold|must|limit|约束|上限|下限|必须|至少|对照|重复|判据|阈值|校验",
}


def _keys(obj, path=""):
    if isinstance(obj, dict):
        for key, value in obj.items():
            pointer = path + "/" + key.replace("~", "~0").replace("/", "~1")
            yield key, pointer
            yield from _keys(value, pointer)
    elif isinstance(obj, list):
        for i, child in enumerate(obj):
            yield from _keys(child, path + "/" + str(i))


def hints(sources):
    index = {k: [] for k in HINTS}
    patterns = {k: re.compile(v, re.I) for k, v in HINTS.items()}
    for filename, src in sources.items():
        for part in src["parts"]:
            text = part["text"]
            is_json = filename.lower().endswith(".json") and not src["warnings"]
            items = _keys(json.loads(text)) if is_json else ((s, i) for i, s in enumerate(text.splitlines(), 1))
            for s, pos in items:
                ref = {"file": filename, "loc": part["loc"], "pointer" if is_json else "line": pos}
                for key, pattern in patterns.items():
                    if pattern.search(s):
                        index[key].append(ref)
    return index


def _show(path, name, loc, lines):
    parts = json.loads(path.read_text(encoding="utf-8"))["sources"][name]["parts"]
    selected = [p for p in parts if not loc or p["loc"] == loc]
    if not selected:
        raise ValueError("no matching parts")
    if lines:
        start, end = map(int, lines.split(":"))
        if not 0 < start <= end:
            raise ValueError("use 1-based inclusive line numbers")
    for p in selected:
        print(f"--- {name} {p['loc']} ---")
        print("\n".join(p["text"].splitlines()[start-1:end]) if lines else p["text"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--out", type=Path, default=Path("/app/work"))
    parser.add_argument("--init", type=Path, help="create an editable bundle only if absent")
    parser.add_argument("--show", help="read the saved index by relative source filename")
    parser.add_argument("--loc", help="one exact part, e.g. p:1, row:5, Sheet1!3 or file")
    parser.add_argument("--lines", help="inclusive interval for --show, e.g. 1:50 per part")
    args = parser.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    path = out / "plan_inputs.json"
    if args.show:
        return _show(path, args.show, args.loc, args.lines)
    if not root.is_dir() or root == out or root in out.parents:
        parser.error("supply a readable input directory and a separate work directory")
    sources = read_sources(root)
    warnings = [f"{k}: {w}" for k, s in sources.items() for w in s["warnings"]]
    for name in ("case.json", "task.md"):
        if name not in sources:
            warnings.append(f"缺少 {name}")
    case = {}
    if "case.json" in sources and not sources["case.json"]["warnings"]:
        obj = json.loads(sources["case.json"]["parts"][0]["text"])
        if isinstance(obj, dict):
            case = obj
    case_id, raw = case.get("case_id"), case.get("output_contract")
    fields = contract_fields(raw)
    if case_id is None or case_id == "":
        warnings.append("缺少 case_id")
    if not fields:
        warnings.append("缺少 output_contract 或字段格式未知，需核对原文")
    index = hints(sources)
    summary = {"case_id": case_id, "contract_fields": fields, "warnings": warnings}
    body = dict(summary, output_contract=raw, sources=sources, hints=index)
    out.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary.update(index=str(path), parts={k: len(s["parts"]) for k, s in sources.items()},
                   hint_counts={k: len(v) for k, v in index.items()})
    if args.init:
        if args.init.exists():
            summary["preserved"] = str(args.init)
        else:
            from validate_plan import template
            bundle = template(case_id, raw)
            args.init.parent.mkdir(parents=True, exist_ok=True)
            with args.init.open("x", encoding="utf-8") as f:
                json.dump(bundle, f, ensure_ascii=False, indent=2)
                f.write("\n")
            summary["created"] = str(args.init)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        sys.exit(f"inspect_plan_inputs: {error}")
