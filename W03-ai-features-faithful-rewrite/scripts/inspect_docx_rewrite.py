"""Offline W03 source inventory. All offsets are zero-based, end-exclusive."""
import argparse
import hashlib
import json
import platform
import re
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

VERSION = "1.0"
FIXED = {"C01": 8, "C02": 8, "C03": 8, "P01": 9}
ID = re.compile(r"(?<![a-zA-Z0-9])[EeＥｅ][ 　]?[0-9０-９]{1,3}(?![a-zA-Z0-9])")
PREFIX = re.compile(r"^\s*(?:#{1,6}\s*)?[*_【\[（(〔〈<「『]*\s*(" + ID.pattern +
                    r")\s*(?:[】\]）)〕〉>」』*_：:、.．|｜]\s*)*")
NUM = r"[+−-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[Ee][+−-]?\d+)?"
UNIT = (r"(?:%|％|‰|°[CF]?|℃|℉|μm|µm|MPa|kPa|Pa|rpm|[mkMG]?Hz|[mµμnkM]?mol|"
        r"[mcµμnkd]?m|[munµμk]?g|[mµμdk]?[lL]|[mµμnkM]?[sAWVJ]|h|min|ha|dB|bp|"
        r"days?|hours?|months?|years?|weeks?|minutes?|seconds?|d|wk|yr|kWh|kN|N|K|"
        r"千克|毫克|微克|毫升|千米|公里|厘米|毫米|微米|平方米|小时|摄氏度|"
        r"毫秒|分钟|小时|个月|周|天|年|月|日|次|例|人|名|组|个|份|株|种|项|秒|岁|倍|克|米)"
        r"(?![a-zA-Z])(?:[²³⁻¹⁰⁴⁵⁶⁷⁸⁹]+|\^[-−]?\d+)?")
QUANTITY = re.compile(r"(" + NUM + r")\s*(" + UNIT + r"(?:\s*[·⋅/]\s*" + UNIT + r")*)")
STAT = re.compile(r"(?<![A-Za-z])(?:(?:CI|IQR|置信区间)\s*[:：=为]?\s*[\[(（]?\s*" + NUM
                  + r"(?:\s*(?:[,，~–—至-]|to)\s*" + NUM + r"\s*[\])）]?)?|"
                  r"(?:p(?:[- ]value)?|[ntrzFuχβ](?![-+−]?\d)|χ²|R²|r_s|df|OR|HR|RR|SD|SE|α|β|ρ|η²|"
                  r"均值|中位数|样本量)(?:\s*[（(][\d,，. ]+[)）])?\s*"
                  r"(?:[=≠<>≤≥≈＝＜＞]{1,2}|为|:|：)?\s*" + NUM + r")", re.I)
NUMERIC_REF = re.compile(r"[\[［【]\s*\d+(?:\s*[,，;；、–—\-~至]\s*\d+)*\s*[\]］】]|"
                         r"(?<![a-zA-Zχρη⁻⁰¹²³⁴⁵⁶⁷⁸⁹])[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
YEAR = r"(?:1[89]|20|21)\d\d[a-z]?"
AUTHOR_REF = re.compile(
    r"(?<![A-Za-z])(?:[A-ZÀ-Þ][\w’'-]+(?:\s+(?:&|and)\s+[A-ZÀ-Þ][\w’'-]+|\s+et al\.)?"
    r"\s*[(（]\s*" + YEAR + r"(?:[,;，；]\s*" + YEAR + r")*\s*[)）])|"
    r"[(（][^()（）\n]*?[A-Za-z\u4e00-\u9fff][^()（）\n]*?[,， ]\s*" + YEAR + r"[^()（）\n]*[)）]")
METHOD = re.compile(r"(?i)(?:ANOVA|MANOVA|ANCOVA|(?:t|z|F|chi[- ]square|paired t|mixed[- ]effects?)"
                    r"[- ](?:test|model)|"
                    r"(?:Mann[–-]Whitney|Kruskal[–-]Wallis|Wilcoxon|Fisher|Pearson|Spearman)"
                    r"(?:(?:’s|'s)?\s+(?:test|correlation)|\s*(?:检验|相关))?|"
                    r"(?:配对|独立样本|双侧|单侧|卡方|秩和|χ²|[tTFχ])\s*(?:检验|相关|试验)|"
                    r"零模型|方差分析|随机效应|混合效应|线性回归|逻辑回归|置信区间|null model)")
SIGN = re.compile(r"<=|>=|[±≤≥≈≠<>＝=＜＞×÷−∓∼→↑↓%％‰℃°αβγχρσΔ⁻⁰¹²³⁴⁵⁶⁷⁸⁹]|(?<=\d)[–—~～/-](?=\d)")
LOCK_KEY = re.compile(r"lock|protect|preserv|constraint|must.keep|verbatim|immutable|fixed_|"
                      r"statistic|method|qualifi|unit|numbers?|citations?|terms?|entities|"
                      r"锁定|不可|不得|不改|保留|检验|限定|保护|数值|专名|术语|引文|引用|单位", re.I)
DIRECTIVE = re.compile(r"锁定|禁止|不可|只读|不改|不得|作者|委托|保留|原样|逐字|编辑范围|限定|"
                       r"do not|must |preserve|verbatim|keep |locked|scope|read.only", re.I)


def eid(value):
    normal = unicodedata.normalize("NFKC", str(value)).replace(" ", "").upper()
    return "E%02d" % int(normal[1:]) if re.fullmatch(r"E\d{1,3}", normal) else normal


def markers(text):
    return list(dict.fromkeys(eid(m.group()) for m in ID.finditer(text)))


def strip_marker(text):
    return PREFIX.sub("", text, count=1)


def locks(text):
    """Return multisets as lists. Label digits are excluded, contents are not rounded."""
    text = strip_marker(text)
    pairs = QUANTITY.findall(text)
    return {
        "numbers": re.findall(NUM, text),
        "units": [u for _, u in pairs],
        "quantities": [n + u for n, u in pairs],
        "statistics": [m.group() for m in STAT.finditer(text)],
        "citations": [m.group() for r in (NUMERIC_REF, AUTHOR_REF) for m in r.finditer(text)],
        "symbols": SIGN.findall(text),
        "methods": METHOD.findall(text),
        "terms": re.findall(r"(?<![A-Za-z])(?:[A-Z][A-Z0-9-]+|[A-Z][a-z]+[A-Z]\w*)(?![A-Za-z])", text),
    }


def local(tag):
    return tag.rsplit("}", 1)[-1]


def attr(element, name, default=""):
    return next((v for k, v in element.attrib.items() if local(k) == name), default)


def children(node):
    if local(node.tag) == "AlternateContent":
        return list(node)[:1]
    return node


def visible(node):
    tag = local(node.tag)
    if tag == "t":
        return node.text or ""
    if tag == "sym":
        try:
            return chr(int(attr(node, "char"), 16))
        except (ValueError, OverflowError):
            return "\ufffd"
    return {"tab": "\t", "ptab": "\t", "br": "\n", "cr": "\n",
            "noBreakHyphen": "\u2011", "softHyphen": "\u00ad"}.get(tag, "")


def comment_text(root):
    lines = []

    def visit(node):
        tag = local(node.tag)
        if tag in ("del", "moveFrom", "rPr", "pPr"):
            return
        if tag == "p":
            lines.append([])
        if lines:
            lines[-1].append(visible(node))
        for child in children(node):
            visit(child)
    visit(root)
    return "\n".join("".join(line) for line in lines)


def new_doc(path):
    return dict(path=path, paragraphs=[], comments=[], highlights=[], tables=[], issues=[])


def parse_part(doc, root, part, comments):
    """Traverse in reading order. Each open range has its own start, even across cells."""
    ps, highlights = doc["paragraphs"], doc["highlights"]
    begin = len(ps)
    opened, points = {}, defaultdict(list)

    def locate(key, left, right, kind):
        i, a = left
        j, b = right
        spans = []
        for k in range(max(begin, i), min(j + 1, len(ps))):
            p = ps[k]
            lo, hi = a if k == i else 0, b if k == j else len(p["text"])
            spans.append(dict(paragraph_id=p["id"], start=lo, end=hi, text=p["text"][lo:hi]))
        row = comments.setdefault(key, dict(id=key, author="", text="", ranges=[], missing_body=True))
        row["ranges"].append(dict(part=part, kind=kind, spans=spans,
                                  anchor="\n".join(s["text"] for s in spans)))

    def walk(node, p=None, tbl=None, row=None, cell=None, color=None):
        tag = local(node.tag)
        if tag in ("del", "moveFrom", "pPr", "rPr", "tblPr", "tcPr", "trPr"):
            return
        if tag == "tbl":
            tbl = dict(id="T%03d" % (len(doc["tables"]) + 1), part=part, rows=[])
            if cell is not None:
                tbl["parent_cell"] = cell["id"]
            doc["tables"].append(tbl)
            row = cell = None
        elif tag == "tr" and tbl is not None:
            row = []
            tbl["rows"].append(row)
        elif tag == "tc" and row is not None:
            cell = dict(id="%sR%dC%d" % (tbl["id"], len(tbl["rows"]), len(row) + 1),
                        paragraph_ids=[], text="")
            row.append(cell)
        elif tag == "p":
            p = dict(id="P%04d" % (len(ps) + 1), part=part, text="", index=len(ps))
            ps.append(p)
            if cell is not None:
                p["cell"] = cell["id"]
                cell["paragraph_ids"].append(p["id"])
            for child in node:
                if local(child.tag) == "pPr":
                    for prop in child.iter():
                        if local(prop.tag) in ("pStyle", "numId", "ilvl"):
                            p[local(prop.tag)] = attr(prop, "val")
        elif tag == "r":
            for prop in node:
                if local(prop.tag) == "rPr":
                    for item in prop:
                        if local(item.tag) == "highlight":
                            color = attr(item, "val")
        elif tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
            key = attr(node, "id")
            if p is not None:
                pos = (p["index"], len(p["text"]))
            elif tag == "commentRangeStart" or len(ps) == begin:
                pos = (len(ps), 0)
            else:
                pos = (len(ps) - 1, len(ps[-1]["text"]))
            if tag == "commentRangeStart":
                opened[key] = pos
            elif tag == "commentRangeEnd":
                kind = "range" if key in opened else "end_only"
                locate(key, opened.pop(key, pos), pos, kind)
            else:
                points[key].append(pos)
        if p is not None:
            text = visible(node)
            if text:
                start = len(p["text"])
                p["text"] += text
                if color and color != "none":
                    prev = highlights[-1] if highlights else {}
                    if (prev.get("paragraph_id") == p["id"] and prev["color"] == color
                            and prev["end"] == start):
                        prev["text"] += text
                        prev["end"] += len(text)
                    else:
                        highlights.append(dict(paragraph_id=p["id"], start=start,
                                               end=start + len(text), color=color, text=text))
        for child in children(node):
            walk(child, p, tbl, row, cell, color)
        if tag == "tc" and cell is not None:
            cell["text"] = "\n".join(ps[int(pid[1:]) - 1]["text"] for pid in cell["paragraph_ids"])

    walk(root)
    for key, start in opened.items():
        locate(key, start, start, "start_only")
    for key, positions in points.items():
        if not comments.get(key, {}).get("ranges"):
            for pos in positions:
                locate(key, pos, pos, "point")


def read_docx(path, doc):
    comments = {}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "word/comments.xml" in names:
            try:
                for node in ET.fromstring(archive.read("word/comments.xml")):
                    if local(node.tag) == "comment":
                        key = attr(node, "id")
                        comments[key] = dict(id=key, author=attr(node, "author"),
                                             text=comment_text(node), ranges=[])
            except (ET.ParseError, zipfile.BadZipFile) as exc:
                doc["issues"].append("comments.xml: %s" % exc)
        parts = ["word/document.xml"] + sorted(n for n in names if re.fullmatch(
            r"word/(?:footnotes|endnotes|header\d*|footer\d*)\.xml", n))
        for part in parts:
            try:
                parse_part(doc, ET.fromstring(archive.read(part)), part, comments)
            except (KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
                doc["issues"].append("%s: %s" % (part, exc))
    for c in comments.values():
        c["anchor"] = "\n".join(r["anchor"] for r in c["ranges"])
        c["paragraph_ids"] = list(dict.fromkeys(
            s["paragraph_id"] for r in c["ranges"] for s in r["spans"]))
        if (not c["ranges"] or c.get("missing_body")
                or any(r["kind"] != "range" for r in c["ranges"])):
            doc["issues"].append("核查批注正文或点锚 #%s" % c["id"])
        doc["comments"].append(c)


def scalar_id(obj):
    for key in ("target_id", "edit_id", "id", "number", "label", "编号", "目标编号"):
        if key in obj and ID.fullmatch(str(obj[key])):
            return eid(obj[key])
    return ""


def read_metadata(data, name, inv, doc, pointer="", target=""):
    """Keep all raw JSON and index explicit directives, even in nested case wrappers."""
    if isinstance(data, list):
        for i, item in enumerate(data):
            here = pointer + "/" + str(i)
            if isinstance(item, str) and re.search(r"/(?:paragraphs|passages|段落)$", pointer):
                add_plain(doc, item, here)
            else:
                read_metadata(item, name, inv, doc, here, target)
        return
    if not isinstance(data, dict):
        return
    target = scalar_id(data) or target
    if not pointer or (target and re.fullmatch(r"/\d+", pointer)) or re.search(
            r"/(?:paragraphs|passages|targets|segments|edits|段落|目标)(/[^/]+)?$", pointer):
        for k in ("original", "original_text", "source_text", "text", "paragraph", "原文"):
            if isinstance(data.get(k), str):
                add_plain(doc, data[k], pointer + "/" + k, target, data.get("paragraph_id"))
                break
    for key, value in data.items():
        path = pointer + "/" + key.replace("~", "~0").replace("/", "~1")
        child_id = eid(key) if ID.fullmatch(key) else target
        rec = dict(path=name, pointer=path, value=value)
        if child_id:
            rec["id"] = child_id
        if key in ("case_specific_instruction", "output_contract") or (
                key == "case_id" and isinstance(value, (str, int))):
            inv["metadata"].append(dict(rec, field=key))
            if value and not inv.get(key):
                inv[key] = value
            if key == "output_contract":
                continue
        if LOCK_KEY.search(key):
            inv["declared_locks"].append(rec)
        if key in ("material", "materials"):
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, dict) and (item.get("path") or item.get("filename")):
                    inv["materials"].append(dict(manifest=name, item=item))
        if isinstance(value, str) and ID.fullmatch(key) and re.search(
                r"/(?:paragraphs|passages|targets|segments|段落|目标)$", pointer):
            add_plain(doc, value, path, child_id)
        read_metadata(value, name, inv, doc, path, child_id)


def add_plain(doc, text, locator, target="", pid=None):
    p = dict(id=str(pid or "P%04d" % (len(doc["paragraphs"]) + 1)),
             part="text", text=text, locator=locator)
    if target:
        p["target_id"] = target
    doc["paragraphs"].append(p)


def read_plain(text, doc):
    lines, start = [], 0
    one_per_line = doc["path"].lower().endswith(".txt")
    for i, line in enumerate(text.splitlines() + [""], 1):
        if lines and (one_per_line or not line.strip() or PREFIX.match(line) or line.startswith("#")):
            add_plain(doc, "\n".join(lines), "L%d-L%d" % (start, i - 1))
            lines = []
        if line.strip():
            if not lines:
                start = i
            lines.append(line)


def check_materials(inv):
    known = {f["path"]: f["sha256"] for f in inv["files"]}
    for entry in inv["materials"]:
        item = entry["item"]
        path = str(item.get("path") or item.get("filename")).replace("\\", "/")
        rel = (Path(entry["manifest"]).parent / path).as_posix()
        expected = str(item.get("sha256", "")).lower()
        hits = [name for name, digest in known.items() if digest == expected]
        if rel in known:
            actual = rel
        elif len(hits) == 1:
            actual = hits[0]
        else:
            hits = [name for name in known if Path(name).name == Path(path).name]
            actual = hits[0] if len(hits) == 1 else None
        entry["resolved"] = actual
        if not actual:
            inv["issues"].append("材料缺失或路径不唯一 " + rel)
        elif expected and expected != known[actual]:
            inv["issues"].append("SHA-256 不符 " + actual)


def isolate_cases(inv):
    """Do not let another case's numbered paragraphs or locks supply this case."""
    ids = {m["path"]: str(m["value"]) for m in inv["metadata"]
           if m["field"] == "case_id" and m["pointer"] == "/case_id"}
    if len(set(ids.values())) <= 1:
        return
    active = ids.get("case.json") or ids.get("input.json", "")
    inv["case_id"] = active
    inv["issues"].append("多案例材料，核实当前案例 " + (active or "未指定，需先分离输入"))
    other = {name for name, case in ids.items() if case != active}
    for key, default in (("case_specific_instruction", ""), ("output_contract", {})):
        inv[key] = next((m["value"] for m in inv["metadata"] if m["field"] == key
                         and m["path"] not in other and m["value"]), default)
    excluded = {m["resolved"] for m in inv["materials"] if m["manifest"] in other}
    included = {m["resolved"] for m in inv["materials"] if ids.get(m["manifest"]) == active}

    def foreign(name):
        if name in included:
            return False
        return (not active or name in excluded or name in other
                or any(Path(p).parent != Path(".") and Path(p).parent in Path(name).parents
                       for p in other))

    for doc in inv["documents"]:
        doc["other_case"] = foreign(doc["path"])
    inv["declared_locks"] = [rec for rec in inv["declared_locks"] if not foreign(rec["path"])]


def explicit_tokens(inv, label, text):
    """Limit literal comparisons to terms actually present in this source paragraph."""
    def leaves(value):
        if isinstance(value, str):
            if value.strip() and value in text:
                yield value
        elif isinstance(value, dict):
            if scalar_id(value) and scalar_id(value) != label:
                return
            for k, item in value.items():
                if not ID.fullmatch(k) or eid(k) == label:
                    yield from leaves(item)
        elif isinstance(value, list):
            for item in value:
                yield from leaves(item)

    return sorted({token for rec in inv["declared_locks"]
                   if "pointer" in rec and rec.get("id", label) == label
                   for token in leaves(rec["value"])})


def collect_targets(doc, inv, groups):
    highlights = defaultdict(list)
    comments = defaultdict(list)
    for h in doc["highlights"]:
        highlights[h["paragraph_id"]].append(h)
    for c in doc["comments"]:
        for pid in c["paragraph_ids"]:
            comments[pid].append(c)
        if DIRECTIVE.search(c["text"]):
            inv["declared_locks"].append(dict(path=doc["path"], comment_id=c["id"],
                                              paragraph_ids=c["paragraph_ids"], value=c["text"]))
    ps = doc["paragraphs"]
    for i, p in enumerate(ps):
        pid, raw = p["id"], p["text"]
        if DIRECTIVE.search(raw):
            inv["declared_locks"].append(dict(path=doc["path"], paragraph_id=pid, value=raw))
        tags = markers(raw)
        if tags:
            p["mentions"] = tags
        if highlights[pid]:
            p["highlighted"] = True
        if comments[pid]:
            p["comment_ids"] = [c["id"] for c in comments[pid]]
        if p["part"] not in ("word/document.xml", "text") or not raw.strip():
            continue
        match = PREFIX.match(raw)
        labelled = p.get("target_id") or (eid(match[1]) if match else "")
        single = [c for c in comments[pid] if len(c["paragraph_ids"]) == 1 and c["anchor"]]
        notes = {tag for c in single for tag in markers(c["text"])}
        annotated = bool(highlights[pid] or single)
        candidates = []
        if labelled and len(tags) <= 1 and strip_marker(raw).strip():
            if not re.match(r"^\s*(?:[-~—–至、,，]|和|及)\s*[EeＥｅ]?\d", strip_marker(raw)):
                candidates.append((labelled, "label", 5 if annotated else (1 if "cell" in p else 3)))
        elif len(tags) == 1 and annotated and not match:
            candidates.append((tags[0], "inline", 2))
        if len(notes) == 1 and not labelled:
            tag = next(iter(notes))
            rank = 4 if highlights[pid] else 2
            if not any(PREFIX.match(c["text"]) for c in single):
                rank = 1
            candidates.append((tag, "comment", rank))
        if not labelled and i:
            prev = ps[i - 1]
            ref = PREFIX.match(prev["text"])
            same_row = prev.get("cell", "").rpartition("C")[0] == p.get("cell", "").rpartition("C")[0]
            if (ref and same_row and (not strip_marker(prev["text"]).strip() or annotated)
                    and prev["part"] == p["part"] and not prev.get("highlighted")
                    and (not strip_marker(prev["text"]).strip()
                         or re.match(r"^\s*[【\[（(].+[】\]）)]\s*$", prev["text"]))):
                candidates.append((eid(ref[1]), "adjacent", 4 if annotated else 1))
        # One paragraph may be identified by both its adjacent heading and comment.
        signals = defaultdict(list)
        for tag, kind, rank in candidates:
            signals[tag].append((rank, kind))
        for tag, clues in signals.items():
            rank, kind = max(clues)
            if len(signals) > 1:
                rank = 1
                inv["issues"].append(doc["path"] + " " + pid + " 标记冲突 " + ", ".join(signals))
            groups[tag].append(dict(id=tag, path=doc["path"], paragraph_id=pid,
                                    via=kind, signals=[k for _, k in clues], rank=rank,
                                    original=strip_marker(raw),
                                    comment_ids=p.get("comment_ids", []),
                                    highlights=highlights[pid], locks=locks(raw)))
        if annotated and not candidates and not labelled:
            p["review_scope"] = True


def select_targets(inv):
    groups = defaultdict(list)
    for doc in inv["documents"]:
        if doc.get("other_case"):
            continue
        collect_targets(doc, inv, groups)
        inv["issues"].extend(doc["path"] + ": " + issue for issue in doc["issues"])
    for label, rows in sorted(groups.items()):
        rows.sort(key=lambda x: -x["rank"])
        for row in rows:
            row["locks"]["declared"] = explicit_tokens(inv, label, row["original"])
        inv["candidates"].extend(rows)
        if rows[0]["rank"] < 2 or (len(rows) > 1 and rows[0]["rank"] == rows[1]["rank"]):
            inv["issues"].append(label + " 候选定位不唯一或仅有弱线索，按 Word 核对")
            continue
        if len(rows) > 1:
            inv["issues"].append(label + " 存在多处标记，需排除目录或委托索引")
        inv["targets"].append(rows[0])
    count = FIXED.get(str(inv.get("case_id", "")), 0)
    inv["expected_ids"] = ["E%02d" % n for n in range(1, count + 1)] or [
        t["id"] for t in inv["targets"]]
    found = {t["id"] for t in inv["targets"]}
    for tag in inv["expected_ids"]:
        if tag not in found:
            inv["issues"].append(tag + " 缺少可靠定位")
    if not found:
        inv["issues"].append("未确认目标，请检查原稿、批注、编号与范围")


def inventory(root, out):
    inv = dict(version=VERSION, python=platform.python_version(), case_id="",
               case_specific_instruction="", output_contract={}, inputs={}, metadata=[],
               files=[], documents=[], declared_locks=[], materials=[], candidates=[],
               targets=[], issues=[])
    paths = [root] if root.is_file() else root.rglob("*")
    ordered = sorted(paths, key=lambda p: (len(p.parts),
                     {"case.json": 0, "input.json": 1}.get(p.name.lower(), 2), str(p)))
    for path in ordered:
        ext = path.suffix.lower()
        if (ext not in (".docx", ".md", ".txt", ".json") or path.name.startswith("~$")
                or not path.is_file() or path.is_symlink() or out in path.resolve().parents):
            continue
        name = path.name if root.is_file() else path.relative_to(root).as_posix()
        doc = new_doc(name)
        try:
            raw = path.read_bytes()
            inv["files"].append(dict(path=name, sha256=hashlib.sha256(raw).hexdigest()))
            if ext == ".docx":
                inv["documents"].append(doc)
                read_docx(path, doc)
                continue
            text = raw.decode("utf-8-sig")
            if ext == ".json":
                inv["inputs"][name] = text
                data = json.loads(text)
                inv["inputs"][name] = data
                read_metadata(data, name, inv, doc)
            else:
                inv["inputs"][name] = text
                if path.name.lower() not in {"task.md", "task-instruction.txt", "output-requirements.md"}:
                    read_plain(text, doc)
            if doc["paragraphs"]:
                inv["documents"].append(doc)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, ET.ParseError) as exc:
            inv["issues"].append("%s: %s" % (name, exc))
    check_materials(inv)
    isolate_cases(inv)
    select_targets(inv)
    return inv


def write_work(folder, filename, data, protected=()):
    folder = folder.resolve()
    target = folder / filename
    for path in (Path("/app/output").absolute(), *(p.resolve() for p in protected)):
        if folder == path or path in folder.parents:
            raise ValueError("诊断目录不可位于受保护目录中")
    if target.is_symlink() or (target.exists() and target.stat().st_nlink > 1):
        raise ValueError("拒绝向链接写入")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    src, folder = args.input.resolve(), args.out.resolve()
    inv = inventory(src, folder)
    write_work(folder, "rewrite_inventory.json", inv, (src,))
    print(json.dumps({k: len(inv[k]) for k in ("files", "documents", "targets", "issues")}))


if __name__ == "__main__":
    main()
