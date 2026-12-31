#!/usr/bin/env python3
"""Read-only non-destructive delivery checker for E4. Never mutates /app/output/result.json."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from scan_experiment import contract_fields, write_work_json


TYPES = {
    "string": (str,), "str": (str,),
    "number": (int, float), "float": (int, float),
    "integer": (int,), "int": (int,),
    "boolean": (bool,), "bool": (bool,),
    "array": (list,), "list": (list,),
    "object": (dict,), "dict": (dict,),
    "null": (type(None),),
}
PLACEHOLDER = re.compile(r"^(?:tbd|todo|n/?a|待填(?:写)?|待补|\.\.\.|…|-+)$", re.I)
VAGUE = re.compile(
    r"(?:^|[，。；;\s])(?:检查数据质量|检查设备|重做实验|重新实验|注意安全|check data quality|redo experiment)(?:$|[，。；;\s])",
    re.I,
)
BOUNDARY_LABELS = {
    "no_control": ("no_control", ("对照", "control", "无对照", "基线")),
    "too_few": ("too_few", ("样本不足", "重复", "n=2", "n = 2", "小样本", "too_few", "replicate")),
    "out_of_range": ("out_of_range", ("超量程", "越界", "上限", "下限", "删失", "out_of_range", "upper", "lower")),
    "mean_check": ("mean_check", ("mean_check", "汇总", "跨表均值", "均值不符", "recomputed", "reported")),
    "possible_clipping": ("possible_clipping", ("平顶", "饱和", "截顶", "clipping")),
    "censored": ("censored", ("删失", "截断", "censored")),
}


def load_json(path):
    def finite(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError(f"非有限数 {s}")
        return v
    obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_float=finite, parse_constant=finite)
    if not isinstance(obj, dict):
        raise ValueError("顶层须为 JSON 对象")
    return obj


def is_missing(value):
    if isinstance(value, str):
        s = value.strip()
        return not s or bool(PLACEHOLDER.match(s))
    if isinstance(value, list):
        return len(value) == 0 or all(is_missing(v) for v in value)
    if isinstance(value, dict):
        return len(value) == 0 or all(is_missing(v) for v in value.values())
    return value is None


def check_type(value, declared):
    if declared is None:
        return True
    choices = declared if isinstance(declared, list) else [declared]
    known = False
    for c in choices:
        if not isinstance(c, str):
            return True
        k = c.strip().lower()
        if k not in TYPES:
            return True
        known = True
        if k in ("number", "integer", "float", "int") and type(value) is bool:
            continue
        if k in ("integer", "int") and type(value) is float and value.is_integer():
            return True
        if type(value) in TYPES[k]:
            return True
    return not known


def check_schema_node(value, spec, path, errors):
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    if "type" in spec and not check_type(value, spec["type"]):
        errors.append(f"{path} 类型与契约不符，应为 {spec['type']}")
        return
    if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        errors.append(f"{path} 不属于契约允许枚举 {spec['enum']}")
    if isinstance(value, dict):
        req = spec.get("required")
        if isinstance(req, list):
            for k in req:
                if isinstance(k, str) and (k not in value or is_missing(value[k])):
                    errors.append(f"{path}.{k} 缺失或为空")
        props = spec.get("properties")
        if isinstance(props, dict):
            for k, sub in props.items():
                if k in value and value[k] is not None:
                    check_schema_node(value[k], sub, f"{path}.{k}", errors)
    elif isinstance(value, list) and isinstance(spec.get("items"), (dict, str)):
        for i, item in enumerate(value):
            check_schema_node(item, spec["items"], f"{path}[{i}]", errors)


def check_contract(result, case, errors):
    cid = result.get("case_id")
    if is_missing(cid):
        errors.append("result.json 缺少有效 case_id")
    elif "case_id" in case and (type(cid) is not type(case["case_id"]) or cid != case["case_id"]):
        errors.append("case_id 与 case.json 不一致")
    specs, required = contract_fields(case.get("output_contract", {}))
    status = str(result.get("status", "")).strip().lower()
    incomplete = status in {"partial", "failed", "部分完成", "失败"}
    for key in dict.fromkeys([*required, "status", "uncertainties"]):
        if key == "case_id":
            continue
        val = result.get(key)
        if key == "uncertainties" and val == [] and not incomplete:
            continue
        if is_missing(val):
            errors.append(f"必填字段 {key} 缺失、为空或含占位内容")
    for key, spec in specs.items():
        if key not in result or result[key] is None:
            continue
        check_schema_node(result[key], spec, key, errors)


def collect_refs(node, files_out, sheets_out, vague_hits, path="$"):
    if isinstance(node, list):
        for i, item in enumerate(node):
            collect_refs(item, files_out, sheets_out, vague_hits, f"{path}[{i}]")
    elif isinstance(node, dict):
        for k, v in node.items():
            kl = k.lower()
            if kl in {"file", "source_file", "filename", "path"} and isinstance(v, str) and v.strip():
                files_out.append((f"{path}.{k}", v.strip()))
            elif kl in {"sheet", "source_sheet", "sheet_name"} and isinstance(v, str) and v.strip():
                sheets_out.append((f"{path}.{k}", v.strip()))
            collect_refs(v, files_out, sheets_out, vague_hits, f"{path}.{k}")
    elif isinstance(node, str) and len(node.strip()) <= 40 and VAGUE.search(node.strip()):
        vague_hits.append((path, node.strip()))


def inspect_work(result, work, warnings):
    files_ref, sheets_ref, vague_hits = [], [], []
    collect_refs(result, files_ref, sheets_ref, vague_hits)
    for path, text in vague_hits[:5]:
        warnings.append(f"vague_action: {path} 含空泛表述「{text}」，建议补充具体操作与判读阈值")

    inv_path = work / "experiment_inventory.json"
    if inv_path.is_file():
        try:
            inv = load_json(inv_path)
            known_files = {f.get("path", "") for f in inv.get("files", [])}
            known_names = {Path(p).name for p in known_files if p}
            known_sheets = {t.get("sheet", "") for f in inv.get("files", []) for t in f.get("tables", []) if t.get("sheet")}
            for loc, ref in files_ref:
                norm = ref.replace("\\", "/").lstrip("./")
                if norm not in known_files and Path(norm).name not in known_names:
                    warnings.append(f"unknown_file: {loc} 引用文件 {ref} 未出现在 experiment_inventory.json")
            for loc, sh in sheets_ref:
                if known_sheets and sh not in known_sheets:
                    warnings.append(f"unknown_sheet: {loc} 引用工作表 {sh} 未出现在 experiment_inventory.json")
        except Exception as exc:
            warnings.append(f"inventory_unavailable: {exc}")

    diag_path = work / "diagnostics.json"
    if diag_path.is_file():
        try:
            diag = load_json(diag_path)
            body = json.dumps(result, ensure_ascii=False).lower()
            ev_map = diag.get("evidence") or {}
            present = set()
            for r in ev_map.values():
                if not isinstance(r, dict):
                    continue
                code = r.get("code")
                if code == "mean_check" and r.get("kind") != "anomaly":
                    continue
                if code in BOUNDARY_LABELS:
                    present.add(code)
            for code in sorted(present):
                tag, hints = BOUNDARY_LABELS[code]
                if not any(h in body for h in hints):
                    warnings.append(f"unaddressed_{tag}: diagnostics.json 检出 {code} 线索，请核实是否已在结果或 uncertainties 中回应")
        except Exception as exc:
            warnings.append(f"diagnostics_unavailable: {exc}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="read-only delivery directory")
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    errors, warnings = [], []
    result_path = out / "result.json"
    try:
        result = load_json(result_path)
    except Exception as exc:
        errors.append(f"result.json 缺失或非法 | {exc}")
        result = None
    try:
        case = load_json(args.case)
    except Exception as exc:
        warnings.append(f"case_unavailable: {exc}")
        case = {}
    if result is not None:
        check_contract(result, case, errors)
        inspect_work(result, work, warnings)
    report = dict(
        status="FAIL" if errors else "PASS",
        ok=not errors,
        errors=errors,
        warnings=warnings,
        error_count=len(errors),
        warning_count=len(warnings),
    )
    try:
        if work == out or out in work.parents:
            raise ValueError("work 目录不可位于交付目录内")
        write_work_json(work, "delivery_check.json", report, indent=2)
    except Exception as exc:
        report["warnings"].append(f"diagnostic_not_saved: {exc}")
        report["warning_count"] = len(report["warnings"])
    print(json.dumps(dict(
        status=report["status"],
        ok=report["ok"],
        errors=errors[:8],
        warnings=report["warnings"][:8],
        error_count=len(errors),
        warning_count=len(report["warnings"]),
    ), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
