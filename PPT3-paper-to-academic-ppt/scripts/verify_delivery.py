#!/usr/bin/env python3
"""Read-only non-destructive delivery checker for PPT3. Never mutates /app/output/result.json."""
import argparse
import json
import math
import re
import sys
import unicodedata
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
FOOT = {"FOOTER", "DATE", "SLIDE_NUMBER", "HEADER"}
FIG_REF = re.compile(r"\b(?:Fig(?:ure)?\.?|Table|Eq\.?|图|表)\s*\d+[A-Za-z]?\b", re.I)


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


def check_contract(result, case, errors, warnings):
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
            warnings.append(f"enum_mismatch: {key} 值不在契约枚举 {spec['enum']} 内，请核对")


def tok(text):
    return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text.lower()))


def norm(text):
    return re.sub(r"[\s\-‐‑]+", "", unicodedata.normalize("NFKC", text).casefold())


def inspect_pptx_and_context(pptx_path, out, work, case, errors, warnings):
    if not pptx_path or not pptx_path.is_file():
        candidates = sorted(out.glob("*.pptx"))
        if candidates:
            pptx_path = candidates[0]
        else:
            errors.append("输出目录未找到可编辑 .pptx 文件")
            return {}
    try:
        from pptx import Presentation
        prs = Presentation(str(pptx_path))
    except Exception as exc:
        errors.append(f"无法打开 PPTX ({pptx_path.name}): {exc}")
        return {}
    n = len(prs.slides)
    if n == 0:
        errors.append("PPTX 页数为 0")
    lo = case.get("min_slides")
    hi = case.get("max_slides")
    exact = case.get("slide_count") or case.get("target_slides")
    if isinstance(exact, int):
        lo = lo if lo is not None else exact
        hi = hi if hi is not None else exact
    if (lo is not None and n < int(lo)) or (hi is not None and n > int(hi)):
        errors.append(f"PPTX 页数 {n} 违反契约范围 [{lo}, {hi}]")

    known_refs = set()
    ctx_path = work / "paper_and_template.json"
    if ctx_path.is_file():
        try:
            ctx = load_json(ctx_path)
            for r in ctx.get("references", []):
                if isinstance(r, dict) and r.get("ref"):
                    known_refs.add(norm(r["ref"]))
        except Exception:
            pass

    W, H = prs.slide_width, prs.slide_height
    for idx, slide in enumerate(prs.slides, 1):
        texts = []
        for sh in slide.shapes:
            if sh.is_placeholder and getattr(sh.placeholder_format.type, "name", "") in FOOT:
                continue
            if None not in (sh.left, sh.top, sh.width, sh.height):
                if sh.left < -12700 or sh.top < -12700 or sh.left + sh.width > W + 12700 or sh.top + sh.height > H + 12700:
                    warnings.append(f"bounds p{idx}: {sh.name} 超出页面画布边界")
            if hasattr(type(sh), "image") or sh.shape_type == 13:
                try:
                    iw, ih = sh.image.size
                    if sh.width and sh.height and ih and abs((sh.width / sh.height) / (iw / ih) - 1.0) > 0.08:
                        warnings.append(f"stretch p{idx}: 图片 {sh.name} 纵横比畸变超 8%")
                except Exception:
                    pass
            if sh.has_text_frame and sh.text.strip():
                texts.append(sh.text.strip())
        body = "\n".join(texts)
        if len(body) > 900:
            warnings.append(f"dense_slide p{idx}: 页面文字长度 {len(body)} 字符，疑似段落堆积")
        if known_refs:
            for m in FIG_REF.finditer(body):
                ref_key = norm(m.group(0)).replace("figure", "fig.")
                if ref_key not in known_refs and ref_key.replace(".", "") not in {r.replace(".", "") for r in known_refs}:
                    warnings.append(f"unknown_ref p{idx}: 页面引用 {m.group(0)} 未见于论文图表目录，请核对编号")
        notes = slide.notes_slide.notes_text_frame.text.strip() if slide.has_notes_slide else ""
        if not notes:
            warnings.append(f"notes_missing p{idx}: 缺少演讲备注")
        else:
            bt, nt = tok(body), tok(notes)
            if bt and nt and len(bt & nt) / max(1, len(bt)) > 0.85 and len(nt) <= len(bt) * 1.25:
                warnings.append(f"notes_copy p{idx}: 演讲备注与页面文字高度复读，建议改写为过渡+强调+答辩依据")
    pdfs = list(out.glob("*.pdf"))
    pngs = list((out / "previews").glob("*.png")) if (out / "previews").is_dir() else list(out.glob("*.png"))
    if not pdfs or not pngs:
        warnings.append("render_preview: 输出目录未同时包含真实 PDF 与 PNG 预览图，请在 uncertainties 如实披露渲染状态")
    return {"pptx": pptx_path.name, "slides": n, "pdfs": len(pdfs), "pngs": len(pngs)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pptx", type=Path, help="path to compiled .pptx (auto-detected under --out if omitted)")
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
        check_contract(result, case, errors, warnings)
    deck_info = inspect_pptx_and_context(args.pptx, out, work, case, errors, warnings)
    report = dict(status="FAIL" if errors else "PASS", ok=not errors, errors=errors,
                  warnings=warnings, deck=deck_info)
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
                          warnings=report["warnings"][:8], deck=deck_info), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
