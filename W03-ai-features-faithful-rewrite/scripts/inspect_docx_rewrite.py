"""Offline W03 source inventory. All offsets are zero-based, end-exclusive."""
import argparse
import hashlib
import json
import platform
import posixpath
import re
import unicodedata
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

VERSION = "2.0"
FIXED = {"C01": 8, "C02": 8, "C03": 8, "P01": 9}
ID = re.compile(r"(?<![a-zA-Z0-9])[EeＥｅ][ 　]?[0-9０-９]{1,3}(?![a-zA-Z0-9])")
PREFIX = re.compile(r"^\s*(?:#{1,6}\s*)?[*_【\[（(〔〈<「『]*\s*(" + ID.pattern +
                    r")\s*(?:(?:[】\]）)〕〉>」』*_：:、．|｜]|\.(?!\d))\s*)*")
NUM = r"(?:[+−-])?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[Ee][+−-]?\d+)?"
EXP = r"(?:[²³⁻¹⁰⁴⁵⁶⁷⁸⁹]+|\^?[−-]\d+|\^\d+)"
UNIT = (r"(?:[%％‰]|(?:°\s*[CF]|°|℃|℉|rpm|ppm|ppb|mmHg|kWh|"
        r"[fpnumcµμdkMGT]?(?:mol|Hz|Pa|[mgLl]|[sAWVJNK]|Ω|M|Bq|Gy|Da|[bB]p)|"
        r"h|min|ha|dB|px|days?|hours?|months?|years?|weeks?|minutes?|seconds?|d|wk|yr|"
        r"千克|毫克|微克|毫升|千米|公里|厘米|毫米|微米|平方米|小时|摄氏度|"
        r"毫秒|分钟|个月|周|天|年|月|日|次|例|人|名|组|个|份|台|株|种|项|秒|岁|倍|克|米|百分点)"
        r"(?![a-zA-Z]))")
COMPOUND = UNIT + EXP + r"?(?:\s*[·⋅/]\s*" + UNIT + EXP + r"?|\s+" + UNIT + EXP + r")*"
MAGNITUDE = NUM + r"(?:\s*[×x]\s*10" + EXP + r")?"
QUANTITY = re.compile(r"(" + MAGNITUDE + r")\s*(" + COMPOUND + r")")
OP = r"(?:<=|>=|≤|≥|≠|≈|≃|[=<>＝＜＞])"
SEP = r"(?:[~～–—−至-]|到|to\b)"
INTERVAL = (r"[\[［(（]\s*" + NUM + r"\s*[,，;；]\s*" + NUM + r"\s*[\]］)）]")
RANGE = re.compile(INTERVAL + "|" + NUM + r"(?:\s*" + COMPOUND + r")?\s*" + SEP
                   + r"\s*" + NUM + r"(?:\s*" + COMPOUND + r")?")
STAT = re.compile(
    r"(?<![A-Za-z])(?:(?:CI|IQR|置信区间|四分位距)\s*(?:[:：=为]|of)?\s*(?:"
    + INTERVAL + r"|" + NUM + r"(?:\s*(?:[,，]|" + SEP + r")\s*" + NUM + r")?)|"
    r"(?:p(?:[- ]value)?|χ²|R(?:²|\^2|2)|r_s|df|OR|HR|RR|SD|SEM?|α|β|ρ|η²|"
    r"[ntrzFuχ](?![-+−]?\d)|均值|中位数|样本量)(?:\s*[（(][\d,，. ]+[)）])?\s*"
    r"(?:" + OP + r"|为|:|：|of\b)?\s*" + NUM + r")", re.I)
NUMERIC_REF = re.compile(r"[\[［【]\s*\d+(?:\s*[,，;；、–—\-~至]\s*\d+)*\s*[\]］】]|"
                         r"(?<![a-zA-Zχρη⁻⁰¹²³⁴⁵⁶⁷⁸⁹])[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
YEAR = r"(?:1[89]|20|21)\d\d[a-z]?"
NAME = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ’'-]+"
AUTHOR = (r"(?<![A-Za-z])" + NAME + r"(?:\s+(?:&|and)\s+" + NAME + r"|\s+et\s+al\.?)?"
          r"|[\u4e00-\u9fff]{2,4}等?")
AUTHOR_REF = re.compile(
    r"[(（](?=[^()（）\n]*[A-Za-z\u4e00-\u9fff])[^()（）\n]*?[,， ]\s*" + YEAR + r"[^()（）\n]*[)）]|"
    r"(?:" + AUTHOR + r")\s*(?:[(（]\s*" + YEAR + r"(?:[,;，；]\s*" + YEAR +
    r")*\s*[)）]|[,，]\s*" + YEAR + r")")
TERM = re.compile(
    r"(?<![A-Za-z])(?:[A-Z][A-Z0-9]*(?:[-/][A-Za-z0-9]+)+|[A-Z][A-Z0-9]{1,}|"
    r"Python|Pandas|Linux|Windows|Excel|Word|GitHub|PyTorch|TensorFlow|"
    r"[A-Za-z]+[a-z][A-Z][a-zA-Z0-9]*|[a-z][A-Z]+[A-Za-z]*|"
    + NAME + r"(?:\s+" + NAME + r")+)(?![A-Za-z])|"
    r"[\u4e00-\u9fff]{2,8}(?:大学|学院|研究所|实验室|研究院)|《[^《》\n]+》")
COMPARATOR = re.compile(OP + r"|不超过|不少于|不低于|不高于|大于等于|小于等于|大于|小于|高于|低于|"
                        r"至少|至多|\b(?:at least|at most|less than|greater than|no more than|"
                        r"higher than|lower than|below|above)\b", re.I)
THRESHOLD = re.compile(r"(?i:" + COMPARATOR.pattern + r")\s*" + MAGNITUDE +
                       r"(?:\s*" + COMPOUND + r")?")
NEGATION = re.compile(
    r"尚未|并未|从未|未曾|没有|并非|不能|不得|无法|并不|未|无(?!疑|论)|"
    r"不(?!仅|但|言而喻|同|断|可或缺)|除外|例外|"
    r"(?<![a-z])(?:no|not|never|neither|nor|without|except|unless|cannot)(?![a-z])|n['’]t\b", re.I)
QUALIFIER = re.compile(
    r"初步|可能|提示|或许|推测|相关|关联|尚不|倾向|不确定|受限|仅限|只限|仅(?!如此)|"
    r"\b(?:may|might|could|suggest(?:s|ed|ing)?|preliminary|perhaps|possibly|likely|"
    r"associat(?:ed|ion|ions)|correlat(?:ed|ion|ions)|limited|only|potentially|appears?)\b", re.I)
PLAN = re.compile(
    r"(?<!模)拟(?!合|态)|计划|将要|将(?!来)|待验证|尚未|有待|方案|预期|待冻结|未开展|待定|"
    r"\b(?:plans?|planned|planning|propos(?:e|es|ed|ing|al)|intend(?:s|ed)?|will|would|"
    r"prospective|pending|protocol|not yet|yet to)\b", re.I)
STATE = re.compile(
    r"构造|假设|示例|示意|举例|自述|实测|已(?:经)?(?:完成|开展|实施|验证|发现|达到|观察|收集)|"
    r"\b(?:constructed|illustrative|examples?|hypothetical|self[- ]report(?:ed|s)?|"
    r"completed|conducted|validated|observed|collected|tested|confirmed)\b", re.I)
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
VERBATIM = re.compile(r"逐字|原样|锁定|不得替换|不得改动|verbatim|exact(?:ly)?|unchanged", re.I)
QUOTED = re.compile(r'[“「『"]([^”」』"\n]+)[”」』"]')


def eid(value):
    normal = unicodedata.normalize("NFKC", str(value)).replace(" ", "").upper()
    return "E%02d" % int(normal[1:]) if re.fullmatch(r"E\d{1,3}", normal) else normal


def markers(text):
    return list(dict.fromkeys(eid(m.group()) for m in ID.finditer(text)))


def strip_marker(text):
    return PREFIX.sub("", text, count=1)


def number_at(match):
    # In 3-5 and 3 - 5 the separator is not the sign of the second bound.
    value = match.group(1) if match.lastindex else match.group()
    if value.startswith(("-", "−")) and match.start():
        if match.string[match.start() - 1] in "0123456789%％‰":
            return value[1:]
    return value


def locks(text):
    """Keep duplicates in reading order. Surface forms are cues, not semantic verdicts."""
    text = strip_marker(text)
    quantities = list(QUANTITY.finditer(text))
    pairs = [(number_at(m), m[2]) for m in quantities]
    stats = list(STAT.finditer(text))
    refs = [m for m in NUMERIC_REF.finditer(text)
            if not any(s.start() <= m.start() < s.end() for s in stats)]
    # A bracketed reference and the degrees of freedom of F are not data intervals.
    intervals = [m.group() for m in RANGE.finditer(text)
                 if not any(r.start() <= m.start() < r.end() for r in refs)
                 and not (m.group()[0] in "(（" and re.search(r"[Ft]\s*$", text[:m.start()]))]
    refs.extend(AUTHOR_REF.finditer(text))
    names = [m.group() for m in TERM.finditer(text)
             if not any(q.start(2) <= m.start() < q.end(2) for q in quantities)]
    return {
        "numbers": [number_at(m) for m in re.finditer(NUM, text)],
        "units": [u for _, u in pairs],
        "quantities": [n + u for n, u in pairs],
        "ranges": intervals,
        "statistics": [m.group() for m in stats],
        "citations": [m.group() for m in sorted(refs, key=lambda m: m.start())],
        "symbols": SIGN.findall(text),
        "comparators": COMPARATOR.findall(text),
        "thresholds": THRESHOLD.findall(text),
        "methods": METHOD.findall(text),
        "terms": [re.sub(r"^[在与和及由的被向对](?=[\u4e00-\u9fff]{4})", "", t) for t in names],
        "negations": NEGATION.findall(text),
        "qualifiers": QUALIFIER.findall(text),
        "plans": PLAN.findall(text),
        "states": STATE.findall(text),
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
    return dict(path=path, paragraphs=[], comments=[], highlights=[], tables=[], issues=[],
                sequence=[])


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


def list_markers(doc, numbering):
    """Recognize literal E-prefixed, single-level Word lists without inferring IDs from order."""
    def child_value(node, key, field="val", default=""):
        return next((attr(c, field) for c in node if local(c.tag) == key), default)

    definitions = {}
    for abstract in numbering:
        if local(abstract.tag) != "abstractNum":
            continue
        for level in abstract:
            if local(level.tag) != "lvl" or attr(level, "ilvl", "0") != "0":
                continue
            template = child_value(level, "lvlText")
            fmt = child_value(level, "numFmt")
            if (fmt in {"decimal", "decimalZero"} and "%1" in template
                    and PREFIX.fullmatch(template.replace("%1", "01"))):
                definitions[attr(abstract, "abstractNumId")] = (
                    template, fmt, child_value(level, "start", default="1"))
    lists = {}
    for num in numbering:
        if local(num.tag) != "num":
            continue
        key = child_value(num, "abstractNumId")
        if key not in definitions:
            continue
        template, fmt, start = definitions[key]
        for override in num:
            if local(override.tag) == "lvlOverride" and attr(override, "ilvl") == "0":
                start = child_value(override, "startOverride", default=start)
                if any(local(c.tag) == "lvl" for c in override):
                    start = ""  # An overridden level can change its label format.
        if start.isdecimal() and len(start) <= 3:
            lists[attr(num, "numId")] = (template, fmt, int(start))
    for p in doc["paragraphs"]:
        key = p.get("numId")
        if key not in lists or p.get("ilvl", "0") != "0" or p["part"] != "word/document.xml":
            continue
        template, fmt, index = lists[key]
        lists[key] = (template, fmt, index + 1)
        rendered = template.replace("%1", str(index).zfill(2 if fmt == "decimalZero" else 1))
        match = PREFIX.fullmatch(rendered)
        if match:
            p["list_marker"] = rendered
            p["list_id"] = eid(match[1])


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
        if "word/numbering.xml" in names:
            try:
                list_markers(doc, ET.fromstring(archive.read("word/numbering.xml")))
            except (ET.ParseError, ValueError, zipfile.BadZipFile) as exc:
                doc["issues"].append("numbering.xml: %s" % exc)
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
            if isinstance(item, str) and re.search(r"/(?:paragraphs|passages|segments|段落)$", pointer):
                add_plain(doc, item, here)
            else:
                read_metadata(item, name, inv, doc, here, target)
        return
    if not isinstance(data, dict):
        return
    target = scalar_id(data) or target
    if pointer in ("", "/input", "/manuscript") or (target and re.fullmatch(r"/\d+", pointer)) or re.search(
            r"/(?:paragraphs|passages|targets|segments|edits|段落|目标)(/[^/]+)?$", pointer):
        for k in ("original", "original_text", "source_text", "text", "paragraph", "原文"):
            if isinstance(data.get(k), str):
                pid = data.get("paragraph_id")
                if not pid and re.fullmatch(r"P\d+", str(data.get("id", "")), re.I):
                    pid = data["id"]
                if not target and not pid and "\n" in data[k] and pointer in ("", "/input", "/manuscript"):
                    read_plain(data[k], doc, pointer + "/" + k)
                else:
                    add_plain(doc, data[k], pointer + "/" + k, target, pid)
                    if (data.get("read_only") is True or data.get("editable") is False or
                            data.get("scope") in ("read_only", "readonly", "只读")):
                        doc["paragraphs"][-1]["protected"] = True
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
                if isinstance(item, str) and Path(item).suffix.lower() in (".docx", ".md", ".txt"):
                    item = {"path": item}
                if isinstance(item, dict) and (item.get("path") or item.get("filename")):
                    inv["materials"].append(dict(manifest=name, item=item))
        if key in ("common_task", "common_output") and isinstance(value, str):
            inv["references"].append(dict(manifest=name, field=key, item={"path": value}))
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


def read_plain(text, doc, pointer=""):
    lines, start = [], 0
    one_per_line = not doc["path"].lower().endswith(".md")
    for i, line in enumerate(text.splitlines() + [""], 1):
        if lines and (one_per_line or not line.strip() or PREFIX.match(line) or line.startswith("#")):
            add_plain(doc, "\n".join(lines), pointer + "L%d-L%d" % (start, i - 1))
            lines = []
        if line.strip():
            if not lines:
                start = i
            lines.append(line)


def check_materials(inv):
    known = {f["path"]: f["sha256"] for f in inv["files"]}
    for entry in inv["materials"] + inv["references"]:
        item = entry["item"]
        path = str(item.get("path") or item.get("filename")).replace("\\", "/")
        # Resolve relative links by matching the inventory. Do not open external paths.
        rel = posixpath.normpath((Path(entry["manifest"]).parent / path).as_posix())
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
    for rec in inv["metadata"]:
        if foreign(rec["path"]):
            rec["other_case"] = True


def index_instructions(inv):
    """Link local exceptions only to the named targets. Keep the full rule for review."""
    def index(value, label=""):
        if isinstance(value, dict):
            label = scalar_id(value) or label
            for key, child in value.items():
                index(child, eid(key) if ID.fullmatch(key) else label)
        elif isinstance(value, list):
            for child in value:
                index(child, label)
        elif isinstance(value, str):
            for tag in markers(value) or ([label] if label else []):
                if not ID.fullmatch(value):
                    rules[tag].append(value)

    rules = defaultdict(list)
    for rec in inv["metadata"]:
        if rec["field"] == "case_specific_instruction" and not rec.get("other_case"):
            index(rec["value"], rec.get("id", ""))
    inv["instructions_by_id"] = {k: "\n".join(dict.fromkeys(v)) for k, v in rules.items()}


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


def link_paragraphs(doc):
    """Keep physical order, but connect prose within its own story or table cell."""
    ps = doc["paragraphs"]
    previous = {}
    for i, p in enumerate(ps):
        p.update(index=i, scope="read_only", locks=locks(p["text"]),
                 previous_id=None, next_id=None)
        doc["sequence"].append(dict(paragraph_id=p["id"], target_id=None))
        if not strip_marker(p["text"]).strip():
            continue
        stream = (p["part"], p.get("cell"))
        if stream in previous:
            prev = previous[stream]
            p["previous_id"], prev["next_id"] = prev["id"], p["id"]
        previous[stream] = p


def context(p, lookup):
    def neighbour(key):
        item = lookup.get(p[key])
        if item:
            return dict(paragraph_id=item["id"], text=item["text"])
    return dict(previous=neighbour("previous_id"), next=neighbour("next_id"))


def collect_targets(doc, inv, groups):
    highlights = defaultdict(list)
    comments = defaultdict(list)
    for h in doc["highlights"]:
        highlights[h["paragraph_id"]].append(h)
    for c in doc["comments"]:
        for pid in c["paragraph_ids"]:
            comments[pid].append(c)
        if DIRECTIVE.search(c["text"]) or VERBATIM.search(c["text"]):
            inv["declared_locks"].append(dict(path=doc["path"], comment_id=c["id"],
                                              paragraph_ids=c["paragraph_ids"], value=c["text"]))
    ps = doc["paragraphs"]
    lookup = {p["id"]: p for p in ps}
    duplicate = {pid for pid, count in Counter(p["id"] for p in ps).items() if count > 1}
    if duplicate:
        doc["issues"].append("原段号重复 " + ", ".join(sorted(duplicate)))
    table_refs = defaultdict(list)
    for table in doc["tables"]:
        for cells in table["rows"]:
            for tag in markers(" ".join(c["text"] for c in cells)):
                table_refs[tag].extend(c["id"] for c in cells)
    for i, p in enumerate(ps):
        pid, raw = p["id"], p["text"]
        if DIRECTIVE.search(raw) or VERBATIM.search(raw):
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
        if p.get("list_id"):
            candidates.append((p["list_id"], "numbering", 5 if annotated else 3))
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
        if not labelled and not p.get("list_id") and i:
            j = i - 1
            while j > 0 and not ps[j]["text"].strip() and ps[j].get("cell") == p.get("cell"):
                j -= 1
            prev = ps[j]
            ref = PREFIX.match(prev["text"])
            same_row = prev.get("cell", "").rpartition("C")[0] == p.get("cell", "").rpartition("C")[0]
            if (ref and same_row and (not strip_marker(prev["text"]).strip() or annotated)
                    and prev["part"] == p["part"] and not prev.get("highlighted")
                    and (not strip_marker(prev["text"]).strip()
                         or re.match(r"^\s*[【\[（(].+[】\]）)]\s*$", prev["text"]))):
                rank = 4 if annotated else (3 if p["part"] == "text" else 1)
                candidates.append((eid(ref[1]), "adjacent", rank))
        # One paragraph may be identified by both its adjacent heading and comment.
        signals = defaultdict(list)
        for tag, kind, rank in candidates:
            signals[tag].append((rank, kind))
        for tag, clues in signals.items():
            rank, kind = max(clues)
            # A register, a reference to another paragraph or a protected paragraph
            # never takes precedence over numbered prose.
            if ("cell" in p or pid in duplicate or p.get("protected")
                    or (kind == "inline" and not re.search(r"[【\[（(]\s*" + ID.pattern, raw))
                    or re.match(r"^\s*(?:本段只读|只读|不得改写|read.only\b|若原句已清楚|"
                                r"编辑要求[：:]|编辑委托[：:])", strip_marker(raw), re.I)
                    or any(re.search(r"(?:本段只读|整段锁定|本段不改|do not edit this paragraph)",
                                     c["text"], re.I) for c in single)):
                rank = 1
            if len(signals) > 1:
                rank = 1
                inv["issues"].append(doc["path"] + " " + pid + " 标记冲突 " + ", ".join(signals))
            groups[tag].append(dict(id=tag, path=doc["path"], paragraph_id=pid,
                                    via=kind, signals=[k for _, k in clues], rank=rank,
                                    original=strip_marker(raw),
                                    comment_ids=p.get("comment_ids", []),
                                    context=context(p, lookup), table_refs=table_refs[tag],
                                    case_specific_instruction=inv["instructions_by_id"].get(tag, ""),
                                    highlights=highlights[pid], locks=p["locks"]))
        if annotated and not candidates and not labelled:
            p["review_scope"] = True


def select_targets(inv):
    groups = defaultdict(list)
    locations = {}
    index_instructions(inv)
    for doc in inv["documents"]:
        link_paragraphs(doc)
        if doc.get("other_case"):
            continue
        collect_targets(doc, inv, groups)
        for p, slot in zip(doc["paragraphs"], doc["sequence"]):
            locations[doc["path"], p["id"]] = (p, slot)
        inv["issues"].extend(doc["path"] + ": " + issue for issue in doc["issues"])
    count = FIXED.get(str(inv.get("case_id", "")), 0)
    for label, rows in sorted(groups.items(), key=lambda pair: int(pair[0][1:])):
        rows.sort(key=lambda x: -x["rank"])
        inv["candidates"].extend(rows)
        if count and not 1 <= int(label[1:]) <= count:
            inv["issues"].append(label + " 超出本案编号范围，按只读线索处理")
            continue
        if rows[0]["rank"] < 2 or (len(rows) > 1 and rows[0]["rank"] == rows[1]["rank"]):
            inv["issues"].append(label + " 候选定位不唯一或仅有弱线索，按 Word 核对")
            continue
        if len(rows) > 1:
            inv["issues"].append(label + " 存在多处标记，需排除目录或委托索引")
        target = rows[0]
        p, slot = locations[target["path"], target["paragraph_id"]]
        slot["target_id"] = p["target_id"] = label
        p["scope"] = "target"
        inv["targets"].append(target)
    for (name, pid), (p, slot) in locations.items():
        source = strip_marker(p["text"])
        tokens = set(explicit_tokens(inv, slot["target_id"], source))
        # Use only explicit quoted text in a lock directive, never every highlighted span.
        for rec in inv["declared_locks"]:
            if rec["path"] != name or "pointer" in rec or not VERBATIM.search(rec["value"]):
                continue
            if "comment_id" in rec and pid not in rec["paragraph_ids"]:
                continue
            ids = markers(rec["value"])
            if ids and slot["target_id"] not in ids:
                continue
            tokens.update(t for t in QUOTED.findall(rec["value"]) if t.strip() and t in source)
        p["locks"]["declared"] = sorted(tokens)
        instruction = inv["instructions_by_id"].get(slot["target_id"])
        if instruction:
            p["locks"]["case_specific_instruction"] = [instruction]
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
               files=[], documents=[], declared_locks=[], materials=[], references=[], candidates=[],
               targets=[], issues=[])
    if not root.exists():
        inv["issues"].append("输入路径不存在 " + str(root))
    single = root.is_file()
    manifest = single and root.name.lower() in ("case.json", "input.json")
    base = root.parent if single else root
    paths = [root] if single else root.rglob("*")
    if manifest:
        # A direct manifest argument permits its companion and named files, not
        # unrelated manuscripts in the same directory.
        companion = base / ("case.json" if root.name.lower() == "input.json" else "input.json")
        if companion.is_file():
            paths.append(companion)
    ordered = sorted(paths, key=lambda p: (len(p.parts),
                     {"case.json": 0, "input.json": 1}.get(p.name.lower(), 2), str(p)))
    for path in ordered:
        ext = path.suffix.lower()
        if (ext not in (".docx", ".md", ".txt", ".json") or path.name.startswith("~$")
                or not path.is_file() or path.is_symlink() or out in path.resolve().parents):
            continue
        name = path.relative_to(base).as_posix()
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
                if manifest:
                    for rec in inv["materials"] + inv["references"]:
                        if rec["manifest"] != name:
                            continue
                        item = rec["item"]
                        rel = str(item.get("path") or item.get("filename")).replace("\\", "/")
                        linked = (path.parent / rel).resolve()
                        if base in linked.parents and linked not in ordered:
                            ordered.append(linked)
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
