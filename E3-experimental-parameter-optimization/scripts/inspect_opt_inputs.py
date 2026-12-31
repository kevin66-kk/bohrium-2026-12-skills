"""Read a case tree into a full text and locator index in a separate work area."""
import argparse
import base64
import csv
from decimal import Decimal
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
    from verify_delivery import contract_fields, field_specs
except ImportError:  # Also allow a standalone copy for inspection only.
    field_specs = None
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

# Narrower than the general clues. A match is a cue to review a clause, never
# an assertion that the condition applies to any particular plan.
HIDDEN = {k: re.compile(v, re.I) for k, v in {
    "domain": TERMS["domain"] + r"|设备|材料|极限|红线|下界|上界|白名单|档位|至少|不得|不超过|权重|独立|equipment|material|tolerance|resolution|floor|ceiling|weight|caps",
    "cost": TERMS["price"] + r"|tariff|fixed|stock|库存|预购|承诺",
    "duration": TERMS["booking"] + r"|分钟|小时|完工|finish|time[ _-]?cap",
    "exclusive_paths": r"互斥|二选一|分支|止损|路径|branch|mutually[ _-]?exclusive|alternative[ _-]?paths?",
    "exclusive_window": r"独占|独享|预约|时窗|预订|不可共享|禁止重叠|不得重叠|不得并行|不可并行|排他|"
                        r"exclusiv|(?<!p)reserv|book(?:ing|ed)|windows?|time[ _-]?slot|blackout|no[ _-]?overlap",
    "changeover": r"清洗|清洁|冲洗|换线|换型|切换|缓冲|清场|冷却|换批|"
                  r"clean|wash|purge|flush|rinse|change[ _-]?over|switch|buffer|cool[ _-]?down|set[ _-]?up|turnaround",
    "pack_minimum": r"起订|起购|最低采购|最少采购|整[包箱套盒袋批]|按[包箱盒]|每[包箱盒]|包装|"
                    r"pack|moq|min(?:imum)?[ _-]?(?:order|purchase|lot)|lot[ _-]?size|whole[ _-]?box",
    "parallel_limit": r"并行|并发|同时|工位|通道|通量|产能|容量|"
                      r"parallel|concurren|simultaneous|capacity|throughput|channels?|max[ _-]?slots?",
    "interlock": r"互锁|联锁|互斥|安全|温度|压力|耐温|耐压|超温|超压|禁配|"
                 r"interlock|safety|incompatib|mutex|temperature|pressure|(?:^|[^a-z])temp(?:[^a-z]|$)|"
                 r"(?:^|[^a-z])[TP]\s*[<>=≤≥]|℃|°C|[kM]Pa\b",
    "control": r"对照|空白|阴性|阳性|参照组|基准组|control(?!ler)|blanks?|baseline[ _-]?group",
    "retest": r"复测|重测|复验|重试|重复|复检|平行样|确认实验|确认试验|"
              r"re[ _-]?(?:test|run|measure|check|peat|tr(?:y|ies))|replicat|confirmation",
}.items()}
NOTE = re.compile(r"备注|说明|脚注|附注|注[:：]|注\d|[＊*†‡※]|(?:foot|end)?note|remark|memo|comment", re.I)
NUMBER = re.compile(r"(?<![A-Za-z0-9.])[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?")
CLAUSE_BREAK = re.compile(r"[;；。！？\n]|[，,、](?!\s*[+\-−]?\d)")
GROUP = re.compile(r"(?:versioned|original|input)?(?:candidate|proposed|alternative|候选|备选|原始)?"
                   r"(?:plans?|candidates?|versions?|proposals?|方案|候选|版本)(?:ids?|list|versions|列表|清单|版本)?")
PLAN_IDS = ("candidateid", "planid", "candidateplanid", "proposalid", "candidatecode",
            "候选方案id", "候选id", "方案id", "候选编号", "候选方案编号", "方案编号", "方案号")
GENERIC_IDS = ("id", "编号", "code", "label", "name", "名称", "方案", "候选", "候选方案", "plan", "candidate")
PLAN_LABELS = {"candidate", "plan", "候选", "方案", "候选方案"}
VERSIONS = ("version", "versionid", "versionno", "versionnumber", "planversion", "candidateversion",
            "candidateplanversion", "revision", "rev", "ver", "planrev", "版本", "版本号", "方案版本",
            "候选版本", "候选方案版本", "方案版本号")
TEXT_ID = re.compile(
    r"(?:(?<![a-z])(?:candidate(?:[ _-]?plan)?|plan|proposal)(?=id|code|[^a-z])|候选(?:方案)?|备选(?:方案)?|方案)"
    r"(?:[ _-]?(?:id|编号|号|code))?[\s:=：#'\"“为_-]*"
    r"([a-z0-9][a-z0-9_.-]*|[甲乙丙丁戊己庚辛壬癸])", re.I)
TEXT_VERSION = re.compile(
    r"(?:(?:版本号?|(?<![a-z])(?:version|rev(?:ision)?|ver))[.\s:=：#'\"“为_-]*|(?<![a-z0-9])(?=v\d))"
    r"([a-z]*\d+[0-9a-z]*(?:[._-][0-9a-z]+)*|[a-z](?![0-9a-z]))", re.I)


def key_name(label):
    return re.sub(r"[\W_]+", "", label.casefold())


def pointer_at(parent, key):
    return parent + "/" + str(key).replace("~", "~0").replace("/", "~1")


def index_refs(rec, candidates, constraints, tree=None):
    """Keep the identity tuple together. Do not fill missing cells from nearby versions."""
    path = rec["path"]
    plan_file = bool(re.search(r"candidate|plans?(?:[ _.-]|$)|候选|方案", path, re.I))

    def clause(loc, text, context="", owner=None):
        if not text.strip():
            return
        scope = context + " " + text
        parts = None
        for kind, pattern in HIDDEN.items():
            if not pattern.search(scope):
                continue
            # Keep the entire line for verification, but do not mix numbers
            # from clearly separate clauses. Never infer a comparator or unit.
            if parts is None:
                parts = CLAUSE_BREAK.split(text)
            selected = parts if pattern.search(context) else [p for p in parts if pattern.search(p)]
            constraints.append(dict(path=path, locator=loc, text=text, context=context,
                                    candidate_locator=owner, kind=kind, note=bool(NOTE.search(scope)),
                                    numbers=[n for p in selected for n in NUMBER.findall(p)]))

    def identity(loc, text, ident, version, data=None):
        if ident[0] is not None or version[0] is not None:
            fields = {}

            def flatten(row, prefix=""):
                for k, v in row.items():
                    if key_name(k) in PLAN_IDS + GENERIC_IDS + VERSIONS or GROUP.fullmatch(key_name(k)):
                        continue
                    if isinstance(v, dict):
                        flatten(v, prefix+k+".")
                    else:
                        fields[prefix+k] = v
            flatten(data or {})
            candidates.append(dict(path=path, locator=loc, text=text, id=ident[0], version=version[0],
                                   id_locator=ident[1], version_locator=version[1], fields=fields))

    empty = (None, None)

    def pair(fields, member=False, hint=empty, rev=empty):
        def first(keys):
            return next((fields[k] for k in keys if k in fields), empty)
        ident = first(PLAN_IDS)
        version = first(VERSIONS)
        labelled = version != empty and ("id" in fields or fields.keys() & PLAN_LABELS)
        if not member and ident == empty and not labelled:
            return empty, empty
        if ident == empty:
            ident = first(GENERIC_IDS if hint == empty else ("id", "编号", "code"))
        return (hint if ident == empty else ident), (rev if version == empty else version)

    def inline(loc, text):
        hits = list(TEXT_ID.finditer(text))
        start = len(candidates)
        for i, hit in enumerate(hits):
            plan_id = hit[1].rstrip(".")
            if plan_id.lower() in ("version", "id", "plan", "plans", "candidate", "candidates"):
                continue
            end = hits[i+1].start() if i+1 < len(hits) else len(text)
            end = hit.end() + len(re.split(r"[，,、；;]\s*(?=[A-Za-z0-9]+[-_]v\d)", text[hit.end():end], maxsplit=1)[0])
            version = TEXT_VERSION.search(text, hit.end(), end)
            if (not version and len(plan_id) > 1 and plan_id.islower() and plan_id.isalpha()
                    and not re.search(r"[:=]|id|code", hit[0], re.I)):
                continue
            identity(loc, text[hit.start():end], (plan_id, loc), (version[1], loc) if version else empty)
        if len(candidates) == start and (plan_file or re.search(r"候选|方案|candidate|\bplan\b", text, re.I)):
            for version in TEXT_VERSION.finditer(text):
                identity(loc, text, empty, (version[1], loc))

    def walk(data, ptr="", group="", member="", hint=empty, rev=empty, owner=None):
        if isinstance(data, dict):
            fields = {key_name(k): (str(v), pointer_at(ptr, k)) for k, v in data.items()
                      if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip()}
            ident, version = pair(fields, member or group, hint if member else empty, rev)
            # Do not count the enclosing manifest's revision as a fourth plan.
            if not member and any(isinstance(v, (list, dict)) and
                                  key_name(k).endswith(("candidates", "plans", "候选方案"))
                                  for k, v in data.items()):
                ident, version, group = empty, empty, ""
            found = ident != empty or version != empty
            nested = any(key_name(k) in ("versions", "版本") and isinstance(v, (list, dict))
                         for k, v in data.items())
            if found:
                owner = ptr or "/"
                if version != empty or not nested:
                    identity(owner, " | ".join(v for v, _ in (ident, version) if v is not None),
                             ident, version, data)
            for k, child in data.items():
                name, loc = key_name(k), pointer_at(ptr, k)
                if name == "outputcontract":
                    continue  # Schema examples and required field names are not original plans.
                if GROUP.fullmatch(name):
                    versions = name.endswith(("versions", "版本"))
                    walk(child, loc, group="versions" if versions else "plans",
                         hint=ident if versions else empty, owner=owner)
                elif group and not found:
                    if group == "versions":
                        walk(child, loc, member=group, hint=hint, rev=(k, loc), owner=owner)
                    else:
                        walk(child, loc, member=group, hint=(k, loc), owner=owner)
                else:
                    walk(child, loc, owner=owner)
        elif isinstance(data, list):
            for i, child in enumerate(data):
                walk(child, pointer_at(ptr, i), member=group, hint=hint, owner=owner)
        elif data is not None:
            text = data if isinstance(data, str) else json.dumps(data)
            clause(ptr or "/", text, ptr, owner)
            if member and not isinstance(data, bool) and text.strip() and not re.search(
                    r"\.(?:pdf|csv|tsv|jsonl?|ya?ml|xlsx|md|txt)$", text, re.I):
                if member == "versions":
                    identity(ptr, text, hint, (text, ptr) if rev == empty else rev)
                else:
                    identity(ptr, text, (text, ptr), empty)
            elif isinstance(data, str) and NOTE.search(ptr):
                inline(ptr, text)

    def table_row(loc, cells, headers, raw=""):
        labels = {col: v.strip() for col, (v, _) in cells.items()}
        keys = {key_name(v) for v in labels.values()}
        if not headers or keys.intersection(PLAN_IDS + VERSIONS):
            for value, ref in cells.values():
                if NUMBER.search(value):
                    clause(ref, value)
            return labels
        fields = {key_name(headers.get(col, "")): (v.strip(), ref)
                  for col, (v, ref) in cells.items() if v.strip()}
        ident, version = pair(fields, plan_file or fields.keys() & PLAN_LABELS or fields.keys() & set(VERSIONS))
        owner = loc if ident != empty or version != empty else None
        if owner:
            identity(loc, raw or " | ".join(v for v, _ in cells.values()), ident, version,
                     {headers[col]: v for col, v in labels.items() if headers.get(col)})
        for col, (value, ref) in cells.items():
            header = headers.get(col, "")
            clause(ref, value, header, owner)
            if NOTE.search(header):
                inline(ref, value)
        return headers

    headers = {}
    if rec.get("json_valid"):
        if tree is None:
            tree = json.loads(rec["text"], parse_float=str)
        walk(tree, group="plans" if plan_file else "")
    elif "rows" in rec:
        for i, row in enumerate(rec["rows"], 1):
            cells = {j: (v, f"row {i} col {j}") for j, v in enumerate(row, 1)}
            headers = table_row(f"row {i}", cells, headers)
    elif "sheets" in rec:
        for tab in rec["sheets"]:
            prefix, headers = tab["name"] + "!", {}
            for row in tab["rows"]:
                cells = {re.sub(r"\d+$", "", coord): (v, prefix + coord) for coord, v in row.items()}
                headers = table_row(prefix + next(iter(row)), cells, headers)
    else:
        for loc, text, _ in locate(rec):
            if path.lower().endswith(".jsonl"):
                try:
                    row = json.loads(text, parse_float=str)
                except ValueError:
                    pass  # The raw line remains searchable.
                else:
                    walk(row, loc + "#", member="plans" if plan_file else "")
                    continue
            if "|" in text:
                columns = text.strip().strip("|").split("|")
                if re.fullmatch(r"[-|: \t]+", text):
                    continue
                if headers or {key_name(v) for v in columns}.intersection(PLAN_IDS + VERSIONS):
                    cells = {i: (v.strip(), loc) for i, v in enumerate(columns)}
                    headers = table_row(loc, cells, headers, text)
                    continue
            headers = {}
            clause(loc, text)
            inline(loc, text)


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
            yield from json_entries(v, pointer_at(pointer, k))
    else:
        yield pointer or "/", json.dumps(value, ensure_ascii=False)


def finite_number(token):
    n = float(token)
    if not math.isfinite(n):
        raise ValueError(f"non-finite or out-of-range JSON number: {token}")
    return n


def locate(rec, tree=None):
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
        if tree is None:
            tree = json.loads(rec["text"], parse_float=str)
        for pointer, value in json_entries(tree):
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
            rows = csv.reader(io.StringIO(rec["text"], newline=""), delimiter="," if suffix == ".csv" else "\t")
            rec["rows"], rec["row_lines"] = [], []
            first = 1
            for row in rows:
                rec["rows"].append(row)
                rec["row_lines"].append([first, rows.line_num])
                first = rows.line_num + 1
        if suffix == ".json":
            value = json.loads(rec["text"], parse_constant=finite_number, parse_float=finite_number)
            rec["json_valid"] = True
            return value
    else:
        warn("checksum only, review original format")


def inspect(root, out):
    files, warnings, case = [], [], {}
    candidates, constraints = [], []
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
            tree = json.loads(rec["text"], parse_float=str) if rec.get("json_valid") else None
            for loc, text, context in locate(rec, tree):
                if not text.strip():
                    continue
                search = " ".join((rel, loc, context, text))
                for k, regex in PATTERNS.items():
                    if regex.search(search):
                        clues[k].append(dict(path=rel, locator=loc, text=text))
            index_refs(rec, candidates, constraints, tree)
        except Exception as exc:
            warn(f"review original ({type(exc).__name__}: {exc})")
    if "case_id" not in case or "output_contract" not in case:
        warnings.append("case.json: check case_id and output_contract against original")
    contract = case.get("output_contract")
    return dict(case_id=case.get("case_id"), output_contract=contract,
                candidate_refs=candidates, constraint_refs=constraints,
                contract_fields=contract_fields(contract), files=files, clues=clues, warnings=warnings)


def contract_map(schema):
    paths = {}

    def visit(spec, path="", needed=None):
        if isinstance(spec, str):
            spec = {"type": spec}
        if path and isinstance(spec, dict):
            paths[path] = {k: spec[k] for k in ("type", "enum", "nullable", "minItems") if k in spec}
            if needed is not None:
                paths[path]["required"] = needed
            if "items" in spec:
                visit(spec["items"], path+"[]")
        for key, (child, required) in field_specs(spec, root=not path).items():
            visit(child, path+"."+key if path else key, required)
    if field_specs:
        visit(schema)
    return paths or schema


PLAN_HINTS = {
    "parameters": r"参数|温度|压力|档位|转速|电压|param|value|temp|pressur|level|speed|setting|rpm|voltage|^(?:t|p|x|ms|ph)$",
    "response": r"响应|指标|净值|产率|response|yield|metric|score|outcome|^y$",
    "samples": r"样本|样品|重复|sample|rep|count|^n$",
    "cost": r"成本|费用|预算|元|cost|price|budget|fee|cny",
    "duration": r"工期|时长|周期|时间|分钟|duration|finish|time|cycle|hour|day",
    "booking": r"预约|独占|窗口|book|reserv|window|slot",
}


def short(value):
    s = json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else str(value)
    return value if len(s) <= 260 else s[:260]+"…"


def plan_rows(refs, warnings):
    # One source per version.
    rows = {}
    def rank(r):
        return (not r["fields"], not (r["id"] and r["version"]), r["path"] != "case.json")
    for r in sorted(refs, key=rank):
        pair = r["id"], r["version"]
        if pair in rows:
            old = rows[pair]["fields"]
            if any(str(old[k]) != str(v) for k, v in r["fields"].items() if k in old):
                warnings.append(f"候选冲突 {pair}，回查 {r['path']} {r['locator']}")
            continue
        rows[pair] = r
    result = []
    if len(rows) > 3:
        warnings.append("仅列优先三条，完整备选与歧义查 candidate_refs")
    bases = {}
    for r in list(rows.values())[:3]:
        row = {k: r[k] for k in ("id", "version", "path", "locator")}
        vals = r["fields"] or {"text": r["text"]}
        row["fields"] = {k: short(v) for k, v in list(vals.items())[:32]}
        if len(vals) > 32:
            row["more"] = len(vals)-32
        labels = []
        for k, v in vals.items():
            if v in (None, [], {}) or str(v).strip().lower() in ("", "-", "na", "n/a", "null", "未知"):
                continue
            if re.search(r"units?$|currency|basis|method|单位|币种|口径|测法", k, re.I):
                bases.setdefault(k, set()).add(str(v))
            else:
                labels.append(k if k != "text" else str(v))
        row["missing"] = [k for k in ("id", "version") if not r[k]] + [
            k for k, regex in PLAN_HINTS.items() if not any(re.search(regex, s, re.I) for s in labels)]
        result.append(row)
    for key, vals in bases.items():
        if len(vals) > 1:
            warnings.append(f"可比性待核 {key} 有不同取值，统一口径后比较")
    if len(result) != 3 or any(not (r["id"] and r["version"]) for r in result):
        warnings.append("三份候选身份待核，查 candidate_refs 与原件")
    return result


BOUND = re.compile(r"([a-z]{1,32}|温度|压力|时长|浓度|转速)[/_ ]*(min|max|下限|上限|>=|<=|≥|≤)"
                   r"[:：= ]*(-?\d+(?:\.\d+)?)\s*([a-z°℃%]*)", re.I)


def brief(index):
    warnings = index["warnings"].copy()
    files = {f["path"]: f["text"] for f in index["files"]}
    if any(f.get("json_valid") and f["path"] == "case.json" for f in index["files"]):
        case = json.loads(files["case.json"])
        if isinstance(case, dict):
            case.pop("output_contract", None)
            files["case.json"] = json.dumps(case, ensure_ascii=False)
    proposals = plan_rows(index["candidate_refs"], warnings)
    for path in re.findall(r'"(?:/input/)?([^"\n]+?\.(?:pdf|csv|xlsx?|txt|md|tsv|jsonl?|ya?ml))"',
                           files.get("case.json", ""), re.I):
        if path.removeprefix("./") not in files and "output" not in path and path != "result.json":
            warnings.append("文件待核 " + path)
    if "task.md" not in files:
        warnings.append("请定位任务原文 task.md")
    for label, pattern in (("单价", r"单价|每包|元/|price|(?<![a-z])rate|per_"),
                           ("历史方差", r"variance|stddev|stdev|方差|标准差|(?<![a-z])(?:std|sd)(?![a-z])")):
        if not any(re.search(pattern, s, re.I) for s in files.values()):
            warnings.append(label + "未定位明示值，按原件核算或列未知")

    clauses, limits = {}, {}
    for r in index["constraint_refs"]:
        path, loc, label, text = r["path"], r["locator"], r["context"], r["text"]
        # Group axis and window endpoints.
        array = label == loc and re.search(r"/\d+$", loc)
        if array:
            loc = loc[:array.start()]
        key = path, loc, "" if array else label
        values, kinds = clauses.setdefault(key, ({}, []))
        values[r["locator"]] = text
        if r["kind"] in kinds:
            continue
        kinds.append(r["kind"])
        if r["candidate_locator"]:
            continue
        bound = re.fullmatch(r"/(floors|limits)/([^/]+)", label)
        key = bound[2]+(" min" if bound[1]=="floors" else " max") if bound else label
        for name, op, x, unit in BOUND.findall((key+" "+text).lower()):
            low, high = limits.setdefault((name, unit), [[], []])
            (low if op in ("min", "下限", ">=", "≥") else high).append(Decimal(x))
    for (name, unit), (low, high) in limits.items():
        if low and high and max(low) > min(high):
            warnings.append(f"约束冲突线索 {name} 下界 {max(low)} > 上界 {min(high)} {unit}，核单位与适用范围")
    hints = []
    def priority(key):
        path, loc, label = key
        cap = re.search(r"budget|deadline|weight|floor|限额|预算|工期|权重", loc+label, re.I)
        history = re.search(r"histor|历史", path+loc, re.I)
        return (bool(history), not cap, path.endswith(".pdf"), path not in ("case.json", "task.md"), -len(clauses[key][1]))
    for path, loc, context in sorted(clauses, key=priority):
        if len(hints) == 48:
            warnings.append(f"仅列48条线索，共{len(clauses)}条，继续查 constraint_refs")
            break
        values, kinds = clauses[path, loc, context]
        text = values[loc] if loc in values else "[" + ", ".join(values.values()) + "]"
        hints.append(dict(path=path, locator=loc, kinds=kinds,
                          text=short(text if not context or context == loc else context+" "+text)))
    return dict(case_id=index["case_id"], contract=contract_map(index["output_contract"]),
                candidates=proposals, constraints=hints, warnings=warnings,
                note="missing 仅指本版未定位，禁止跨版借值。省略处与原文查 opt_inputs.json。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    if not root.is_dir() or root == out or root in out.parents or out in root.parents:
        parser.error("use a readable input directory and separate work directory")
    delivery = Path("/app/output").resolve()
    if (out == delivery or delivery in out.parents or root == delivery
            or delivery in root.parents or root in delivery.parents):
        parser.error("the input inventory belongs in work, never in the delivery directory")
    out.mkdir(parents=True, exist_ok=True)
    dest, summary = out / "opt_inputs.json", out / "opt_brief.json"
    for p in (dest, summary):
        if p.is_symlink() or (p.exists() and p.stat().st_nlink != 1):
            parser.error("linked index path")
    index = inspect(root, out)
    with dest.open("w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    report = brief(index)
    summary.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(index=str(dest), brief=str(summary), files=len(index["files"]), case_id=index["case_id"],
                          candidate_refs=len(index["candidate_refs"]), constraint_refs=len(index["constraint_refs"]),
                          candidates=[[r["id"], r["version"]] for r in report["candidates"]],
                          contract_fields=index["contract_fields"], warnings=len(report["warnings"]))))


if __name__ == "__main__":
    main()
