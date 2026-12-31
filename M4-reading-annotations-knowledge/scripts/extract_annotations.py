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
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from verify_delivery import contract_fields


VERSION = "1.0.0"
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
            "topic subjects collection project version revision alias aliases status "
            "标题 作者 题名 来源 日期 时间 年份 版本 别名 标签 主题 实体 项目").split())
ALIAS = re.compile(r"alias|canonical|alternate.?name|same.?as|duplicate.?of|别名|别称|规范名|同名", re.I)
VER = re.compile(r"version|revision|supersed|replac(?:ed|es)|previous|current|prior.?file|"
                 r"old.?file|new.?file|版本|修订|旧版|新版|替换|前版|后版|变更", re.I)
MARK = re.compile(r"==(?!=)(.+?)==|(?P<note>\[\s*(?:note|comment|annotation|批注|注释|笔记)\s*\]\s*[:：]?\s*)(?P<body>.+)", re.I)
COMMENT = "comment comments note notes annotationcomment body 批注 评语 笔记 注释"
QUOTE = "quote quotation exact highlight highlightedtext annotationtext excerpt selectedtext selection 原文 高亮 摘录"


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

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.ignored.append(tag)
        if self.ignored:
            return
        a = {k: v or "" for k, v in attrs}
        if tag in self.breaks:
            self.parts.append("\n")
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
        for item in self.opened:
            item[-1].append(data)
        if not self.opened and ("==" in data or "[" in data or ">" in data):
            marked_lines(data, self.emit, self.getpos()[0], {"html_offset": self.getpos()[1]})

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
                self.emit(type=kind, line=line, column=col+1, html_tag=tag, attributes=a,
                          quote="" if kind == "Note" and not note else body,
                          comment=note or (body if kind == "Note" else ""),
                          color=color_rgb(color), raw_color=color, author=a.get("data-author"),
                          created=a.get("datetime") or a.get("data-time"), tags=tags(a.get("data-tags")))
            return


def pointer(s):
    return str(s).replace("~", "~0").replace("/", "~1")


def structured(obj, record, emit, hint, location="", row=None, in_notes=False):
    if isinstance(obj, list):
        for i, child in enumerate(obj):
            structured(child, record, emit, hint, location+"/"+str(i), row, in_notes)
        return
    loc = {"pointer": location} if row is None else {"row": row}
    if not isinstance(obj, dict):
        if isinstance(obj, str):
            if in_notes:
                emit(type="Note", comment=obj, **loc)
            else:
                marked_lines(obj, emit, extra=loc)
        return
    d = {key(k): v for k, v in obj.items()}
    flat = {k: v for k, v in obj.items() if not isinstance(v, dict) and
            (not isinstance(v, list) or not any(isinstance(x, (list, dict)) for x in v))}
    fields = " ".join(str(k) for k in flat)
    if ALIAS.search(fields) or VER.search(fields):
        hint(fields, flat, loc)
    md = {k: v for k, v in flat.items() if key(k) in META}
    if md:
        record.setdefault("metadata_records", []).append({**loc, "fields": md})
    if not location and row is None:
        for k, v in md.items():
            add_metadata(record, k, v)
    kind = first(d, "annotationtype subtype type kind 类型")
    quote = first(d, QUOTE)
    note = first(d, COMMENT)
    explicit = re.search(r"highlight|underline|strikeout|freetext|ink\b|sticky|^text$|note|高亮|划线|便签", as_text(kind), re.I)
    annotated = in_notes or explicit or quote is not None or note is not None
    if annotated:
        body = first(d, "text content value annotation 文本 内容")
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
                 raw_color=color, tags=tags(first(d, "tags tag keywords 标签")),
                 created=first(d, "created dateadded date time timestamp 创建时间 日期"),
                 modified=first(d, "modified datemodified updated 修改时间"),
                 reported_page=first(d, "page pagenumber pagelabel pageindex 页码"),
                 reported_rect=first(d, "rect position annotationposition coordinates 坐标"),
                 reported_source=first(d, "source file path document 文献 来源"),
                 original_id=first(d, "id key annotationid"), fields=flat, **loc)
    for k, val in obj.items():
        k1 = key(k)
        child = location + "/" + pointer(k)
        if record["path"] == "case.json" and k1 in {"outputcontract", "instructions", "task", "questions", "queries", "searches"}:
            continue
        if isinstance(val, dict) and (ALIAS.search(k) or VER.search(k)):
            hint(k, {k: val}, {"pointer": child})
        is_notes = k1 in {"annotations", "notes", "comments", "highlights", "annotation", "批注", "摘录", "笔记"}
        if isinstance(val, (dict, list)) or (isinstance(val, str) and
                (("==" in val or "[" in val or val.startswith("> ")) or (is_notes and not annotated))):
            structured(val, record, emit, hint, child, row, is_notes)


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


def extract_text(path, record, emit, hint):
    text, encoding = read_text(path)
    record.update(text=text, encoding=encoding, backend="stdlib")
    ext = path.suffix.lower()
    if ext in {".json", ".jsonl", ".ndjson"}:
        if ext == ".json":
            data = json.loads(text)
            structured(data, record, emit, hint)
            if "\\u" in text:
                record["decoded_text"] = as_text(data)
            if record["path"] == "case.json":
                return data
        else:
            for n, raw in enumerate(text.splitlines(), 1):
                if raw.strip():
                    structured(json.loads(raw), record, emit, hint, row=n)
    elif ext in {".csv", ".tsv"}:
        try:
            sep = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            sep = "\t" if ext == ".tsv" else ","
        rows = csv.DictReader(io.StringIO(text, newline=""), delimiter=sep)
        for n, obj in enumerate(rows, 2):
            if None in obj:
                obj["unmapped_values"] = obj.pop(None)
            structured(obj, record, emit, hint, row=n)
    elif ext in {".html", ".htm", ".xhtml"} or re.search(r"(?i)^\s*<(?:!doctype html|html\b)", text):
        parser = Clip(record, emit)
        parser.feed(text)
        parser.close()
        while parser.opened:
            parser.ignored.clear()
            parser.handle_endtag(parser.opened[-1][0])
        record["text"] = "".join(parser.parts)
    else:
        if record["path"] not in CONTROL:
            marked_lines(text, emit)
        for n, raw in enumerate(text.splitlines(), 1):
            match = re.match(r"^\s*[-*]*\s*([^:=：]{1,32})\s*[:=：]\s*(.+)", raw)
            if match and key(match[1]) in META:
                add_metadata(record, match[1], match[2].strip())
            if raw.startswith("# ") and not record["metadata"].get("title"):
                add_metadata(record, "heading", raw[2:].strip())
            if record["path"] not in CONTROL and (ALIAS.search(raw) or VER.search(raw)):
                hint(raw, raw, {"line": n})
            elif n <= 100 and raw.strip() and (ALIAS.search(path.stem) or VER.search(path.stem)):
                hint(path.stem, raw, {"line": n})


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
        elif ext in TEXT_EXT:
            case = extract_text(path, record, emit, hint)
            if ref == "case.json" and isinstance(case, dict):
                index["case_id"] = case.get("case_id")
                index["output_contract"] = case.get("output_contract")
                index["required_fields"] = contract_fields(index["output_contract"])
        else:
            record["status"] = "unsupported"
            issue("unsupported", f"Inventory only: {ext}", "Use an authorized native reader or export.")
        if path.stat().st_mtime_ns != info.st_mtime_ns:
            record["status"] = "partial"
            issue("source_changed", "Modified during extraction.", "Re-hash and re-extract a stable copy.")
    except OSError as e:
        record["status"] = "unreadable"
        issue("unreadable", str(e), "Check access and obtain a verified readable copy.")
    except Exception as e:
        record["status"] = "partial"
        issue("parse_error", f"{type(e).__name__}: {e}", "Inspect encoding and format, then retry this source.")


REV_SUFFIX = re.compile(r"(?:[ _.-]*(?:v(?:er(?:sion)?)?|rev(?:ision)?|r)[ _.-]*\d+(?:\.\d+)*"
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


def relate(index):
    files = {r["path"]: r for r in index["files"] if r["sha256"]}
    anns = {a["id"]: a for a in index["annotations"]}
    hashes, names, identifiers, bases = (defaultdict(list) for _ in range(4))
    for ref, row in files.items():
        hashes[row["sha256"]].append(ref)
        if ref in CONTROL:
            continue
        names[Path(ref).name].append(ref)
        stem = norm(Path(ref).stem)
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
    for row in index["alias_candidates"] + index["version_candidates"]:
        if row["basis"] == "record":
            body = as_text(row["evidence"]).replace("\\\\", "/")
            row["paths"] = [p for p in files if p not in CONTROL and
                            (p in body or (len(names[Path(p).name]) == 1 and Path(p).name in body))]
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
                          (Path(__file__), Path(__file__).with_name("verify_delivery.py"))},
                 case_id=None, output_contract=None, required_fields=[], directories=[], files=[],
                 annotations=[], duplicates=[], alias_candidates=[], version_candidates=[],
                 version_diffs=[], issues=[])
    for path, ref in walk(root, root, index):
        inspect_file(path, ref, index)
    if index["case_id"] is None or index["output_contract"] is None:
        add_issue(index, "case.json", "missing_contract", "Missing case_id or output_contract.",
                  "Check the original work order. Do not invent missing keys.")
    relate(index)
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


def search_index(index, query, notes_path=None, source=None, tag=None, topic=None, entity=None, kind=None):
    q = norm(query).strip()
    src_f = source.replace("\\", "/") if source else None
    tag_f = norm(tag).strip() if tag else None
    top_f = norm(topic).strip() if topic else None
    ent_f = norm(entity).strip() if entity else None
    kind_f = norm(kind).strip() if kind else None
    hits = []
    if notes_path is not None:
        raw = json.loads(Path(notes_path).read_text(encoding="utf-8-sig"))
        note_list = raw.get("notes", raw) if isinstance(raw, dict) else raw
        if isinstance(note_list, list):
            for n in note_list:
                if not isinstance(n, dict):
                    continue
                if src_f and n.get("path") != src_f and src_f not in as_text(n.get("source")):
                    continue
                if tag_f and not any(tag_f == norm(t).strip() for t in (n.get("tags") or [])):
                    continue
                if top_f and top_f not in norm(n.get("topic", "")):
                    continue
                if ent_f and not any(ent_f in norm(e) for e in (n.get("entities") or [])):
                    continue
                if kind_f and kind_f != norm(n.get("kind", "")).strip():
                    continue
                blob = norm(json.dumps(n, ensure_ascii=False))
                if not q or q in blob:
                    hits.append(dict(hit_type="note", **n))
        return dict(query=query, count=len(hits), hits=hits)

    for a in index.get("annotations", []):
        if src_f and a.get("path") != src_f:
            continue
        if tag_f and not any(tag_f == norm(t).strip() for t in (a.get("tags") or [])):
            continue
        if kind_f and kind_f != norm(a.get("type", "")).strip():
            continue
        blob = norm(" ".join(as_text(a.get(k)) for k in ("quote", "comment", "context", "region_text", "author", "path")))
        if not q or q in blob:
            hits.append(dict(hit_type="annotation", id=a["id"], path=a["path"], page=a.get("page"),
                             type=a.get("type"), quote=a.get("quote"), comment=a.get("comment")))
    if not hits:
        for f in index.get("files", []):
            if f.get("role") == "control" or (src_f and f.get("path") != src_f):
                continue
            if q and q in norm(f.get("text", "")):
                hits.append(dict(hit_type="file", path=f["path"], sha256=f.get("sha256")))
    return dict(query=query, count=len(hits), hits=hits)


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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--search", help="Search existing index or notes JSON without modifying files")
    ap.add_argument("--notes", type=Path, help="Optional structured notes JSON / result.json to search")
    ap.add_argument("--source", help="Filter search by relative file path")
    ap.add_argument("--tag", help="Filter search by tag")
    ap.add_argument("--topic", help="Filter search by topic")
    ap.add_argument("--entity", help="Filter search by entity")
    ap.add_argument("--kind", help="Filter search by note/annotation kind")
    args = ap.parse_args()
    idx_path = args.out.resolve() / INDEX
    if args.search is not None:
        index = json.loads(idx_path.read_text(encoding="utf-8-sig")) if idx_path.is_file() else {}
        res = search_index(index, args.search, args.notes, args.source, args.tag, args.topic, args.entity, args.kind)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    inp, out = args.input.resolve(), args.out.resolve()
    if inp == out or inp in out.parents:
        raise ValueError("--out must be a separate work directory outside --input")
    index = build(inp)
    write_atomic(idx_path, index)
    summary = dict(
        index=str(idx_path),
        case_id=index["case_id"],
        required_fields=index["required_fields"],
        files=len(index["files"]),
        annotations=len(index["annotations"]),
        duplicates=len(index["duplicates"]),
        version_candidates=len(index["version_candidates"]),
        issues=len(index["issues"]),
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
