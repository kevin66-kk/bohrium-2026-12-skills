"""Read a library, then inspect or search evidence without changing its sources."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

sys.dont_write_bytecode = True
from document_formats import extract_bib, extract_docx
from verify_delivery import contract_fields


VERSION = "2.0.0"
INDEX = "annotations_index.json"
CONTROL = {"case.json", "task.md", "environment/resources.yaml"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def as_text(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "" if value is None else str(value)


def norm(value):
    return unicodedata.normalize("NFKC", as_text(value)).casefold()


def key(value):
    return re.sub(r"[\W_]+", "", norm(value))


def first(obj, names, default=None):
    for name in names.split():
        if name in obj and obj[name] not in (None, "", [], {}):
            return obj[name]
    return default


def tags(value):
    if isinstance(value, list):
        return [as_text(x.get("tag", x) if isinstance(x, dict) else x) for x in value]
    return [v.strip("# ") for v in re.split(r"[,，;；|\s]+", as_text(value)) if v.strip("# ")]


def color_rgb(value):
    if isinstance(value, (tuple, list)) and len(value) == 3:
        try:
            nums = [float(c) for c in value]
            if min(nums) >= 0 and max(nums) <= 255:
                return [c / (255 if max(nums) > 1 else 1) for c in nums]
        except (TypeError, ValueError):
            pass
    s = norm(value).strip()
    s = {"yellow": "#ffff00", "red": "#ff0000", "blue": "#0000ff",
         "green": "#008000", "black": "#000000", "white": "#ffffff"}.get(s, s)
    s = {"黄": "yellow", "黄色": "yellow", "红色": "red", "蓝色": "blue",
         "绿色": "green", "橙色": "#ffa500", "orange": "#ffa500", "purple": "#800080",
         "pink": "#ffc0cb", "cyan": "#00ffff", "magenta": "#ff00ff"}.get(s, s)
    if s in {"yellow", "red", "blue", "green"}:
        return color_rgb(s)
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        s = "#" + "".join(c * 2 for c in s[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return [int(s[i:i+2], 16) / 255 for i in (1, 3, 5)]
    if re.fullmatch(r"rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)", s):
        return [int(c)/255 for c in re.findall(r"\d+", s)] if all(
            int(c) <= 255 for c in re.findall(r"\d+", s)) else None


META = set(("id itemid key documentid docid title author authors creator creators date year "
            "modified created updated time timestamp published language publisher journal "
            "doi isbn issn url source sourceurl path filename file tags keywords entities "
            "topic topics entity subject subjects collection project version revision alias aliases status abstract "
            "tag canonical canonicalpath relativepath filepath sourcefile originalname controlledtags "
            "文档 文档编号 文件名 文件路径 规范名 材料编号 受控标签 关键词 摘要 "
            "标题 作者 题名 来源 日期 时间 年份 版本 别名 标签 主题 实体 项目").split())
ALIAS = re.compile(r"alias|canonical|alternate.?name|same.?as|duplicate.?of|别名|别称|规范名|同名|原文件名", re.I)
VER = re.compile(r"version|revision|administrative|supersed|replac(?:ed|es)|previous|current|prior.?file|"
                 r"old.?file|new.?file|行政说明|版本|修订|旧版|新版|替换|前版|后版|变更", re.I)
MARK = re.compile(r"==(?!=)(.+?)==|(?P<note>(?:\[\s*(?:note|comment|annotation|批注|注释|笔记)\s*\]\s*[:：]?"
                  r"|^\s*(?:note|comment|annotation|批注|注释|笔记)\s*[:：])\s*)(?P<body>.+)", re.I)
COMMENT = "comment comments note notes annotationcomment annotationbody 批注 评语 笔记 注释"
QUOTE = "quote quotation exact highlight highlightedtext annotationtext excerpt selectedtext selection 原文 高亮 摘录"
SEARCH_FIELDS = {
    "tags": "tags tag controlledtags keywords 标签 受控标签 关键词",
    "entities": "entities entity 实体",
    "topic": "topic topics subject subjects 主题",
    "time": "created dateadded date time timestamp 创建时间 日期 时间 modified datemodified updated 修改时间",
}


def facets(obj):
    d = {key(k): v for k, v in obj.items()}
    result = {}
    for field, names in SEARCH_FIELDS.items():
        value = first(d, names)
        if value is not None:
            result[field] = tags(value) if field == "tags" else value
    return result


def add_metadata(record, field, value):
    if value in (None, "", [], {}):
        return
    field = key(field)
    md = record["metadata"]
    if field in md and md[field] != value:
        prior = md[field] if isinstance(md[field], list) else [md[field]]
        md[field] = prior + [value] if value not in prior else prior
    else:
        md[field] = value


def marked_lines(text, emit, start=1, extra=None):
    fenced = None
    for line, raw in enumerate(text.splitlines(), start):
        s = raw.strip()
        if s.startswith(("```", "~~~")):
            fenced = None if fenced == s[:3] else (fenced or s[:3])
            continue
        if fenced:
            continue
        attrs = dict(extra or {}, line=line, context=raw)
        attrs.setdefault("tags", re.findall(r"(?<!\w)#([\w/-]+)", raw))
        block = re.match(r"^\s*>+\s?(.*\S)", raw)
        if block:
            emit(type="BlockQuote", quote=block[1], column=block.start(1)+1, **attrs)
        for m in MARK.finditer(raw):
            if m["note"]:
                emit(type="Note", comment=m["body"], column=m.start("body")+1, **attrs)
            else:
                emit(type="Highlight", quote=m[1], column=m.start(1)+1, **attrs)


class Clip(HTMLParser):
    """Keep physical tag locations even when visible text spans nested tags."""
    types = {"mark": "Highlight", "u": "Underline", "ins": "Insert", "del": "StrikeOut",
             "s": "StrikeOut", "strike": "StrikeOut", "blockquote": "BlockQuote", "q": "Quote"}
    skip = {"style", "script", "template", "noscript"}
    breaks = {"p", "div", "li", "tr", "br", "blockquote", "section", "h1", "h2", "article"}

    def __init__(self, record, emit):
        super().__init__(convert_charrefs=True)
        self.record, self.emit = record, emit
        self.parts, self.opened, self.ignored = [], [], []
        self.visible_lines = {}

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.ignored.append(tag)
        if self.ignored:
            return
        a = {k: v or "" for k, v in attrs}
        if tag in self.breaks:
            self.parts.append("\n")
            line = self.getpos()[0]
            self.visible_lines[line] = self.visible_lines.get(line, "") + " "
            for item in self.opened:
                item[-1].append("\n")
        if tag == "meta":
            add_metadata(self.record, a.get("name") or a.get("property") or "meta", a.get("content"))
        if tag == "link" and a.get("rel") == "canonical":
            add_metadata(self.record, "url", a.get("href"))
        style = a.get("style", "")
        bg = re.search(r"(?:^|;)\s*background(?:-color)?\s*:\s*([^;]+)", style, re.I)
        kind = self.types.get(tag)
        if tag == "title":
            kind = "Title"
        if not kind and (bg or "highlight" in a.get("class", "").lower()):
            kind = "Highlight"
        if not kind and (any(i in a for i in ("data-note", "data-comment", "data-annotation")) or
                         re.search(r"\b(note|annotation|comment|sticky)\b", a.get("class", ""), re.I)):
            kind = "Note"
        if kind:
            color = a.get("data-color") or (bg[1].strip() if bg else None)
            self.opened.append((tag, kind, self.getpos(), a, color, []))
        elif self.opened and tag in {t[0] for t in self.opened}:
            self.opened.append((tag, None, self.getpos(), a, None, []))

    def handle_data(self, data):
        if self.ignored:
            return
        self.parts.append(data)
        for i, part in enumerate(data.split("\n"), self.getpos()[0]):
            self.visible_lines[i] = self.visible_lines.get(i, "") + part
        for item in self.opened:
            item[-1].append(data)
        if self.record.get("extension") in {".htm", ".html", ".xhtml"} and not self.opened:
            if "==" in data or "[" in data or ">" in data:
                line, col = self.getpos()
                def located(**attrs):
                    if attrs["line"] == line:
                        attrs["column"] += col
                    self.emit(**attrs)
                marked_lines(data, located, line)

    def handle_comment(self, data):
        if self.ignored or not data.strip():
            return
        line, col = self.getpos()
        self.emit(type="Comment", line=line, column=col+1, end_line=line+data.count("\n"),
                  comment=data.strip(), html_tag="!--")

    def handle_endtag(self, tag):
        if self.ignored:
            if self.ignored[-1] == tag:
                self.ignored.pop()
            return
        if tag in self.breaks or tag == "title":
            self.parts.append("\n")
        for i in range(len(self.opened)-1, -1, -1):
            if self.opened[i][0] != tag:
                continue
            _, kind, (line, col), a, color, buf = self.opened.pop(i)
            body = "".join(buf).strip()
            if kind == "Title":
                add_metadata(self.record, "title", body)
            elif kind:
                note = a.get("data-note") or a.get("data-comment") or a.get("data-annotation") or ""
                self.emit(type=kind, line=line, end_line=self.getpos()[0], column=col+1, html_tag=tag, attributes=a,
                          quote="" if kind == "Note" and not note else body,
                          comment=note or (body if kind == "Note" else ""),
                          color=color_rgb(color), raw_color=color, author=a.get("data-author"),
                          created=a.get("datetime") or a.get("data-time"), tags=tags(a.get("data-tags")),
                          topic=a.get("data-topic"), entities=a.get("data-entities") or a.get("data-entity"))
            return


def pointer(s):
    return str(s).replace("~", "~0").replace("/", "~1")


def json_locations(text, data):
    """Walk JSON tokens alongside the parsed tree, keeping physical source positions."""
    tokens = iter(re.finditer(r'"(?:[^"\\]|\\.)*"|[\[\]{}]|[^,\s:\[\]{}"]+', text))
    pos, line, locations = 0, 1, {}

    def take():
        nonlocal pos, line
        match = next(tokens)
        line += text.count("\n", pos, match.start())
        pos = match.start()
        return line, pos - text.rfind("\n", 0, pos)

    def visit(value, path):
        begin, col = take()
        if isinstance(value, (dict, list)):
            for k, child in (value.items() if isinstance(value, dict) else enumerate(value)):
                if isinstance(value, dict):
                    take()
                visit(child, path + "/" + pointer(k))
            take()
        locations[path] = dict(line=begin, column=col, end_line=line)

    visit(data, "")
    return locations


def yaml_data(text, offset):
    """Read scalar values literally. Never construct application objects from YAML."""
    import yaml
    root = yaml.compose(text, Loader=yaml.BaseLoader)
    locations, seen = {}, set()

    def visit(node, path):
        if id(node) in seen:
            raise ValueError("YAML anchors require separate review")
        seen.add(id(node))
        begin = offset + node.start_mark.line + 1
        end = offset + node.end_mark.line + int(node.end_mark.column > 0)
        locations[path] = dict(line=begin, end_line=max(begin, end), column=node.start_mark.column+1)
        if node.id == "mapping":
            return {k.value: visit(v, path+"/"+pointer(k.value)) for k, v in node.value}
        if node.id == "sequence":
            return [visit(v, path+"/"+str(i)) for i, v in enumerate(node.value)]
        return node.value

    return visit(root, "") if root else {}, locations, yaml.__version__


def structured(obj, record, emit, hint, location="", row=None, in_notes=False,
               positions=None, inherited=None, section=""):
    positions = positions or {}
    loc = {"pointer": location, **positions.get(location, {})}
    if row:
        loc.update(row)
    control = record["role"] == "control"
    if isinstance(obj, list):
        for i, child in enumerate(obj):
            structured(child, record, emit, hint, location+"/"+str(i), row, in_notes,
                       positions, inherited, section)
        return
    if not isinstance(obj, dict):
        if isinstance(obj, str) and not control:
            if in_notes:
                if in_notes == "highlights":
                    emit(type="Highlight", quote=obj, **(inherited or {}), **loc)
                else:
                    emit(type="Note", comment=obj, **(inherited or {}), **loc)
            elif "==" in obj or "[" in obj or obj.startswith("> "):
                # Inner line/column are in a decoded string, not in the source file.
                def located(**mark):
                    mark["value_line"] = mark.pop("line")
                    mark["value_column"] = mark.pop("column")
                    emit(**mark, **loc)
                marked_lines(obj, located)
        return
    d = {key(k): v for k, v in obj.items()}
    flat = {k: v for k, v in obj.items() if not isinstance(v, dict) and
            (not isinstance(v, list) or not any(isinstance(x, (list, dict)) for x in v))}
    fields = " ".join(str(k) for k in flat)
    if flat and (not control or section or location):
        hint(fields + " " + section + " " + Path(record["path"]).stem, flat, loc)
    md = {k: v for k, v in flat.items() if key(k) in META}
    if (not location and row is None) or location in {"/metadata", "/meta"}:
        for k, v in md.items():
            add_metadata(record, k, v)
    attrs = {**(inherited or {}), **facets(obj)}
    kind = first(d, "annotationtype subtype type kind 类型")
    quote, note = first(d, QUOTE), first(d, COMMENT)
    explicit = re.fullmatch(r"highlight|underline|strikeout|freetext|ink|sticky|text|note|comment|"
                            r"annotation|blockquote|高亮|划线|便签|笔记|批注", as_text(kind), re.I)
    annotated = in_notes or explicit or quote is not None or note is not None
    if row and "columns" in record and not annotated:
        md = flat
    if md and not control:
        scope = "annotation" if annotated else "record"
        record.setdefault("metadata_records", []).append({**loc, "scope": scope, "fields": md})
    if annotated and not control:
        body = first(d, "text content value annotation body 文本 内容")
        if body and not (quote or note) and (in_notes or explicit):
            if re.search("highlight|underline|strikeout|高亮|划线", as_text(kind), re.I):
                quote = body
            else:
                note = body
        elif body and quote and not note and body != quote:
            note = body
        if any(isinstance(v, str) and v for v in (quote, note)) or first(d, "rect position coordinates"):
            color = first(d, "color colour rgb annotationcolor 颜色")
            emit(type=as_text(kind or ("Highlight" if first(d, "highlight 高亮") else "Annotation")),
                 quote=quote if isinstance(quote, str) else "", comment=note if isinstance(note, str) else "",
                 author=first(d, "author creator user annotationauthorname 作者"), color=color_rgb(color),
                 raw_color=color, created=first(d, "created dateadded date time timestamp 创建时间 日期"),
                 modified=first(d, "modified datemodified updated 修改时间"),
                 reported_page=first(d, "page pagenumber pagelabel pageindex annotationpagelabel 页码"),
                 reported_rect=first(d, "rect position annotationposition coordinates 坐标"),
                 reported_source=first(d, "source file path document 文献 来源"),
                 original_id=first(d, "id key annotationid"), fields=flat, **attrs, **loc)
    for k, val in obj.items():
        k1 = key(k)
        child = location + "/" + pointer(k)
        if control:
            if k1 in {"questions", "queries", "searches", "检索", "问题"}:
                record.setdefault("requests", []).append({"pointer": child, "value": val})
            if k1 in {"outputcontract", "instructions", "task", "questions", "queries", "searches"}:
                continue
        signal = ALIAS.search(k) or VER.search(k)
        if signal and ((control and not location and not isinstance(val, list)) or isinstance(val, dict)):
            hint(k, {k: val}, {"pointer": child, **positions.get(child, {})})
        is_notes = k1 in {"annotations", "notes", "comments", "highlights", "annotation", "批注", "摘录", "笔记"}
        if isinstance(val, (dict, list)) or (isinstance(val, str) and
                ("==" in val or "[" in val or val.startswith("> ") or (is_notes and not annotated))):
            structured(val, record, emit, hint, child, row, k1 if is_notes else False, positions,
                       attrs, k if signal else section)


def read_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if b"\0" in data:
        raise ValueError("binary data or undeclared UTF-16")
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("gb18030"), "gb18030 (inferred)"


def plain_fields(text, record, hint, offset=0):
    stem = Path(record["path"]).stem
    for n, raw in enumerate(text.splitlines(), offset+1):
        match = re.match(r"^\s*[-*]*\s*([^:=：]{1,48})\s*[:=：]\s*(.+)", raw)
        if match and key(match[1]) in META:
            value = match[2].strip().strip("'\"")
            if value.startswith("[") and value.endswith("]"):
                value = [v.strip(" '\"") for v in value[1:-1].split(",")]
            add_metadata(record, match[1], value)
            record.setdefault("metadata_records", []).append(dict(line=n, fields={match[1]: value}))
        if raw.startswith("# ") and not record["metadata"].get("title"):
            add_metadata(record, "heading", raw[2:].strip())
        if raw.strip():
            hint(stem + " " + raw, raw, {"line": n})


def extract_text(path, record, emit, hint, issue):
    text, encoding = read_text(path)
    record.update(text=text, encoding=encoding, backend="stdlib")
    # Physical lines use CRLF, CR or LF. Keep the original source string unchanged.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    ext = path.suffix.lower()
    if ext in {".json", ".jsonl", ".ndjson"}:
        if ext == ".json":
            data = json.loads(text)
            structured(data, record, emit, hint, positions=json_locations(text, data))
            if "\\u" in text:
                record["decoded_text"] = as_text(data)
            if record["path"] == "case.json":
                return data
        else:
            for n, raw in enumerate(text.split("\n"), 1):
                if raw.strip():
                    try:
                        structured(json.loads(raw), record, emit, hint, row={"row": n, "line": n})
                    except ValueError as e:
                        record["status"] = "partial"
                        issue("parse_error", f"Line {n}: {e}", "Check the indicated JSON line.")
        return
    if record["role"] == "control":
        return
    if ext in {".csv", ".tsv"}:
        try:
            sep = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            sep = "\t" if ext == ".tsv" else ","
        rows = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
        header = next(rows, [])
        record["columns"] = header
        if len(set(header)) != len(header):
            record["status"] = "partial"
            issue("column_conflict", "Duplicate column names.", "Check the full row against its header.")
        previous = rows.line_num
        for n, values in enumerate(rows, 2):
            row = dict(row=n, line=previous+1, end_line=rows.line_num)
            previous = rows.line_num
            if values:
                obj = dict(zip(header, values))
                if len(values) > len(header):
                    obj["unmapped_values"] = values[len(header):]
                structured(obj, record, emit, hint, row=row)
        return
    if ext == ".bib":
        extract_bib(text, record)
        for r in record["metadata_records"]:
            hint(" ".join(r["fields"]), r["fields"], {"line": r["line"]})
        return

    html = ext in {".html", ".htm", ".xhtml"} or re.search(r"(?i)^\s*<(?:!doctype html|html\b)", text)
    yaml_file = ext in {".yaml", ".yml"}
    front = None if html or yaml_file else re.match(r"^---[ \t]*\n(.*?)(?:^---|^\.\.\.)[ \t]*(?:\n|$)", text, re.M | re.S)
    if yaml_file or front:
        header, offset = (text, 0) if yaml_file else (front[1], 1)
        try:
            data, loc, version = yaml_data(header, offset)
            record.update(backend="PyYAML+stdlib", backend_version=version)
            structured(data, record, emit, hint, positions=loc)
        except Exception as exc:
            record["status"] = "partial"
            issue("yaml_fallback", str(exc), "Check nested YAML and lists with a trusted YAML reader.")
            plain_fields(header, record, hint, offset)
        if yaml_file:
            return
        text = "\n" * text[:front.end()].count("\n") + text[front.end():]
    if not html:
        marked_lines(text, emit)
        # Mask code before scanning inline HTML or administrative notes.
        masked, fence = [], None
        for line in text.split("\n"):
            m = re.match(r"^\s*(`{3}|~{3})", line)
            if m:
                fence = None if fence == m[1] else fence or m[1]
            masked.append("" if m or fence else line)
        text = "\n".join(masked)
        plain_fields(text, record, hint)
    if html or re.search(r"(?i)<(?:!--|mark\b|blockquote\b|u\b|span\b|del\b|q\b|ins\b|s\b)", text):
        parser = Clip(record, emit)
        parser.feed(text)
        parser.close()
        while parser.opened:
            parser.ignored.clear()
            parser.handle_endtag(parser.opened[-1][0])
        if html:
            record["raw_text"] = record["text"]
            record["text"] = "".join(parser.parts)
            record["visible_lines"] = parser.visible_lines


def permissions(path, info):
    return {"mode": oct(stat.S_IMODE(info.st_mode)), "read": os.access(path, os.R_OK),
            "write": os.access(path, os.W_OK), "execute": os.access(path, os.X_OK)}


def add_issue(index, path, code, detail, recovery, page=None):
    item = dict(path=path, code=code, detail=detail, recovery=recovery)
    if page is not None:
        item["page"] = page
    index["issues"].append(item)


def walk(root, directory, index):
    """Enumerate even empty and inaccessible folders. Do not follow links."""
    name = directory.relative_to(root).as_posix()
    row = {"path": name}
    index["directories"].append(row)
    try:
        row["permissions"] = permissions(directory, directory.stat())
        entries = sorted(directory.iterdir(), key=lambda p: p.name)
    except OSError as e:
        add_issue(index, name, "unreadable", str(e), "Request read and traversal access.")
        return
    for path in entries:
        ref = path.relative_to(root).as_posix()
        try:
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or (hasattr(path, "is_junction") and path.is_junction()):
                add_issue(index, ref, "skipped_link", "Link not followed.", "Request an in-scope file.")
            elif stat.S_ISDIR(mode):
                yield from walk(root, path, index)
            elif stat.S_ISREG(mode):
                yield path, ref
            else:
                add_issue(index, ref, "unsupported", "Not a regular file.", "Request a regular file.")
        except OSError as e:
            add_issue(index, ref, "unreadable", str(e), "Check traversal rights.")


TEXT_EXT = {".md", ".markdown", ".txt", ".text", ".csv", ".tsv", ".json", ".jsonl",
            ".ndjson", ".html", ".htm", ".xhtml", ".xml", ".yaml", ".yml", ".bib",
            ".ris", ".log", ".rst", ".org", ".enw", ".url", ".tex", ".clip", ""}


def inspect_file(path, ref, index):
    ext = path.suffix.lower()
    record = dict(path=ref, role="control" if ref in CONTROL else "input", extension=ext,
                  status="ok", sha256=None, metadata={}, text="", annotation_ids=[], warnings=[])
    index["files"].append(record)

    def issue(code, detail, recovery, page=None):
        add_issue(index, ref, code, detail, recovery, page)
        record["warnings"].append(code)

    def emit(**fields):
        pos = len(record["annotation_ids"]) + 1
        anchor = digest(f"{record['sha256']}:{pos}".encode())[:20]
        uid = "A-" + digest((ref+"\0"+anchor).encode())[:20]
        data = dict(id=uid, content_id=anchor, path=ref, sha256=record["sha256"],
                    page=None, rect=None, color=None, author=None, created=None, modified=None,
                    quote="", comment="", tags=[])
        data.update(fields)
        if data.get("line"):
            data.setdefault("end_line", data["line"])
        index["annotations"].append(data)
        record["annotation_ids"].append(uid)

    def hint(signal, evidence, location):
        row = dict(source=ref, **location, evidence=evidence, basis="record")
        if ALIAS.search(signal):
            index["alias_candidates"].append(row)
        if VER.search(signal):
            index["version_candidates"].append(row.copy())

    try:
        info = path.stat()
        record.update(size=info.st_size, permissions=permissions(path, info),
                      mtime_utc=datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat())
        record["sha256"] = file_hash(path)
        if ext == ".pdf":
            extract_pdf(path, record, emit, issue)
        elif ext == ".docx":
            extract_docx(path, record, emit, issue)
        elif ext in TEXT_EXT:
            case = extract_text(path, record, emit, hint, issue)
            if ref == "case.json" and isinstance(case, dict):
                index["case_id"] = case.get("case_id")
                index["output_contract"] = case.get("output_contract")
                index["required_fields"] = contract_fields(index["output_contract"])
        else:
            record["status"] = "unsupported"
            issue("unsupported", f"Inventory only: {ext}", "Use an authorized native reader or export.")
        if "pages" not in record:
            raw = record.get("raw_text", record["text"])
            record["line_offsets"] = [0] + [m.end() for m in re.finditer(r"\r\n?|\n", raw)]
        if path.stat().st_mtime_ns != info.st_mtime_ns:
            record["status"] = "partial"
            issue("source_changed", "Modified during extraction.", "Re-hash and re-extract a stable copy.")
    except OSError as e:
        record["status"] = "unreadable"
        issue("unreadable", str(e), "Check access and obtain a verified readable copy.")
    except Exception as e:
        record["status"] = "partial"
        issue("parse_error", f"{type(e).__name__}: {e}", "Inspect encoding and format, then retry this source.")


REV_SUFFIX = re.compile(r"(?:[ _.-]*(?:v(?:er(?:sion)?)?|rev(?:ision)?|(?<!\w)r|(?<=_)r)[ _.-]*\d+(?:\.\d+)*"
                        r"|[ _.-]+(?:old|new|latest|draft|final|revised|current|20\d\d[-_]\d\d[-_]\d\d)"
                        r"|[ _.-]*(?:旧版|新版|初稿|终稿|修订版|第\d+版))$", re.I)


def compare_pair(left, right, by_id):
    """A lexical comparison. Pair order has no chronological meaning."""
    def lines(f):
        return Counter(s.strip() for s in f["text"].splitlines() if s.strip())

    a, b = lines(left), lines(right)
    diff = dict(paths=[left["path"], right["path"]], hashes=[left["sha256"], right["sha256"]],
                statuses=[left["status"], right["status"]], annotation_matches=[])
    if a and b:
        diff["only_in_each"] = [{"line_count": sum(c.values()),
                                  "sample": [s[:240] for s in list(c)[:3]]} for c in (a-b, b-a)]
    else:
        diff["text_comparison"] = "insufficient extracted text"

    def groups(f):
        g = defaultdict(list)
        for uid in f["annotation_ids"]:
            mark = by_id[uid]
            text = mark.get("quote") or mark.get("comment")
            if text:
                g[(mark["type"], " ".join(text.split()))].append(uid)
        return g

    g1, g2 = groups(left), groups(right)
    for k in sorted(g1.keys() & g2.keys()):
        diff["annotation_matches"].append([g1[k], g2[k]])
    diff["unmatched"] = [[u for k in x if k not in y for u in x[k]] for x, y in ((g1, g2), (g2, g1))]
    return diff


COPY_SUFFIX = re.compile(r"(?:[ _.-]*(?:copy|duplicate|alias|副本|拷贝)(?:[ _.-]*\d+)?|[ _.-]*\(\d+\))$", re.I)
TARGET_FIELDS = ("canonical canonicalpath canonicalfile canonicalfilename originalpath target targetpath "
                 "relativepath filepath sourcepath sourcefile filename path file 规范名 文件路径 文件名 文档")


def alias_pairs(value):
    if isinstance(value, str):
        pair = re.split(r"\s*(?:->|=>|→|\t)\s*", value.strip(), maxsplit=1)
        if len(pair) == 2:
            yield tuple(pair)
    elif isinstance(value, dict):
        d = {key(k): v for k, v in value.items()}
        aliases = first(d, "alias aliases aliasname alternatefilename originalname 别名 别称 原文件名")
        dest = first(d, TARGET_FIELDS)
        if isinstance(aliases, dict):
            yield from aliases.items()
        elif not aliases and not dest and all(isinstance(v, str) for v in value.values()):
            for name, path in value.items():
                if key(name) not in META and Path(path).suffix:
                    yield name, path
        elif isinstance(dest, str):
            for name in aliases if isinstance(aliases, list) else [aliases]:
                if isinstance(name, str):
                    yield name, dest


def relate(index):
    files = {r["path"]: r for r in index["files"] if r["sha256"]}
    anns = {a["id"]: a for a in index["annotations"]}
    hashes, names, identifiers, bases, copies = (defaultdict(list) for _ in range(5))
    for ref, row in files.items():
        hashes[row["sha256"]].append(ref)
        if ref in CONTROL:
            continue
        names[Path(ref).name].append(ref)
        stem = norm(Path(ref).stem)
        copies[COPY_SUFFIX.sub("", stem), Path(ref).suffix.lower()].append(ref)
        base = REV_SUFFIX.sub("", stem).strip(" _.-")
        if base:
            bases[base].append(ref)
        for field in ("doi", "documentid", "docid"):
            val = row["metadata"].get(field)
            if isinstance(val, str) and val.strip():
                identifiers[field, norm(val).strip()].append(ref)
    for sha, refs in hashes.items():
        if len(refs) > 1:
            index["duplicates"].append({"sha256": sha, "paths": refs})
            index["alias_candidates"].append({"basis": "sha256", "paths": refs, "sha256": sha})

    for (field, val), refs in identifiers.items():
        if len(refs) > 1:
            index["version_candidates"].append(dict(paths=refs, basis=field, evidence=val))
    for base, refs in bases.items():
        if len(refs) > 1 and any(REV_SUFFIX.search(Path(r).stem) for r in refs):
            index["version_candidates"].append(dict(paths=refs, basis="filename", evidence=base))
    for refs in copies.values():
        if len(refs) > 1 and len({files[p]["sha256"] for p in refs}) > 1:
            index["alias_candidates"].append(dict(paths=refs, basis="filename"))

    def resolve(path):
        if not isinstance(path, str):
            return []
        path = re.sub(r"^(?:/input/|\./)", "", path.strip().replace("\\", "/"))
        if path in files and path not in CONTROL:
            return [path]
        return names.get(path, [])

    def mentioned(body):
        body = as_text(body).replace("\\\\", "/")
        for p in files:
            if p in CONTROL:
                continue
            filename = Path(p).name
            for name in [p] + ([filename] if len(names[filename]) == 1 else []):
                if re.search(r"(?<![\w./-])(?:/input/|\./)?" + re.escape(name) + r"(?![\w/-])", body):
                    yield p
                    break

    mapped, unresolved = defaultdict(set), set()
    for row in index["alias_candidates"] + index["version_candidates"]:
        if row["basis"] != "record":
            continue
        row["paths"] = list(mentioned(row["evidence"]))
        if len(row["paths"]) != 2 and isinstance(row["evidence"], dict):
            target = first({key(k): v for k, v in row["evidence"].items()}, TARGET_FIELDS)
            if len(resolve(target)) == 1:
                row["paths"] = sorted(set(row["paths"] + resolve(target)))
    for row in index["alias_candidates"]:
        for name, dest in alias_pairs(row.get("evidence")):
            paths = resolve(dest)
            if name and isinstance(dest, str):
                row.setdefault("declarations", []).append(dict(alias=name, target=dest, paths=paths))
                mapped[name].update(paths)
                if not paths:
                    unresolved.add(name)
    index["alias_lookup"] = {name: sorted(paths) for name, paths in mapped.items()}
    index["alias_conflicts"] = sorted(name for name, paths in mapped.items()
                                      if len(paths) != 1 or name in unresolved or
                                      (name in files and name not in paths))

    for row in index["version_candidates"]:
        if row["basis"] != "record":
            continue
        # A mention suggests scope, not lineage. Never compare two different
        # papers solely because they are named in the same administrative note.
        body = as_text(row["evidence"])
        mentions = {alias: paths for alias, paths in index["alias_lookup"].items()
                    if re.search(r"(?<![a-zA-Z0-9_])"+re.escape(alias)+r"(?![a-zA-Z0-9_])", body)}
        if mentions:
            row["alias_mentions"] = mentions

    # Link only rows naming one physical file. Never pool all tags from a catalogue.
    for ref, f in files.items():
        if ref in CONTROL:
            continue
        for obj in f.get("metadata_records", []):
            if obj.get("scope") == "annotation":
                continue
            d = {key(k): v for k, v in obj["fields"].items()}
            matches = resolve(first(d, TARGET_FIELDS))
            if len(matches) == 1 and matches[0] != ref:
                files[matches[0]].setdefault("metadata_links", []).append(dict(source=ref, **obj))

    for a in index["annotations"]:
        f = files.get(a["path"])
        if not f:
            continue
        for field, value in facets(f["metadata"]).items():
            if not a.get(field) and not (field == "time" and (a.get("created") or a.get("modified"))):
                a[field] = value
                a.setdefault("inherited_fields", []).append(field)
        if a.get("line") and not a.get("context") and "pointer" not in a:
            raw = f.get("raw_text", f["text"])
            offsets = f.get("line_offsets", [])
            start, end = a["line"]-1, a["end_line"]
            if 0 <= start < len(offsets):
                a["context"] = raw[offsets[start]:offsets[end] if end < len(offsets) else None].rstrip("\r\n")

    compared = set()
    for row in index["version_candidates"]:
        # Long catalogues mentioning many documents are not pairwise relationships.
        refs = sorted(row["paths"])
        if row["basis"] == "record" and len(refs) != 2:
            continue
        for left, right in zip(refs, refs[1:]):
            if files[left]["sha256"] == files[right]["sha256"] or (left, right) in compared:
                continue
            compared.add((left, right))
            index["version_diffs"].append(compare_pair(files[left], files[right], anns))


def build(root):
    index = dict(version=VERSION, python=sys.version.split()[0], root=str(root),
                 scripts={p.name: file_hash(p) for p in
                          (Path(__file__), Path(__file__).with_name("verify_delivery.py"),
                           Path(__file__).with_name("document_formats.py"))},
                 case_id=None, output_contract=None, required_fields=[], directories=[], files=[],
                 annotations=[], duplicates=[], alias_candidates=[], version_candidates=[],
                 version_diffs=[], issues=[])
    for path, ref in walk(root, root, index):
        inspect_file(path, ref, index)
    if index["case_id"] is None or index["output_contract"] is None:
        add_issue(index, "case.json", "missing_contract", "Missing case_id or output_contract.",
                  "Check the original work order. Do not invent missing keys.")
    relate(index)
    index["summary"] = dict(
        files=len(index["files"]), directories=len(index["directories"]),
        input_files=sum(f["role"] == "input" for f in index["files"]),
        unique_input_hashes=len({f["sha256"] for f in index["files"] if f["role"] == "input" and f["sha256"]}),
        annotations=len(index["annotations"]), duplicates=len(index["duplicates"]),
        alias_candidates=len(index["alias_candidates"]), version_candidates=len(index["version_candidates"]),
        issues=len(index["issues"]), issue_counts=dict(Counter(i["code"] for i in index["issues"])))
    return index

def pdf_rgb(colors):
    """Preserve the source channels separately. CMYK here is a device approximation."""
    channels = colors.get("stroke") or colors.get("fill") or colors.get("text") or []
    if len(channels) == 1:
        return [float(channels[0])] * 3
    if len(channels) == 3:
        return list(map(float, channels))
    if len(channels) == 4:
        return [max(0.0, 1 - float(x) - float(channels[3])) for x in channels[:3]]


def pdf_text_color(appearance):
    """Read a FreeText default appearance, which can differ from its frame."""
    tokens = appearance.split()
    for i in reversed(range(len(tokens))):
        n = {"rg": 3, "g": 1, "k": 4}.get(tokens[i])
        if n and i >= n:
            try:
                return [float(v) for v in tokens[i-n:i]]
            except ValueError:
                pass
    return []


def pdf_page_text(page, lib):
    # An ordinary page.get_text() can include a FreeText annotation's own words.
    tp = page.get_displaylist(annots=False).get_textpage()
    if not hasattr(tp, "extractText"):
        tp = lib.TextPage(tp)
    return tp


def pdf_regions(page, lib, tp, quads, cache):
    """Keep quad order. Cross-check clipped words against unannotated glyphs."""
    if tp is None:
        return [], []
    if "lines" not in cache:
        cache["lines"] = [
            (lib.Rect(line["bbox"]), [c for s in line["spans"] for c in s["chars"]])
            for block in tp.extractRAWDICT()["blocks"] for line in block.get("lines", [])
        ]
    parts, word_boxes = [], []
    for quad in quads:
        # The display list uses rotated coordinates. Annotation rects and
        # get_text clips use the unrotated page, including on rotated pages.
        rotated = quad * page.rotation_matrix
        segments = []
        for box, chars in cache["lines"]:
            if not box.intersects(rotated.rect):
                continue
            line = []
            for c in chars:
                x0, y0, x1, y1 = c["bbox"]
                if lib.Point((x0+x1)/2, (y0+y1)/2) in rotated:
                    line.append(c["c"])
            if "".join(line).strip():
                segments.append("".join(line).strip())
        exact = "\n".join(segments)
        words = page.get_text("words", clip=quad.rect)
        candidate = " ".join(w[4] for w in words)
        if candidate and candidate == exact:
            parts.append(candidate)
            word_boxes.extend([*w[:5]] for w in words)
        else:
            # Partial words, overlaps, rotated baselines or multiple lines:
            # only retain characters whose centers lie inside this selection.
            parts.append(exact)
    return parts, word_boxes


def pdf_mupdf_page(page, lib, row, emit, warn):
    n = row["page"]
    row.update(rotation=page.rotation, crop_box=list(page.cropbox), label=page.get_label())
    tp, cache = None, {}
    try:
        tp = pdf_page_text(page, lib)
        row["text"] = tp.extractText()
    except Exception as e:
        warn("text_error", str(e), "Inspect the page and retry with another reader.", n)
    for a in page.annots():
        try:
            kind, info = a.type[1], a.info
            colors = dict(a.colors)
            if kind == "FreeText":
                colors["text"] = pdf_text_color(page.parent.xref_get_key(a.xref, "DA")[1])
            rect, points = a.rect, a.vertices or []
            selected = kind in {"Highlight", "Underline", "StrikeOut", "Squiggly"}
            quotes, context, boxes = [], "", []
            try:
                if selected and points and len(points) % 4 == 0:
                    quads = [lib.Quad(points[i:i+4]) for i in range(0, len(points), 4)]
                    if any(not q.is_convex for q in quads):
                        raise ValueError("non-convex QuadPoints")
                    quotes, boxes = pdf_regions(page, lib, tp, quads, cache)
                elif not rect.is_empty:
                    parts, _ = pdf_regions(page, lib, tp, [rect.quad], cache)
                    context = "\n".join(parts)
            except Exception as e:
                warn("anchor_error", f"xref {a.xref}: {e}", "Inspect the annotation geometry.", n)
            if selected and (not quotes or not all(quotes)):
                warn("unanchored", f"{kind} xref {a.xref} lacks a complete text selection.",
                     "Reopen each quad. Do not substitute a nearby line.", n)
            emit(type=kind, page=n, rect=list(rect), vertices=points, color=pdf_rgb(colors),
                 quad_points=points if selected else [],
                 raw_colors=colors, opacity=a.opacity, flags=a.flags, xref=a.xref,
                 source_id=info.get("id"), author=info.get("title"), subject=info.get("subject"),
                 created=info.get("creationDate"), modified=info.get("modDate"),
                 comment=info.get("content", ""), quote="\n".join(quotes).strip(),
                 quad_text=quotes, word_boxes=boxes, region_text=context)
        except Exception as e:
            warn("annotation_error", f"xref {a.xref}: {e}", "Reopen this annotation.", n)


def pdf_pypdf_page(page, row, emit, warn):
    n = row["page"]
    row.update(rotation=int(page.get("/Rotate", 0)), crop_box=list(map(float, page.cropbox)))
    try:
        row["text"] = page.extract_text() or ""
    except Exception as e:
        warn("text_error", str(e), "Retry the page with PyMuPDF.", n)
    for ref in page.get("/Annots", []) and page["/Annots"] or []:
        try:
            a = ref.get_object()
            kind = str(a.get("/Subtype", "")).lstrip("/")
            if kind in ("Popup", "Link", "Widget"):
                continue
            def get(key):
                return str(a[key]) if key in a else ""

            def numbers(key):
                return list(map(float, a[key])) if key in a else []

            def pairs(values):
                return list(zip(values[::2], values[1::2]))

            colors = {"stroke": numbers("/C"), "fill": numbers("/IC"),
                      "text": pdf_text_color(get("/DA"))}
            points = pairs(numbers("/QuadPoints") or numbers("/Vertices"))
            if "/InkList" in a:
                points = [pairs(list(map(float, line))) for line in a["/InkList"]]
            emit(type=kind, page=n, rect=numbers("/Rect"), vertices=points,
                 quad_points=pairs(numbers("/QuadPoints")),
                 color=pdf_rgb(colors), raw_colors=colors, xref=getattr(ref, "idnum", None),
                 source_id=get("/NM"), author=get("/T"), subject=get("/Subj"),
                 created=get("/CreationDate"), modified=get("/M"), comment=get("/Contents"),
                 quote="", region_text="")
        except Exception as e:
            warn("annotation_error", str(e), "Retry this annotation with PyMuPDF.", n)


def extract_pdf(path, record, emit, issue):
    """Read one document without changing it. One broken page does not stop later pages."""
    record.update(status="ok", text="", pages=[], metadata={})

    def warn(code, detail, recovery, page=None):
        if record["status"] == "ok":
            record["status"] = "partial"
        issue(code, detail, recovery, page)

    def read_pages(count, read):
        if not count:
            raise ValueError("No PDF pages")
        for i in range(count):
            row = {"page": i + 1, "text": ""}
            record["pages"].append(row)
            try:
                read(i, row)
            except Exception as e:
                warn("page_error", str(e), "Reopen this page from a verified copy.", i + 1)
            if not row["text"].strip():
                warn("no_text", "No extracted text. Possible scan, blank or unreadable page.",
                     "Inspect visually. If authorized, OCR a copy and verify coordinates.", i + 1)
        record["text"] = "\f".join(p["text"] for p in record["pages"])

    def locked():
        record["status"] = "encrypted"
        warn("encrypted", "PDF requires access.", "Obtain an authorized readable copy.")

    try:
        try:
            import pymupdf as lib
        except ImportError:
            import fitz as lib
        doc = lib.open(str(path))
    except Exception as e:
        reason, missing = str(e), isinstance(e, (ImportError, AttributeError))
    else:
        try:
            with doc:
                record.update(backend="pymupdf", backend_version=getattr(lib, "VersionBind", ""),
                              coord_space="unrotated PyMuPDF points, top-left, y down")
                if doc.needs_pass:
                    return locked()
                if not doc.is_pdf:
                    raise ValueError("Not a PDF")
                record.update(metadata=doc.metadata or {}, pdf_permissions=doc.permissions)
                if doc.is_repaired:
                    warn("repaired", "Parser repaired damaged PDF structures in memory.",
                         "Compare against a verified copy before using anchors.")
                read_pages(len(doc), lambda i, r: pdf_mupdf_page(doc[i], lib, r, emit, warn))
                return
        except Exception as e:
            reason, missing = str(e), False
    try:
        import pypdf
        with path.open("rb") as stream:
            record.update(backend="pypdf", backend_version=pypdf.__version__,
                          coord_space="PDF default user space, y up, raw box offsets")
            reader = pypdf.PdfReader(stream, strict=False)
            if reader.is_encrypted:
                return locked()
            warn("pdf_fallback", "PyMuPDF unavailable or failed: " + reason,
                 "Use PyMuPDF to verify coordinates and recover selected text.")
            record["metadata"] = {k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()}
            read_pages(len(reader.pages), lambda i, r: pdf_pypdf_page(reader.pages[i], r, emit, warn))
    except Exception as e:
        unavailable = missing and isinstance(e, ImportError)
        record["status"] = "unavailable" if unavailable else "damaged"
        warn(record["status"], f"PyMuPDF: {reason}. pypdf: {e}",
             "Install a PDF reader." if unavailable else "Check file integrity and restore a readable copy.")


def calendar_day(value):
    """Compare recorded calendar dates, without guessing missing time zones."""
    m = re.match(r"(?:D:)?(\d{4})[-/]?(\d{2})[-/]?(\d{2})", as_text(value).strip())
    if m:
        try:
            return date(*map(int, m.groups())).isoformat()
        except ValueError:
            pass


def phrase(value):
    return " ".join(norm(value).split())


def members(value):
    if not isinstance(value, list):
        value = re.split(r"[,，;；|]", as_text(value))
    return {phrase(s) for s in value}


def locate(text, query):
    """Display a short window only. The index retains the full original text."""
    normalized = phrase(text)
    pos = normalized.find(query)
    if pos < 0:
        return
    raw = as_text(text)
    if len(raw) <= 300:
        return raw
    # The displayed snippet collapses spacing, never the stored original.
    compact = " ".join(raw.split())
    if len(normalized) != len(compact):
        # Keep source spelling when case folding or compatibility forms expand.
        count = 0
        for offset, char in enumerate(compact):
            count += len(norm(char))
            if count > pos:
                pos = offset
                break
    left, right = max(0, pos-90), pos+len(query)+120
    return ("…" if left else "") + compact[left:right] + ("…" if right < len(compact) else "")


def body_lines(f):
    if "pages" in f:
        for page in f["pages"]:
            for n, line in enumerate(page["text"].splitlines(), 1):
                yield {"page": page["page"], "line": n}, line
    elif "visible_lines" in f:
        for n, line in f["visible_lines"].items():
            yield {"line": int(n)}, line
    else:
        for n, line in enumerate(re.split(r"\r\n?|\n", f["text"]), 1):
            yield {"line": n}, line


def search_index(index, query, notes_path=None, source=None, tag=None, topic=None, entity=None,
                 kind=None, color=None, since=None, until=None):
    q = phrase(query)
    src = re.sub(r"^(?:/input/|\./)", "", source.replace("\\", "/")) if source else None
    filters = dict(source=source, tag=tag, topic=topic, entity=entity, kind=kind,
                   color=color, since=since, until=until)
    filters = {k: v for k, v in filters.items() if v is not None}
    files = {f["path"]: f for f in index["files"] if f["role"] != "control"}
    warnings, hits = [], []
    if src and src not in files and src in index.get("alias_conflicts", []):
        warnings.append(f"ambiguous_source: {src}. Check missing or conflicting alias targets.")
        src = None
    if src and src not in files:
        choices = index.get("alias_lookup", {}).get(src)
        if choices is None:
            choices = [p for p in files if Path(p).name == src]
        if len(choices) == 1:
            src = choices[0]
            warnings.append(f"source_resolved: {source} -> {src}. Verify the declaration against the file.")
        elif choices:
            warnings.append(f"ambiguous_source: {choices}. Specify one relative path.")
            src = None  # Keep the requested filter active even when ambiguous.
    rgb = color_rgb(color) if color else None

    def accepts(a):
        if source and (src is None or (src != (a.get("path") or a.get("source")) and
                                      src not in (a.get("paths") or []))):
            return False
        if kind and phrase(kind) != phrase(a.get("kind") or a.get("type")):
            return False
        if color:
            actual = color_rgb(a.get("color"))
            equal = rgb and actual and max(abs(x-y) for x, y in zip(actual, rgb)) <= 0.5/255
            if phrase(color) in {"green", "绿色"} and actual == [0, 1, 0]:
                equal = True
            if not equal and phrase(color) != phrase(a.get("raw_color") or a.get("color")):
                return False
        attrs = facets(a)
        if tag and phrase(tag).strip("#") not in members(attrs.get("tags")):
            return False
        if entity and phrase(entity) not in members(attrs.get("entities")):
            return False
        if topic and phrase(topic) not in members(attrs.get("topic")):
            return False
        if since or until:
            when = calendar_day(attrs.get("time"))
            if not when or (since and when < since) or (until and when > until):
                return False
        return True

    def consider(hit_type, obj, fields, extra=None):
        if not accepts(obj):
            if hit_type != "annotation":
                return
            # A joined row may fill absent fields but never override an annotation.
            for row in files[obj["path"]].get("metadata_links", []):
                candidate = dict(obj)
                for k, value in facets(row["fields"]).items():
                    if not candidate.get(k) and not (k == "time" and (obj.get("created") or obj.get("modified"))):
                        candidate[k] = value
                if accepts(candidate):
                    extra, obj = {"catalogue": row}, candidate
                    break
            else:
                return
        for field in fields:
            value = obj.get(field)
            if not value:
                continue
            snippet = locate(value, q)
            if snippet is not None:
                break
        else:
            if q:
                return
            field, snippet = None, ""
        evidence = {k: obj[k] for k in ("id", "content_id", "path", "source", "sha256", "page",
                    "rect", "quad_points", "line", "end_line", "column", "pointer", "row", "paragraph",
                    "inherited_fields", "reported_source", "reported_page", "type", "kind", "quote", "comment", "annotation_ids",
                    "tags", "entities", "topic", "color", "raw_color", "created", "modified", "time", "author")
                    if obj.get(k) is not None}
        hits.append(dict(**evidence, hit_type=hit_type, matched_field=field, snippet=snippet, **(extra or {})))

    if notes_path:
        data = json.loads(notes_path.read_text(encoding="utf-8-sig"))
        notes = data.get("notes", []) if isinstance(data, dict) else data
        if isinstance(notes, list):
            for n in notes:
                if isinstance(n, dict):
                    consider("note", n, list(n), {"note": n})
    else:
        for a in index["annotations"]:
            if a["path"] not in files:
                continue
            consider("annotation", a, ("quote", "comment", "region_text", "author", "topic", "tags", "entities"))
        if not kind and not color:
            for p, f in files.items():
                if source and p != src:
                    continue
                base = dict(path=p, sha256=f["sha256"], **facets(f["metadata"]))
                for row in f.get("metadata_records", []):
                    values = row["fields"]
                    obj = {**base, **facets(values), **row}
                    consider("metadata", obj, ["fields"])
                # Only apply catalogue facets from one unambiguous source row at a time.
                candidates = [base] + [{**facets(row["fields"]), **base, "catalogue": row}
                                       for row in f.get("metadata_links", [])]
                scope = next((b for b in candidates if accepts(b)), None)
                if scope is None:
                    continue
                if not q:
                    consider("file", scope, [], {"catalogue": scope.get("catalogue")})
                    continue
                for pos, line in body_lines(f):
                    snippet = locate(line, q)
                    if snippet is not None:
                        hits.append(dict(hit_type="text", snippet=snippet, matched_field="text", **scope, **pos))
    if not hits:
        warnings.append("low_recall: no match. Check spelling, aliases, date coverage and filters separately.")
    unread = [p for p, f in files.items() if f["status"] != "ok" and (not source or p == src)]
    if unread:
        warnings.append("low_recall: incomplete extraction. Check issues before answering.")
    if hits:
        warnings.append("possible_false_positive: check context, negation, versions and duplicate hashes. "
                        "Lexical hits are not independent findings.")
    return dict(query=query, filters=filters, count=len(hits), hits=hits, incomplete_sources=unread,
                warnings=warnings)


def write_atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".idx-", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def beneath(path, parent):
    return path == parent or parent in path.parents


def workspace_path(path, root):
    resolved = (root / path).resolve()
    if not beneath(resolved, root):
        raise ValueError(f"Path is outside {root}")
    return resolved


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="Work directory only")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--search", nargs="?", const="", help="Query the work index or a notes snapshot")
    mode.add_argument("--check-copy", nargs=2, type=Path, metavar=("SOURCE", "WORK_COPY"),
                      help="Compare a file under input to an existing copy under work, read only")
    ap.add_argument("--notes", type=Path, help="Notes JSON snapshot under work")
    ap.add_argument("--source", help="Relative path, unique basename or declared alias")
    for field in ("tag", "topic", "entity", "color"):
        ap.add_argument("--"+field)
    ap.add_argument("--kind", "--type", help="Annotation type or note kind")
    ap.add_argument("--since", type=date.fromisoformat, help="Inclusive start, YYYY-MM-DD")
    ap.add_argument("--until", type=date.fromisoformat, help="Inclusive end, YYYY-MM-DD")
    ap.add_argument("--time", type=date.fromisoformat, help="One recorded day, YYYY-MM-DD")
    args = ap.parse_args()
    if args.search is None and any((args.source, args.tag, args.topic, args.entity, args.kind,
                                    args.color, args.since, args.until, args.time, args.notes)):
        ap.error("Use --search with filters or --notes")
    inp, work = args.input.resolve(), args.out.resolve()
    reserved = [Path("/app/output").absolute(), Path("/input").resolve()]
    if (beneath(work, inp) or any(beneath(work, path) for path in reserved)
            or beneath(inp, reserved[0])
            or any(p.name.casefold() == "output" and p.parent.name.casefold() == "app"
                   for root in (work, inp) for p in (root, *root.parents))):
        ap.error("Use a separate work directory outside input and output")
    if not inp.is_dir():
        ap.error("Input directory is unavailable")
    idx_path = work / INDEX
    try:
        if args.check_copy:
            src, dst = args.check_copy
            left = file_hash(workspace_path(src, inp))
            right = file_hash(workspace_path(dst, work))
            res = dict(source=str(src), work_copy=str(dst), source_sha256=left, target_sha256=right,
                       equal=left == right)
        elif args.search is not None:
            index = json.loads(workspace_path(INDEX, work).read_text(encoding="utf-8-sig"))
            if index["root"] != str(inp):
                ap.error("Index belongs to another input. Rebuild it first.")
            notes = workspace_path(args.notes, work) if args.notes else None
            since, until = args.time or args.since, args.time or args.until
            if since and until and since > until:
                ap.error("Invalid date range")
            res = search_index(index, args.search, notes, args.source, args.tag, args.topic,
                               args.entity, args.kind, args.color,
                               since and since.isoformat(), until and until.isoformat())
        else:
            index = build(inp)
            write_atomic(idx_path, index)
            res = dict(index=str(idx_path), case_id=index["case_id"], required_fields=index["required_fields"],
                       **index["summary"])
    except (OSError, ValueError) as e:
        ap.error(str(e))
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
