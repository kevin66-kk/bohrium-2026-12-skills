"""Read-only inventory and line index. Only the build command writes to the work directory."""
import argparse
import codecs
import csv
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
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from verify_delivery import contract_fields, reject_constant


TEXT = set(("txt md markdown mdx rst log tex json jsonl ndjson csv tsv yaml yml htm html "
            "bib bibtex ris xml rdf org rtf conf ini toml srt vtt").split())
VERSION = re.compile(
    r"(?<![a-z])(?:v(?:er(?:sion)?)?[. _-]?\d+(?:\.\d+)*|rev(?:ision)?[. _-]?\d+|"
    r"final|draft|revised|preprint|published|accepted|latest|old|new)(?![a-z])|"
    r"第\s*\d+\s*版|初稿|草稿|定稿|最终版?|终稿|修订(?:版|稿)?|旧版|新版|存档版", re.I)
COPY = re.compile(r"(?<![a-z])(?:copy|backup|duplicate)\s*\d*|副本\s*\d*|备份|\(\d+\)$", re.I)
ADMIN = re.compile(r"version|revis|administrative|current|supersed|replac|canonical|preferred|"
                   r"alias|duplicate|版本|行政|管理|主版|别名|替代|作废|以.+为准|副本", re.I)
FIELD = re.compile(
    r"""^\s*(?:[-*]\s*)?["']?(title|authors?|year|date|doi|id|doc_?id|source|url|journal|"""
    r"""tags?|aliases|alias|version|status|标题|作者|年份|来源|别名|版本)["']?\s*[:=：]\s*(.+?)\s*$""", re.I)
PATH_KEYS = set("path file filepath filename relativepath relpath sourcepath sourcefile originalpath "
                "originalfile fullpath localpath attachment targetpath canonicalpath documentpath "
                "canonicalfile sourcerelpath sourcefilename storedpath librarypath actualpath "
                "文件 文件名 文件路径 相对路径 路径 原路径".split())
ALIAS_KEYS = set("alias aliases aliasname alternatenames formername originalname oldname "
                 "oldfilename filenamealiases aliasfilename aliaspath 别名 旧名 原名".split())
VER_KEYS = set("version versions versionlabel versionid adminversion administrativeversion "
               "revision 版本 管理版本 行政版本".split())
META_KEYS = PATH_KEYS | ALIAS_KEYS | VER_KEYS | set(
    "id docid documentid recordid itemid key title author authors date year doi url source tags "
    "journal collection status canonical preferred relation parentid supersedes note notes "
    "canonicalid aliasof duplicateof currentversion versionnote versionnotes logicalid "
    "logicaldocumentid documenttype publisher publicationyear sha256 "
    "编号 标题 作者 年份 来源 标签 状态 备注".split())


def fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def key(text):
    return re.sub(r"[\s._-]+", "", fold(str(text)))


def unique(items):
    return list(dict.fromkeys(v for v in items if v))


def show_error(exc):
    return f"{type(exc).__name__}: {exc}"


def hints(path):
    result = []
    if path in ("case.json", "task.md"):
        result.append("control")
    if ADMIN.search(path) or re.search(r"changelog|readme|history|说明|沿革", path, re.I):
        result.append("administration?")
    if re.search(r"metadata|catalog|manifest|inventory|register|元数据|清单|目录", path, re.I):
        result.append("metadata?")
    if re.search(r"quer(y|ies)|questions?|search|workorder|工单|检索|问题", path, re.I):
        result.append("workorder?")
    return result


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
    return dict(path=rel, type=path.suffix.lower().lstrip(".") or "unknown",
                size=None, mode=None, readable=None, sha256=None, status="ok", issues=[],
                role_hints=hints(rel), version=" ".join(versions) or "unknown",
                version_hints=versions, family_key=family, aliases=unique([path.name, stem]),
                metadata={}, metadata_refs=[], note_lines=[], empty_pages=[], lines=[])


def pdf_extract(f, data):
    """Keep a page ledger even when part of the document is damaged."""
    trials = []
    modern = False
    f["pdf_attempts"] = []
    for package in ("pymupdf", "fitz", "pypdf"):
        if package == "fitz" and modern:
            continue
        engine = None
        doc = None
        try:
            engine = importlib.import_module(package)
            modern = package == "pymupdf"
            if package == "pypdf":
                doc = engine.PdfReader(io.BytesIO(data), strict=False)
                locked = doc.is_encrypted
            else:
                doc = engine.open(stream=data, filetype="pdf")
                locked = doc.needs_pass or not (doc.permissions & engine.PDF_PERM_COPY)
            if locked:
                f["parser"] = package
                problem(f, "PDF password or extraction restriction; request authorized text", "restricted")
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
            if getattr(doc, "is_repaired", False):
                errors["structure"] = "PDF parser repaired input in memory; verify against source"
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
                doc.close()
    if not trials:
        missing = all("ModuleNotFoundError" in a.get("error", "") for a in f["pdf_attempts"])
        problem(f, "No PDF reader available" if missing else "PDF parsing failed; see pdf_attempts",
                "unsupported" if missing else "error")
        return
    usable, package, texts, meta, errors = max(trials, key=lambda t: (t[0], -len(t[4])))
    f.update(parser=package, page_count=len(texts), metadata=meta,
             failed_pages=[k for k in errors if isinstance(k, int)])
    for where, why in errors.items():
        problem(f, f"PDF {where}: {why}")
    for n, value in enumerate(texts, 1):
        if value is None:
            continue
        if not value.strip():
            f["empty_pages"].append(n)
            continue
        for j, line in enumerate(value.splitlines(), 1):
            add_line(f, line, n, page_line=j)
    if f["empty_pages"]:
        problem(f, "No extractable text on listed pages; blank or image-only, inspect before OCR")
    if not usable:
        f["status"] = "error" if len(f["failed_pages"]) == len(texts) else "no_text"


class VisibleHTML(HTMLParser):
    breaks = set("address article aside blockquote br div dl dt dd figcaption h1 h2 h3 h4 h5 h6 "
                 "hr li main p pre section table td th title tr ul ol".split())

    def __init__(self, f):
        super().__init__(convert_charrefs=True)
        self.f = f
        self.hidden = set()
        self.start = 1
        self.buffer = ""

    def flush(self):
        if self.buffer.strip():
            add_line(self.f, self.buffer, html_line=self.start)
        self.buffer = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self.hidden.add(tag)
        if tag in self.breaks:
            self.flush()
        if tag == "meta":
            attrs = dict(attrs)
            name = attrs.get("name") or attrs.get("property")
            if name and attrs.get("content"):
                self.f["metadata"].setdefault(name, []).append(attrs["content"])

    def handle_endtag(self, tag):
        self.hidden.discard(tag)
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


def xlsx_extract(f, data):
    def rich_text(element):
        return "".join(node.text or "" for node in element.iterfind(".//{*}t"))

    with zipfile.ZipFile(io.BytesIO(data)) as book:
        def xml(name):
            return ET.fromstring(book.read(name))
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [rich_text(si) for si in xml("xl/sharedStrings.xml").findall("{*}si")]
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
    fields = {k: v for k, v in row.items() if k and key(k) in META_KEYS and v is not None}
    if fields:
        records.append(dict(source=f["path"], locator=locator, fields=fields))


def json_records(records, f, obj, ptr=""):
    if isinstance(obj, dict):
        record(records, f, ptr or "/", obj)
        for k, v in obj.items():
            if f["path"] == "case.json" and k == "output_contract":
                continue
            if isinstance(v, (dict, list)):
                json_records(records, f, v, ptr + "/" + k.replace("~", "~0").replace("/", "~1"))
    elif isinstance(obj, list):
        for n, item in enumerate(obj):
            json_records(records, f, item, ptr + "/" + str(n))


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
    if typ in ("md", "markdown", "txt", "yaml", "yml"):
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
            csv.field_size_limit(min(sys.maxsize, 2147483647))
            reader = csv.reader(io.StringIO(value, newline=""),
                                delimiter="\t" if typ == "tsv" else ",", strict=True)
            header = next(reader, [])
            f["metadata"]["columns"] = header
            start = reader.line_num + 1
            for row in reader:
                if row:
                    if len(row) != len(header):
                        problem(f, f"L{start}: row width differs from header")
                    record(records, f, f"L{start}-{reader.line_num}", dict(zip(header, row)))
                start = reader.line_num + 1
    except (csv.Error, ValueError, RecursionError) as exc:
        problem(f, "Structured parse failed; raw lines preserved. " + show_error(exc))


def extract(path, f, records):
    digest = hashlib.sha256()
    typ = f["type"]
    material = typ in TEXT or typ in ("pdf", "xlsx", "unknown")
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
    elif typ == "xlsx":
        xlsx_extract(f, data)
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


def relate(db):
    paths = {f["path"]: f for f in db["files"]}
    names, hashes, families = defaultdict(list), defaultdict(list), defaultdict(list)
    for name, f in paths.items():
        names[Path(name).name].append(name)
        if f["sha256"]:
            hashes[f["sha256"]].append(name)
        if f["family_key"]:
            families[f["family_key"]].append(name)
    db["duplicate_groups"] = [dict(sha256=h, paths=group) for h, group in hashes.items() if len(group) > 1]
    db["family_candidates"] = [dict(key=k, paths=group) for k, group in families.items() if len(group) > 1]
    # Reference metadata by its exact input record. A basename match requires uniqueness.
    for rec in db["metadata_records"]:
        found = set()
        for raw in values(rec["fields"], PATH_KEYS):
            rel = raw.replace("\\", "/").removeprefix("/input/").removeprefix("./")
            if rel in paths:
                found.add(rel)
            elif "/" not in rel:
                found.update(names.get(rel, []))
        rec["candidates"] = sorted(found)
        if len(found) == 1:
            f = paths[found.pop()]
            f["metadata_refs"].append(dict(source=rec["source"], locator=rec["locator"]))
            f["aliases"] = unique(f["aliases"] + list(values(rec["fields"], ALIAS_KEYS)))
            f["version_hints"] = unique(f["version_hints"] + list(values(rec["fields"], VER_KEYS)))
    for f in paths.values():
        f["same_hash_paths"] = [p for p in hashes.get(f["sha256"], []) if p != f["path"]]
        if f["version"] == "unknown" and f["version_hints"]:
            f["version"] = " ".join(f["version_hints"])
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


def build(root, work):
    root = root.absolute()
    work = work.resolve()
    if any(work.is_relative_to(p.resolve()) for p in (root, Path("/input"), Path("/app/output"))):
        raise ValueError("choose a separate work directory")
    db = dict(case_id=None, contract_fields=[], output_contract=None, directories=[], files=[],
              metadata_records=[], issues=[])
    scan(root, db)
    relate(db)
    work.mkdir(parents=True, exist_ok=True)
    dest = work / "kb_index.json"
    with tempfile.TemporaryDirectory(dir=work) as staging:
        pending = Path(staging) / dest.name
        with pending.open("w", encoding="utf-8", errors="backslashreplace") as stream:
            json.dump(db, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        pending.replace(dest)
    report = {k: db[k] for k in ("case_id", "contract_fields", "directories", "duplicate_groups",
                                 "family_candidates", "issues")}
    report.update(index=str(dest), file_count=len(db["files"]), metadata_count=len(db["metadata_records"]))
    report["files"] = []
    for f in db["files"]:
        row = {k: f[k] for k in ("path", "size", "mode", "sha256", "status", "version", "role_hints",
                                  "empty_pages", "failed_pages", "issues") if f.get(k) or k == "size"}
        row["lines"] = len(f["lines"])
        report["files"].append(row)
    return report


def line_range(value):
    match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", value)
    if match and int(match[1]) <= int(match[2] or match[1]):
        return int(match[1]), int(match[2] or match[1])
    raise argparse.ArgumentTypeError("use a one-based range such as 1-80")


def query(args):
    db = json.loads((args.out / "kb_index.json").read_text(encoding="utf-8"))
    pattern = re.compile(args.search, re.I) if args.regex else None
    needle = fold(args.search or "")
    selected = args.show.removeprefix("/input/").removeprefix("./") if args.show else None
    hits, scope, total = [], [], 0
    distinct_hashes = set()
    file_count = 0
    for f in db["files"]:
        name = f["path"]
        if selected and selected != name:
            continue
        if args.file and fold(args.file) not in fold(name):
            continue
        if args.alias and not any(fold(args.alias) in fold(a) for a in f["aliases"]):
            continue
        if args.version and not any(fold(args.version) in fold(v) for v in [f["version"], *f["version_hints"]]):
            continue
        before = total
        for row in f["lines"]:
            if args.page and args.page != row["page"]:
                continue
            if args.lines and not args.lines[0] <= row["line"] <= args.lines[1]:
                continue
            if pattern is not None:
                if not pattern.search(row["text"]):
                    continue
            elif needle and needle not in fold(row["text"]):
                continue
            total += 1
            if total > args.offset and (args.limit is None or len(hits) < args.limit):
                hits.append(dict(file=name, version=f["version"], sha256=f["sha256"], **row))
        scope.append(dict(path=name, status=f["status"], empty_pages=f["empty_pages"],
                          failed_pages=f.get("failed_pages", []), matches=total - before))
        if total > before:
            file_count += 1
            distinct_hashes.add(f["sha256"])
    return dict(total=total, matched_files=file_count, distinct_hashes=len(distinct_hashes),
                offset=args.offset, returned=len(hits), scope=scope, hits=hits)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, default=Path("/input"))
    cli.add_argument("--out", type=Path, default=Path("/app/work"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--search", metavar="QUERY", help="case-insensitive literal in each full line")
    mode.add_argument("--show", metavar="PATH", help="exact input-relative path")
    cli.add_argument("--regex", action="store_true", help="interpret QUERY as Python regular expression")
    cli.add_argument("--file", help="substring of relative path")
    cli.add_argument("--version", help="substring of version hint")
    cli.add_argument("--alias", help="substring of filename or linked alias")
    cli.add_argument("--page", type=int)
    cli.add_argument("--lines", type=line_range)
    cli.add_argument("--limit", type=int)
    cli.add_argument("--offset", type=int, default=0)
    args = cli.parse_args()
    if args.regex and args.search is None:
        cli.error("--regex requires --search")
    if args.offset < 0 or (args.limit is not None and args.limit < 0) or (args.page is not None and args.page < 1):
        cli.error("offset and limit must be nonnegative, pages start at 1")
    searching = args.search is not None or args.show is not None
    if not searching and any(x is not None for x in (args.file, args.alias, args.version, args.page,
                                                       args.lines, args.limit, args.offset or None)):
        cli.error("use --search or --show to query the index")
    try:
        result = query(args) if searching else build(args.input, args.out)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except (OSError, ValueError, re.error) as exc:
        cli.error(show_error(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
