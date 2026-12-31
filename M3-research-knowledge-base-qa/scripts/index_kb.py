"""Read-only inventory and line index. Only the build command writes to the work directory."""
import argparse
import codecs
import csv
import difflib
import hashlib
import importlib
import io
import json
import os
import posixpath
import re
import stat
import sys
import tempfile
import unicodedata
import zipfile
from collections import Counter, defaultdict
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree as ET

from verify_delivery import contract_fields, reject_constant, version_rank
from workorders import SOURCE, checklist, classify_controls, key, unique


TEXT = set(("txt md markdown mdx rst log tex json jsonl ndjson csv tsv yaml yml htm html "
            "bib bibtex ris xml rdf org rtf conf ini toml srt vtt").split())
VERSION = re.compile(
    r"(?<![a-z])(?:v(?:er(?:sion)?)?[. _-]?\d+(?:\.\d+)*|rev(?:ision)?[. _-]?\d+|"
    r"final|draft|revised|preprint|published|accepted|latest|old|new)(?![a-z])|"
    r"第\s*\d+\s*版|版本[ _-]?\d+(?:\.\d+)*|初稿|草稿|定稿|最终版?|终稿|修订(?:版|稿)?|旧版|新版|存档版", re.I)
COPY = re.compile(r"(?<![a-z])(?:copy|backup|duplicate)\s*\d*|副本\s*\d*|备份|\(\d+\)$", re.I)
ADMIN = re.compile(r"version|revis|administrative|current|supersed|replac|canonical|preferred|"
                   r"alias|duplicate|版本|行政|管理|主版|别名|替代|取代|作废|沿用|采信|以.+为准|副本", re.I)
CONTROL = re.compile(
    r"^(?:case\.json|task\.md)$|(?:^|[._\s-])(?:tasks?|work[_ -]?orders?|questions?|queries|"
    r"query|searches|search[_ -]?(?:terms?|requests?|tasks?|list)|prompts?|instructions?|"
    r"output[_-]?contract)(?:[._\s\d-]|$)|^search\.\w+$|"
    r"工单|任务书|任务说明|问题清单|检索式|检索任务|问答任务|^(?:问题|检索|问答|任务)[._]", re.I)
FIELD = re.compile(
    r"""^\s*(?:[-*]\s*)?["']?(title|authors?|year|date|doi|id|doc_?id|source|url|journal|"""
    r"""tags?|aliases|alias|version|status|标题|作者|年份|来源|别名|版本)["']?\s*[:=：]\s*(.+?)\s*$""", re.I)
PATH_KEYS = set("path file filepath filename relativepath relpath sourcepath sourcefile originalpath "
                "originalfile fullpath localpath attachment targetpath canonicalpath documentpath "
                "canonicalfile sourcerelpath sourcefilename storedpath librarypath actualpath "
                "actualfile actualfilename realfile newfilename canonicalfilename currentfile "
                "targetfile targetfilename target relfile relativefilepath resolvedpath canonicalname "
                "canonical newname aliasof actualrelativepath libraryfile storedfilename "
                "文件 文件名 文件路径 相对路径 路径 原路径 新文件名 目标路径 实际路径".split()) | SOURCE
ALIAS_KEYS = set("alias aliases aliasname alternatenames formername originalname oldname "
                 "oldfile oldfilename originalfilename filenamealias filenamealiases aliasfilename "
                 "aliaspath aliasfile oldpath alternatefilename 别名 旧名 原名 旧文件名 文件别名".split())
VER_KEYS = set("version versions versionlabel versionid adminversion administrativeversion "
               "revision 版本 管理版本 行政版本".split())
ID_KEYS = set("id docid documentid recordid itemid fileid sourceid canonicalid targetid "
              "libraryid materialid refid itemkey citekey key canonicaldocid 编号 文献编号 文档编号 文件编号".split())
FAMILY_KEYS = set("family familyid documentfamily logicalid logicaldocumentid workid groupid 文献族".split())
META_KEYS = PATH_KEYS | ALIAS_KEYS | VER_KEYS | ID_KEYS | FAMILY_KEYS | set(
    "id docid documentid recordid itemid key title author authors date year doi url source tags "
    "journal collection status canonical preferred relation parentid supersedes replaces previousid previousfile note notes "
    "canonicalid aliasof duplicateof currentversion versionnote versionnotes logicalid "
    "logicaldocumentid documenttype publisher publicationyear sha256 "
    "编号 标题 作者 年份 来源 标签 状态 备注".split())


def fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def show_error(exc):
    return f"{type(exc).__name__}: {exc}"


def hints(path):
    result = []
    if CONTROL.search(Path(path).name) or re.search(
            r"(?:^|/)(?:questions|queries|searches|work[_-]?orders?|工单)/", path, re.I):
        result.append("control")
    if ADMIN.search(path) or re.search(r"changelog|readme|history|说明|沿革", path, re.I):
        result.append("administration?")
    if re.search(r"metadata|catalog|manifest|inventory|register|元数据|清单|目录", path, re.I):
        result.append("metadata?")
    if "control" in result:
        result.append("workorder?")
    return result


def role(path, tags):
    if "control" in tags:
        return "control"
    if re.search(r"(?<![a-z])versions?(?![a-z\d]|[. _-]\d)|administrative|changelog|supersed|revision[_ -]?(history|notes?)|"
                 r"版本(?![ _-]?\d)|行政|沿革|管理说明", Path(path).stem, re.I):
        return "administration"
    if "metadata?" in tags or re.search(r"alias|别名", path, re.I):
        return "metadata"
    return "material"


def add_line(f, text, page=None, **coords):
    f["lines"].append(dict(line=len(f["lines"]) + 1, page=page, text=text, **coords))


def problem(f, message, status="partial"):
    f["issues"].append(message)
    if f["status"] == "ok" or status != "partial":
        f["status"] = status


def identity(path, rel):
    stem = path.stem
    versions = unique(VERSION.findall(stem))
    family = key(COPY.sub("", VERSION.sub("", stem))).strip("()[]（）")
    tags = hints(rel)
    return dict(path=rel, type=path.suffix.lower().lstrip(".") or "unknown", role=role(rel, tags),
                size=None, mode=None, readable=None, sha256=None, status="ok", issues=[],
                role_hints=tags, version=" ".join(versions) or "unknown",
                version_hints=versions, family_key=family, aliases=unique([path.name, stem]),
                metadata={}, metadata_refs=[], note_lines=[], empty_pages=[], lines=[])


def pdf_extract(f, data):
    """Keep a page ledger. Fill gaps only when readers agree on the page count."""
    trials = []
    modern = False
    f["pdf_attempts"] = []
    for package in ("pymupdf", "fitz", "pypdf"):
        if package == "fitz" and modern:
            continue
        doc = None
        try:
            engine = importlib.import_module(package)
            modern = package == "pymupdf"
            if package == "pypdf":
                doc = engine.PdfReader(io.BytesIO(data), strict=False)
                encrypted = locked = bool(doc.is_encrypted)
            else:
                doc = engine.open(stream=data, filetype="pdf")
                encrypted = bool(doc.needs_pass or (doc.metadata or {}).get("encryption"))
                locked = encrypted or not (doc.permissions & engine.PDF_PERM_COPY)
            f["encrypted"] = encrypted
            if locked:
                f["parser"] = package
                f["pdf_attempts"].append(dict(parser=package, restricted=True))
                reason = "Encrypted PDF" if encrypted else "PDF copying restricted"
                problem(f, reason + "; request authorized text", "restricted")
                return
            pages = doc.pages if package == "pypdf" else doc
            count = len(pages)
            if count == 0:
                raise ValueError("PDF contains no pages")
            errors, texts, meta = {}, [], {}
            try:
                meta = {str(k).lstrip("/"): str(v) for k, v in (doc.metadata or {}).items() if v}
            except Exception as exc:
                errors["metadata"] = show_error(exc)
            if getattr(doc, "is_repaired", False) or b"%%EOF" not in data:
                errors["structure"] = "Repaired or incomplete PDF structure; verify against source"
            for i in range(count):
                try:
                    page = pages[i]
                    value = page.extract_text() if package == "pypdf" else page.get_text("text")
                    texts.append(value or "")
                except Exception as exc:
                    errors[i + 1] = show_error(exc)
                    texts.append(None)
            usable = sum(bool(t and t.strip()) for t in texts)
            f["pdf_attempts"].append(dict(parser=package, pages=count, with_text=usable, errors=errors))
            trials.append((usable, package, texts, meta, errors))
            if usable == count:
                break
        except Exception as exc:
            f["pdf_attempts"].append(dict(parser=package, error=show_error(exc)))
        finally:
            if doc is not None and hasattr(doc, "close"):
                try:
                    doc.close()
                except Exception as exc:
                    problem(f, "Closing PDF reader: " + show_error(exc))
    if not trials:
        missing = all("ModuleNotFoundError" in a.get("error", "") for a in f["pdf_attempts"])
        problem(f, "No PDF reader available" if missing else "PDF parsing failed; see pdf_attempts",
                "unsupported" if missing else "error")
        return
    _, package, texts, meta, errors = max(trials, key=lambda t: (t[0], len(t[2]), -len(t[4])))
    f.update(parser=package, page_count=len(texts), metadata=meta, failed_pages=[])
    readers = [package] * len(texts)
    for _, other, pages, _, defects in trials:
        if other == package:
            continue
        if len(pages) != len(texts):
            problem(f, "PDF readers disagree on page count; inspect pdf_attempts")
            continue
        if "structure" in defects and "structure" not in errors:
            problem(f, defects["structure"])
        for i, value in enumerate(pages):
            if value and value.strip() and not (texts[i] or "").strip():
                texts[i], readers[i] = value, other
                problem(f, f"PDF page {i + 1} recovered using {other}; check against original")
    for where, why in errors.items():
        problem(f, f"PDF {where}: {why}")
    for n, value in enumerate(texts, 1):
        if value is None:
            f["failed_pages"].append(n)
            continue
        if not value.strip():
            f["empty_pages"].append(n)
            continue
        for j, line in enumerate(value.splitlines(), 1):
            add_line(f, line, n, page_line=j, parser=readers[n - 1])
    if f["empty_pages"]:
        problem(f, "No extractable text on listed pages; blank or image-only, inspect before OCR")
    if not f["lines"]:
        f["status"] = "error" if len(f["failed_pages"]) == len(texts) else "no_text"


class VisibleHTML(HTMLParser):
    breaks = set("address article aside blockquote br div dl dt dd figcaption h1 h2 h3 h4 h5 h6 "
                 "hr li main p pre section table td th title tr ul ol".split())

    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, f):
        super().__init__(convert_charrefs=True)
        self.f = f
        self.hidden = []
        self.start = 1
        self.buffer = ""

    def flush(self):
        if self.buffer.strip():
            add_line(self.f, self.buffer, html_line=self.start)
        self.buffer = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.append(tag)
            return
        if tag not in self.void and (
                tag in ("script", "style", "template") or "hidden" in attrs or
                re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", attrs.get("style") or "", re.I)):
            self.hidden.append(tag)
            return
        if tag in self.breaks:
            self.flush()
        if tag == "meta":
            name = attrs.get("name") or attrs.get("property")
            if name and attrs.get("content"):
                self.f["metadata"].setdefault(name, []).append(attrs["content"])

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag in self.breaks:
            self.flush()

    def handle_data(self, data):
        if not self.hidden:
            for n, part in enumerate(data.split("\n")):
                if n:
                    self.flush()
                if not self.buffer:
                    self.start = self.getpos()[0] + n
                self.buffer += part


def xlsx_extract(f, book):
    def rich_text(element):
        return "".join(node.text or "" for node in element.iterfind(".//{*}t"))

    def xml(name):
        return ET.fromstring(book.read(name))

    shared = []
    if "xl/sharedStrings.xml" in book.namelist():
        try:
            shared = [rich_text(si) for si in xml("xl/sharedStrings.xml").findall("{*}si")]
        except Exception as exc:
            problem(f, "sharedStrings: " + show_error(exc))
    refs = {node.get("Id"): node.get("Target")
            for node in xml("xl/_rels/workbook.xml.rels")
            if node.get("TargetMode") != "External"}
    f["metadata"]["sheets"] = []
    for sheet in xml("xl/workbook.xml").iterfind(".//{*}sheet"):
        name = sheet.get("name")
        f["metadata"]["sheets"].append(dict(name=name, state=sheet.get("state", "visible")))
        try:
            ref = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
            target = posixpath.normpath(posixpath.join("xl", refs[ref])).lstrip("/")
            table = xml(target)
        except Exception as exc:
            problem(f, f"sheet {name}: {show_error(exc)}")
            continue
        for node in table.iterfind(".//{*}sheetData/{*}row/{*}c"):
            cell = node.get("r")
            try:
                kind = node.get("t")
                value = node.findtext("{*}v")
                formula = node.findtext("{*}f")
                if kind == "s":
                    value = shared[int(value)]
                elif kind == "inlineStr":
                    value = rich_text(node)
                if formula is not None:
                    add_line(f, "=" + formula, sheet=name, cell=cell, kind="formula")
                if value is not None:
                    add_line(f, value, sheet=name, cell=cell, kind="cached" if formula is not None else "value")
            except Exception as exc:
                problem(f, f"{name}!{cell}: {show_error(exc)}")


def word_paragraphs(f, part, root):
    """Keep run order, including nested text boxes, without re-reading table text."""
    from itertools import groupby

    paragraph = table = 0
    symbols = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "‑", "softHyphen": "\u00ad"}

    def pieces(node, position, number=0):
        nonlocal paragraph, table
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in ("del", "moveFrom", "pPr", "rPr"):
            return
        if tag == "AlternateContent":
            # Choice and Fallback usually encode the same drawing twice.
            if len(node):
                yield from pieces(node[0], position, number)
            return
        if tag == "tbl":
            table += 1
            position = dict(table=table, row=0)
        elif tag == "tr":
            position.update(row=position.get("row", 0) + 1, column=0)
        elif tag == "tc":
            position["column"] = position.get("column", 0) + 1
        elif tag == "p":
            paragraph += 1
            number = paragraph
        elif number and (tag == "t" or tag in symbols):
            yield number, position.copy(), symbols.get(tag, node.text or "")
        for child in node:
            yield from pieces(child, position, number)

    for number, group in groupby(pieces(root, {}), key=lambda item: item[0]):
        runs = []
        for _, position, text in group:
            runs.append(text)
        for line in "".join(runs).splitlines():
            if line.strip():
                add_line(f, line, part=part, paragraph=number, **position)


def docx_extract(f, book):
    """Read internal text parts only. Do not render, resolve URLs or execute fields."""
    parts = ["word/document.xml"]
    parts.extend(sorted(name for name in book.namelist() if re.fullmatch(
        r"word/(?:(?:header|footer)[^/]*|footnotes|endnotes|comments)\.xml", name)))
    if "docProps/core.xml" in book.namelist():
        parts.append("docProps/core.xml")
    for part in parts:
        try:
            root = ET.fromstring(book.read(part))
            if part == "docProps/core.xml":
                f["metadata"].update({item.tag.rsplit("}", 1)[-1]: item.text
                                      for item in root if item.text})
            else:
                word_paragraphs(f, part, root)
        except Exception as exc:
            problem(f, f"{part}: {show_error(exc)}")
    if f["issues"] and not f["lines"]:
        f["status"] = "error"


def office_extract(f, data):
    if data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        f["encrypted"] = "EncryptedPackage".encode("utf-16le") in data
        if f["encrypted"]:
            problem(f, "Encrypted Office package; request authorized copy", "restricted")
        else:
            problem(f, "Legacy compound file; request OOXML export", "unsupported")
        return
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        f["encrypted"] = any(info.flag_bits & 1 for info in book.infolist())
        if f["encrypted"]:
            problem(f, "Encrypted ZIP member; request authorized copy", "restricted")
        elif f["type"] == "docx":
            docx_extract(f, book)
        else:
            xlsx_extract(f, book)


def decode(data):
    if data.startswith((codecs.BOM_UTF32_BE, codecs.BOM_UTF32_LE)):
        return data.decode("utf-32"), "utf-32"
    if data.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
        return data.decode("utf-16"), "utf-16"
    if b"\0" in data:
        raise ValueError("NUL bytes: binary content or unknown encoding")
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("gb18030"), "gb18030?"


def record(records, f, locator, row):
    fields = {k: v for k, v in row.items() if k and (key(k) in META_KEYS or
              f["role"] == "metadata" and not isinstance(v, (list, dict)))}
    if fields:
        records.append(dict(source=f["path"], locator=locator, fields=fields))


def json_records(records, f, obj, ptr=""):
    if isinstance(obj, dict):
        record(records, f, ptr or "/", obj)
        # Some alias exports are maps in either direction, without column labels.
        mapping = (not ptr and re.search("alias|别名", f["path"], re.I) or
                   key(ptr.rsplit("/", 1)[-1]) in ALIAS_KEYS | {"aliasmap", "filealiases"})
        for k, v in obj.items():
            if f["role"] == "control" and key(k) in {
                    "outputcontract", "questions", "queries", "searches", "examples", "answers"}:
                continue
            child = ptr + "/" + k.replace("~", "~0").replace("/", "~1")
            if mapping and key(k) not in META_KEYS and isinstance(v, (str, list)) and (
                    isinstance(v, str) or all(isinstance(i, str) for i in v)):
                records.append(dict(source=f["path"], locator=child, fields={"alias": v}, map_key=k))
            elif isinstance(v, (dict, list)):
                json_records(records, f, v, child)
    elif isinstance(obj, list):
        for n, item in enumerate(obj):
            json_records(records, f, item, ptr + "/" + str(n))


def column_name(number):
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def delimited_records(records, f, value):
    csv.field_size_limit(min(sys.maxsize, 2147483647))
    reader = csv.reader(io.StringIO(value, newline=""),
                        delimiter="\t" if f["type"] == "tsv" else ",", strict=True)
    header = None
    start = 1
    for n, row in enumerate(reader, 1):
        # Keep physical lines intact, even inside a quoted field spanning several lines.
        cells = [dict(cell=column_name(i) + str(n), text=v) for i, v in enumerate(row, 1)]
        for line in f["lines"][start - 1:reader.line_num]:
            line["row"] = n
            if line["line"] == start:
                line["cells"] = cells
            else:
                line["row_start"] = start
        if header is None:
            header = row
            f["metadata"]["columns"] = header
        elif row:
            if len(row) != len(header):
                problem(f, f"L{start}: row width differs from header")
            padded = row + [None] * max(0, len(header) - len(row))
            record(records, f, f"L{start}-{reader.line_num}", dict(zip(header, padded)))
        start = reader.line_num + 1


def simple_records(records, f):
    """Recognize simple row-oriented lists and pipe tables. Raw lines remain authoritative."""
    fields, start, columns = {}, 1, []
    alias_map = re.search("alias|别名", f["path"], re.I)
    for row in f["lines"]:
        n, text = row["line"], row["text"].strip()
        if text.count("|") >= 2:
            parts = [part.strip(" \x60") for part in text.strip("|").split("|")]
            if any(key(part) in PATH_KEYS | ID_KEYS | ALIAS_KEYS for part in parts):
                columns = parts
            elif columns and len(columns) == len(parts) and not re.fullmatch("[: -]+", parts[0]):
                record(records, f, f"L{n}", dict(zip(columns, parts)))
                continue
        if f["type"] not in ("yaml", "yml") and not alias_map:
            continue
        match = re.fullmatch(r"(-\s+)?([^:#=]+?)\s*(?::|=|→)\s*(.+)", text)
        if not match:
            continue
        new, name, val = match.groups()
        name = name.strip(" '\"")
        val = val.strip(" '\"")
        if val.startswith("[") and val.endswith("]"):
            val = [v.strip(" '\"") for v in val[1:-1].split(",")]
        if key(name) not in META_KEYS:
            if alias_map:
                records.append(dict(source=f["path"], locator=f"L{n}", fields={"alias": val}, map_key=name))
            continue
        if new or name in fields:
            record(records, f, f"L{start}-{n-1}", fields)
            fields = {}
        if not fields:
            start = n
        fields[name] = val
    if fields:
        record(records, f, f"L{start}-{len(f['lines'])}", fields)


def text_extract(f, data, records):
    value, encoding = decode(data)
    typ = f["type"]
    f["encoding"] = encoding
    if encoding.endswith("?"):
        problem(f, "Assumed GB18030; verify encoding against original")
    if typ in ("htm", "html"):
        parser = VisibleHTML(f)
        parser.feed(value)
        parser.close()
        parser.flush()
        return
    for raw in io.StringIO(value, newline=None):
        line = raw.removesuffix("\n")
        add_line(f, line)
        match = FIELD.match(line)
        if match:
            k, v = match.groups()
            f["metadata"].setdefault(k.lower(), []).append(v.strip(" ,\"'{}"))
        if typ in ("md", "markdown") and line.startswith("# "):
            f["metadata"].setdefault("heading", line[2:])
    if typ in ("md", "markdown", "txt", "yaml", "yml") and f["role"] == "material":
        f["aliases"] = unique(f["aliases"] + list(values(f["metadata"], ALIAS_KEYS)))
        f["version_hints"] = unique(f["version_hints"] + list(values(f["metadata"], VER_KEYS)))
    try:
        if typ == "json":
            json_records(records, f, json.loads(value, parse_constant=reject_constant, parse_float=str))
        elif typ in ("jsonl", "ndjson"):
            for row in f["lines"]:
                if row["text"].strip():
                    try:
                        item = json.loads(row["text"], parse_constant=reject_constant, parse_float=str)
                        json_records(records, f, item, f"L{row['line']}")
                    except ValueError as exc:
                        problem(f, f"L{row['line']}: {show_error(exc)}")
        elif typ in ("csv", "tsv"):
            delimited_records(records, f, value)
        elif typ in ("yaml", "yml", "md", "markdown", "txt"):
            simple_records(records, f)
    except (csv.Error, ValueError, RecursionError) as exc:
        problem(f, "Structured parse failed; raw lines preserved. " + show_error(exc))


def extract(path, f, records):
    digest = hashlib.sha256()
    typ = f["type"]
    material = typ in TEXT or typ in ("pdf", "docx", "xlsx", "unknown")
    if material:
        data = path.read_bytes()
        digest.update(data)
    else:
        with path.open("rb") as stream:
            for part in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(part)
    f.update(sha256=digest.hexdigest(), readable=True)
    if not f["size"]:
        problem(f, "Zero bytes", "empty")
    elif typ == "pdf":
        pdf_extract(f, data)
    elif typ in ("docx", "xlsx"):
        office_extract(f, data)
    elif material:
        text_extract(f, data, records)
    else:
        problem(f, "Format not indexed; hash retained", "unsupported")
    if f["status"] == "ok" and not any(r["text"].strip() for r in f["lines"]):
        problem(f, "No indexable text", "no_text")
    f["note_lines"] = [r["line"] for r in f["lines"] if ADMIN.search(r["text"])]
    if f["note_lines"] and "administration?" not in f["role_hints"] and "control" not in f["role_hints"]:
        f["role_hints"].append("contains_relation_terms?")


def scan(root, db):
    """List even empty directories and inaccessible entries. Never follow library links."""
    todo = [root]
    while todo:
        path = todo.pop()
        rel = path.relative_to(root).as_posix()
        is_dir = path == root
        entry = identity(path, rel)
        try:
            info = path.lstat()
            entry.update(size=info.st_size, mode=stat.filemode(info.st_mode))
            link = stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 1024)
            is_dir = is_dir or stat.S_ISDIR(info.st_mode)
            if link or not (is_dir or stat.S_ISREG(info.st_mode)):
                problem(entry, "Link/reparse point or special entry; not followed", "skipped")
            elif not info.st_mode & 0o444 or not os.access(path, os.R_OK):
                raise PermissionError("no read access")
            elif is_dir:
                if not stat.S_ISDIR(info.st_mode):
                    raise NotADirectoryError(str(path))
                if os.name != "nt" and (not info.st_mode & 0o111 or not os.access(path, os.X_OK)):
                    raise PermissionError("directory traversal not allowed")
                entry["readable"] = True
                children = []
                try:
                    for child in path.iterdir():
                        if child.name.casefold() == "output" and path.name.casefold() == "app":
                            db["issues"].append("Skipped reserved delivery tree")
                            continue
                        children.append(child)
                finally:
                    todo.extend(sorted(children, reverse=True, key=lambda p: p.name))
                    entry["entries"] = len(children)
            else:
                extract(path, entry, db["metadata_records"])
        except PermissionError as exc:
            entry["readable"] = False
            problem(entry, show_error(exc), "restricted")
        except Exception as exc:
            if entry["sha256"] is None:
                entry["readable"] = False
                problem(entry, show_error(exc), "unreadable")
            else:
                problem(entry, show_error(exc), "partial" if entry["lines"] else "error")
        if is_dir:
            db["directories"].append({k: entry[k] for k in (
                "path", "mode", "readable", "status", "issues", "entries") if k in entry})
        else:
            db["files"].append(entry)


def values(fields, keys):
    for k, v in fields.items():
        if key(k) in keys:
            for item in v if isinstance(v, list) else [v]:
                if isinstance(item, (str, int)) and str(item).strip():
                    yield str(item).strip()


def relative(raw):
    return raw.replace("\\", "/").removeprefix("/input/").removeprefix("./")


def link_records(db, paths, names, families):
    """Join on explicit paths first, then stable IDs. Keep ambiguous matches unassigned."""
    ids = defaultdict(set)
    for f in paths.values():
        f["ids"] = []
        if f["role"] == "material":
            f["ids"] = unique(values(f["metadata"], ID_KEYS))
            for ident in f["ids"]:
                ids[ident].add(f["path"])

    def lookup(raw):
        rel = relative(raw)
        if rel in paths:
            return {rel}
        return set(names.get(rel, ())) if "/" not in rel else set()

    def resolve(strings):
        return {p for s in strings for p in lookup(s) | ids.get(s, set())}

    active, controls = [], []
    for rec in db["metadata_records"]:
        # Question rows can contain expected files and aliases. They are never registry entries.
        if paths[rec["source"]]["role"] == "control" and not (
                rec["source"] == "case.json" and any(key(k) in
                {"aliases", "filealiases", "filenamealiases", "aliasmap", "metadata", "inventory", "documents"}
                for k in rec["locator"].split("/"))):
            rec["candidates"] = []
            controls.append(rec)
            continue
        active.append(rec)
        fields = rec["fields"]
        found = {p for v in values(fields, PATH_KEYS) for p in lookup(v)}
        rec["candidates"] = sorted(found)
        if len(found) == 1:
            for ident in values(fields, ID_KEYS):
                ids[ident].update(found)

    db["metadata_records"], db["control_records"] = active, controls
    for rec in active:
        fields = rec["fields"]
        identifiers = list(values(fields, ID_KEYS))
        found = set(rec["candidates"]) or resolve(identifiers)
        if not found and re.search("alias|别名", rec["source"], re.I):
            found = resolve(values(fields, PATH_KEYS))
        aliases = [s.strip() for v in values(fields, ALIAS_KEYS) for s in re.split(r"[|;；]", v)]
        if "map_key" in rec:
            left = rec["map_key"]
            a, b = resolve([left]), resolve(aliases)
            found = a | b
            if b and not a:
                aliases = [left]
        rec["candidates"] = sorted(found)
        if len(found) != 1:
            if aliases or len(found) > 1:
                db["issues"].append(f"Check mapping {rec['source']} {rec['locator']}: {sorted(found)}")
            continue
        name = next(iter(found))
        f = paths[name]
        f["metadata_refs"].append(dict(source=rec["source"], locator=rec["locator"]))
        f["ids"] = unique(f["ids"] + identifiers)
        f["aliases"] = unique(f["aliases"] + aliases)
        f["version_hints"] = unique(f["version_hints"] + list(values(fields, VER_KEYS)))
        for family in values(fields, FAMILY_KEYS):
            families["id:" + family].append(name)
        earlier = resolve(values(fields, {"supersedes", "replaces", "previousid", "previousfile"}))
        if len(earlier) == 1 and name not in earlier:
            old = paths[next(iter(earlier))]
            old["successors"] = unique(old.get("successors", []) + [name])


def relationships(db, paths, hashes, families):
    aliases, neighbors = defaultdict(list), defaultdict(set)
    for name, f in paths.items():
        if f["role"] != "control":
            for alias in unique([name, *f["aliases"], *f["ids"]]):
                aliases[alias].append(name)
        f["same_hash_paths"] = [p for p in hashes.get(f["sha256"], []) if p != name]
        if f["version"] == "unknown" and f["version_hints"]:
            f["version"] = " ".join(f["version_hints"])
    db["alias_map"] = dict(aliases)
    db["family_candidates"] = [dict(key=k, paths=unique(group)) for k, group in families.items()
                               if len(set(group)) > 1]
    for group in [*db["family_candidates"], *db["duplicate_groups"]]:
        for p in group["paths"]:
            neighbors[p].update(group["paths"])
    for name, f in paths.items():
        for successor in f.get("successors", []):
            neighbors[name].add(successor)
            neighbors[successor].add(name)
    db["administrative_notes"] = []
    for f in paths.values():
        if f["role"] == "control":
            continue
        for row in f["lines"]:
            if f["role"] != "administration" and not ADMIN.search(row["text"]):
                continue
            if not row["text"].strip():
                continue
            body = fold(row["text"])
            mentioned = sorted({p for a, targets in aliases.items()
                                if len(a) >= 2 and fold(a) in body and
                                re.search(r"(?<![a-z0-9])" + re.escape(fold(a)) + r"(?![a-z0-9])", body)
                                for p in targets if p != f["path"]})
            if f["role"] != "administration" and not mentioned:
                continue
            db["administrative_notes"].append(dict(file=f["path"], paths=mentioned, **row))
            # A management line naming several files suggests a comparison, never precedence.
            if f["role"] == "administration" and (VERSION.search(row["text"]) or
                    re.search(r"supersed|replac|替代|取代|为准", row["text"], re.I)):
                for p in mentioned:
                    neighbors[p].update(mentioned)
    for name, f in paths.items():
        f["related_paths"] = sorted(neighbors[name] - {name})


def relate(db):
    classify_controls(db["files"])
    db["excluded_controls"] = [f["path"] for f in db["files"] if f["role"] == "control"]
    paths = {f["path"]: f for f in db["files"]}
    names, hashes, families = defaultdict(list), defaultdict(list), defaultdict(list)
    for name, f in paths.items():
        names[Path(name).name].append(name)
        if f["sha256"]:
            hashes[f["sha256"]].append(name)
        if f["family_key"] and f["role"] == "material":
            families[f["family_key"]].append(name)
    db["duplicate_groups"] = [dict(sha256=h, paths=group) for h, group in hashes.items() if len(group) > 1]
    link_records(db, paths, names, families)
    relationships(db, paths, hashes, families)
    case_file = paths.get("case.json")
    if not case_file:
        db["issues"].append("case.json not found")
    else:
        try:
            case = json.loads("\n".join(row["text"] for row in case_file["lines"]),
                              parse_constant=reject_constant)
            if not isinstance(case, dict):
                raise ValueError("case.json must contain an object")
            db["case_id"] = case.get("case_id")
            db["output_contract"] = case.get("output_contract")
            db["contract_fields"] = contract_fields(db["output_contract"])
            if db["case_id"] is None or not db["contract_fields"]:
                db["issues"].append("Inspect case_id and output_contract in the original case")
        except (ValueError, RecursionError) as exc:
            db["issues"].append(show_error(exc))
    if not db["files"]:
        db["issues"].append("No files found; check root, permissions and mount")


def in_output(path):
    # Protect the production path as well as app/output in a locally remapped sandbox.
    for candidate in (path.absolute(), path.resolve()):
        if any(p.name.casefold() == "output" and p.parent.name.casefold() == "app"
               for p in (candidate, *candidate.parents)):
            return True
    return False


def build(root, work):
    root = root.absolute()
    if in_output(root) or in_output(work):
        raise ValueError("input and work must stay outside delivery")
    work = work.resolve()
    if any(work.is_relative_to(p.resolve()) for p in (root, Path("/input"), Path("/app/output"))):
        raise ValueError("choose a separate work directory")
    db = dict(case_id=None, contract_fields=[], output_contract=None, directories=[], files=[],
              metadata_records=[], issues=[])
    scan(root, db)
    relate(db)
    work.mkdir(parents=True, exist_ok=True)
    brief = make_brief(db)
    with tempfile.TemporaryDirectory(dir=work) as staging:
        documents = {"kb_index.json": db, "kb_brief.json": brief}
        for name, obj in documents.items():
            with (Path(staging) / name).open("w", encoding="utf-8", errors="backslashreplace") as stream:
                json.dump(obj, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        for name in documents:
            (Path(staging) / name).replace(work / name)
    return compact_report(brief, work)


def line_range(value):
    match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", value)
    if match and int(match[1]) <= int(match[2] or match[1]):
        return int(match[1]), int(match[2] or match[1])
    raise argparse.ArgumentTypeError("use a one-based range such as 1-80")


def short_quote(text, span):
    """Slice original text, never the case-folded search string."""
    first, last = span
    start = max(0, first - 48)
    return text[start:min(start + 192, max(start + 128, last + 24))]


def hit(f, row, span=(0, 0), match="text"):
    if "row_start" in row:
        row = {**row, "cells": f["lines"][row["row_start"] - 1]["cells"]}
    return dict(file=f["path"], version=f["version"], sha256=f["sha256"], role=f["role"],
                quote=short_quote(row["text"], span), match=match, **row)


def expand(db, matches):
    direct = {p for a, paths in db["alias_map"].items() if matches(a) for p in paths}
    related = {p for f in db["files"] if f["path"] in direct for p in f["related_paths"]}
    return direct, related - direct


def literal_span(text, terms):
    plain = fold(text)
    for term in terms:
        pos = plain.find(term)
        if pos < 0:
            continue
        if len(plain) == len(text):
            return pos, pos + len(term)
        # Ligatures and full forms can change length. Map back to original offsets.
        def offset(end):
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi) // 2
                if len(fold(text[:mid])) >= end:
                    hi = mid
                else:
                    lo = mid + 1
            return lo
        return max(0, offset(pos + 1) - 1), offset(pos + len(term))


def locate_cells(item, span):
    """Refine a CSV/TSV match only when the excerpt is literal in both cell and physical line."""
    raw = item["text"]
    word = raw[slice(*span)]
    if not word:
        return
    matches = [c for c in item["cells"] if word in c["text"]]
    item["matched_cells"] = [c["cell"] for c in matches]
    if len(matches) == 1:
        cell = matches[0]
        for part in cell["text"].splitlines():
            if word in part and part in raw:
                start = part.index(word)
                item["cell"] = cell["cell"]
                item["quote"] = short_quote(part, (start, start + len(word)))
                break


def query(db, args, term):
    selected = relative(args.show) if args.show else None
    if not selected and (not isinstance(term, str) or not term.strip()):
        raise ValueError("need a nonempty query")
    pattern = re.compile(term, re.I) if args.regex else None
    needle = fold(term or "")
    direct, related, aliases = set(), set(), []
    if args.expand_aliases:
        direct, related = expand(db, pattern.fullmatch if pattern else lambda a: fold(a) == needle)
        targets = direct | related
        aliases = unique(a for a, paths in db["alias_map"].items()
                         if len(a) > 1 and targets.intersection(paths) and fold(a) != needle)
    terms = unique(fold(a) for a in aliases)
    eligible = None
    if args.alias:
        selected_alias, relatives = expand(db, lambda a: fold(args.alias) in fold(a))
        eligible = selected_alias | (relatives if args.expand_aliases else set())
    version = None
    if args.version:
        suffix = r"(?!\d|\.\d)" if args.version[-1:].isdigit() else ""
        version = re.compile(re.escape(fold(args.version)) + suffix)
    hits, scope, excluded = [], [], []
    total = text_hits = material_hits = file_count = 0
    distinct_hashes, material_hashes = set(), set()
    for f in db["files"]:
        name = f["path"]
        if selected and selected != name:
            continue
        if f["role"] == "control" and not selected and not args.include_control:
            excluded.append(name)
            continue
        if args.file and fold(args.file) not in fold(name):
            continue
        if eligible is not None and name not in eligible:
            continue
        if version and not any(version.search(fold(v)) for v in [f["version"], *f["version_hints"]]):
            continue
        before = total
        first = None
        for row in f["lines"]:
            if args.page and args.page != row["page"]:
                continue
            if args.lines and not args.lines[0] <= row["line"] <= args.lines[1]:
                continue
            text = row["text"]
            if first is None and text.strip():
                first = row
            if selected:
                span = (0, 0)
            elif pattern:
                found = pattern.search(text)
                span = found.span() if found else None
            else:
                span = literal_span(text, [needle])
            kind = "show" if selected else "text"
            if span is None and terms:
                span = literal_span(text, terms)
                kind = "expanded_text"
            if span is None:
                continue
            total += 1
            text_hits += 1
            if f["role"] == "material":
                material_hits += 1
                material_hashes.add(f["sha256"])
            if total > args.offset and (args.limit is None or len(hits) < args.limit):
                item = hit(f, row, span, kind)
                if not selected and "cells" in item:
                    locate_cells(item, span)
                hits.append(item)
        if total == before and first is not None and (name in direct or name in related):
            # A name can resolve a document whose body never mentions that name.
            total += 1
            if total > args.offset and (args.limit is None or len(hits) < args.limit):
                hits.append(hit(f, first, match="alias_path" if name in direct else "related_path"))
        scope.append(dict(path=name, role=f["role"], status=f["status"], empty_pages=f["empty_pages"],
                          failed_pages=f.get("failed_pages", []), matches=total - before))
        if total > before:
            file_count += 1
            distinct_hashes.add(f["sha256"])
    diagnostics = []
    if not total:
        diagnostics.append("zero_hits: 零命中。核对范围、别名、单位、同义词和跨行断词，回看原件。")
    elif not selected and len(material_hashes) < 2:
        diagnostics.append("low_recall: 低召回。检查其他版本、反例与资料正文，勿以管理记录代证。")
    if total > text_hits:
        diagnostics.append("path_only: alias_path/related_path 仅展示首个非空行供导航，不能当作词命中。")
    if not scope:
        diagnostics.append("empty_scope: 范围内没有文件，请核对筛选条件。")
    if any(s["status"] != "ok" for s in scope) or any(d["status"] != "ok" for d in db["directories"]):
        diagnostics.append("incomplete_scope: 存在受限或抽取异常项，核对其相关性后再判断缺证。")
    return dict(query=term, regex=args.regex, total=total, text_hits=text_hits, material_hits=material_hits,
                matched_files=file_count, distinct_hashes=len(distinct_hashes), material_hashes=len(material_hashes),
                excluded_controls=excluded,
                alias_paths=sorted(direct), related_paths=sorted(related), expanded_terms=aliases,
                diagnostics=diagnostics, offset=args.offset, returned=len(hits), scope=scope, hits=hits)


FOCUS = {
    "number": re.compile(r"\d|[%±℃°]"),
    "condition": re.compile(r"条件|样本|剂量|温度|湿度|压力|浓度|时间|组别|仅当|如果|环境|范围|批次|"
                            r"\b(if|when|under|at|only|unless|dose|temperature|samples?|batch)\b", re.I),
    "conclusion": re.compile(r"结论|结果|支持|否定|不|无|未|显著|降低|提高|增加|有效|通过|失败|"
                             r"\b(conclu\w*|results?|no|not|never|significant\w*|fail\w*|pass\w*|"
                             r"decreas\w*|increas\w*|effective|ineffective|reject\w*|support\w*)\b", re.I)
}


def diff(db, args):
    paths = {f["path"]: f for f in db["files"]}
    wanted = [relative(name) for name in args.diff]
    docs = [paths.get(p) for p in wanted]
    result = dict(paths=wanted, sources=[], changes=[], diagnostics=[], total=0, offset=args.offset)
    for name, doc in zip(wanted, docs):
        if not doc:
            result["diagnostics"].append(f"unknown file: {name}")
            continue
        result["sources"].append({k: doc[k] for k in ("path", "role", "version", "sha256", "status", "issues")})
        if doc["status"] != "ok":
            result["diagnostics"].append(f"{name}: {doc['status']}, verify coverage before use")
    if all(doc and doc["lines"] for doc in docs):
        left, right = docs
        a, b = left["lines"], right["lines"]
        matcher = difflib.SequenceMatcher(None, [r["text"] for r in a], [r["text"] for r in b])
        for kind, i, j, k, m in matcher.get_opcodes():
            if kind == "equal":
                continue
            result["total"] += 1
            if result["total"] <= args.offset or (args.limit is not None and len(result["changes"]) >= args.limit):
                continue
            focus = set()
            change = {"kind": kind, "before": [], "after": []}
            for side, doc, rows in (("before", left, a[i:j]), ("after", right, b[k:m])):
                for offset, row in enumerate(rows):
                    marks = [key for key, rx in FOCUS.items() if rx.search(row["text"])]
                    focus.update(marks)
                    # For a long, replaced line put the quote at the first differing character.
                    pos = 0
                    if offset < min(j - i, m - k):
                        pair = (a[i + offset]["text"], b[k + offset]["text"])
                        pos = len(os.path.commonprefix(pair))
                    change[side].append(dict(hit(doc, row, (pos, pos), "diff"), focus=marks))
            change["focus"] = sorted(focus)
            result["changes"].append(change)
        if not result["total"]:
            result["diagnostics"].append("No extracted line differences. Check source hashes and layout separately.")
    else:
        result["diagnostics"].append("Cannot compare without two readable texts.")
    result["returned"] = len(result["changes"])
    return result


def metadata_summary(db, required):
    """Preserve provenance. Conflicting values are review candidates, never automatic edits."""
    records, embedded, missing, conflicts, unregistered = [], [], [], [], []
    fields, observed, index = set(), defaultdict(set), defaultdict(lambda: defaultdict(list))
    by_id = defaultdict(list)
    docs = {f["path"]: f for f in db["files"]}
    synonyms = {"标题": "title", "作者": "author", "authors": "author", "年份": "year",
                "publicationyear": "year", **{k: "version" for k in VER_KEYS}}

    def collect(path, field, value, ref):
        field = key(field)
        observed[path].add(field)
        field = synonyms.get(field, field)
        if field in ("title", "year", "doi", "author", "version", "sha256") and isinstance(value, (str, int)):
            index[path, field][str(value).strip()].append(ref)

    for rec in db["metadata_records"]:
        ref = dict(source=rec["source"], locator=rec["locator"])
        records.append(dict(**ref, fields=list(rec["fields"]), candidates=rec["candidates"]))
        for name, value in rec["fields"].items():
            fields.add(name)
            if value is None or isinstance(value, str) and not value.strip():
                missing.append(dict(**ref, field=name, reason="blank"))
            elif len(rec["candidates"]) == 1:
                collect(rec["candidates"][0], name, value, ref)
        if len(rec["candidates"]) > 1:
            conflicts.append(dict(**ref, candidates=rec["candidates"], reason="ambiguous link"))
    for p, f in docs.items():
        if f["role"] == "control":
            continue
        if f["metadata"]:
            fields.update(f["metadata"])
            embedded.append(dict(source=p, locator="files[].metadata", fields=list(f["metadata"])))
        if f["role"] != "material":
            continue
        for ident in f["ids"]:
            by_id[ident].append(p)
        if not f["metadata_refs"] and not any(key(k) in META_KEYS for k in f["metadata"]):
            unregistered.append(p)
        if f["sha256"]:
            collect(p, "sha256", f["sha256"], dict(source=p, locator="bytes"))
        for label in VERSION.findall(Path(p).stem):
            collect(p, "version", label, dict(source=p, locator="filename"))
        for name, value in f["metadata"].items():
            for item in value if isinstance(value, list) else [value]:
                if item is not None and item != "":
                    collect(p, name, item, dict(source=p, locator="metadata." + name))
        for name in required:
            if key(name) not in observed[p]:
                missing.append(dict(source=p, field=name, reason="required field not located"))
    for (path, field), vals in index.items():
        if len({fold(v) for v in vals}) > 1:
            conflicts.append(dict(path=path, field=field, values=dict(vals)))
    for ident, paths in by_id.items():
        if len({docs[p]["sha256"] for p in paths if docs[p]["sha256"]}) > 1:
            conflicts.append(dict(field="id", value=ident, paths=paths, reason="shared ID, different bytes"))
    return dict(fields=sorted(fields), records=records, embedded=embedded,
                missing_fields=missing, conflicts=conflicts, without_linked_or_embedded_fields=unregistered)


def preview_pair(left, right):
    """Show both sides of salient changes. Bound edit alignment and the preview, not full --diff."""
    a, b = left["lines"], right["lines"]
    out = dict(paths=[left["path"], right["path"]], versions=[left["version"], right["version"]],
               status=[left["status"], right["status"]], changes=[], diagnostics=[])
    if not a or not b:
        out["diagnostics"].append("Cannot compare without two readable texts")
        return out
    if len(a) * len(b) <= 4_000_000:
        blocks = difflib.SequenceMatcher(None, [r["text"] for r in a], [r["text"] for r in b]).get_opcodes()
    else:
        blocks = [("replace", 0, len(a), 0, len(b))]
        out["diagnostics"].append("Large pair: approximate line alignment, use --diff")
    picked, priority = [], set()
    count = 0
    for kind, i, j, k, m in blocks:
        if kind == "equal":
            continue
        for n in range(max(j - i, m - k)):
            before = a[i+n] if i+n < j else None
            after = b[k+n] if k+n < m else None
            x, y = ((r or {}).get("text", "") for r in (before, after))
            if x == y:
                continue
            count += 1
            pos = len(os.path.commonprefix((x, y)))
            tags = {label for label, rx in FOCUS.items() if rx.search(x) or rx.search(y)}
            if len(picked) >= 3 and not tags - priority:
                continue
            priority.update(tags)
            change = dict(focus=sorted(tags))
            for name, row in (("before", before), ("after", after)):
                if row:
                    coord = {k: v for k, v in row.items() if k not in ("text", "cells") and v is not None}
                    change[name] = dict(**coord, quote=short_quote(row["text"], (pos, pos)))
            picked.append(change)
    out.update(changes=picked, changed_rows=count, truncated=count > len(picked))
    if not count:
        out["diagnostics"].append("No extracted line differences; compare bytes and layout")
    return out


def version_summary(db):
    docs = {f["path"]: f for f in db["files"] if f["role"] == "material"}
    groups = db["family_candidates"]
    pairs = {}
    # Explicit replacements take priority over similarity of stems or coexistence in notes.
    linked = [[p, q] for p, doc in docs.items() for q in doc.get("successors", [])]
    candidates = [(paths, True) for paths in linked]
    for note in db["administrative_notes"]:
        if len(note["paths"]) >= 2 and re.search(r"替代|取代|为准|修订|采用|现行|当前|supersed|replac|current", note["text"], re.I):
            candidates.append((note["paths"], False))
    candidates.extend((g["paths"], False) for g in groups)
    for paths, directed in candidates:
        unique_docs = {}
        for p in paths:
            if p in docs:
                unique_docs.setdefault(docs[p]["sha256"] or p, docs[p])
        if not directed:
            unique_docs = dict(sorted(unique_docs.items(), key=lambda item: version_rank(item[1])[1]))
        for a, b in combinations(unique_docs, 2):
            pair = frozenset((a, b))
            if pair in pairs:
                continue
            if len(pairs) >= 32:
                return dict(family_candidates=groups, administrative_notes=db["administrative_notes"],
                            pair_diff_preview=list(pairs.values()), preview_truncated=True)
            pairs[pair] = preview_pair(unique_docs[a], unique_docs[b])
    return dict(family_candidates=groups, administrative_notes=db["administrative_notes"],
                pair_diff_preview=list(pairs.values()), preview_truncated=False)


def access_summary(db, expected):
    files = db["files"]
    dirs = db["directories"]
    known = {f["path"] for f in files}
    blocked = {d["path"] for d in dirs + files if d["status"] in {"restricted", "skipped", "unreadable"}}
    by_name = defaultdict(list)
    for path in sorted(known):
        by_name[Path(path).name].append(path)
    missing, uncertain = [], []
    for request in expected:
        name = relative(request["path"])
        if name in known:
            continue
        choices = by_name.get(name, [])
        if len(choices) == 1:
            continue
        if (choices or ":" in name or name.startswith("/") or ".." in name.split("/") or
                any(d == "." or name.startswith(d + "/") for d in blocked)):
            uncertain.append(dict(**request, candidates=choices))
        else:
            missing.append(dict(request, path=name))

    def with_status(*statuses):
        return [f["path"] for f in files if f["status"] in statuses]

    return dict(
        files=[{k: f[k] for k in ("path", "role", "mode", "readable", "status", "type", "size",
                                  "sha256", "version", "ids", "aliases", "metadata_refs", "issues") if k in f}
               for f in files],
        restricted=with_status("restricted"), unreadable=[f["path"] for f in files if f["readable"] is False],
        damaged=with_status("error"), unsupported=with_status("unsupported"), skipped=with_status("skipped"),
        partial=with_status("partial"), empty_files=with_status("empty"), no_text=with_status("no_text"),
        encrypted=[f["path"] for f in files if f.get("encrypted")],
        empty_pages={f["path"]: f["empty_pages"] for f in files if f["empty_pages"]},
        failed_pages={f["path"]: f["failed_pages"] for f in files if f.get("failed_pages")},
        missing_files=unique(r["path"] for r in missing), missing_records=missing, unresolved_inputs=uncertain)


def make_brief(db):
    tasks, expected = checklist(db)
    files = db["files"]
    types = defaultdict(Counter)
    names = defaultdict(dict)
    for f in files:
        counts = types[f["type"]]
        counts["count"] += 1
        counts["readable"] += int(f["readable"] is True)
        counts["with_text"] += int(bool(f["lines"]) and f["status"] != "no_text")
        if f["sha256"]:
            names[Path(f["path"]).name][f["path"]] = f["sha256"]
    directories = [dict(d, depth=len(Path(d["path"]).parts)) for d in db["directories"]]
    six = dict(
        file_types=dict(types),
        metadata=metadata_summary(db, tasks["required_metadata_fields"]),
        directories=dict(entries=directories,
                         empty=[d["path"] for d in directories if d["status"] == "ok" and d.get("entries") == 0],
                         restricted=[d["path"] for d in directories if d["status"] == "restricted"]),
        duplicates=dict(same_hash=db["duplicate_groups"], same_name_different_hash=[
            dict(name=n, paths=list(h), hashes=h) for n, h in names.items() if len(set(h.values())) > 1]),
        versions=version_summary(db),
        permissions_and_sources=access_summary(db, expected))
    return dict(case_id=db["case_id"], file_count=len(files), roles=Counter(f["role"] for f in files),
                six_dimensions=six, workorder_checklist=tasks, excluded_controls=db["excluded_controls"],
                issues=db["issues"])


def compact_report(brief, work):
    six, orders = brief["six_dimensions"], brief["workorder_checklist"]
    meta, dirs, dup = (six[k] for k in ("metadata", "directories", "duplicates"))
    versions, access = six["versions"], six["permissions_and_sources"]
    previews = []
    for pair in versions["pair_diff_preview"][:4]:
        previews.append(dict(paths=pair["paths"], changes=[
            [c[side]["quote"] if side in c else None for side in ("before", "after")]
            for c in pair["changes"]], diagnostics=pair["diagnostics"]))
    compact = dict(
        file_types=six["file_types"],
        metadata=dict(fields=meta["fields"][:30], missing=len(meta["missing_fields"]), conflicts=len(meta["conflicts"])),
        directories=dict(count=len(dirs["entries"]), empty=dirs["empty"][:10], restricted=dirs["restricted"][:10]),
        duplicates={k: [g["paths"][:10] for g in v[:10]] for k, v in dup.items()},
        versions=dict(families=len(versions["family_candidates"]),
                      administrative_notes=[[r["file"], r["line"], r["text"][:160]]
                                            for r in versions["administrative_notes"][:5]],
                      pair_diff_preview=previews),
        permissions_and_sources={k: list(v)[:10] for k, v in access.items() if v and k not in ("files", "missing_records")})
    return dict(index=str(work / "kb_index.json"), brief=str(work / "kb_brief.json"), case_id=brief["case_id"],
                file_count=brief["file_count"], roles=brief["roles"], metadata_count=len(meta["records"]), contract_fields=[
                    k for k in orders["output_contract"]["required_fields"] if "." not in k],
                six_dimensions=compact, excluded_controls=brief["excluded_controls"],
                workorder_checklist=dict(question_ids=orders["question_ids"][:40],
                                         queries=[[q["id"], q["query"][:120]] for q in orders["queries"][:20]],
                                         artifact_paths=orders["artifact_paths"][:20],
                                         action_ids=unique(a["id"] for a in orders["actions"])[:20],
                                         output_contract=orders["output_contract"]["types"]),
                issues=(brief["issues"] + orders["warnings"])[:10])



def batch(db, args):
    path = args.batch
    if in_output(path):
        raise ValueError("keep query lists in /input or /app/work")
    raw = path.read_text(encoding="utf-8-sig")
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        items = list(csv.DictReader(io.StringIO(raw, newline=""), delimiter="\t" if ext == ".tsv" else ","))
    elif ext in (".jsonl", ".ndjson"):
        items = [json.loads(line) for line in raw.splitlines() if line.strip()]
    else:
        items = json.loads(raw, parse_constant=reject_constant)
        if isinstance(items, dict) and isinstance(items.get("workorder_checklist"), dict):
            items = items["workorder_checklist"]
        if isinstance(items, dict):
            items = items.get("queries", items.get("questions", items))
        if isinstance(items, dict):
            items = [dict(id=k, query=v) for k, v in items.items()]
    if not isinstance(items, list):
        raise ValueError("expected list of queries")
    results = []
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            item = {"query": item}
        fields = {key(k): v for k, v in item.items()}
        ident = next((fields[k] for k in ("id", "questionid", "queryid", "searchid", "qid", "问题编号",
                                          "检索编号", "编号") if k in fields), n)
        term = next((fields[k] for k in ("query", "querytext", "searchquery", "term", "search", "检索式",
                                         "检索词", "question", "问题") if fields.get(k)), None)
        try:
            results.append(dict(id=ident, **query(db, args, term)))
        except (ValueError, re.error) as exc:
            results.append(dict(id=ident, query=term, error=show_error(exc), diagnostics=["query_failed"]))
    return dict(count=len(results), results=results)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, default=Path("/input"))
    cli.add_argument("--out", type=Path, default=Path("/app/work"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--search", metavar="QUERY", help="case-insensitive literal in each full line")
    mode.add_argument("--show", metavar="PATH", help="exact input-relative path")
    mode.add_argument("--diff", nargs=2, metavar=("PATH_A", "PATH_B"), help="compare indexed lines A to B")
    mode.add_argument("--batch", type=Path, help="query list (JSON, JSONL, CSV or TSV)")
    cli.add_argument("--expand-aliases", action="store_true", help="also resolve named documents and related versions")
    cli.add_argument("--include-control", action="store_true", help="include work orders in search (audit only)")
    cli.add_argument("--regex", action="store_true", help="interpret QUERY as Python regular expression")
    cli.add_argument("--file", help="substring of relative path")
    cli.add_argument("--version", help="substring of version hint")
    cli.add_argument("--alias", help="substring of filename or linked alias")
    cli.add_argument("--page", type=int)
    cli.add_argument("--lines", type=line_range)
    cli.add_argument("--limit", type=int)
    cli.add_argument("--offset", type=int, default=0)
    args = cli.parse_args()
    searching = args.search is not None or args.batch is not None
    if (args.regex or args.expand_aliases or args.include_control) and not searching:
        cli.error("use --search or --batch with search options")
    if args.offset < 0 or (args.limit is not None and args.limit < 0) or (args.page is not None and args.page < 1):
        cli.error("offset and limit must be nonnegative, pages start at 1")
    if not searching and args.show is None:
        if any(x is not None for x in (args.file, args.alias, args.version, args.page, args.lines)):
            cli.error("use --search, --batch or --show with filters")
        if not args.diff and (args.limit is not None or args.offset):
            cli.error("pagination requires a query")
    try:
        if searching or args.show is not None or args.diff:
            index = args.out / "kb_index.json"
            if in_output(index):
                raise ValueError("index must be in work directory")
            db = json.loads(index.read_text(encoding="utf-8"))
            if args.diff:
                result = diff(db, args)
            elif args.batch:
                result = batch(db, args)
            else:
                result = query(db, args, args.search)
        else:
            result = build(args.input, args.out)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    except (OSError, ValueError, csv.Error, re.error) as exc:
        cli.error(show_error(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
