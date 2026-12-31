#!/usr/bin/env python3
"""Read-only non-destructive delivery checker for D02. Never mutates /app/output/result.json."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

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


def extract_contract(contract):
    if isinstance(contract, dict) and isinstance(contract.get("result.json"), (dict, list)):
        contract = contract["result.json"]
    specs, required = {}, set()
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item.strip():
                specs[item.strip()] = {}
                required.add(item.strip())
            elif isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key", "field_name") if isinstance(item.get(k), str)), None)
                if name:
                    specs[name] = item
                    if item.get("required", True) is not False and item.get("optional") is not True:
                        required.add(name)
        return specs, list(required)
    if not isinstance(contract, dict):
        return {}, []
    req_keys = ("required", "required_fields", "required_keys", "top_level_fields")
    prop_keys = ("properties", "fields", "output_fields")
    has_wrapper = any(isinstance(contract.get(k), (dict, list)) for k in (*req_keys, *prop_keys))
    if not has_wrapper:
        for k, v in contract.items():
            if k in ("type", "description", "additionalProperties", "$schema", "title"):
                continue
            specs[k] = v if isinstance(v, dict) else {"type": v}
            required.add(k)
        return specs, list(required)
    for k in prop_keys:
        blk = contract.get(k)
        if isinstance(blk, dict):
            for name, sub in blk.items():
                specs[name] = sub if isinstance(sub, dict) else {"type": sub}
        elif isinstance(blk, list):
            s2, r2 = extract_contract(blk)
            specs.update(s2)
            if not any(isinstance(contract.get(rk), (dict, list)) for rk in req_keys):
                required.update(r2)
    for rk in req_keys:
        blk = contract.get(rk)
        if isinstance(blk, list):
            for item in blk:
                if isinstance(item, str):
                    specs.setdefault(item, {})
                    required.add(item)
                elif isinstance(item, dict):
                    s2, r2 = extract_contract([item])
                    specs.update(s2)
                    required.update(r2)
        elif isinstance(blk, dict):
            for name, sub in blk.items():
                specs.setdefault(name, sub if isinstance(sub, dict) else {"type": sub})
                required.add(name)
    for name, sub in specs.items():
        if isinstance(sub, dict):
            if sub.get("required") is True:
                required.add(name)
            elif sub.get("required") is False or sub.get("optional") is True:
                required.discard(name)
    return specs, [k for k in specs if k in required]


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


def scan_stats_sanity(node, path, warnings):
    if isinstance(node, list):
        for i, item in enumerate(node):
            scan_stats_sanity(item, f"{path}[{i}]", warnings)
    elif isinstance(node, dict):
        for k, v in node.items():
            kl = k.lower()
            if kl in {"p", "p_value", "pvalue", "p_holm", "p_bh", "p_tukey", "q_value"} and isinstance(v, (int, float)) and type(v) is not bool:
                if not (0.0 <= float(v) <= 1.0):
                    warnings.append(f"invalid_p: {path}.{k}={v} 超出 [0,1]")
            if kl.endswith("ci95") or kl in {"ci", "ci_95", "confidence_interval"}:
                if isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) and type(x) is not bool for x in v):
                    if v[0] > v[1]:
                        warnings.append(f"reversed_ci: {path}.{k}={v} 下限大于上限")
            scan_stats_sanity(v, f"{path}.{k}", warnings)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="read-only delivery directory")
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    errors, warnings = [], []
    result = None
    try:
        result = load_json(out / "result.json")
    except Exception as exc:
        errors.append(f"result.json 缺失或非法 | {exc}")
    try:
        case = load_json(args.case)
    except Exception as exc:
        warnings.append(f"case_unavailable: {exc}")
        case = {}
    if result is not None:
        cid = result.get("case_id")
        if is_missing(cid):
            errors.append("result.json 缺少有效 case_id")
        elif "case_id" in case and (type(cid) is not type(case["case_id"]) or cid != case["case_id"]):
            errors.append("case_id 与 case.json 不一致")
        specs, required = extract_contract(case.get("output_contract", {}))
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
            if key not in result or result[key] is None or not isinstance(spec, dict):
                continue
            if "type" in spec and not check_type(result[key], spec["type"]):
                errors.append(f"{key} 类型与契约不符，应为 {spec['type']}")
            if isinstance(spec.get("enum"), list) and result[key] not in spec["enum"]:
                warnings.append(f"enum_mismatch: {key} 值不在契约枚举 {spec['enum']} 内")
        scan_stats_sanity(result, "$", warnings)
    report = dict(status="FAIL" if errors else "PASS", ok=not errors, errors=errors, warnings=warnings)
    try:
        if work == out or out in work.parents:
            raise ValueError("work 目录不可位于交付目录内")
        work.mkdir(parents=True, exist_ok=True)
        tmp = work / ".delivery_check.json.tmp"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(work / "delivery_check.json")
    except Exception as exc:
        report["warnings"].append(f"diagnostic_not_saved: {exc}")
    print(json.dumps(dict(status=report["status"], ok=report["ok"], errors=errors[:8],
                          warnings=report["warnings"][:8]), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
