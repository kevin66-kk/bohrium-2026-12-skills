"""Read-only inventory. All inferred labels and versions are retrieval hints."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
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


def _parse(text):
    return json.loads(text, object_pairs_hook=_unique, parse_float=str, parse_constant=_invalid)


def load_json(path):
    obj = _parse(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(obj, (dict, list)):
        raise ValueError(f"{path} 应为 JSON 对象或数组")
    return obj


def contract_fields(case):
    """Recognize common field lists, name descriptors, flat maps and JSON Schema."""
    names = []

    def visit(obj):
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    item = next((item[k] for k in ("name", "field", "key", "field_name") if k in item), item)
                visit(item)
        elif isinstance(obj, str):
            names.extend(key.strip() for key in re.split(r"[,，\n]", obj) if key.strip())
        elif isinstance(obj, dict):
            groups = ("required", "required_fields", "fields", "properties", "required_keys",
                      "required_result_fields", "result_json_fields", "required_top_level_fields",
                      "required_result_json_fields", "result_json_required_fields", "top_level_fields")
            keys = [k for k in groups if isinstance(obj.get(k), (dict, list))]
            if keys:
                for k in keys:
                    if isinstance(obj[k], dict):
                        names.extend(obj[k])
                    else:
                        visit(obj[k])
            elif isinstance(obj.get("result.json", obj.get("result_json")), (list, dict)):
                visit(obj.get("result.json", obj.get("result_json")))
            else:
                names.extend(obj)

    visit(case.get("output_contract"))
    return list(dict.fromkeys(names))


_PLAN = re.compile(r"plan|candidate|方案|候选", re.I)
_VERSION = re.compile(r"""(?<![a-z])v\d+(?:[._-]\d+)*|(?:version(?![a-z_])|版本)\s*[:：=]?\s*['"]?([\w.-]+)""", re.I)
_KINDS = {
    "resource": r"resource|inventory|equipment|material|库存|资源|设备|材料|耗材",
    "price": r"pricing|price|quote|cost|采购|报价|单价|价格|费用",
    "booking": r"booking|slot|schedule|calendar|预约|排期|窗口",
    "approval": r"approval|ethic|permit|safety|审批|许可|伦理|安全",
    "sop": r"(?<![a-z])sop(?![a-z])|规程",
    "contract": r"(?<!output_)contract|合同|约定",
}


def _index(manifest, rec, text, obj):
    """JSON pointers are exact. Plain text hints point to the extracted copy."""
    path = rec["path"]
    plans = manifest["plans"]
    before = len(plans)

    def walk(node, ptr, candidate=False, parent_id=None):
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{ptr}/{i}", candidate, parent_id)
        elif isinstance(node, dict):
            label = next((node[k] for k in ("plan_id", "candidate_id", "id", "name") if k in node), parent_id)
            ver = next((node[k] for k in ("version", "plan_version", "revision") if k in node), None)
            if (candidate and "versions" not in node) or (ver is not None and (label or _PLAN.search(path))):
                direct = candidate or "plan_id" in node or "candidate_id" in node
                plans.append(dict(path=path, locator=ptr, plan_id=label, version=ver,
                                  structured=direct and ("name" not in node or
                                                        any(k in node for k in ("id","plan_id","candidate_id")))))
            for k, item in node.items():
                if k == "output_contract":
                    continue
                pointer = ptr + "/" + k.replace("~", "~0").replace("/", "~1")
                group = k.lower() in ("plans", "candidates", "candidate_plans", "versions", "方案")
                if group and isinstance(item, dict) and all(isinstance(x, dict) for x in item.values()):
                    for key, child in item.items():
                        hint = {"version": key} if k == "versions" or _VERSION.fullmatch(key) else {"id": key}
                        if "version" in hint and {"revision", "plan_version"}.intersection(child):
                            hint = {}
                        ref = pointer + "/" + key.replace("~", "~0").replace("/", "~1")
                        walk({**hint, **child}, ref, True, label if k == "versions" else None)
                else:
                    walk(item, pointer, group, label if k == "versions" else None)
        elif candidate and isinstance(node, str):
            plans.append(dict(path=path, locator=ptr, label=node))

    walk(obj, "#", isinstance(obj, list) and bool(_PLAN.search(path)))
    if path.lower().endswith((".csv", ".tsv")):
        delim = "," if path.lower().endswith(".csv") else "\t"
        reader = csv.reader(io.StringIO(text), delimiter=delim, strict=True)
        rec["header"] = next(reader)
        keys = [s.strip().lower() for s in rec["header"]]
        rec["rows"] = 0
        for row in reader:
            rec["rows"] += 1
            fields = dict(zip(keys, row))
            pid = fields.get("plan_id") or fields.get("candidate_id") or fields.get("方案")
            ver = fields.get("version") or fields.get("plan_version") or fields.get("版本")
            if pid or (ver and _PLAN.search(path)):
                plans.append(dict(path=path, locator=f"L{reader.line_num}", plan_id=pid, version=ver,
                                  structured=bool(pid)))
    lines = text.splitlines()
    file_ver = _VERSION.search(Path(path).stem)
    if len(plans) == before:
        for n, line in enumerate(lines, 1):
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
        line = next((i for i, s in enumerate(lines, 1) if rx.search(s)), None)
        if line or rx.search(path):
            manifest["contracts"].append(dict(path=path, kind=kind, locator=f"L{line}" if line else "file"))


def _pdf(path):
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
        raise ValueError("PDF 未提取，检查解析器或扫描件") from exc
    return [page.extract_text() or "" for page in PdfReader(path).pages], "pypdf"


def _extract(path, record, issues):
    ext = path.suffix.lower()
    if ext == ".pdf":
        pages, record["reader"] = _pdf(path)
        if not pages:
            raise ValueError("PDF 未检测到页面")
        record["pages"] = len(pages)
        blank = [i for i, page in enumerate(pages, 1) if not page.strip()]
        if blank:
            issues.append(f"{record['path']} 以下页无可提取文本，需查原件 {blank}")
        return "\n".join(f"[p.{i}]\n{s}" for i, s in enumerate(pages, 1))
    if ext not in (".json", ".yaml", ".yml", ".csv", ".tsv", ".md", ".txt"):
        raise ValueError("仅登记哈希，格式需另读")
    return path.read_text(encoding="utf-8-sig")


def scan(root, out):
    root, out = Path(root).resolve(), Path(out).resolve()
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
            content = _extract(path, rec, issues)
            if not content.strip() or "\x00" in content:
                raise ValueError("文件为空或含 NUL")
            copy = copies / (rec["sha256"] + ".txt")
            if copy.is_symlink() or (copy.exists() and copy.stat().st_nlink > 1):
                raise ValueError("提取路径不能是链接")
            copy.write_text(content, encoding="utf-8")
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
            _index(manifest, rec, content, obj)
        except Exception as exc:
            issues.append(f"{rel} {type(exc).__name__} {str(exc)[:180]}")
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
        print(json.dumps(dict(status=data["status"], files=len(data["files"]), issues=data["issues"],
                              contract_fields=data["contract_fields"]), ensure_ascii=False))
        return int(data["status"] == "failed")
    except (ValueError, OSError) as exc:
        print(f"scan failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
