"""Read-only census. Candidate fields are evidence to inspect, never resolved identities."""
import argparse
import csv
import hashlib
import io
import json
import math
import mmap
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
import zipfile
import zlib
from collections import defaultdict
from html.parser import HTMLParser


HINTS = {
    "aliases": re.compile(
        r"alias|(?<![a-z])aka\b|also.?known.?as|alternat(?:e|ive).?name|renam|canonical.?(?:path|id|name)|"
        r"(?:old|former|legacy|original)[_ -]?(?:name|filename|path|id)|别名|曾用名|旧名|映射|改名|旧路径", re.I),
    "version_notes": re.compile(
        r"supersed|(?<![a-z])version|revision|replace[ds]?|change.?log|administrative|admin.?notes?|"
        r"predecessor|successor|obsolete|deprecated|版本|替代|取代|修订|行政|废止|现行|沿革|作废|变更", re.I),
    "permissions": re.compile(
        r"licen[sc]e|(?<![a-z])rights?(?![a-z])|copyright|access|permission|sharing|redistribut|confidential|read.?only|"
        r"internal[ _-]?(?:use|only)|restricted|权限|许可|授权|保密|内部使用|仅限.{0,20}(?:内部|组内|使用|查阅)|"
        r"不得外传|只读|访问范围|再分发|公开范围|版权", re.I),
    "metadata": re.compile(
        r"metadata|catalog|bibliogr|manifest|register|file[_ -]?list|^(?:expected_)?files$|zotero|author|creator|title|doi\b|isbn|year|journal|"
        r"\bdate\b|publisher|issued|keywords|published|project|instrument|citation.?key|abstract|"
        r"doc(?:ument)?[_ -]?id|retention|元数据|清单|目录|作者|标题|题名|年份|日期|期刊|"
        r"关键词|项目|仪器|来源|保存期|文档编号|摘要|出版", re.I),
}
KEY_VALUE = re.compile(r"^\s*[-*]?\s*([^:=：\n]{1,100}?)\s*[:=：]\s*(.+?)\s*$")
CONTROL = {"output_contract", "instructions", "order", "questions", "searches", "examples",
           "requirements", "task", "description", "prompt", "queries"}
IDENTITY = {"doc_id", "document_id", "id", "path", "filename", "source", "文档编号", "路径", "canonical_path"}
RELATIONS = {"aliases", "version_notes", "permissions"}


def roles(label):
    return {group for group, pattern in HINTS.items() if pattern.search(label)}


def alias_map(fields, context, locator):
    """Project explicit alias pairs only. Each row stands alone, including conflicting rows."""
    def keys(obj):
        return {re.sub(r"[_ -]", "", k.casefold()): v for k, v in obj.items()}

    f = keys(fields)
    if len(f) != len(fields):
        return {}
    names = [v for k, v in f.items() if k in {
        "alias", "aliases", "aliasname", "aliaspath", "aka", "oldname", "oldpath",
        "legacyname", "formername", "别名", "曾用名", "旧名", "旧路径"}]
    if not names and not IDENTITY.intersection(fields) and re.search(r"/(?:aliases|alias_map|别名映射)$", locator, re.I):
        if fields and all(isinstance(v, str) and v.strip() for v in fields.values()):
            return fields
    if len(names) != 1:
        return {}
    if isinstance(names[0], str) and names[0].lstrip().startswith(("[", "{", "|", ">")):
        # A YAML flow collection, block scalar or serialized list isn't a single alias.
        return {}
    labels = names[0] if isinstance(names[0], list) else names
    for obj in (f, keys((context or {}).get("fields", {}))):
        for group in (("canonical", "canonicalpath", "canonicalid", "canonicalname", "主路径", "规范名"),
                      ("docid", "documentid", "文档编号", "newpath", "newname", "新名", "新路径"),
                      ("path", "路径", "filename", "id")):
            targets = [obj[k] for k in group if k in obj and isinstance(obj[k], str) and obj[k].strip()]
            if targets:
                if len(set(targets)) != 1:
                    return {}
                return {v: targets[0] for v in labels if isinstance(v, str) and v.strip() and v != targets[0]}
    return {}


def evidence(result, entry, locator, fields, hints=(), context=None):
    groups = set(hints).union(roles(" ".join(fields)), note_roles(fields))
    row = {"source": entry["path"], "locator": locator, "fields": fields}
    if context:
        row["context"] = context
    if "permissions" in groups:
        groups.add("metadata")
    if "aliases" in groups and "duplicate_json_key" not in entry["issues"]:
        pairs = alias_map(fields, context, locator)
        if pairs:
            row["alias_map"] = pairs
    for group in groups:
        result[group].append(row)


def issue(result, entry, code, detail=""):
    if code not in entry["issues"]:
        entry["issues"].append(code)
        result["issues"].append({"path": entry["path"], "code": code, "detail": str(detail)})


def json_rows(data, emit, hints, pointer="", context=None, case=False):
    """Locate scalar fields of each record by JSON Pointer, retaining compound author lists."""
    if isinstance(data, list):
        for i, child in enumerate(data):
            json_rows(child, emit, hints, f"{pointer}/{i}", context, case)
    elif isinstance(data, dict):
        fields = {}
        identity = {k: v for k, v in data.items()
                    if k.lower() in IDENTITY and isinstance(v, (str, int))}
        parent = {"locator": "#" + pointer, "fields": identity} if identity else context
        for key, value in data.items():
            if case and key in {"files", "expected_files"} and isinstance(value, list):
                value = [{"path": v} if isinstance(v, str) else v for v in value]
            nested = isinstance(value, dict) or (isinstance(value, list)
                                                and any(isinstance(v, (dict, list)) for v in value))
            if case and key.lower() in CONTROL and not (nested and key.lower() in {"order", "task"}):
                continue
            if nested and key.lower() not in {
                    "author", "authors", "creators", "tags", "keywords", "作者", "关键词"}:
                pointer_key = key.replace("~", "~0").replace("/", "~1")
                json_rows(value, emit, hints | roles(key), f"{pointer}/{pointer_key}", parent, case)
            elif not case or pointer or roles(key):
                fields[key] = value
        if fields:
            emit("#" + pointer, fields, hints, context)
    elif hints:
        emit("#" + pointer, {"value": data}, hints, context)


def note_roles(fields):
    # Inspect free-text notes, not every value (e.g. filenames containing "version").
    notes = [v for k, v in fields.items() if isinstance(v, str) and re.fullmatch(
        r"(?:admin[_ -]?)?(?:notes?|remarks?|comments?|reason|description|relation|subject|说明|备注|原因|关系)",
        k.strip(), re.I)]
    return roles(" ".join(notes)) & RELATIONS


def text_record(emit, locator, text, groups, context=None):
    match = KEY_VALUE.match(text)
    fields = {match[1]: match[2]} if match else {"text": text}
    groups = groups | (roles(text) & RELATIONS)
    if not match and re.match(r"^#{1,6}\s+", text):
        fields = {"heading": text}
        groups.add("metadata")
    emit(locator, fields, groups, context)


class HTMLRecords(HTMLParser):
    """Capture declared HTML fields and visible text by line. Never follow URLs."""
    def __init__(self, emit, hints):
        super().__init__()
        self.emit, self.hints = emit, hints
        self.tag, self.start, self.parts = "", 0, []
        self.header, self.cells = [], []
        self.heading = set()

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        if tag == "table":
            self.header = []
        if tag == "meta":
            attrs = dict(attrs)
            key = attrs.get("name") or attrs.get("property") or attrs.get("itemprop")
            if key and attrs.get("content"):
                self.emit(f"L{line} meta", {key: attrs["content"]}, {"metadata"})
        if tag in {"title", "h1", "h2", "p", "li", "tr", "script", "style"}:
            self.tag, self.start, self.parts = tag, line, []
            if tag == "tr":
                self.cells = []
        elif tag in {"td", "th"} and self.tag == "tr":
            self.parts = []
        elif tag == "br":
            self.parts.append(" ")

    def handle_data(self, data):
        if self.tag in {"script", "style"}:
            return
        if self.tag:
            self.parts.append(data)
        else:
            for n, line in enumerate(data.splitlines(), self.getpos()[0]):
                if line.strip():
                    text_record(self.emit, f"L{n}", line.strip(), self.hints | self.heading)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.tag == "tr":
            self.cells.append((tag, " ".join("".join(self.parts).split())))
            return
        if tag != self.tag:
            return
        text = " ".join("".join(self.parts).split())
        if tag == "tr" and self.cells:
            columns, values = zip(*self.cells)
            if set(columns) == {"th"}:
                self.header = values if len(set(values)) == len(values) and all(values) else []
                text = ""
            elif len(values) == len(self.header):
                self.emit(f"L{self.start} tr", dict(zip(self.header, values)), self.hints | self.heading)
                text = ""
            elif len(values) == 2 and columns == ("th", "td"):
                self.emit(f"L{self.start} tr", {values[0]: values[1]}, self.hints | self.heading)
                text = ""
            else:
                text = " ".join(values)
        if text:
            loc = f"L{self.start} {tag}"
            if tag in {"title", "h1", "h2"}:
                if tag != "title":
                    self.heading = roles(text) & RELATIONS
                self.emit(loc, {tag: text}, {"metadata"} | self.hints | self.heading)
            else:
                text_record(self.emit, loc, text, self.hints | self.heading)
        self.tag, self.parts = "", []


def read_text(stream, emit, hints, kind):
    # Preserve raw lines for complex BibTeX/YAML; these are candidates, not a full parser.
    sections, heading = [], set()
    previous, header, context, level = [], [], None, 0
    for n, line in enumerate(stream, 1):
        text, loc = line.strip(), f"L{n}"
        if not text:
            previous, header = [], []
            continue
        if kind in {"bib", "ris"}:
            fields = {"text": text}
            start = re.match(r"@([a-zA-Z]+)\s*[{(]\s*([^\s,})]+)\s*,", text)
            if start:
                fields.update(entry_type=start[1], citation_key=start[2])
                context = {"locator": loc, "fields": {"citation_key": start[2]}}
            for k, quoted, braced, bare in re.findall(
                    r'([a-zA-Z][\w-]*)\s*=\s*(?:"([^"\\]*)"|\{((?:[^{}\\]|\{[^{}\\]*\})*)\}|(\d+)\b)', text):
                fields[k] = quoted or braced or bare
            emit(loc, fields, hints | {"metadata"}, context)
            continue
        if kind == "md":
            if "|" in text and "\\|" not in text:
                cells = [s.strip() for s in text.removeprefix("|").removesuffix("|").split("|")]
                if len(cells) == len(previous) > 1 and all(re.fullmatch(r":?-+:?", s) for s in cells):
                    if len(set(previous)) == len(previous) and all(previous):
                        header = previous
                    continue
                if header and len(cells) == len(header):
                    emit(loc, dict(zip(header, cells)), hints | heading)
                    continue
                previous = cells
            else:
                previous, header = [], []
        if kind in {"yaml", "yml", "md", "txt"}:
            indent = len(line) - len(line.lstrip())
            while sections and sections[-1][0] >= indent:
                sections.pop()
            if re.match(r"^#{1,6}\s+", text) and kind in {"md", "txt"}:
                heading = roles(text)
            if kind in {"yaml", "yml"} and text.startswith("#"):
                continue
            if kind in {"yaml", "yml"}:
                if indent < level or (indent == level and text.startswith("- ")) or text in {"---", "..."}:
                    context = None
                keyval = KEY_VALUE.match(text)
                if sections and "aliases" in sections[-1][1] and text.startswith("- ") and not keyval:
                    emit(loc, {"alias": text[2:].strip(), "text": text}, hints | {"aliases"}, context)
                    continue
                if keyval and keyval[1].casefold() in IDENTITY:
                    level = indent + (2 if text.startswith("- ") else 0)
                    context = {"locator": loc, "fields": {keyval[1]: keyval[2]}}
            label = re.fullmatch(r"[-*]?\s*([^:：]{1,100})[:：]\s*(?:[|>][-+]?)?", text)
            if label:
                sections.append((indent, roles(label[1])))
        groups = hints.union(heading, *(s[1] for s in sections))
        text_record(emit, loc, text, groups, context)


def read_records(stream, result, entry):
    path, kind = entry["path"], entry["type"]
    hints = roles(Path(path).stem)

    def emit(locator, fields, groups, context=None):
        evidence(result, entry, locator, fields, groups, context)

    def reject(value):
        raise ValueError(f"Non-finite JSON value {value}")

    def real(token):
        value = float(token)
        return value if math.isfinite(value) else reject(token)

    def record(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            issue(result, entry, "duplicate_json_key", "Review raw keys before using values")
        return obj

    if kind in {"json", "jsonl", "ndjson"}:
        encoded = [stream.read()] if kind == "json" else stream
        for n, line in enumerate(encoded, 1):
            if kind != "json" and not line.strip():
                continue
            try:
                data = json.loads(line, parse_constant=reject, parse_float=real, object_pairs_hook=record)
                if path == "case.json":
                    if not isinstance(data, dict):
                        raise ValueError("case.json must contain an object")
                    for key in ("case_id", "output_contract"):
                        result[key] = data.get(key)
                if kind == "json":
                    json_rows(data, emit, hints, case=path == "case.json")
                else:
                    json_rows(data, lambda p, f, h, c: emit(f"L{n}{p}", f, h, c), hints)
            except (ValueError, RecursionError) as exc:
                issue(result, entry, "invalid_json", f"Record {n}: {exc}")
    elif kind in {"csv", "tsv"}:
        rows = csv.reader(stream, delimiter="\t" if kind == "tsv" else ",", strict=True)
        header = next(rows, [])
        entry["columns"] = header
        unique = len(header) == len(set(header)) and all(h.strip() for h in header)
        if not unique or not header:
            issue(result, entry, "invalid_csv", "Duplicate or missing header")
        groups = hints | roles(" ".join(header))
        for row in rows:
            if not row:
                continue
            if len(row) != len(header) or not unique:
                issue(result, entry, "invalid_csv", f"Ambiguous columns at L{rows.line_num}")
                fields = {"raw_cells": row}
            else:
                fields = dict(zip(header, row))
            emit(f"L{rows.line_num}", fields, groups)
        entry["lines"] = rows.line_num
    elif kind in {"html", "htm"}:
        parser = HTMLRecords(emit, hints)
        for line in stream:
            parser.feed(line)
        parser.close()
    elif path != "task.md":
        read_text(stream, emit, hints, kind)


def xml_part(package, name, limit):
    import xml.etree.ElementTree as ET
    try:
        info = package.getinfo(name)
    except KeyError as exc:
        raise ValueError(f"missing {name}") from exc
    if info.flag_bits & 1 or info.file_size > limit:
        raise ValueError(f"encrypted or oversized part: {name}")
    if package.namelist().count(name) != 1:
        raise ValueError(f"ambiguous part: {name}")
    with package.open(info) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or b"<!DOCTYPE" in data.replace(b"\x00", b"").upper():
        raise ValueError(f"unsafe XML or size limit: {name}")
    return ET.fromstring(data)


def docx_paragraphs(package):
    """Yield nonempty current body paragraphs with their 1-based XML paragraph ordinals."""
    root = xml_part(package, "word/document.xml", 8 * 1024 * 1024)
    if root.tag.split("}")[-1] != "document":
        raise ValueError("unexpected DOCX document root")
    ns = root.tag[:-len("document")]
    body = root.find(ns + "body")
    if body is None:
        raise ValueError("missing DOCX body")
    for i, paragraph in enumerate(body.iter(ns + "p"), 1):
        parts = []
        for node in paragraph.iter():
            if node.tag == ns + "t":
                parts.append(node.text or "")
            elif node.tag in {ns + "tab", ns + "br", ns + "cr"}:
                parts.append(" ")
        text = "".join(parts).strip()
        if text:
            yield i, text


def inspect_zip(file, result, entry):
    import xml.etree.ElementTree as ET
    # Only selected small members are read and CRC-checked. Never extract to disk.
    with zipfile.ZipFile(file) as package:
        members = package.infolist()
        entry["member_count"] = len(members)
        if any(member.flag_bits & 1 for member in members):
            issue(result, entry, "encrypted_archive")
            return
        for part in ("docProps/core.xml", "docProps/custom.xml", "meta.xml"):
            if part not in package.namelist():
                continue
            try:
                root = xml_part(package, part, 1024 * 1024)
            except (ValueError, ET.ParseError, zipfile.BadZipFile) as exc:
                issue(result, entry, "metadata_unverified", exc)
                continue
            for i, node in enumerate(root.iter()):
                if part == "docProps/custom.xml":
                    if node.get("name"):
                        value = " ".join(t.strip() for t in node.itertext() if t.strip())
                        if value:
                            evidence(result, entry, f"{part} element {i}", {node.get("name"): value}, {"metadata"})
                    continue
                if node.text and node.text.strip():
                    field = node.tag.split("}")[-1]
                    evidence(result, entry, f"{part} element {i}", {field: node.text}, {"metadata"})
        if entry["type"] == "docx":
            def emit(locator, fields, groups, context=None):
                evidence(result, entry, locator, fields, groups)

            hints = roles(Path(entry["path"]).stem)
            entry["text_paragraphs"] = 0
            if "word/document.xml" not in package.namelist():
                issue(result, entry, "corrupt_archive", "Missing word/document.xml")
                return
            missing = {"[Content_Types].xml", "_rels/.rels"}.difference(package.namelist())
            if missing:
                issue(result, entry, "docx_package_unverified", "Missing " + ", ".join(sorted(missing)))
            try:
                for n, text in docx_paragraphs(package):
                    entry["text_paragraphs"] += 1
                    text_record(emit, f"word/document.xml#p{n}", text, hints)
                if not entry["text_paragraphs"]:
                    issue(result, entry, "docx_text_unverified", "No nonempty body paragraphs")
            except ValueError as exc:
                issue(result, entry, "docx_text_unverified", exc)


OBJECT = re.compile(rb"\b(\d+\s+\d+)\s+obj\b")
REF = re.compile(rb"(\d+\s+\d+)\s+R\b")
PDF_FIELD = re.compile(
    rb"/(Title|Author|Subject|Keywords|CreationDate|ModDate|Creator|Producer)\s*"
    rb"(?:\(((?:[^()\\]|\\.)*)\)|<([0-9a-fA-F\s]+)>)", re.S)


def pdf_value(literal, hex_string):
    """Only unambiguous encodings; do not guess PDFDocEncoding or local codepages."""
    if hex_string is not None:
        raw = bytes.fromhex(hex_string.decode("ascii"))
    else:
        escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                   b"\r": b"", b"\n": b"", b"\r\n": b""}

        def unescape(m):
            code = m[1]
            if code[:1] in b"01234567":
                return bytes([int(code, 8) % 256])
            return escapes.get(code, code)

        raw = re.sub(rb"\\([0-7]{1,3}|\r\n|.)", unescape, literal, flags=re.S)
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if b"\x00" in raw:
        raise ValueError("ambiguous encoding")
    return raw.decode("ascii")


def pdf_stream(pdf, start, end, header, limit):
    """Return bytes only for simple, bounded streams."""
    if end < start or end - start > limit:
        return None
    body = pdf[start:end]
    if b"/Filter" in header:
        if not re.search(rb"/Filter\s*/FlateDecode\b", header):
            return None
        decoder = zlib.decompressobj()
        try:
            body = decoder.decompress(body, limit)
        except zlib.error:
            return None
        if not decoder.eof:
            return None
    return body


def stream_signal(pdf, start, end, header):
    # A text operator is not proof of extractable text.
    body = pdf_stream(pdf, start, end, header, 8 * 1024 * 1024)
    if body is None:
        return "pdf_text_unverified"
    if re.search(rb"\bBT\b", body) and re.search(rb"\bT[jJ]\b|['\"]", body):
        return "text_operators"
    return "scan_or_blank"


def xmp_fields(pdf, stream, result, entry, number):
    import xml.etree.ElementTree as ET
    body = pdf_stream(pdf, *stream, 1024 * 1024)
    loc = "XMP object " + number
    if not body or b"<!DOCTYPE" in body.replace(b"\0", b"").upper():
        issue(result, entry, "metadata_unverified", loc)
        return
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError, LookupError):
        issue(result, entry, "metadata_unverified", loc)
        return
    for i, node in enumerate(root.iter()):
        field = node.tag.split("}")[-1]
        if field in {"title", "creator", "subject", "rights", "date", "description", "identifier",
                     "Keywords", "CreateDate", "ModifyDate", "doi"}:
            values = [s.strip() for s in node.itertext() if s.strip()]
            if values:
                groups = {"metadata"} | (roles(" ".join(values)) & RELATIONS)
                evidence(result, entry, f"{loc} element {i}", {field: values}, groups)


def inspect_pdf(file, result, entry):
    # Object numbers identify evidence, not page ordinals. Never decode encrypted payloads.
    pages, streams = [], {}
    entry["pdf_pages"] = pages
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as pdf:
        if b"%PDF-" not in pdf[:1024] or b"%%EOF" not in pdf[-4096:]:
            issue(result, entry, "corrupt_pdf", "Missing header or EOF marker")
        if re.search(rb"/Encrypt\b", pdf):
            issue(result, entry, "encrypted_pdf")
            return
        infos = set(re.findall(rb"/Info\s+(\d+\s+\d+)\s+R\b", pdf))
        if len(infos) > 1:
            issue(result, entry, "metadata_unverified", "Multiple Info references; check active trailer")
        for obj in OBJECT.finditer(pdf):
            number = obj[1].decode("ascii")
            start = obj.end()
            end = pdf.find(b"endobj", start)
            if end < 0:
                issue(result, entry, "corrupt_pdf", "Missing endobj")
                break
            stream = pdf.find(b"stream", start, end)
            header_end = end if stream < 0 else stream
            if header_end - start > 1024 * 1024:
                issue(result, entry, "pdf_text_unverified", number)
                continue
            header = pdf[start:header_end]
            if obj[1] in infos:
                fields = {}
                for match in PDF_FIELD.finditer(header):
                    try:
                        fields[match[1].decode()] = pdf_value(match[2], match[3])
                    except ValueError:
                        issue(result, entry, "metadata_unverified", "Info object " + number)
                if fields:
                    groups = {"metadata"} | (roles(" ".join(fields.values())) & RELATIONS)
                    evidence(result, entry, "Info object " + number, fields, groups)
            if re.search(rb"/Type\s*/Page\b", header):
                content = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", header)
                refs = [ref.decode() for ref in REF.findall(content[1])] if content else []
                pages.append({"object": number, "contents": refs})
            if stream >= 0:
                offset = stream + 6
                offset += 2 if pdf[offset:offset+2] == b"\r\n" else 1
                streams[number] = (offset, pdf.find(b"endstream", offset, end), header)
                if re.search(rb"/Type\s*/Metadata\b", header) and re.search(rb"/Subtype\s*/XML\b", header):
                    xmp_fields(pdf, streams[number], result, entry, number)
        if not pages:
            issue(result, entry, "pdf_text_unverified", "No directly readable page objects")
        for page in pages:
            signals = {stream_signal(pdf, *streams[ref]) if ref in streams else "pdf_text_unverified"
                       for ref in page["contents"]}
            if "text_operators" in signals:
                page["signal"] = "text_operators"
            else:
                code = "pdf_text_unverified" if "pdf_text_unverified" in signals else "scan_or_blank"
                page["signal"] = code
                issue(result, entry, code, "Inspect pdf_pages; object IDs are not page numbers")


def inspect(file, result, entry):
    kind = entry["type"]
    header = file.read(1024)
    file.seek(0)
    if not header:
        issue(result, entry, "empty")
        return
    if kind == "pdf" or header.lstrip().startswith(b"%PDF-"):
        if kind != "pdf":
            issue(result, entry, "type_mismatch", "PDF signature")
        inspect_pdf(file, result, entry)
    elif kind in {"zip", "docx", "pptx", "xlsx", "odt", "ods", "odp"} or header.startswith(b"PK\x03\x04"):
        import xml.etree.ElementTree as ET
        if kind not in {"zip", "docx", "pptx", "xlsx", "odt", "ods", "odp"}:
            issue(result, entry, "type_mismatch", "ZIP signature")
        try:
            inspect_zip(file, result, entry)
        except (zipfile.BadZipFile, ET.ParseError, zlib.error, EOFError) as exc:
            issue(result, entry, "corrupt_archive", exc)
    elif kind in {"csv", "tsv", "json", "jsonl", "ndjson", "md", "txt", "bib", "ris", "yml", "yaml",
                  "html", "htm"}:
        codec = "utf-16" if header.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        entry["encoding_attempted"] = codec
        with io.TextIOWrapper(file, encoding=codec, newline="") as stream:
            try:
                read_records(stream, result, entry)
            except UnicodeError as exc:
                issue(result, entry, "undecodable", exc)
            except csv.Error as exc:
                issue(result, entry, "invalid_csv", exc)


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024


def snapshot(path, root, result):
    rel = path.relative_to(root).as_posix()
    entry = {"path": rel, "type": path.suffix.lower()[1:] or "unknown", "size": None,
             "mode": None, "access": "skipped", "sha256": None, "issues": []}
    try:
        info = path.lstat()
    except OSError as exc:
        result["files"].append(entry)
        entry["access"] = "denied" if isinstance(exc, PermissionError) else "unreadable"
        issue(result, entry, "unreadable", exc)
        return []
    entry.update(mode=f"{stat.S_IMODE(info.st_mode):04o}", mtime_ns=info.st_mtime_ns, size=info.st_size)
    link = is_link(info)
    directory = not link and stat.S_ISDIR(info.st_mode)
    result["directories" if directory else "files"].append(entry)
    if link:
        entry["type"] = "link"
        issue(result, entry, "symlink", "Link or reparse point not followed")
        return []
    if directory:
        entry["type"] = "directory"
    if not info.st_mode & 0o444 or (directory and os.name != "nt" and not info.st_mode & 0o111):
        entry["access"] = "denied"
        issue(result, entry, "no_read_bits", "Confirm access before reading")
        return []
    try:
        if directory:
            children = sorted(path.iterdir(), key=lambda p: p.name, reverse=True)
            entry.update(access="listed", child_count=len(children))
            return children
        if not stat.S_ISREG(info.st_mode):
            issue(result, entry, "non_regular")
            return []
        hashed = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                hashed.update(chunk)
            entry.update(access="read", sha256=hashed.hexdigest())
            file.seek(0)
            try:
                inspect(file, result, entry)
            except Exception as exc:
                # A single malformed container must not discard the census or its byte hash.
                issue(result, entry, "inspection_failed", f"{type(exc).__name__}: {exc}")
        after = path.lstat()
        if not os.path.samestat(info, after) or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            entry.update(access="changed", sha256=None)
            issue(result, entry, "changed", "Source changed during inventory; repeat on stable input")
    except OSError as exc:
        entry.update(access="denied" if isinstance(exc, PermissionError) else "unreadable", sha256=None)
        issue(result, entry, "unreadable", exc)
    return []


def inventory(root):
    result = {"case_id": None, "output_contract": None, "files": [], "directories": [],
              "issues": [], "metadata": [], "aliases": [], "version_notes": [], "permissions": []}
    stack = [root]
    while stack:
        stack.extend(snapshot(stack.pop(), root, result))
    # Never keep a candidate parsed from a source whose snapshot did not complete.
    unstable = {e["path"] for e in result["files"] if not e["sha256"]}
    if unstable:
        for key in HINTS:
            result[key] = [r for r in result[key] if r["source"] not in unstable]
        if "case.json" in unstable:
            result.update(case_id=None, output_contract=None)
    hashes, names = defaultdict(list), defaultdict(list)
    for entry in result["files"]:
        name = unicodedata.normalize("NFC", Path(entry["path"]).name).casefold()
        names[name].append(entry)
        if entry["sha256"]:
            hashes[entry["sha256"]].append(entry["path"])
    result["duplicate_groups"] = [{"sha256": key, "paths": paths}
                                  for key, paths in hashes.items() if len(paths) > 1]
    result["name_collisions"], result["unresolved_names"] = [], []
    for name, items in names.items():
        if len(items) < 2:
            continue
        known = {e["path"]: e["sha256"] for e in items if e["sha256"]}
        if len(set(known.values())) > 1:
            result["name_collisions"].append({"name": name, "paths": list(known), "sha256_by_path": known})
        if len(known) < len(items):
            result["unresolved_names"].append({"name": name, "paths": [e["path"] for e in items],
                                               "unknown": [e["path"] for e in items if not e["sha256"]]})
    # Only compare explicit inventory paths. Never open a path supplied by a document.
    seen = {e["path"] for e in result["files"] + result["directories"]}
    blocked = {d["path"] for d in result["directories"] if d["access"] != "listed"}
    blocked.update(unstable)
    for row in result["metadata"]:
        for key, value in row["fields"].items():
            if key.casefold() not in {"path", "file_path", "source_path", "路径", "文件路径"} or not isinstance(value, str):
                continue
            path = value.removeprefix("/input/").removeprefix("./")
            if (path in seen or "\\" in path or ":" in path or set(path.split("/")) & {"", ".", ".."}
                    or any(path.startswith(d + "/") for d in blocked)):
                continue
            seen.add(path)
            result["issues"].append(dict(path=path, code="missing", detail=row["source"] + " " + row["locator"]))
    for item in result["issues"]:
        code = item["code"]
        item["recovery"] = ("核清单路径并索取授权副本" if code == "missing" else
                            "申请授权可读导出" if code.startswith(("encrypted", "no_read", "unreadable")) else
                            "索取完整副本并重验" if code.startswith(("empty", "corrupt")) else "复核原件后重盘")
    return result


def summary(data):
    notes = data["version_notes"]
    return {
        "same_name_diff_hash": len(data["name_collisions"]),
        "diff_name_same_hash": sum(len({unicodedata.normalize("NFC", Path(p).name).casefold()
                                        for p in g["paths"]}) > 1 for g in data["duplicate_groups"]),
        "version_evidence": {"candidate_rows": len(notes), "explicit_fields": sum(
            any(r["fields"].get(k) for k in ("supersedes", "version_of", "替代")) for r in notes)},
        "exceptions": len({i["path"] for i in data["issues"]}),
        "rules": ["同名异内容分存，保留独立 ID、来源和完整 SHA-256，禁止覆盖",
                  "异名同内容可复用，保留全部来源路径和别名映射",
                  "仅据正文、元数据或行政说明明示建立 supersedes/version_of，疑似同族不按 final/v2 或时间戳排序",
                  "损坏、加密、空件、无权、清单缺件逐件查 issues 和恢复条件，勿补造",
                  "固定目标，先验哈希，相同复用，恢复后读回实物重算 SHA-256"],
        **{k: len(v) for k, v in data.items() if k != "output_contract" and isinstance(v, list)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Separate working directory")
    args = parser.parse_args()
    for path in (args.input, args.out):
        try:
            if is_link(path.lstat()):
                parser.error("Do not use symlink roots")
        except FileNotFoundError:
            pass
    root, work = args.input.resolve(), args.out.resolve()
    if not root.is_dir() or work == root or root in work.parents or work in root.parents:
        parser.error("Use disjoint input and work directories")
    work.mkdir(parents=True, exist_ok=True)
    csv.field_size_limit(2**31 - 1)
    result = inventory(root)
    with tempfile.NamedTemporaryFile("w", dir=work, encoding="utf-8", errors="backslashreplace",
                                     delete=False) as temp:
        try:
            json.dump(result, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.close()
            os.replace(temp.name, work / "library_inventory.json")
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)
    print(json.dumps(summary(result), ensure_ascii=False))


if __name__ == "__main__":
    main()
