"""Read-only inventory. All inferred labels and versions are retrieval hints."""
import json
import math
from pathlib import Path
import re
import sys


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
    "budget": r"budget|预算|总额|经费|成本上限",
    "deadline": r"deadline|lead[_ -]?time|duration|工期|交期|货期|截止|时限|小时内|至第\s*\d",
    "equipment": r"equipment|device|instrument|设备|仪器|机台|量程",
    "resource": r"resource|inventory|equipment|material|库存|资源|设备|材料|耗材",
    "price": r"pricing|price|quote|cost|采购|报价|单价|价格|费用",
    "booking": r"booking|slot|schedule|calendar|window|预约|排期|窗口|独占窗|开窗|关窗",
    "approval": r"approval|ethic|permit|safety|审批|许可|伦理|安全|备案",
    "sop": r"(?<![a-z])sop(?![a-z])|规程",
    "contract": r"(?<!output_)contract|合同|约定",
    "domain": r"domain|(?:parameter|device)[_ -]?(?:range|limits?)|参数域|量程|取值范围",
}


def _table_hint(plans, path, locator, fields, candidate=False):
    pid = next((fields[k] for k in _IDS if fields.get(k)), None)
    ver = next((fields[k] for k in _VERSIONS if fields.get(k)), None)
    if candidate or _PLAN.search(path):
        pid = pid or fields.get("id")
    if pid or (ver and (candidate or _PLAN.search(path) or any(k in fields for k in _VERSION_IDS))):
        plans.append(dict(path=path, locator=locator, plan_id=pid, version=ver, structured=True))


def _csv(plans, rec, text):
    import csv
    import io
    path = rec["path"]
    delim = "," if path.lower().endswith(".csv") else "\t"
    limit = csv.field_size_limit()
    try:
        csv.field_size_limit(max(limit, len(text)))
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
        rec["header"] = next(reader)
        keys = [s.strip().lower() for s in rec["header"]]
        rec["rows"] = 0
        for row in reader:
            rec["rows"] += 1
            _table_hint(plans, path, f"L{reader.line_num}", dict(zip(keys, row)))
    finally:
        csv.field_size_limit(limit)


def _index(manifest, rec, text, obj, before):
    """JSON pointers are exact. Plain text hints point to the extracted copy."""
    path = rec["path"]
    plans = manifest["plans"]

    def walk(node, ptr, candidate=False, parent_id=None, version_list=False):
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{ptr}/{i}", candidate, parent_id, version_list)
        elif isinstance(node, dict):
            label = next((node[k] for k in ("plan_id", "candidate_id", "id", "name") if k in node), parent_id)
            ver = next((node[k] for k in _VERSIONS if k in node), None)
            if version_list and ver is None and "id" in node:
                label, ver = parent_id, node["id"]
            direct = candidate or any(k in node for k in ("plan_id", "candidate_id", *_VERSION_IDS))
            if (direct or (ver is not None and (label or _PLAN.search(path)))) and not _VERSION_GROUPS.intersection(node):
                plans.append(dict(path=path, locator=ptr, plan_id=label, version=ver,
                                  structured=direct and ("name" not in node or
                                                        any(k in node for k in ("id", "plan_id", "candidate_id")))))
            for k, item in node.items():
                if k == "output_contract":
                    continue
                pointer = ptr + "/" + k.replace("~", "~0").replace("/", "~1")
                versions = k.lower() in _VERSION_GROUPS
                group = versions or k.lower() in ("plans", "candidates", "candidate_plans", "方案")
                if group and isinstance(item, dict) and all(isinstance(x, dict) for x in item.values()):
                    for key, child in item.items():
                        hint = {"version": key} if versions or _VERSION.fullmatch(key) else {"id": key}
                        if "version" in hint and set(_VERSIONS).intersection(child):
                            hint = {}
                        ref = pointer + "/" + key.replace("~", "~0").replace("/", "~1")
                        walk({**hint, **child}, ref, True, label if versions else None, versions)
                else:
                    walk(item, pointer, group, label if versions else None, versions)
        elif candidate and type(node) in (str, int):
            if version_list:
                plans.append(dict(path=path, locator=ptr, plan_id=parent_id, version=node, structured=True))
            else:
                plans.append(dict(path=path, locator=ptr, label=node))

    walk(obj, "#", isinstance(obj, list) and bool(_PLAN.search(path)))
    if path.lower().endswith((".csv", ".tsv")):
        _csv(plans, rec, text)
    if path == "case.json" and "output_contract" in obj:
        match = re.search(r'"output_contract"\s*:\s*', text)
        if match:  # Ignore schema vocabulary without changing line numbers.
            end = json.JSONDecoder().raw_decode(text, match.end())[1]
            text = text[:match.start()] + "\n" * text.count("\n", match.start(), end) + text[end:]
    lines = text.splitlines()
    file_ver = _VERSION.search(Path(path).stem)
    if len(plans) == before:
        for n, line in enumerate(lines, 1):
            label = _LABEL.match(line)
            if label:
                key = "plan_id" if label[1].lower() in _IDS else "version"
                plans.append(dict(path=path, locator=f"L{n}", **{key: label[2]}))
                if key == "plan_id" and (m := _VERSION.search(line[label.end():])):
                    plans[-1]["version"] = m[1] or m[0]
                continue
            if _PLAN.search(path) or _PLAN.search(line) or re.match(r"^\s*(?:#+|-?\s*(?:version|版本)\s*[:：])", line, re.I):
                for m in _VERSION.finditer(line):
                    plans.append(dict(path=path, locator=f"L{n}", version=m[1] or m[0], hint=line[:150]))
        ids = {p["plan_id"] for p in plans[before:] if p.get("plan_id")}
        if len(ids) == 1 and len({p["version"] for p in plans[before:] if p.get("version")}) == 1:
            for row in plans[before:]:
                row.setdefault("plan_id", next(iter(ids)))
                row["structured"] = "hint" not in row
        if len(plans) == before and _PLAN.search(path):
            plans.append(dict(path=path, locator="file", version=(file_ver[1] or file_ver[0]) if file_ver else None))
    if file_ver and len(plans) > before:
        rec["filename_version"] = file_ver[1] or file_ver[0]
        versions = {str(p["version"]).lower() for p in plans[before:] if p.get("version") is not None}
        if not versions and len(plans) == before + 1:
            plans[-1].update(version=rec["filename_version"], structured=False)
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
    import posixpath
    from xml.etree import ElementTree as ET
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


def _xlsx(path, rec, issues, plans):
    """Preserve raw cell values, text runs and formulas. Never evaluate a workbook."""
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile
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
                        fields[address.rstrip("0123456789")] = value
                    if rendered:
                        lines.append("\t".join(rendered))
                    keys = {col: val.strip().lower() for col, val in fields.items()}
                    if set(keys.values()).intersection(_IDS + _VERSIONS + ("id",)):
                        headers = keys
                    elif headers:
                        _table_hint(plans, rec["path"], f"{sheet}!{number}",
                                    {headers[k]: v for k, v in fields.items() if k in headers},
                                    bool(_PLAN.search(sheet)))
            except (KeyError, ET.ParseError, OSError, ValueError) as exc:
                issues.append(f"{rec['path']} 工作表 {sheet} 读取不完整 {exc}")
    return "\n".join(lines)


def _pdf(path):
    import shutil
    import subprocess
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


def _extract(path, record, issues, plans):
    ext = path.suffix.lower()
    if ext == ".xlsx":
        return _xlsx(path, record, issues, plans)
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
    import hashlib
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
                    plans=[], contracts=[], issues=issues)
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
            content = _extract(path, rec, issues, manifest["plans"])
            if not content.strip() or "\x00" in content:
                raise ValueError("文件为空或含 NUL")
            copy = copies / (rec["sha256"] + ".txt")
            if copy.is_symlink() or (copy.exists() and copy.stat().st_nlink > 1):
                raise ValueError("提取路径不能是链接")
            copy.write_bytes(content.encode("utf-8"))
            rec.update(text=copy.relative_to(out).as_posix(), lines=len(content.splitlines()))
            obj = None
            if path.suffix.lower() == ".json":
                obj = _parse(content)
                if rel == "case.json":
                    cid = obj.get("case_id") if isinstance(obj, dict) else None
                    if type(cid) not in (int, str) or not str(cid).strip():
                        raise ValueError("缺少有效 case_id")
                    manifest.update(case_id=cid, output_contract=obj.get("output_contract"),
                                    contract_fields=contract_fields(obj))
                    if not manifest["contract_fields"]:
                        issues.append("case.json 未识别到 output_contract 字段，请核对原文")
            _index(manifest, rec, content, obj, before)
        except Exception as exc:
            issues.append(f"{rel} {type(exc).__name__} {str(exc)[:180]}")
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


def overview(data):
    required, fields = contract_spec(data)
    types = {}
    for key in required:
        spec = fields[key]
        if isinstance(spec, dict):
            spec = spec.get("type", "enum" if "enum" in spec else "?")
        types[key] = spec if isinstance(spec, list) or spec in (
            "object", "array", "string", "integer", "number", "boolean", "null", "enum") else "?"

    def location(row):
        loc = row["locator"]
        return row["path"] + (loc if loc.startswith("#") else "#" + loc)

    candidates, limits = {}, {}
    for p in sorted(data["plans"], key=lambda x: (x.get("plan_id") is None, not x.get("structured"),
                                                   not _PLAN.search(x["path"]), x["path"] == "case.json")):
        pid, ver = p.get("plan_id"), p.get("version")
        if ver is not None:
            candidates.setdefault((str(pid) if pid is not None else p["path"], str(ver)), [pid, ver, location(p)])
    for rec in data["contracts"]:
        kind = rec["kind"]
        if kind in ("budget", "deadline", "booking", "equipment"):
            limits.setdefault(kind, []).append(location(rec))
    return dict(output_contract=types, candidates=list(candidates.values())[:3],
                constraints={k: v[:3] for k, v in limits.items()})


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = scan(args.input, args.out)
        print(json.dumps(dict(**overview(data), status=data["status"], case_id=data["case_id"], files=len(data["files"]),
                              plan_hints=len(data["plans"]), contract_fields=data["contract_fields"],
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
