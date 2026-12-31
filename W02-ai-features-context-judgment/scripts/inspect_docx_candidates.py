"""Read manuscript evidence and candidate labels. Never infer a verdict or number."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import tempfile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


def tag(element):
    return element.tag.rsplit("}", 1)[-1]


def attr(element, key):
    return next((v for k, v in element.attrib.items() if k.rsplit("}", 1)[-1] == key), "")


def children(element):
    """Use only one branch of Word's compatibility wrappers."""
    if tag(element) == "AlternateContent":
        return list(element)[:1]
    return element


def tokens(element, color=None):
    name = tag(element)
    if name in {"del", "moveFrom", "pPr", "rPr", "instrText", "delText"}:
        return
    if name == "r":
        for props in element:
            if tag(props) == "rPr":
                for prop in props:
                    if tag(prop) == "highlight":
                        color = attr(prop, "val")
    if name in {"commentRangeStart", "commentRangeEnd", "commentReference",
                "footnoteReference", "endnoteReference"}:
        yield name, attr(element, "id"), None
    elif name == "t":
        yield "text", element.text or "", color
    elif name in SPECIAL:
        yield "text", SPECIAL[name], color
    elif name not in {"p", "tbl"}:
        for child in children(element):
            yield from tokens(child, color)


SPECIAL = {"tab": "\t", "ptab": "\t", "br": "\n", "cr": "\n",
           "noBreakHyphen": "\u2011", "softHyphen": "\u00ad"}


def runs(paragraph):
    for child in paragraph:
        yield from tokens(child)


def text_boxes(node):
    for child in children(node):
        if tag(child) == "txbxContent":
            yield child
        elif tag(child) not in {"del", "moveFrom"}:
            yield from text_boxes(child)


def block_text(element):
    return "\n".join("".join(s for kind, s, _ in runs(p) if kind == "text")
                     for p in element.iter() if tag(p) == "p")


def new_document(source):
    return dict(source=source, paragraphs=[], tables=[], comments=[], highlights=[])


def span(p, start, end):
    return dict(paragraph_id=p["id"], start=start, end=end, text=p["text"][start:end])


def read_story(doc, xml, part, comments, warnings, heading_styles):
    ps = doc["paragraphs"]
    active, points = {}, {}
    first = len(ps)

    def marker(kind, cid, i, offset):
        record = comments.setdefault(cid, dict(id=cid, text="", ranges=[]))
        if kind == "commentRangeStart":
            active[cid] = (i, offset)
        elif kind == "commentRangeEnd" and cid in active:
            start, left = active.pop(cid)
            segments = [span(ps[n], left if n == start else 0,
                             offset if n == i else len(ps[n]["text"]))
                        for n in range(start, i + 1)]
            record["ranges"].append(dict(segments=segments,
                                         quote="\n".join(s["text"] for s in segments)))
        else:
            points.setdefault(cid, (i, offset))

    def visit(node, table="", row=None, cell=None, note=None):
        name = tag(node)
        if name in {"del", "moveFrom"}:
            return
        if name in {"footnote", "endnote"}:
            note = name + ":" + attr(node, "id")
        elif name == "tbl":
            table = "T" + str(len(doc["tables"]) + 1)
            doc["tables"].append(dict(id=table, part=part, rows=[]))
            row = cell = None
        elif name == "tr" and table:
            rows = doc["tables"][int(table[1:]) - 1]["rows"]
            rows.append([])
            row, cell = len(rows), None
        elif name == "tc" and row:
            cells = doc["tables"][int(table[1:]) - 1]["rows"][row - 1]
            cells.append([])
            cell = len(cells)
        elif name == "p":
            p = dict(id="P" + str(len(ps) + 1), part=part, text="")
            if note:
                p["note"] = note
            for props in node:
                if tag(props) == "pPr":
                    for prop in props:
                        val = attr(prop, "val")
                        if tag(prop) == "pStyle":
                            p["style"] = val
                            if val in heading_styles or is_heading_style(val):
                                p["heading"] = True
                                match = re.search("[1-9]$", val)
                                level = heading_styles.get(val, int(match[0]) if match else 1)
                                if level > 1:
                                    p["heading_level"] = level
                        if tag(prop) == "outlineLvl" and val.isdigit() and int(val) < 9:
                            p["heading"] = True
                            p["heading_level"] = int(val) + 1
            ps.append(p)
            if cell:
                p["table"] = f"{table}/R{row}/C{cell}"
                doc["tables"][int(table[1:]) - 1]["rows"][row - 1][cell - 1].append(p["id"])
            chunks, marks, highlights = [], [], []
            pos = 0
            for kind, s, color in runs(node):
                if kind in {"footnoteReference", "endnoteReference"}:
                    p.setdefault("note_refs", []).append(
                        dict(note=kind[:-9] + ":" + s, offset=pos))
                    continue
                if kind != "text":
                    marks.append((kind, s, pos))
                    continue
                if not s:
                    continue
                end = pos + len(s)
                if color and color != "none":
                    if highlights and highlights[-1][1:] == [pos, color]:
                        highlights[-1][1] = end
                    else:
                        highlights.append([pos, end, color])
                chunks.append(s)
                pos = end
            p["text"] = "".join(chunks)
            for a, b, color in highlights:
                doc["highlights"].append(dict(span(p, a, b), color=color))
            for kind, cid, offset in marks:
                marker(kind, cid, len(ps) - 1, offset)
            # Text boxes have their own paragraphs, not part of the parent run text.
            for box in text_boxes(node):
                visit(box, note=note)
            return
        elif name in {"commentRangeStart", "commentRangeEnd", "commentReference"}:
            cid = attr(node, "id")
            if name == "commentRangeStart":
                active[cid] = (len(ps), 0)
            elif len(ps) > first:
                marker(name, cid, len(ps) - 1, len(ps[-1]["text"]))
            return
        for child in children(node):
            visit(child, table, row, cell, note)

    visit(xml)
    for cid, (i, offset) in {**points, **active}.items():
        c = comments.setdefault(cid, dict(id=cid, text="", ranges=[]))
        if not c["ranges"] and i < len(ps):
            c["point"] = span(ps[i], offset, offset)
        if cid in active:
            warnings.append(f"{doc['source']} 批注 {cid} 缺少范围终点")


def is_heading_style(name):
    return re.fullmatch(r"(?:heading|标题)\s*[1-9]?", name, re.I)


def read_docx(path, source, warnings):
    doc = new_document(source)
    records = {}
    with ZipFile(path) as archive:
        parts = archive.namelist()
        heading_styles = {}
        if "word/styles.xml" in parts:
            try:
                for style in ET.fromstring(archive.read("word/styles.xml")):
                    if tag(style) != "style":
                        continue
                    for prop in style.iter():
                        val = attr(prop, "val")
                        if tag(prop) == "name" and is_heading_style(val):
                            level = re.search("[1-9]$", val)
                            heading_styles[attr(style, "styleId")] = int(level[0]) if level else 1
                        if tag(prop) == "outlineLvl" and val.isdigit() and int(val) < 9:
                            heading_styles[attr(style, "styleId")] = int(val) + 1
            except (ET.ParseError, BadZipFile) as err:
                warnings.append(f"{source} 标题样式读取失败 {err}")
        if "word/comments.xml" in parts:
            try:
                root = ET.fromstring(archive.read("word/comments.xml"))
                for item in root:
                    if tag(item) == "comment":
                        cid = attr(item, "id")
                        records[cid] = dict(id=cid, text=block_text(item), ranges=[],
                                            author=attr(item, "author"))
            except (ET.ParseError, BadZipFile) as err:
                warnings.append(f"{source} 批注损坏，需回查原件 {err}")
        stories = ["word/document.xml"] + sorted(
            x for x in parts if re.fullmatch(r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml", x))
        for part in stories:
            try:
                read_story(doc, ET.fromstring(archive.read(part)), part, records, warnings,
                           heading_styles)
            except (KeyError, ET.ParseError, BadZipFile) as err:
                warnings.append(f"{source} 无法读取 {part} {err}")
    notes = {}
    for p in doc["paragraphs"]:
        if "note" in p:
            notes.setdefault(p["note"], []).append(p["id"])
    for p in doc["paragraphs"]:
        for ref in p.get("note_refs", []):
            ref["paragraph_ids"] = notes.get(ref["note"], [])
            if not ref["paragraph_ids"]:
                warnings.append(f"{source} {p['id']} 未找到注释 {ref['note']}")
    for record in records.values():
        record["quote"] = "\n".join(r["quote"] for r in record["ranges"])
        if not record["ranges"] and "point" not in record:
            warnings.append(f"{source} 批注 {record['id']} 无正文锚点")
        doc["comments"].append(record)
    return doc


def as_paragraphs(obj):
    if isinstance(obj, str):
        yield from obj.splitlines()
    elif isinstance(obj, list):
        for item in obj:
            yield from as_paragraphs(item)
    elif isinstance(obj, dict):
        for key in ("title", "abstract", "manuscript", "paragraphs", "body", "text", "full_text",
                    "content", "sections", "正文", "段落", "原文", "tables", "rows", "cells"):
            if key in obj:
                yield from as_paragraphs(obj[key])
        if isinstance(obj.get("material"), dict):
            yield from as_paragraphs(obj["material"])


def walk_objects(root):
    if isinstance(root, dict):
        yield root
        for k, v in root.items():
            if k not in {"output_contract", "schema", "examples", "example", "result"}:
                yield from walk_objects(v)
    elif isinstance(root, list):
        for v in root:
            yield from walk_objects(v)


def value(obj, *fields):
    if not isinstance(obj, dict):
        return ""
    for field in fields:
        v = obj.get(field)
        if isinstance(v, (str, int)) and str(v).strip():
            return str(v).strip()
    return ""


def declarations(root):
    # A standalone JSON candidate sheet can also be a list of records.
    if isinstance(root, list):
        root = {"candidates": [o for o in root if isinstance(o, dict) and
                               ("candidate_id" in o or "候选编号" in o or
                                ("id" in o and ("quote" in o or "expression" in o)))]}
    for obj in walk_objects(root):
        for k in ("candidate_groups", "candidates", "candidate_list", "candidate_ids",
                  "script_candidates", "candidate_items", "候选清单", "候选列表", "候选项", "候选编号列表"):
            items = obj.get(k, [])
            if isinstance(items, dict):
                items = [dict(v, candidate_id=i) if isinstance(v, dict)
                         else dict(candidate_id=i, text=v) for i, v in items.items()]
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    item = {"candidate_id": item}
                cid = value(item, "candidate_id", "id", "group_id", "候选编号", "编号")
                if cid:
                    yield cid, item, k == "candidate_groups"


def case_number(data):
    if isinstance(data, dict):
        explicit = value(data, "case_id", "案例编号")
        if explicit:
            return explicit
        ids = {value(o, "case_id") for o in walk_objects(data) if value(o, "case_id")}
        if len(ids) == 1:
            return next(iter(ids))
    return ""


def inventory(root, work):
    paths = sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()
                   and root in p.resolve().parents and work not in p.resolve().parents
                   and p.suffix.lower() in {".json", ".txt", ".md", ".docx"}
                   and not p.name.startswith("~$"))
    data, failures, digests = {}, {}, {}
    for p in paths:
        if p.suffix.lower() != ".docx":
            try:
                raw = p.read_bytes()
                digests[p] = hashlib.sha256(raw).hexdigest()
                text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
                data[p] = json.loads(text) if p.suffix.lower() == ".json" else text
            except (ValueError, OSError) as err:
                failures[p] = str(err)
    selected = case_number(data.get(root / "case.json"))
    scopes = {p.parent: case_number(v) for p, v in data.items()
              if p.name.lower() == "input.json" and case_number(v)}
    ids = set(scopes.values())
    ambiguous = not selected and len(ids) > 1
    if not selected and len(ids) == 1:
        selected = next(iter(ids))
    notes, docs, metadata, files, materials = [], [], {}, [], []
    if ambiguous:
        notes.append("发现多案且未指定 case_id；请逐案指定输入目录，禁止混合")
    for path in paths:
        src = path.relative_to(root).as_posix()
        scope = next((scopes[d] for d in path.parents if d in scopes), "")
        if ambiguous or (scope and selected and scope != selected and path != root / "case.json"):
            continue
        obj = data.get(path)
        if selected and case_number(obj) and case_number(obj) != selected:
            continue
        record = dict(source=src, sha256=digests.get(path), read_status="ok")
        files.append(record)
        if path in failures:
            record.update(read_status="failed", error=failures[path])
            notes.append(f"{src} 读取失败 {failures[path]}")
            continue
        try:
            if path.suffix.lower() == ".docx":
                record["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                start = len(notes)
                docs.append(read_docx(path, src, notes))
                if len(notes) > start:
                    record["read_status"] = "partial"
            elif path.name.lower() in {"task-instruction.txt", "output-requirements.md"}:
                metadata[src] = obj
            else:
                if path.suffix.lower() == ".json":
                    metadata[src] = obj
                if isinstance(obj, list) and any(declarations(obj)):
                    continue  # Candidate sheets are references, never manuscript evidence.
                if path.name.lower() in {"case.json", "input.json"} and isinstance(obj, dict):
                    skip = {"title"}
                    if path.name.lower() == "case.json" or value(obj.get("material") or {}, "path", "filename"):
                        skip.update(("abstract", "text", "content"))
                    obj = {k: v for k, v in obj.items() if k not in skip}
                paragraphs = [dict(id=f"P{i}", text=t) for i, t in enumerate(as_paragraphs(obj), 1)]
                if paragraphs:
                    docs.append(dict(new_document(src), paragraphs=paragraphs))
        except (OSError, BadZipFile, RuntimeError, ValueError, LookupError) as err:
            record.update(read_status="failed", error=str(err))
            notes.append(f"{src} 解析失败 {err}")
    revision = ""
    for src, obj in metadata.items():
        for o in walk_objects(obj):
            if o.get("case_revision") and (not revision or Path(src).name == "input.json"):
                revision = o["case_revision"]
            material = o.get("material")
            if not isinstance(material, dict):
                continue
            name = value(material, "filename", "path").replace("\\", "/").split("/")[-1]
            if name:
                declared = value(material, "path", "filename").replace("\\", "/")
                exact = ((root / src).parent / declared).resolve()
                matches = [f for f in files if root / f["source"] == exact]
                if not matches:
                    matches = [f for f in files if Path(f["source"]).name == name]
                ref = dict(manifest=src, path=declared, expected_sha256=value(material, "sha256"),
                           sha256=None, read_status="missing")
                materials.append(ref)
                if not matches:
                    notes.append(f"{src} 声明的原件未找到 {name}")
                elif len(matches) > 1:
                    ref["read_status"] = "ambiguous"
                    notes.append(f"{name} 有多份同名文件，须核对来源")
                else:
                    ref.update(matches[0])
                    if ref["expected_sha256"] and ref["sha256"]:
                        ref["sha256_match"] = ref["expected_sha256"].lower() == ref["sha256"]
                        if not ref["sha256_match"]:
                            notes.append(f"{name} SHA-256 与清单不符")
    if not any(p["text"].strip() for d in docs for p in d["paragraphs"]):
        notes.append("未读到稿件正文，不能据说明或候选清单编造判决")
    return dict(case_id=selected, case_revision=revision, files=files, materials=materials,
                metadata=metadata, documents=docs, warnings=notes,
                python=platform.python_version(), version="2.0")


def paragraph(doc, pid):
    return doc["paragraphs"][int(pid[1:]) - 1]


def hits(doc, pid):
    return [h for h in doc["highlights"] if h["paragraph_id"] == pid]


def overlaps(a, b):
    return (a["paragraph_id"] == b["paragraph_id"] and
            a["start"] < b["end"] and b["start"] < a["end"])


def row_key(p):
    return p.get("table", "").rsplit("/", 1)[0]


def same_row(doc, p):
    key = row_key(p)
    return [q for q in doc["paragraphs"] if key and row_key(q) == key]


def nearby(doc, location):
    """Only associate a label to an unambiguous adjacent highlight."""
    pid = location["paragraph_id"]
    text = paragraph(doc, pid)["text"]
    options = []
    for h in hits(doc, pid):
        lo, hi = sorted((location, h), key=lambda s: s["start"])
        gap = text[lo["end"]:hi["start"]]
        if not re.search(r"[\w\u4e00-\u9fff]", gap):
            options.append((len(gap), h))
    options.sort(key=lambda pair: pair[0])
    if options and (len(options) == 1 or options[0][0] < options[1][0]):
        return options[0][1]


def anchored_record(cid):
    return dict(id=cid, declarations=[], labels=[], anchors=[], contexts=[])


def record_anchor(item, doc, loc, via):
    for old in item["anchors"]:
        if (old["source"] == doc["source"] and
                all(old[k] == loc[k] for k in ("paragraph_id", "start", "end"))):
            if via not in old["via"]:
                old["via"].append(via)
            return
    item["anchors"].append(dict(loc, source=doc["source"], via=[via]))


def collect_labels(index, items):
    refs = {}
    has_list = False
    for source, obj in index["metadata"].items():
        for cid, info, is_group in declarations(obj):
            has_list |= not is_group
            item = items.setdefault(cid, anchored_record(cid))
            item["declarations"].append(dict(source=source, data=info))
            if is_group:
                if "group" in item and item["group"] != info:
                    index["warnings"].append(f"{cid} 分组说明冲突，须核对来源")
                item["group"] = info
            ref = value(info, "comment_id", "批注编号")
            if ref:
                refs[ref] = cid

    # A group mapping alone is only supplemental. A supplied candidate list
    # constrains which Word labels can add anchors to the frozen records.
    def allowed(cid, where):
        if has_list and cid not in items:
            index["warnings"].append(f"{where} 编号 {cid} 不在清单，回查冲突，未增项")
            return False
        return True

    prefix = re.escape(index["case_id"]) if index["case_id"] else r"[A-Za-z]+\d*"
    choices = [re.escape(x) for x in sorted(items, key=len, reverse=True)]
    choices.append(prefix + r"-\d+")
    pattern = re.compile(r"(?<![A-Za-z0-9_-])(?:" + "|".join(choices) + r")(?![A-Za-z0-9_-])")
    crossref = re.compile(r"(?:示例|例如|比如|格式如|参照|参看|参考|参阅|详见|另见|见|对照|"
                          r"同上项?|同|类似|比照|参见|关联到|引用|比较|仿照)"
                          r"[\s:：]*(?:候选(?:编号|项|ID)?|编号)?[\s:：#【\[（(]*$", re.I)
    label = re.compile(r"(?:候选(?:项|编号|ID)?|candidate(?:_id)?|编号)[\s:：#【\[]*([A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*)", re.I)
    for doc in index["documents"]:
        source = doc["source"]
        for c in doc["comments"]:
            found = list(dict.fromkeys(m.group() for m in pattern.finditer(c["text"])
                                       if not crossref.search(c["text"][:m.start()])))
            cid = refs.get(c["id"])
            if not cid and len(found) > 1:
                index["warnings"].append(f"{source} 批注 {c['id']} 引用多个编号，未推定主编号")
                continue
            if not cid and found:
                cid = found[0]
            if not cid and not index["case_id"]:
                match = label.search(c["text"])
                if match and not crossref.search(c["text"][:match.start(1)]):
                    cid = match[1]
            if not cid or not allowed(cid, f"{source} 批注 {c['id']}"):
                continue
            if len(found) > 1 or found and found[0] != cid:
                index["warnings"].append(f"{source} 批注 {c['id']} 含多个或冲突的编号，须核对 {cid}")
            item = items.setdefault(cid, anchored_record(cid))
            spans = [s for r in c["ranges"] for s in r["segments"]]
            if not spans and c.get("point"):
                spans.append(c["point"])
            item["labels"].append(dict(source=source, comment_id=c["id"], text=c["text"],
                                       segments=spans))
            if "group" not in item:
                for s in spans:
                    if s["text"]:
                        # Retain the full comment range in labels even if only a
                        # short expression in the range is highlighted.
                        marked = [h for h in hits(doc, s["paragraph_id"])
                                  if s["start"] <= h["start"] and h["end"] <= s["end"]]
                        target = marked[0] if len(marked) == 1 and len(spans) == 1 else s
                        record_anchor(item, doc, target, f"comment:{c['id']}")
                    else:
                        h = nearby(doc, s)
                        if h:
                            record_anchor(item, doc, h, f"point:{c['id']}")
        for p in doc["paragraphs"]:
            for m in pattern.finditer(p["text"]):
                cid = m.group()
                before = p["text"][:m.start()].rstrip()
                if crossref.search(before):
                    continue
                if (SCOPE.search(p["text"]) and not hits(doc, p["id"]) and
                        p["text"].strip(" \t【】[]") != cid):
                    continue
                if not allowed(cid, f"{source} {p['id']}"):
                    continue
                if not before or before[-1] in "【[（(〔<〈《#|" or re.search(
                        r"(?:候选(?:编号|项|ID)?|编号|candidate(?:_id)?)\s*[:：]?\s*$", before, re.I):
                    loc = span(p, m.start(), m.end())
                    item = items.setdefault(cid, anchored_record(cid))
                    item["labels"].append(dict(source=source, segments=[loc]))
                elif hits(doc, p["id"]):
                    loc = span(p, m.start(), m.end())
                    if nearby(doc, loc):
                        items.setdefault(cid, anchored_record(cid))["labels"].append(
                            dict(source=source, segments=[loc]))


def bind_group(item, docs, warnings):
    group = item["group"]
    raw_members = group.get("members")
    members = [value(m, "text", "quote", "member") if isinstance(m, dict) else str(m)
               for m in (raw_members if isinstance(raw_members, list) else [])]
    anchor = value(group, "paragraph_anchor")
    if not members or not all(members):
        warnings.append(f"{item['id']} 分组缺少可定位的成员文本")
        return
    item["group_boundary"] = "按同段全体成员只判一次。段内枚举不自动等同连续正文段首排比 S10a。"
    options = []
    for doc in docs:
        labels = [s for lab in item["labels"] if lab["source"] == doc["source"]
                  for s in lab["segments"]]
        for p in doc["paragraphs"]:
            text = p["text"]
            origin = text.find(anchor)
            if origin < 0:
                continue
            highlights = hits(doc, p["id"])
            local = [s for s in labels if s["paragraph_id"] == p["id"]]
            # A quoted list may precede the labelled enumeration in the same paragraph.
            # Work backwards to exclude matches that would consume a later member.
            latest, limit = [], len(text)
            for member in reversed(members):
                limit = text.rfind(member, 0, limit)
                if limit < 0:
                    break
                latest.append(limit)
            if len(latest) != len(members):
                continue
            spans, pos, marked = [], 0, 0
            for member, last in zip(members, reversed(latest)):
                choices = []
                for match in re.finditer(re.escape(member), text[pos:last + len(member)]):
                    loc = span(p, pos + match.start(), pos + match.end())
                    direct = any(overlaps(loc, s) for s in local)
                    colored = any(overlaps(loc, h) for h in highlights)
                    key = (direct, colored, loc["start"] >= origin, -loc["start"])
                    choices.append((key, loc))
                key, chosen = max(choices, key=lambda pair: pair[0])
                spans.append(chosen)
                marked += key[1]
                pos = chosen["end"]
            score = (any(overlaps(spans[0], s) for s in local), marked, bool(local))
            options.append((score, doc, spans))
    options.sort(key=lambda x: x[0], reverse=True)
    if not options or (len(options) > 1 and options[0][0] == options[1][0]):
        warnings.append(f"{item['id']} 无法唯一定位同段全部成员，请按原件和分组说明回查")
        return
    score, doc, spans = options[0]
    if score[1] != len(members) and doc["source"].lower().endswith(".docx"):
        warnings.append(f"{item['id']} 部分成员未见对应高亮，已保留同段逐字位置")
    for s in spans:
        record_anchor(item, doc, s, "candidate_groups")


def bind_single(item, docs, warnings):
    if item["anchors"]:
        return
    options = []
    for doc in docs:
        locations = [s for lab in item["labels"] if lab["source"] == doc["source"]
                     for s in lab["segments"]]
        for dec in item["declarations"]:
            data = dec["data"]
            quote = value(data, "quote", "text", "original", "expression", "excerpt", "原文", "候选原文")
            pid = value(data, "paragraph_id")
            key = value(data, "paragraph_anchor")
            if not quote:
                continue
            for p in doc["paragraphs"]:
                if (pid and p["id"] != pid) or key not in p["text"]:
                    continue
                for m in re.finditer(re.escape(quote), p["text"]):
                    loc = span(p, m.start(), m.end())
                    marked = any(overlaps(loc, h) for h in hits(doc, p["id"]))
                    options.append((5 if marked else 2, doc, loc, "declaration"))
        for loc in locations:
            h = nearby(doc, loc)
            if h:
                options.append((4, doc, h, "adjacent"))
            p = paragraph(doc, loc["paragraph_id"])
            row = same_row(doc, p)
            if row:
                row_ids = {q["id"] for q in row}
                cells = {q["text"].strip(" \t“”「」") for q in row}
                for h in doc["highlights"]:
                    if h["paragraph_id"] in row_ids and h["text"].strip() != item["id"]:
                        options.append((3, doc, h, "table"))
                    elif h["text"].strip() in cells and h["text"].strip() != item["id"]:
                        options.append((3, doc, h, "table-quote"))
            if not doc["source"].lower().endswith(".docx") and p["text"].strip() != item["id"]:
                options.append((1, doc, span(p, 0, len(p["text"])), "labelled-line"))
    if options:
        best = max(v[0] for v in options)
        unique = {(d["source"], s["paragraph_id"], s["start"], s["end"]): (d, s, via)
                  for rank, d, s, via in options if rank == best}
        if len(unique) == 1:
            record_anchor(item, *next(iter(unique.values())))
        else:
            warnings.append(f"{item['id']} 有多处可能锚点，须回查批注与原文")


# These are navigation hints, never classification rules. All coordinates
# refer to unchanged paragraph text, including punctuation and whitespace.
SECTION = re.compile(
    r"(?:摘要|关键词|引言|前言|背景|绪论|文献综述|研究背景|研究问题|理论框架|概念界定|"
    r"(?:研究|理论|核心)?(?:命题|假设|内容|设计|方法|意义|价值|目标|思路|方案)|"
    r"(?:材料|对象|资料|数据)(?:与|及|和)方法|研究对象与方法|数据来源|统计分析|测量|"
    r"(?:研究|主要)?结果(?:与讨论)?|讨论(?:与分析)?|(?:研究)?局限(?:性)?(?:与展望)?|"
    r"(?:研究)?伦理(?:审查|声明|与安全|与隐私|边界|要求)?|管理建议|管理启示|"
    r"(?:研究)?结[论语](?:与(?:建议|展望))?|参考文献|附录|"
    r"abstract|introduction|(?:materials and )?methods?|results?|discussion|"
    r"limitations?|ethics|conclusions?)", re.I)
NUMBERING = re.compile(r"^(?:第[一二三四五六七八九十百\d]+[章节]|[（(][一二三四五六七八九十\d]+[）)]|"
                       r"[一二三四五六七八九十]+[、.．]|\d+(?:\.\d+)*(?:[、.．]|\s+|(?=[\u4e00-\u9fff])))\s*")
TOPICS = {
    "设计与测量": r"设计|观察(?:性|研究|数据)|横断面|纵向|队列|随访|对照|随机|干预|样本|测量|互证|访谈|抽样|编码|实验|纳入|排除",
    "结果与推论": r"结果显示|相关|关联|一致|差异|效应|因果|导致|证明|推断|推论|推及|解释|处方|建议|必须|应当|推广",
    "限定与局限": r"局限|不足|混杂|偏[差倚]|外推|仅|限于|尚未|未能|不(?:能|可|代表|等于|适用|支持|宜)|尚无|缺乏|前提|例外|适用",
    "伦理与否定": r"伦理|同意|授权|匿名|隐私|脱敏|退出|自愿|不得|禁止|严禁|并非|不用于|拒绝|撤回",
    "定义与命题": r"定义|界定|指的是|是指|特指|区分|假设|命题|拟检验|待验证|操作化|理论框架",
}
SCOPE = re.compile(r"作者(?:要求|意见|说明|范围|指示|编辑)|(?:编辑|审校|修改|处理|可改|允许)(?:范围|要求|权限)|"
                   r"(?:仅|只)(?:限|可|能|允许)?(?:处理|修改|审|编|改|复核|判断|高亮|黄色)|锁定|禁改|勿改|保护区|只读|"
                   r"(?:不可|不得|禁止|不予|不允许|严禁|请勿|不作)(?:擅自)?[更修改删动编调]|须保留|必须保留")
LOCK = re.compile(r"(?<!未)(?<!不)锁定|禁改|勿改|保护区|只读|原样保留|逐字保留|保持原样|"
                  r"(?:不可|不得|禁止|不予|不允许|严禁|请勿|不作)(?:擅自)?[更修改删动编调]|须保留|必须保留")
UNLOCK = re.compile(r"解除锁定|取消锁定|未锁定|非锁定|不锁定|无锁定|锁定(?:区|范围)?[：: ]*(?:无|没有|未设)")
ZONE_END = re.compile(r"(?:锁定区?|保护区|禁改区)[】\]：: ]*(?:结束|止)|(?:结束|/)(?:锁定区?|保护区|禁改区)")
ZONE_START = re.compile(r"(?:锁定区?|保护区|禁改区)[】\]：: ]*(?:开始|起)|^(?:【|\[)?(?:锁定区|保护区|禁改区)(?:】|\])?$")


def story(p):
    return p.get("part", "text"), p.get("note")


def heading(p):
    raw = p["text"].strip().lstrip("# ").strip()
    content = NUMBERING.sub("", raw)
    label = re.split(r"[：:]", content, maxsplit=1)[0].strip("【】[] ")
    if SECTION.fullmatch(label):
        return label
    if p.get("heading") or (content != raw and len(content) <= 40
                            and not re.search(r"[，。；！？：:]", content)):
        return content
    return ""


def navigate(index, doc):
    outline, cues = index["section_outline"], index["design_and_boundary_cues"]
    source, section, last_story = doc["source"], None, None
    stack = []
    for p in doc["paragraphs"]:
        title = heading(p) if not p.get("table") else ""
        if story(p) != last_story:
            stack.clear()
        if title:
            number = re.match(r"\s*(\d+(?:\.\d+)+)", p["text"])
            level = p.get("heading_level", 1 + number[1].count(".") if number else 1)
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
        if title or not section or story(p) != last_story:
            section = dict(source=source, part=story(p)[0], title=title or p.get("note", "未标章题"),
                           start=p["id"], end=p["id"])
            outline.append(section)
        last_story = story(p)
        section["end"] = p["id"]
        p["section"], p["section_start"] = section["title"], section["start"]
        if len(stack) > 1:
            p["parent_sections"] = [name for _, name in stack[:-1]]
        for m in re.finditer(r"[^。！？!?\n]+[。！？!?]*", p["text"]):
            topics = [k for k, pattern in TOPICS.items() if re.search(pattern, m[0])]
            if topics:
                cues.append(dict(span(p, *m.span()), source=source, section=p["section"],
                                 topics=topics))


def lock_clause(text):
    """Separate explicit permissions from prohibitions in the same instruction."""
    if re.search(r"可(?:以)?(?:修改|编辑|改动|改|调整)|允许(?:修改|编辑|改动)|未锁定|不锁定|解除锁定", text):
        clauses = re.split(r"[，,。；;\n]", text)
        return "。".join(c for c in clauses if LOCK.search(c) and not UNLOCK.search(c))
    return "" if UNLOCK.search(text) else text


def collect_requirements(index, doc):
    """Retain source evidence separately from the manuscript and rule labels."""
    src = doc["source"]
    records = index["author_requirements"]

    def capture(text, location, segments=(), lock=False, **extra):
        locked = bool(lock or LOCK.search(lock_clause(text)))
        records.append(dict(source=src, location=location, text=text, segments=list(segments),
                            lock=locked, **extra))

    for c in doc["comments"]:
        if SCOPE.search(c["text"]) or LOCK.search(c["text"]) or re.search(r"作者|author", c.get("author", ""), re.I):
            ranges = [s for r in c["ranges"] for s in r["segments"]]
            capture(c["text"], "comment:" + c["id"], ranges, author=c.get("author", ""))
    zone, seen_rows = None, set()
    for p in doc["paragraphs"]:
        text, pid = p["text"].strip(), p["id"]
        if zone and (story(p) != zone[0] or ZONE_END.search(text)):
            zone = None
        if ZONE_END.search(text):
            capture(text, pid)
            records[-1]["lock"] = False
            continue
        if zone:
            zone[1]["segments"].append(span(p, 0, len(p["text"])))
        if not (SCOPE.search(text) or LOCK.search(text)):
            continue
        if p.get("table"):
            row = row_key(p)
            if row in seen_rows:
                continue
            seen_rows.add(row)
            cells = same_row(doc, p)
            capture(" | ".join(q["text"] for q in cells), row,
                    paragraph_ids=[q["id"] for q in cells])
        elif ZONE_START.search(text) and not UNLOCK.search(text):
            capture(text, pid, lock=True)
            zone = story(p), records[-1]
        else:
            capture(text, pid)
            # An inline lock prefix marks this paragraph. A directive naming
            # other paragraphs is resolved separately, never by proximity.
            if records[-1]["lock"] and re.match(r"^[【\[](?:锁定区?|禁改区?|保护区|只读)[】\]]", text):
                records[-1]["segments"].append(span(p, 0, len(p["text"])))
    if zone:
        index["warnings"].append(f"{src} {zone[1]['location']} 锁定区未见结束标记，须核对范围")


def metadata_requirements(index):
    keys = {"author_requirements", "author_instructions", "editing_scope", "edit_scope",
            "editing_requirements", "author_editing_requirements",
            "author_scope", "author_request", "作者要求", "作者范围", "编辑范围", "编辑要求"}
    locks = {"locked", "locked_zones", "locked_ranges", "locked_sections", "locked_paragraphs",
             "locked_zone", "locked_areas", "locked_content",
             "locked_regions", "locked_ids", "锁定区", "锁定范围", "锁定要求", "禁改区"}
    for src, obj in index["metadata"].items():
        for o in walk_objects(obj):
            for key in sorted(o.keys() & (keys | locks)):
                val = o[key]
                if val is True and value(o, "candidate_id", "id"):
                    val = value(o, "candidate_id", "id")
                for entry in val if isinstance(val, list) else [val]:
                    if not entry:
                        continue
                    text = entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False)
                    index["author_requirements"].append(dict(
                        source=src, location=key, text=text, segments=[],
                        lock=bool(key in locks or LOCK.search(lock_clause(text))),
                        target=entry if isinstance(entry, dict) else {}))


def names_section(title, text, target, quotes):
    if text == title or title in quotes or target.get("section") == title:
        return True
    literal = re.escape(title)
    return (re.search(literal + r"[】》」” ]*(?:一?章|一?节|部分|段|全文|全节|锁定|不得|禁改|不可|只读)", text)
            or re.search(r"(?:锁定|禁改)(?:区|范围)?[：: |【《]*" + literal + r"(?:[】》。，、\s]|$)", text))


def apply_locks(index, docs, items):
    """Resolve explicit ranges only. Leave ambiguous prose visible for review."""
    for n, rule in enumerate(index["author_requirements"]):
        if not rule["lock"]:
            continue
        target, text = rule.get("target", {}), lock_clause(rule["text"])
        src = target.get("source", rule["source"] if rule["source"] in docs else "")
        segments = list(rule["segments"])
        ids = {cid for cid in items if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(cid)
                                               + r"(?![A-Za-z0-9_-])", text)}
        # A comment range is more precise than a section name in its prose.
        if not segments or not rule["location"].startswith("comment:"):
            ranges = [(int(a), int(b or a)) for a, b in re.findall(
                r"(?<![A-Za-z0-9])P(\d+)(?:\s*[-–—~至到]\s*P?(\d+))?", text)]
            quotes = re.findall(r"[“「『]([^”」』]+)[”」』]", text)
            if value(target, "quote", "text"):
                quotes.append(value(target, "quote", "text"))
            for doc in docs.values():
                if src and doc["source"] != src:
                    continue
                for p in doc["paragraphs"]:
                    pid, title = p["id"], p["section"]
                    section_ref = not ranges and not ids and any(
                        names_section(name, text, target, quotes)
                        for name in [title, *p.get("parent_sections", [])])
                    by_number = any(a <= int(pid[1:]) <= b for a, b in ranges)
                    if (by_number and not quotes) or section_ref:
                        left, right = target.get("start", 0), target.get("end", len(p["text"]))
                        if isinstance(left, int) and isinstance(right, int) and 0 <= left <= right <= len(p["text"]):
                            segments.append(span(p, left, right))
                            if not src:
                                segments[-1]["source"] = doc["source"]
                    if not ranges or by_number:
                        for quote in quotes:
                            if quote == title or pid == rule["location"] or pid in rule.get("paragraph_ids", []):
                                continue
                            for m in re.finditer(re.escape(quote), p["text"]):
                                segments.append(span(p, *m.span()))
                                if not src:
                                    segments[-1]["source"] = doc["source"]
        matched = []
        for cid, item in items.items():
            if cid in ids or any(a["source"] == s.get("source", src) and overlaps(a, s)
                                 for a in item["anchors"] for s in segments):
                matched.append(cid)
                item["locked"] = True
                item["lock_evidence"].append(dict(requirement=n, source=rule["source"],
                                                  location=rule["location"], text=text))
        index["locked_ranges"].append(dict(requirement=n, source=src, segments=segments,
                                           candidate_ids=sorted(matched)))
        if not segments and not ids:
            index["warnings"].append(f"{rule['source']} {rule['location']} 锁定说明未能自动定界，请回查")


def assemble(index):
    index.update(section_outline=[], design_and_boundary_cues=[], author_requirements=[],
                 locked_ranges=[])
    for doc in index["documents"]:
        navigate(index, doc)
        collect_requirements(index, doc)
    metadata_requirements(index)
    items = {}
    collect_labels(index, items)
    warnings = index["warnings"]
    docs = {doc["source"]: doc for doc in index["documents"]}
    if not items:
        warnings.append("未发现明确候选编号，禁止按高亮次序创建编号")
    for item in items.values():
        item.update(locked=False, lock_evidence=[])
        if "group" in item:
            bind_group(item, docs.values(), warnings)
        else:
            bind_single(item, docs.values(), warnings)
        if not item["anchors"]:
            warnings.append(f"{item['id']} 缺少确定的原文范围")
        for a in item["anchors"]:
            doc = docs[a["source"]]
            a["colors"] = list(dict.fromkeys(h["color"] for h in hits(doc, a["paragraph_id"])
                                              if overlaps(a, h)))
            a["section"] = paragraph(doc, a["paragraph_id"])["section"]
        places = [(a["source"], a["paragraph_id"]) for a in item["anchors"]]
        if not places:
            places = [(lab["source"], s["paragraph_id"]) for lab in item["labels"]
                      for s in lab["segments"]]
        for source, pid in dict.fromkeys(places):
            doc = docs[source]
            i = int(pid[1:]) - 1
            ps, p = doc["paragraphs"], paragraph(doc, pid)
            window = dict(source=source, section=p["section"],
                          before=[q for q in ps[max(0, i - 2):i] if story(q) == story(p)], current=p,
                          after=[q for q in ps[i + 1:i + 3] if story(q) == story(p)])
            if "note_refs" in p:
                window["notes"] = [paragraph(doc, n) for ref in p["note_refs"]
                                   for n in ref["paragraph_ids"]]
            if p.get("table"):
                window["row"] = same_row(doc, p)
            item["contexts"].append(window)
        # Zero-based links share complete cue sentences across candidates.
        sources = {s for s, pid in places}
        item["navigation"] = {key: [n for n, entry in enumerate(index[key])
                                    if entry["source"] in sources]
                              for key in ("section_outline", "design_and_boundary_cues")}
    apply_locks(index, docs, items)
    for doc in docs.values():
        for h in doc["highlights"]:
            h["candidate_ids"] = [cid for cid, item in items.items()
                                  if any(a["source"] == doc["source"] and overlaps(a, h)
                                         for a in item["anchors"])]
            if len(h["candidate_ids"]) > 1:
                warnings.append(f"{doc['source']} {h['paragraph_id']} 高亮涉及多个编号，须核对范围")
    def natural(cid):
        return [int(s) if s.isdigit() else s for s in re.split(r"([0-9]+)", cid)]

    index["candidate_ids"] = sorted(items, key=natural)
    index["candidates"] = [items[k] for k in index["candidate_ids"]]
    index["unassigned_highlights"] = [
        dict(source=doc["source"], **h) for doc in docs.values()
        for h in doc["highlights"] if not h["candidate_ids"]]
    if index["unassigned_highlights"]:
        warnings.append("存在未绑定高亮，核对原件，不得自行编号")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root, work = args.input.resolve(), args.out.resolve()
    if (not root.is_dir() or root == work or root in work.parents or work in root.parents
            or "output" in {part.casefold() for part in work.parts}):
        parser.error("输入应为只读目录，--out 请指定独立工作目录")
    index = inventory(root, work)
    assemble(index)
    work.mkdir(parents=True, exist_ok=True)
    target = work / "candidates_index.json"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=work, delete=False) as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(f.name, target)
    print(json.dumps(dict(index=str(target), case_id=index["case_id"],
                          candidate_ids=index["candidate_ids"], warnings=index["warnings"]),
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
