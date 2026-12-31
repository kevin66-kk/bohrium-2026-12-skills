"""Read-only inventory. All inferred labels and versions are retrieval hints."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"JSON 重复键 {key}")
        result[key] = value
    return result


def _invalid(value):
    raise ValueError(f"非法 JSON 数值 {value}")


def _number(token):
    number = float(token)
    return number if math.isfinite(number) else _invalid(token)


def _parse(text, parse_float=_number):
    return json.loads(text, object_pairs_hook=_unique, parse_float=parse_float, parse_constant=_invalid)


def load_json(path, parse_float=_number):
    obj = _parse(Path(path).read_text(encoding="utf-8-sig"), parse_float)
    if not isinstance(obj, (dict, list)):
        raise ValueError(f"{path} 应为 JSON 对象或数组")
    return obj


_REQUIRED = ("required", "required_fields", "required_keys", "required_result_fields", "required_top_level",
             "required_top_level_fields", "required_top_level_keys", "required_result_json_fields",
             "result_json_required_fields", "required_result_keys")
_GROUPS = ("fields", "properties", "result_json_fields", "top_level_fields", "optional_fields")
_WRAPPERS = ("result.json", "result_json", "result_json_schema", "schema", "json_schema")


def contract_spec(case):
    """Return mandatory keys separately from all declared top-level fields and their specs."""
    required, fields = {}, {}

    def add(key, spec, mandatory):
        if not isinstance(key, str) or not key.strip():
            return
        if isinstance(spec, dict) and isinstance(spec.get("required"), bool):
            mandatory = spec["required"]
        if mandatory:
            required[key] = None
        if spec or key not in fields:
            fields[key] = spec

    def collect(items, mandatory):
        if isinstance(items, dict):
            for key, spec in items.items():
                add(key, spec, mandatory)
        elif isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    name = next((item[k] for k in ("name", "field", "key", "field_name")
                                 if isinstance(item.get(k), str)), None)
                    if name:
                        add(name, item, mandatory)
                    else:
                        collect(item, mandatory)
                elif isinstance(item, str):
                    add(item, {}, mandatory)
        elif isinstance(items, str):
            for key in re.split(r"[,，\n]", items):
                if re.fullmatch(r"[\w.-]+", key.strip()):
                    add(key.strip(), {}, mandatory)

    def visit(obj):
        if not isinstance(obj, dict):
            collect(obj, True)
            return
        groups = [k for k in _REQUIRED + _GROUPS if isinstance(obj.get(k), (list, dict))]
        wrappers = [k for k in _WRAPPERS if isinstance(obj.get(k), (list, dict))]
        if not groups and not wrappers:
            collect(obj, True)
            return
        explicit = any(k in _REQUIRED for k in groups)
        for key in groups:
            # A JSON Schema property is optional unless required by name.
            mandatory = key in _REQUIRED or (not explicit and key not in ("properties", "optional_fields"))
            collect(obj[key], mandatory)
        # Some contracts put type descriptors beside their required-name list.
        for key in required.keys() & obj.keys():
            if key not in groups and key not in wrappers and isinstance(obj[key], (str, dict)):
                add(key, obj[key], True)
        for key in wrappers:
            visit(obj[key])

    visit(case.get("output_contract"))
    return list(required), fields


def contract_fields(case):
    return list(contract_spec(case)[1])


_PLAN = re.compile(r"plan|candidate|方案|候选", re.I)
_IDS = ("plan_id", "candidate_id", "方案id", "候选id", "方案编号", "方案")
_VERSION_IDS = ("version_id", "candidate_version_id", "plan_version_id", "plan_version",
                "candidate_version", "revision", "版本id", "版本号")
_VERSIONS = _VERSION_IDS + ("version", "版本")
_VERSION_GROUPS = {"versions", "candidate_versions", "plan_versions", "version_ids"}
_LABEL = re.compile(r"^\s*[-#*]*\s*(" + "|".join(_IDS + _VERSIONS) + r""")\s*[:：=]\s*['"]?([\w.-]+)""", re.I)
_VERSION = re.compile(r"""(?<![a-z])v\d+(?:[._-]\d+)*|(?:version(?![a-z_])|版本)\s*[:：=]?\s*['"]?([a-z0-9_-]+(?:\.[a-z0-9_-]+)*)""", re.I)
_KINDS = {
    "resource": r"resource|inventory|equipment|material|库存|资源|设备|材料|耗材",
    "price": r"pricing|price|quote|cost|采购|报价|单价|价格|费用",
    "booking": r"booking|slot|schedule|calendar|预约|排期|窗口",
    "approval": r"approval|ethic|permit|safety|审批|许可|伦理|安全|备案",
    "sop": r"(?<![a-z])sop(?![a-z])|规程",
    "contract": r"(?<!output_)contract|合同|约定",
    "domain": r"domain|(?:parameter|device)[_ -]?(?:range|limits?)|参数域|量程|取值范围",
}

# These terms trigger a check of the original clause, never a resource status or verdict.
_CLAUSES = {kind: re.compile(pattern, re.I) for kind, pattern in {
    "footnote": r"脚注|尾注|表注|备注|附注|注[：:]|footnote|table[_ -]?note|^\s*(?:[*†‡※⁎¹²³]|notes?\s*[:：])",
    "exclusive_window": r"独占|排他|不可并行|不可重叠|预约|开窗|关窗|时窗|exclusive|booking|time[_ -]?(?:slot|window)|no[_ -]?(?:overlap|parallel)",
    "changeover": r"换料|换批|换样|清洗|灭菌|消毒|缓冲|切换|change[_ -]?over|sterili[sz]|cleaning|buffer|turnaround",
    "pack_minimum": r"整包|起订|起购|最低采购|按包|每包|/包|包装|pack[_ -]?size|whole[_ -]?pack|min(?:imum)?[_ -]?(?:pack|order)|(?<![a-z])moq(?![a-z])",
    "approval": r"审批|批准|批件|许可|备案|回执|危化|伦理|生物安全|approval|permit|ethic|bio[_ -]?safety|hazard|(?<![a-z])irb(?![a-z])",
    "control": r"对照|空白组|基准组|质控|controls?(?![a-z])|blank[_ -]?(?:group|sample)|required[_ -]?qc",
    "conservation": r"样本|样品|试剂|用量|余量|库存|守恒|留样|备用|损耗|单耗|重复数|sample|specimen|reagent|replicate|reserve|stock|balance|consumption",
    "outsource_lead": r"外协|委外|外包|周转|交期|货期|outsourc|subcontract|lead[_ -]?time|turnaround",
    "validation": r"复测|重测|复读|复验|(?:确认|验证|复核)(?:实|试)验|re[_ -]?(?:test|read|check|measure)|confirmatory|confirmation|validation",
}.items()}


def _escape(key):
    return str(key).replace("~", "~0").replace("/", "~1")


def _leaves(node, field=""):
    """Use relative JSON pointer paths. Never splice a parent or sibling into a revision."""
    if not isinstance(node, (dict, list)) or not node:
        yield field, node
        return
    for key, value in (node.items() if isinstance(node, dict) else enumerate(node)):
        if not field and key in (*_IDS, *_VERSIONS, "id", "output_contract"):
            continue
        yield from _leaves(value, field + "/" + _escape(key))


class _Hints:
    """Bound the retrieval index independently of the full, unabridged text copies."""
    def __init__(self, manifest):
        self.manifest = manifest
        self.records = []
        self.clipped = set()
        self.counts = {}

    def clause(self, path, locator, value, field=""):
        text = value.strip() if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if not text and not field:
            return
        hits = {}
        for kind, pattern in _CLAUSES.items():
            match = pattern.search(text)
            if match:
                hits[kind] = match.start()
            elif field and pattern.search(field):
                hits[kind] = 0
        if not hits:
            return
        rows = self.manifest["clause_hints"]
        if len(rows) >= 400 or all(self.counts.get((path, k), 0) >= 20 for k in hits):
            self.clipped.add("clause_hints")
            return
        for kind in hits:
            self.counts[path, kind] = self.counts.get((path, kind), 0) + 1
        start = max(0, min(hits.values()) - 40)
        hint = dict(path=path, locator=locator, kinds=list(hits), quote=text[start:start+160])
        if field:
            hint["field"] = field[:120]
        rows.append(hint)

    def candidate(self, plan, cells):
        # Each entry is one independently located occurrence, including conflicting duplicates.
        if plan.get("plan_id") is None and plan.get("version") is None:
            return
        if len(self.records) >= 48:
            self.clipped.add("version_diffs")
            return
        fields = {}
        for key, loc, value in cells:
            if not key or key in (*_IDS, *_VERSIONS, "id"):
                continue
            if len(fields) >= 128:
                self.clipped.add("version_diffs")
                break
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            fields[key] = (loc, text[:160], hashlib.sha256(text.encode()).hexdigest())
        self.records.append((plan, fields))

    def groups(self):
        # Compare records within one table first. Compare isolated files separately so that
        # a short version index cannot accidentally be read as a partially empty protocol.
        by_source = {}
        for plan, fields in self.records:
            loc = plan["locator"]
            sheet = loc.rsplit("!", 1)[0] if plan["path"].lower().endswith(".xlsx") else ""
            by_source.setdefault((plan["path"], sheet), []).append((plan, fields))
        isolated = [rows[0] for rows in by_source.values() if len(rows) == 1]
        for rows in [*by_source.values(), isolated]:
            if len(rows) > 1:
                by_plan = {}
                for plan, fields in rows:
                    by_plan.setdefault(str(plan.get("plan_id")), []).append((plan, fields))
                singletons = []
                for group in by_plan.values():
                    if len(group) > 1:
                        yield group
                    else:
                        singletons.extend(group)
                if len(singletons) > 1:
                    yield singletons

    def finish(self):
        diffs = self.manifest["version_diffs"]
        for group in self.groups():
            for field in dict.fromkeys(k for _, row in group for k in row):
                if len(diffs) >= 80:
                    self.clipped.add("version_diffs")
                    break
                if len({row[field][2] if field in row else None for _, row in group}) == 1:
                    continue
                entries = []
                for plan, row in group:
                    item = {k: plan.get(k) for k in ("plan_id", "version", "path", "locator")}
                    if field in row:
                        item["locator"], item["value"], _ = row[field]
                    else:
                        item["missing"] = True  # absent in this record, not necessarily in the case
                    entries.append(item)
                diffs.append(dict(field=field, entries=entries))
        if self.clipped:
            self.manifest["issues"].append(f"{', '.join(sorted(self.clipped))} 提示达到上限，须查完整提取本")


def _table_hint(plans, path, locator, fields, hints, locations, candidate=False):
    pid = next((fields[k] for k in _IDS if fields.get(k)), None)
    ver = next((fields[k] for k in _VERSIONS if fields.get(k)), None)
    if candidate or _PLAN.search(path):
        pid = pid or fields.get("id")
    if pid or (ver and (candidate or _PLAN.search(path) or any(k in fields for k in _VERSION_IDS))):
        plans.append(dict(path=path, locator=locator, plan_id=pid, version=ver, structured=True))
        hints.candidate(plans[-1], ((k, locations[k], v) for k, v in fields.items()))


def _csv(plans, rec, text, hints):
    path = rec["path"]
    delim = "," if path.lower().endswith(".csv") else "\t"
    limit = csv.field_size_limit()
    try:
        csv.field_size_limit(max(limit, len(text)))
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
        keys = None
        rec["rows"] = 0
        first = 1
        for row in reader:
            lines = f"L{first}" + (f"-L{reader.line_num}" if reader.line_num > first else "")
            first = reader.line_num + 1
            locations = [f"{lines}:C{i}" for i in range(1, len(row)+1)]
            for i, value in enumerate(row):
                hints.clause(path, locations[i], value, keys[i] if keys and i < len(keys) else "")
            if keys is None:
                rec["header"] = row
                keys = [s.strip().lower() for s in row]
                continue
            rec["rows"] += 1
            _table_hint(plans, path, f"L{reader.line_num}", dict(zip(keys, row)),
                        hints, dict(zip(keys, locations)))
    finally:
        csv.field_size_limit(limit)


def _text_hints(path, lines, hints, filename_version):
    """Only align explicit version headings with simple, adjacent key/value lines."""
    page, offset, pid, version = None, 0, None, filename_version
    origin, cells = "file", []

    def finish():
        if version and cells:
            hints.candidate(dict(path=path, locator=origin, plan_id=pid, version=version), cells)
        cells.clear()

    for n, line in enumerate(lines, 1):
        if path.lower().endswith(".pdf") and re.fullmatch(r"\[p\.\d+\]", line):
            page, offset = line[1:-1], n
            continue
        locator = f"{page}:L{n-offset}" if page else f"L{n}"
        hints.clause(path, locator, line)
        label = _LABEL.match(line)
        if label:
            if label[1].lower() in _IDS:
                if pid is not None and pid != label[2]:
                    finish()
                    version = filename_version
                pid = label[2]
            else:
                finish()
                version, origin = label[2], locator
        elif re.match(r"^\s*(?:#+|(?:方案|候选|plan|candidate)\s*|v\d)", line, re.I):
            versions = list(_VERSION.finditer(line))
            if versions:
                finish()
                version = (versions[0][1] or versions[0][0]) if len(versions) == 1 else None
                origin = locator
        elif version:
            pair = re.match(r"^\s*[-*]?\s*([^:=：\n]{1,64}?)\s*[:：=]\s*(\S.*)", line)
            if pair:
                cells.append((pair[1].strip(), locator, pair[2].strip()))
    finish()


def _index(manifest, rec, text, obj, before, hints):
    """JSON pointers are exact. Plain text hints point to the extracted copy."""
    path = rec["path"]
    plans = manifest["plans"]
    ext = Path(path).suffix.lower()
    file_ver = _VERSION.search(Path(path).stem)
    filename_version = (file_ver[1] or file_ver[0]) if file_ver and _PLAN.search(path) else None

    def walk(node, ptr, candidate=False, parent_id=None, version_list=False):
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{ptr}/{i}", candidate, parent_id, version_list)
        elif isinstance(node, dict):
            label = next((node[k] for k in (*_IDS, "id") if k in node and type(node[k]) in (str, int)),
                         parent_id if parent_id is not None else node.get("name"))
            ver = next((node[k] for k in _VERSIONS if k in node), None)
            if version_list and ver is None and "id" in node:
                label, ver = parent_id, node["id"]
            if ptr == "#" and ver is None and filename_version:
                ver = filename_version
            direct = candidate or any(type(node.get(k)) in (str, int) for k in (*_IDS[:-1], *_VERSION_IDS))
            if (direct or (ver is not None and (label or _PLAN.search(path)))) and not _VERSION_GROUPS.intersection(node):
                plans.append(dict(path=path, locator=ptr, plan_id=label, version=ver,
                                  structured=direct and ("name" not in node or
                                                        any(k in node for k in ("id", "plan_id", "candidate_id")))))
                hints.candidate(plans[-1], ((f[1:], ptr + f, value) for f, value in _leaves(node)))
            for k, item in node.items():
                if k == "output_contract":
                    continue
                pointer = ptr + "/" + _escape(k)
                versions = k.lower() in _VERSION_GROUPS
                group = versions or k.lower() in ("plans", "candidates", "candidate_plans", "方案", "候选方案")
                if group and isinstance(item, dict) and all(isinstance(x, dict) for x in item.values()):
                    for key, child in item.items():
                        hint = {"version": key} if versions or _VERSION.fullmatch(key) else {"id": key}
                        if "version" in hint and set(_VERSIONS).intersection(child):
                            hint = {}
                        ref = pointer + "/" + _escape(key)
                        walk({**hint, **child}, ref, True, label if versions else None, versions)
                else:
                    walk(item, pointer, group, label if versions else None, versions)
        else:
            hints.clause(path, ptr, node, ptr.split("#/", 1)[-1])
            if candidate and type(node) in (str, int):
                if version_list:
                    plans.append(dict(path=path, locator=ptr, plan_id=parent_id, version=node, structured=True))
                else:
                    plans.append(dict(path=path, locator=ptr, label=node))

    lines = text.splitlines()
    if ext == ".json":
        walk(obj, "#", isinstance(obj, list) and bool(_PLAN.search(path)))
    elif ext in (".csv", ".tsv"):
        _csv(plans, rec, text, hints)
    elif ext != ".xlsx":
        _text_hints(path, lines, hints, filename_version)
    if len(plans) == before:
        for n, line in enumerate(lines, 1):
            label = _LABEL.match(line)
            if label:
                key = "plan_id" if label[1].lower() in _IDS else "version"
                plans.append(dict(path=path, locator=f"L{n}", **{key: label[2]}))
                continue
            if _PLAN.search(path) or _PLAN.search(line) or re.match(r"^\s*(?:#+|-?\s*(?:version|版本)\s*[:：])", line, re.I):
                for m in _VERSION.finditer(line):
                    plans.append(dict(path=path, locator=f"L{n}", version=m[1] or m[0], hint=line[:150]))
        if len(plans) == before and _PLAN.search(path):
            plans.append(dict(path=path, locator="file", version=(file_ver[1] or file_ver[0]) if file_ver else None))
    if file_ver and len(plans) > before:
        rec["filename_version"] = file_ver[1] or file_ver[0]
        versions = {str(p["version"]).lower() for p in plans[before:] if p.get("version") is not None}
        if versions and rec["filename_version"].lower() not in versions:
            manifest["issues"].append(f"{path} 文件名与正文版本标记不同，请查原件")
    for kind, pattern in _KINDS.items():
        rx = re.compile(pattern, re.I)
        line = None
        if kind == "approval":
            line = next((i for i, s in enumerate(lines, 1)
                         if re.search(r"审批|许可|伦理|备案|approval|ethic|permit", s, re.I)), None)
        if line is None:
            line = next((i for i, s in enumerate(lines, 1) if rx.search(s)), None)
        if line or rx.search(path):
            manifest["contracts"].append(dict(path=path, kind=kind, locator=f"L{line}" if line else "file"))


def _sheets(book):
    """Read worksheet parts only, following internal workbook relationships in display order."""
    sheets = []
    members = set(book.namelist())
    if "xl/workbook.xml" in members:
        targets = {}
        rels = "xl/_rels/workbook.xml.rels"
        if rels in members:
            for rel in ET.fromstring(book.read(rels)):
                if rel.get("TargetMode") != "External":
                    name = rel.get("Target", "")
                    if name not in members:
                        name = posixpath.join("xl", name)
                    targets[rel.get("Id")] = posixpath.normpath(name).lstrip("/")
        tree = ET.fromstring(book.read("xl/workbook.xml"))
        for i, sheet in enumerate(tree.findall(".//{*}sheet"), 1):
            rid = next((v for k, v in sheet.items() if k.endswith("}id")), None)
            sheets.append((sheet.get("name", f"Sheet{i}"), targets.get(rid, f"xl/worksheets/sheet{i}.xml")))
    if not sheets:
        sheets = [(Path(n).stem, n) for n in sorted(members) if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)]
    return sheets


def _rich_text(node):
    return "".join(t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t"))


def _column(number):
    label = ""
    while number:
        number, digit = divmod(number - 1, 26)
        label = chr(65 + digit) + label
    return label


def _xlsx(path, rec, issues, plans, hints):
    """Preserve raw cell values, text runs and formulas. Never evaluate a workbook."""
    lines = []
    with ZipFile(path) as book:
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [_rich_text(item) for item in ET.fromstring(book.read("xl/sharedStrings.xml"))]
        sheets = _sheets(book)
        rec["sheets"] = [s for s, _ in sheets]
        for sheet, member in sheets:
            lines.append(f"[sheet: {sheet}]")
            headers = {}
            try:
                table = ET.fromstring(book.read(member))
                for n, row in enumerate(table.iterfind(".//{*}row"), 1):
                    number = row.get("r", str(n))
                    rendered, fields = [], {}
                    for i, cell in enumerate(row.findall("{*}c"), 1):
                        address = cell.get("r") or _column(i) + number
                        value = cell.findtext("{*}v") or ""
                        kind = cell.get("t")
                        if kind == "inlineStr":
                            inline = cell.find("{*}is")
                            value = _rich_text(inline) if inline is not None else ""
                        elif kind == "s" and value:
                            if value.isdigit() and int(value) < len(shared):
                                value = shared[int(value)]
                            else:
                                issues.append(f"{rec['path']} {sheet}!{address} 共享字符串索引异常")
                        elif kind == "b":
                            value = {"0": "FALSE", "1": "TRUE"}.get(value, value)
                        if kind == "e":
                            issues.append(f"{rec['path']} {sheet}!{address} 单元格错误 {value}")
                        formula = cell.find("{*}f")
                        if formula is not None:
                            cached = f"缓存值 {value}" if value else "无缓存值"
                            rendered.append(f"{address}=={formula.text or ''} [{cached}]")
                            if not rec.get("formulas"):
                                issues.append(f"{rec['path']} 含公式，缓存值可能缺失或过期，请按原件复算")
                                rec["formulas"] = True
                        else:
                            rendered.append(f"{address}={value}")
                        col = address.rstrip("0123456789")
                        fields[col] = value
                        hints.clause(rec["path"], f"{sheet}!{address}", value, headers.get(col, ""))
                    if rendered:
                        lines.append("\t".join(rendered))
                    keys = {col: val.strip().lower() for col, val in fields.items()}
                    if set(keys.values()).intersection(_IDS + _VERSIONS + ("id",)):
                        headers = keys
                    elif headers:
                        _table_hint(plans, rec["path"], f"{sheet}!{number}",
                                    {headers[k]: v for k, v in fields.items() if k in headers},
                                    hints, {k: f"{sheet}!{col}{number}" for col, k in headers.items()},
                                    bool(_PLAN.search(sheet)))
            except (KeyError, ET.ParseError, OSError, ValueError) as exc:
                issues.append(f"{rec['path']} 工作表 {sheet} 读取不完整 {exc}")
    return "\n".join(lines)


def _pdf(path):
    pages = []
    if shutil.which("pdftotext"):
        try:
            raw = subprocess.check_output(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                                          stderr=subprocess.PIPE, timeout=45)
            pages = raw.decode().removesuffix("\f").split("\f")
            if any(page.strip() for page in pages):
                return pages, "pdftotext"
        except (OSError, UnicodeError, subprocess.SubprocessError):
            pass
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        if pages:
            return pages, "pdftotext"
        raise ValueError("PDF 未提取，检查解析器或扫描件") from exc
    pages = []
    for page in PdfReader(path).pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")  # retain the page number and flag the gap below
    return pages, "pypdf"


def _extract(path, record, issues, plans, hints):
    ext = path.suffix.lower()
    if ext == ".xlsx":
        return _xlsx(path, record, issues, plans, hints)
    if ext == ".pdf":
        pages, record["reader"] = _pdf(path)
        if not pages:
            raise ValueError("PDF 未检测到页面")
        record["pages"] = len(pages)
        blank = [i for i, page in enumerate(pages, 1) if not page.strip()]
        record["blank_pages"] = blank
        if blank:
            issues.append(f"{record['path']} 以下页无可提取文本，疑似扫描页或解析失败，需查原件 {blank}")
        return "\n".join(f"[p.{i}]\n{s}" for i, s in enumerate(pages, 1))
    if ext not in (".json", ".yaml", ".yml", ".csv", ".tsv", ".md", ".txt"):
        raise ValueError("仅登记哈希，格式需另读")
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _delivery_path(root, out):
    return any(p == root.parent / "output" or (p.name.lower() == "output" and p.parent.name.lower() == "app")
               for p in (out, *out.parents))


def scan(root, out):
    root, out = Path(root).resolve(), Path(out).absolute()
    if _delivery_path(root, out) or _delivery_path(root, out.resolve()):
        raise ValueError("扫描只写工作区，不可写入交付目录 /app/output")
    out = out.resolve()
    if not root.is_dir() or root == out or root in out.parents:
        raise ValueError("输入必须是存在的目录，输出必须位于输入目录之外")
    copies = out / "text"
    target = out / "input_manifest.json"
    if copies.resolve() != copies or copies == root or target.is_symlink():
        raise ValueError("输出路径不能是链接")
    copies.mkdir(exist_ok=True, parents=True)
    issues = []
    manifest = dict(case_id=None, output_contract=None, contract_fields=[], files=[],
                    plans=[], contracts=[], issues=issues, clause_hints=[], version_diffs=[])
    hints = _Hints(manifest)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink() or path.resolve() != path:
            issues.append(f"{rel} 跳过链接")
            continue
        if not path.is_file():
            continue
        rec = dict(path=rel)
        manifest["files"].append(rec)
        try:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(block)
            rec.update(sha256=digest.hexdigest(), bytes=path.stat().st_size)
            before = len(manifest["plans"])
            content = _extract(path, rec, issues, manifest["plans"], hints)
            if not content.strip() or "\x00" in content:
                raise ValueError("文件为空或含 NUL")
            copy = copies / (rec["sha256"] + ".txt")
            if copy.is_symlink() or (copy.exists() and copy.stat().st_nlink > 1):
                raise ValueError("提取路径不能是链接")
            copy.write_bytes(content.encode("utf-8"))
            rec.update(text=copy.relative_to(out).as_posix(), lines=len(content.splitlines()))
            obj = None
            if path.suffix.lower() == ".json":
                # Preserve original decimal spellings in hints, retain JSON types in the contract.
                obj = _parse(content, parse_float=str)
                if rel == "case.json":
                    case = _parse(content)
                    cid = case.get("case_id") if isinstance(case, dict) else None
                    if type(cid) not in (int, str) or not str(cid).strip():
                        raise ValueError("缺少有效 case_id")
                    manifest.update(case_id=cid, output_contract=case.get("output_contract"),
                                    contract_fields=contract_fields(case))
                    if not manifest["contract_fields"]:
                        issues.append("case.json 未识别到 output_contract 字段，请核对原文")
            _index(manifest, rec, content, obj, before, hints)
        except Exception as exc:
            issues.append(f"{rel} {type(exc).__name__} {str(exc)[:180]}")
    hints.finish()
    if not any(Path(f["path"]).name.lower() == "task.md" for f in manifest["files"]):
        issues.append("未找到 task.md，请核对实际任务说明")
    if manifest["case_id"] is None:
        issues.append("缺少有效 case.json")
        manifest["status"] = "failed"
    else:
        manifest["status"] = "partial" if issues else "ok"
    if target.exists() and target.stat().st_nlink > 1:
        raise ValueError("清单为硬链接")
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = scan(args.input, args.out)
        print(json.dumps(dict(status=data["status"], case_id=data["case_id"], files=len(data["files"]),
                              plan_hints=len(data["plans"]), contract_fields=data["contract_fields"],
                              clause_hints=len(data["clause_hints"]), version_diffs=len(data["version_diffs"]),
                              issue_count=len(data["issues"]), issues=data["issues"][:5],
                              manifest=str(args.out / "input_manifest.json")), ensure_ascii=False))
        return int(data["status"] == "failed")
    except (ValueError, OSError) as exc:
        print(f"scan failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
