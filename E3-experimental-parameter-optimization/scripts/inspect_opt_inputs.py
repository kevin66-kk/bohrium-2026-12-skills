"""Read a case tree into a full text and locator index in a separate work area."""
import argparse
import base64
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shutil
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib

try:
    from verify_delivery import contract_fields
except ImportError:  # Also allow a standalone copy for inspection only.
    def contract_fields(contract):
        if isinstance(contract, dict):
            for k in ("properties", "fields", "required_fields", "required"):
                if isinstance(contract.get(k), (list, dict)):
                    contract = contract[k]
                    break
        return list(contract) if isinstance(contract, (dict, list)) else []


TERMS = {
    "domain": r"参数|取值|上限|下限|范围|阈值|步长|步进|温度|压力|互斥|约束|耦合|"
              r"domain|param|bounds?|limit|threshold|grid|allowed|values|range|step|coupl|"
              r"exclusive|constraint|temp|pressur|(?:^|[^a-z])(?:min|max)(?:[^a-z]|$)|[≤≥<>]",
    "price": r"价格|报价|单价|费用|成本|预算|计费|整包|起订|税|元|[¥￥$]|"
             r"price|cost|fee|budget|billing|charg|pack|currency|cny|usd|rate|tax",
    "booking": r"预约|预订|窗口|工期|排程|机时|截止|时段|时长|班次|"
               r"book|reserv|slot|window|duration|hour|schedul|deadline|calendar|shift|availability",
    "history": r"历史|数据|批次|记录|响应|产率|测量|观测|重复|history|historical|"
               r"batch|trial|observ|response|yield|measur|replicate|record|past_run",
    "resource": r"材料|仪器|设备|资源|库存|容量|耗材|通量|样品|试剂|安全|伦理|"
                r"stock|resource|material|instrument|equipment|capacity|reagent|throughput|"
                r"sample|safety|ethic|supply|inventory",
    "validation": r"验证|校验|核对|对照|判据|必填|必需|停止|版本|候选|"
                  r"validat|verif|control|required|criteria|check|stop|version|candidate|v[123]\b",
}
PATTERNS = {k: re.compile(v, re.I) for k, v in TERMS.items()}


def decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("gb18030"), "gb18030"


def json_entries(value, pointer=""):
    if isinstance(value, (dict, list)) and value:
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for k, v in items:
            escaped = str(k).replace("~", "~0").replace("/", "~1")
            yield from json_entries(v, pointer + "/" + escaped)
    else:
        yield pointer or "/", json.dumps(value, ensure_ascii=False)


def finite_number(token):
    n = float(token)
    if not math.isfinite(n):
        raise ValueError(f"non-finite or out-of-range JSON number: {token}")
    return n


def locate(rec):
    if "pages" in rec:
        for page in rec["pages"]:
            for i, line in enumerate(page["text"].splitlines(), 1):
                yield f"p.{page['page']}:L{i}", line, ""
    elif "sheets" in rec:
        for tab in rec["sheets"]:
            header = ""
            for row in tab["rows"]:
                text = json.dumps(row, ensure_ascii=False)
                header = header or text
                yield tab["name"] + "!" + next(iter(row), ""), text, header
    elif "rows" in rec:
        for i, row in enumerate(rec["rows"], 1):
            yield f"row {i}", json.dumps(row, ensure_ascii=False), " ".join(rec["rows"][0])
    elif rec["path"].lower().endswith(".json") and rec.get("json_valid"):
        # Preserve lexical precision of decimal tokens in candidate evidence.
        for pointer, value in json_entries(json.loads(rec["text"], parse_float=str)):
            yield pointer, value, ""
    else:
        for i, line in enumerate(rec["text"].splitlines(), 1):
            yield f"L{i}", line, ""


def lname(tag):
    return tag.rsplit("}", 1)[-1]


def attr(node, key, default=""):
    return next((v for k, v in node.attrib.items() if lname(k) == key), default)


def column(n):
    name = ""
    while n:
        n, d = divmod(n - 1, 26)
        name = chr(65 + d) + name
    return name


def rich_text(node):
    return "".join(t.text or "" for t in node.iter() if lname(t.tag) == "t")


def sheet_rows(xml, shared, warn):
    """Preserve sparse A1 coordinates, formulas and caches without evaluating."""
    rows, i = [], 0
    for row in xml.iter():
        if lname(row.tag) not in ("row", "Row"):
            continue
        i = int(attr(row, "r") or attr(row, "Index") or i + 1)
        cells, j = {}, 0
        for cell in row:
            if lname(cell.tag) not in ("c", "Cell"):
                continue
            j = int(attr(cell, "Index") or j + 1)
            if j < 1:
                raise ValueError("invalid column index")
            coord = attr(cell, "r") or column(j) + str(i)
            ref = re.fullmatch(r"([A-Z]+)\d+", coord)
            if ref:
                j = 0
                for ch in ref[1]:
                    j = j * 26 + ord(ch) - 64
            kind = attr(cell, "t")
            value, formula = "", attr(cell, "Formula")
            for part in cell:
                tag = lname(part.tag)
                if tag in ("v", "Data"):
                    value = "".join(part.itertext())
                elif tag == "is":
                    value = rich_text(part)
                elif tag == "f":
                    formula = "=" + (part.text or "[shared " + attr(part, "si") + "]")
            if kind == "s":
                if value.isdigit() and int(value) < len(shared):
                    value = shared[int(value)]
                else:
                    warn(f"{coord}: unresolved shared string {value}")
                    value = f"[unresolved shared string {value}]"
            if kind == "e":
                warn(f"{coord}: sheet error {value}")
            if formula:
                value = f"{formula} [cache {value}]" if value else f"{formula} [no cache]"
            cells[coord] = value
            j += int(attr(cell, "MergeAcross", 0))
        if cells:
            rows.append(cells)
    return rows


def workbook(data, warn):
    """Use ZIP/XML directly. Also accept a standalone worksheet or SpreadsheetML."""
    sheets = []
    if not zipfile.is_zipfile(io.BytesIO(data)):
        xml = ET.fromstring(data)
        tabs = [t for t in xml.iter() if lname(t.tag).lower() == "worksheet"]
        for i, tab in enumerate(tabs or [xml], 1):
            sheets.append(dict(name=attr(tab, "Name") or attr(tab, "name") or f"Sheet{i}",
                               rows=sheet_rows(tab, [], warn)))
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            parts, shared, seen = set(z.namelist()), [], set()

            def xml(path):
                return ET.fromstring(z.read(path))

            if "xl/sharedStrings.xml" in parts:
                shared = [rich_text(node) for node in xml("xl/sharedStrings.xml")
                          if lname(node.tag) == "si"]
            sheets_xml = sorted(p for p in parts if re.fullmatch(r"xl/worksheets/[^/]+\.xml", p))
            links = {}
            if "xl/_rels/workbook.xml.rels" in parts:
                for link in xml("xl/_rels/workbook.xml.rels"):
                    if attr(link, "TargetMode") != "External":
                        target = attr(link, "Target")
                        if not target.startswith(("/", "xl/")):
                            target = "xl/" + target
                        links[attr(link, "Id")] = posixpath.normpath(target.lstrip("/"))
            tabs = []
            if "xl/workbook.xml" in parts:
                for tab in xml("xl/workbook.xml").iter():
                    if lname(tab.tag) == "sheet":
                        fallback = "xl/worksheets/sheet" + attr(tab, "sheetId", str(len(tabs)+1)) + ".xml"
                        part = links.get(attr(tab, "id"), fallback)
                        tabs.append((part, attr(tab, "name", part)))
            for part, name in tabs + [(p, Path(p).stem) for p in sheets_xml]:
                if part in seen:
                    continue
                seen.add(part)
                try:
                    rows = sheet_rows(xml(part), shared, warn)
                    sheets.append(dict(name=name, rows=rows))
                except (KeyError, ET.ParseError, ValueError, zipfile.BadZipFile) as exc:
                    warn(f"{name}: unreadable sheet ({exc})")
    if not any(tab["rows"] for tab in sheets):
        warn("no readable spreadsheet cells")
    return sheets


REF = re.compile(rb"(\d+)\s+\d+\s+R\b")
OBJ = re.compile(rb"(?<!\d)(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", re.S)
STREAM = re.compile(rb"\bstream[ \t]*(?:\r\n|\n|\r)(.*?)\bendstream\b", re.S)
ESCAPES = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}


def literal(raw, pos):
    buf, depth = bytearray(), 1
    while pos < len(raw):
        c = raw[pos]
        pos += 1
        if c == 92 and pos < len(raw):
            c = raw[pos]
            pos += 1
            if c in (10, 13):
                if c == 13 and raw[pos:pos+1] == b"\n":
                    pos += 1
                continue
            if 48 <= c <= 55:
                start = pos - 1
                while pos < min(len(raw), start + 3) and 48 <= raw[pos] <= 55:
                    pos += 1
                c = int(raw[start:pos], 8) & 255
            else:
                c = ESCAPES.get(c, c)
        elif c == 40:
            depth += 1
        elif c == 41:
            depth -= 1
            if not depth:
                break
        buf.append(c)
    return bytes(buf), pos


def pdf_string(buf):
    if buf.startswith((b"\xfe\xff", b"\xff\xfe")):
        return buf.decode("utf-16", "replace")
    if b"\0" in buf and len(buf) % 2 == 0:
        return buf.decode("utf-16-be", "replace")
    try:
        return buf.decode("utf-8")
    except UnicodeDecodeError:
        return buf.decode("cp1252", "replace")


PDF_OPERATOR = re.compile(rb"\(|<([a-fA-F\d\s]+)>|\bT[jJ]\b|['\x22]|-?\d+(?:\.\d+)?|\[|\]")


def text_operators(raw):
    lines = []
    for block in re.findall(rb"\bBT\b(.*?)\bET\b", raw, re.S) or [raw]:
        parts, offset, array = [], 0, False
        while True:
            tok = PDF_OPERATOR.search(block, offset)
            if not tok:
                break
            offset, word = tok.end(), tok[0]
            if word == b"(":
                buf, offset = literal(block, offset)
                parts.append(pdf_string(buf))
            elif tok[1]:
                hexdata = b"".join(tok[1].split())
                parts.append(pdf_string(bytes.fromhex((hexdata + b"0" * (len(hexdata) % 2)).decode())))
            elif word == b"[":
                array = True
            elif word == b"]":
                array = False
            elif word in (b"Tj", b"TJ", b"'", b'"'):
                if parts:
                    lines.append("".join(parts))
                parts.clear()
            elif array and word.startswith(b"-") and float(word) <= -150:
                parts.append(" ")
    return "\n".join(lines)


def stream_text(obj):
    match = STREAM.search(obj)
    if not match:
        return ""
    data = match[1]
    filters = re.search(rb"/Filter\s*(\[[^]]*\]|/\w+)", obj[:match.start()])
    for kind in re.findall(rb"/(\w+)", filters[1]) if filters else []:
        if kind in (b"FlateDecode", b"Fl"):
            data = zlib.decompress(data)
        elif kind in (b"ASCII85Decode", b"A85"):
            data = base64.a85decode(data.strip(), adobe=True)
        elif kind in (b"ASCIIHexDecode", b"AHx"):
            data = bytes.fromhex(data.strip().rstrip(b">").decode())
        else:
            raise ValueError(f"unhandled PDF filter {kind!r}")
    return text_operators(data)


def classic_objects(data, warn):
    objects = dict(OBJ.findall(data))
    pages, seen = [], set()

    def visit(key):
        if key in seen:
            return
        seen.add(key)
        obj = objects.get(key, b"")
        if re.search(rb"/Type\s*/Page\b", obj):
            pages.append(obj)
        else:
            kids = re.search(rb"/Kids\s*\[(.*?)\]", obj, re.S)
            if kids:
                for child in REF.findall(kids[1]):
                    visit(child)

    for obj in objects.values():
        if re.search(rb"/Type\s*/Catalog\b", obj):
            root = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", obj)
            if root:
                visit(root[1])
    if not pages:
        for k, obj in objects.items():
            if re.search(rb"/Type\s*/Pages\b", obj):
                visit(k)
    if not pages:
        pages = [obj for obj in objects.values() if re.search(rb"/Type\s*/Page\b", obj)]
    if not pages:
        warn("PDF page tree unavailable, page numbers unverified")
        pages = [data]
    return pages, objects


def simple_pdf(pages, objects, warn):
    """Classic page objects and plain text operators only, no font remapping."""
    texts = []
    for i, page in enumerate(pages, 1):
        found = re.search(rb"/Contents\s*(\[[^]]*\]|\d+\s+\d+\s+R)", page)
        contents = [objects.get(k, b"") for k in REF.findall(found[1])] if found else [page]
        pieces = []
        for content in contents:
            try:
                pieces.append(stream_text(content))
            except (zlib.error, ValueError, OverflowError) as exc:
                warn(f"p.{i}: stream extraction failed ({exc})")
        texts.append("\n".join(pieces))
    return texts


def embedded_scan(page, objects):
    """Extract a single image as a visual aid only, without page transforms."""
    resources = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", page)
    resource = objects.get(resources[1], b"") if resources else page
    indirect = re.search(rb"/XObject\s+(\d+)\s+\d+\s+R", resource)
    if indirect:
        resource = objects.get(indirect[1], b"")
    images = [objects[k] for k in set(REF.findall(resource)) if k in objects
              and re.search(rb"/Subtype\s*/Image\b", objects[k])]
    if len(images) != 1:
        return None
    obj = images[0]
    match = STREAM.search(obj)
    if not match:
        return None
    header, raw = obj[:match.start()], match[1]
    if raw.startswith(b"\xff\xd8") and raw.rstrip().endswith(b"\xff\xd9"):
        return raw.rstrip(), ".jpg"
    color = re.search(rb"/ColorSpace\s*/Device(Gray|RGB)\b", header)
    if not color or not re.search(rb"/BitsPerComponent\s+8\b", header):
        return None
    width, height = [re.search(rb"/" + key + rb"\s+(\d+)", header) for key in (b"Width", b"Height")]
    if not width or not height:
        return None
    w, h = int(width[1]), int(height[1])
    channels = 3 if color[1] == b"RGB" else 1
    if b"/FlateDecode" in header:
        raw = zlib.decompress(raw)
    elif b"/Filter" in header:
        return None
    stride = w * channels
    if not stride or not h or len(raw) < h * stride or raw[h*stride:].strip():
        return None

    def chunk(kind, buf):
        return struct.pack(">I", len(buf)) + kind + buf + struct.pack(">I", zlib.crc32(kind + buf))

    png_header = struct.pack(">IIBBBBB", w, h, 8, channels - 1, 0, 0, 0)
    rows = b"".join(b"\0" + raw[i:i+stride] for i in range(0, h*stride, stride))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", png_header) +
            chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""), ".png")


def external(cmd, out, seconds, data=None):
    env = dict(os.environ, TMPDIR=str(out), TMP=str(out), TEMP=str(out))
    run = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=seconds, cwd=out, env=env, check=True)
    return run.stdout


def scan_page(path, page, out, digest, deadline, warn, classic):
    number = str(page["page"])
    render, ocr = shutil.which("pdftoppm"), shutil.which("tesseract")
    try:
        if render and time.monotonic() < deadline:
            image = external([render, "-f", number, "-l", number, "-r", "180", "-singlefile",
                              "-png", str(path)], out, 25)
            if not image.startswith(b"\x89PNG"):
                raise ValueError("empty or invalid preview")
            suffix = ".png"
            page["image_kind"] = "rendered_page"
        else:
            pages, objects = classic
            index = page["page"] - 1
            extracted = embedded_scan(pages[index], objects) if index < len(pages) else None
            if extracted is None:
                warn(f"p.{number}: no extracted text, view original page (renderer unavailable or OCR time limit)")
                return
            image, suffix = extracted
            page["image_kind"] = "embedded_image_only"
        dest = out / "opt_scans" / f"{digest}-p{number}{suffix}"
        if dest.parent.is_symlink() or dest.is_symlink() or (dest.exists() and dest.stat().st_nlink != 1):
            raise OSError("linked preview path")
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(image)
        page["image"] = dest.relative_to(out).as_posix()
        if ocr and time.monotonic() < deadline:
            raw = external([ocr, "stdin", "stdout", "-l", "eng+chi_sim"], out, 25, image)
            if raw.strip():
                page.update(text=raw.decode("utf-8", "replace"), method="ocr")
        warn(f"p.{number}: possible scan, verify symbols, units and tables against preview")
    except (ValueError, OSError, zlib.error, struct.error, subprocess.SubprocessError) as exc:
        warn(f"p.{number}: preview or OCR failed ({exc}), view original page")


def pdf_pages(path, data, out, digest, warn, deadline):
    reader, texts = shutil.which("pdftotext"), []
    if reader:
        try:
            raw = external([reader, "-layout", "-enc", "UTF-8", str(path), "-"], out, 60)
            if raw:
                texts = raw.decode("utf-8", "replace").split("\f")
                if not texts[-1]:
                    texts.pop()
        except (OSError, subprocess.SubprocessError) as exc:
            warn(f"pdftotext failed ({exc})")
    method, classic = "pdftotext", ([], {})
    if not texts:
        method = "stdlib"
        warn("basic PDF parser, verify pages, fonts, tables and figures against original")
        classic = classic_objects(data, warn)
        texts = simple_pdf(*classic, warn)
    elif any(not s.strip() for s in texts) and not shutil.which("pdftoppm"):
        classic = classic_objects(data, warn)
    pages = []
    for number, text in enumerate(texts, 1):
        scan = not text.strip()
        page = dict(page=number, text=text, method=method if not scan else "unreadable",
                    scan_suspected=scan)
        if scan:
            scan_page(path, page, out, digest, deadline, warn, classic)
        pages.append(page)
    return pages


def inspect_file(path, rec, out, warn, scan_deadline):
    data = path.read_bytes()
    rec.update(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        rec["pages"] = pdf_pages(path, data, out, rec["sha256"], warn, scan_deadline)
        rec["text"] = "\f".join(p["text"] for p in rec["pages"])
    elif suffix in (".xlsx", ".xlsm", ".xml"):
        rec["sheets"] = workbook(data, warn)
        rec["text"] = "\n".join("[" + tab["name"] + "]\n" + "\n".join(
            json.dumps(row, ensure_ascii=False) for row in tab["rows"]) for tab in rec["sheets"])
    elif suffix in (".md", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".json",
                    ".jsonl", ".rst", ".toml", ".log", ".tex", ".bib", ".html"):
        rec["text"], rec["encoding"] = decode(data)
        if suffix in (".csv", ".tsv"):
            csv.field_size_limit(2**31 - 1)
            rec["rows"] = list(csv.reader(io.StringIO(rec["text"], newline=""),
                                          delimiter="," if suffix == ".csv" else "\t"))
        if suffix == ".json":
            value = json.loads(rec["text"], parse_constant=finite_number, parse_float=finite_number)
            rec["json_valid"] = True
            return value
    else:
        warn("checksum only, review original format")


def inspect(root, out):
    files, warnings, case = [], [], {}
    clues = {k: [] for k in TERMS}
    scan_deadline = time.monotonic() + 150
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or root not in path.resolve().parents:
            warnings.append(rel + ": linked path skipped")
            continue
        if not path.is_file():
            continue
        rec = {"path": rel, "text": "", "sha256": None}
        files.append(rec)

        def warn(message):
            warnings.append(f"{rel}: {message}")

        try:
            value = inspect_file(path, rec, out, warn, scan_deadline)
            if rel == "case.json" and isinstance(value, dict):
                case = value
            for loc, text, context in locate(rec):
                if not text.strip():
                    continue
                search = " ".join((rel, loc, context, text))
                for k, regex in PATTERNS.items():
                    if regex.search(search):
                        clues[k].append(dict(path=rel, locator=loc, text=text))
        except Exception as exc:
            warn(f"review original ({type(exc).__name__}: {exc})")
    if "case_id" not in case or "output_contract" not in case:
        warnings.append("case.json: check case_id and output_contract against original")
    contract = case.get("output_contract")
    return dict(case_id=case.get("case_id"), output_contract=contract,
                contract_fields=contract_fields(contract), files=files, clues=clues, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    if not root.is_dir() or root == out or root in out.parents or out in root.parents:
        parser.error("use a readable input directory and separate work directory")
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "opt_inputs.json"
    if dest.is_symlink() or (dest.exists() and dest.stat().st_nlink != 1):
        parser.error("linked index path")
    index = inspect(root, out)
    with dest.open("w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps(dict(index=str(dest), files=len(index["files"]), case_id=index["case_id"],
                          contract_fields=index["contract_fields"], warnings=len(index["warnings"]))))


if __name__ == "__main__":
    main()
