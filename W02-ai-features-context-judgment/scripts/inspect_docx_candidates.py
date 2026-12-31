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
    if name in {"commentRangeStart", "commentRangeEnd", "commentReference"}:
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


def read_story(doc, xml, part, comments, warnings):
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

    def visit(node, table="", row=None, cell=None):
        name = tag(node)
        if name in {"del", "moveFrom"}:
            return
        if name == "tbl":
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
            ps.append(p)
            if cell:
                p["table"] = f"{table}/R{row}/C{cell}"
                doc["tables"][int(table[1:]) - 1]["rows"][row - 1][cell - 1].append(p["id"])
            chunks, marks, highlights = [], [], []
            pos = 0
            for kind, s, color in runs(node):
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
                visit(box)
            return
        elif name in {"commentRangeStart", "commentRangeEnd", "commentReference"}:
            cid = attr(node, "id")
            if name == "commentRangeStart":
                active[cid] = (len(ps), 0)
            elif len(ps) > first:
                marker(name, cid, len(ps) - 1, len(ps[-1]["text"]))
            return
        for child in children(node):
            visit(child, table, row, cell)

    visit(xml)
    for cid, (i, offset) in {**points, **active}.items():
        c = comments.setdefault(cid, dict(id=cid, text="", ranges=[]))
        if not c["ranges"] and i < len(ps):
            c["point"] = span(ps[i], offset, offset)
        if cid in active:
            warnings.append(f"{doc['source']} 批注 {cid} 缺少范围终点")


def read_docx(path, source, warnings):
    doc = new_document(source)
    records = {}
    with ZipFile(path) as archive:
        parts = archive.namelist()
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
                read_story(doc, ET.fromstring(archive.read(part)), part, records, warnings)
            except (KeyError, ET.ParseError, BadZipFile) as err:
                warnings.append(f"{source} 无法读取 {part} {err}")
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
    data, failures = {}, {}
    for p in paths:
        if p.suffix.lower() != ".docx":
            try:
                raw = p.read_bytes()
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
    notes, docs, metadata, files = [], [], {}, []
    if ambiguous:
        notes.append("发现多案且未指定 case_id；请逐案指定输入目录，禁止混合")
    for path in paths:
        src = path.relative_to(root).as_posix()
        scope = next((scopes[d] for d in path.parents if d in scopes), "")
        if ambiguous or (scope and selected and scope != selected and path != root / "case.json"):
            continue
        if path in failures:
            notes.append(f"{src} 读取失败 {failures[path]}")
            continue
        obj = data.get(path)
        if selected and case_number(obj) and case_number(obj) != selected:
            continue
        try:
            files.append(dict(source=src, sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            if path.suffix.lower() == ".docx":
                docs.append(read_docx(path, src, notes))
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
        except (OSError, BadZipFile, RuntimeError, ValueError) as err:
            notes.append(f"{src} 解析失败 {err}")
    for src, obj in metadata.items():
        for o in walk_objects(obj):
            material = o.get("material")
            if not isinstance(material, dict):
                continue
            name = value(material, "filename", "path").replace("\\", "/").split("/")[-1]
            if name:
                exact = (root / src).parent / value(material, "path", "filename")
                matches = [f for f in files if root / f["source"] == exact]
                if not matches:
                    matches = [f for f in files if Path(f["source"]).name == name]
                if not matches:
                    notes.append(f"{src} 声明的原件未找到 {name}")
                elif len(matches) > 1:
                    notes.append(f"{name} 有多份同名文件，须核对来源")
                elif material.get("sha256") and matches[0]["sha256"] != material["sha256"]:
                    notes.append(f"{name} SHA-256 与清单不符")
    if not any(p["text"].strip() for d in docs for p in d["paragraphs"]):
        notes.append("未读到稿件正文，不能据说明或候选清单编造判决")
    return dict(case_id=selected, files=files, metadata=metadata, documents=docs, warnings=notes,
                python=platform.python_version(), version="1.0")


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
    for source, obj in index["metadata"].items():
        for cid, info, is_group in declarations(obj):
            item = items.setdefault(cid, anchored_record(cid))
            item["declarations"].append(dict(source=source, data=info))
            if is_group:
                if "group" in item and item["group"] != info:
                    index["warnings"].append(f"{cid} 分组说明冲突，须核对来源")
                item["group"] = info
            ref = value(info, "comment_id", "批注编号")
            if ref:
                refs[ref] = cid

    prefix = re.escape(index["case_id"]) if index["case_id"] else r"[A-Za-z]+\d*"
    choices = [re.escape(x) for x in sorted(items, key=len, reverse=True)]
    choices.append(prefix + r"-\d+")
    pattern = re.compile(r"(?<![A-Za-z0-9_-])(?:" + "|".join(choices) + r")(?![A-Za-z0-9_-])")
    label = re.compile(r"(?:候选(?:项|编号|ID)?|candidate(?:_id)?|编号)[\s:：#【\[]*([A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*)", re.I)
    for doc in index["documents"]:
        source = doc["source"]
        for c in doc["comments"]:
            found = list(dict.fromkeys(m.group() for m in pattern.finditer(c["text"])))
            cid = refs.get(c["id"])
            if not cid and found:
                cid = found[0]
            if not cid and not index["case_id"]:
                match = label.search(c["text"])
                if match:
                    cid = match[1]
            if not cid:
                continue
            if len(found) > 1 or found and found[0] != cid:
                index["warnings"].append(f"{source} 批注 {c['id']} 含多个或冲突的编号，须核对 {cid}")
            item = items.setdefault(cid, anchored_record(cid))
            spans = [s for r in c["ranges"] for s in r["segments"]]
            if not spans and c.get("point"):
                spans.append(c["point"])
            item["labels"].append(dict(source=source, comment_id=c["id"], segments=spans))
            if "group" not in item:
                for s in spans:
                    if s["text"]:
                        record_anchor(item, doc, s, f"comment:{c['id']}")
                    else:
                        h = nearby(doc, s)
                        if h:
                            record_anchor(item, doc, h, f"point:{c['id']}")
        for p in doc["paragraphs"]:
            for m in pattern.finditer(p["text"]):
                cid = m.group()
                before = p["text"][:m.start()].rstrip()
                if re.search(r"(?:例如|示例|比如|格式如)[\s:：【\[(（]*$", before):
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


def assemble(index):
    items = {}
    collect_labels(index, items)
    warnings = index["warnings"]
    docs = {doc["source"]: doc for doc in index["documents"]}
    if not items:
        warnings.append("未发现明确候选编号，禁止按高亮次序创建编号")
    for item in items.values():
        if "group" in item:
            bind_group(item, docs.values(), warnings)
        else:
            bind_single(item, docs.values(), warnings)
        if not item["anchors"]:
            warnings.append(f"{item['id']} 缺少确定的原文范围")
        places = [(a["source"], a["paragraph_id"]) for a in item["anchors"]]
        if not places:
            places = [(lab["source"], s["paragraph_id"]) for lab in item["labels"]
                      for s in lab["segments"]]
        for source, pid in dict.fromkeys(places):
            doc = docs[source]
            i = int(pid[1:]) - 1
            ps, p = doc["paragraphs"], paragraph(doc, pid)
            window = dict(source=source, before=ps[max(0, i - 2):i], current=p,
                          after=ps[i + 1:i + 3])
            if p.get("table"):
                window["row"] = same_row(doc, p)
            item["contexts"].append(window)
    for doc in docs.values():
        for h in doc["highlights"]:
            h["candidate_ids"] = [cid for cid, item in items.items()
                                  if any(a["source"] == doc["source"] and overlaps(a, h)
                                         for a in item["anchors"])]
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
