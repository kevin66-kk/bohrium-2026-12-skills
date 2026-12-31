#!/usr/bin/env python3
"""Read the final delivery in place. Only write a diagnostic in the work directory."""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
from index_manuscript import contract_specs, load_json, save


TYPES = {"string": (str,), "number": (int, float), "integer": (int,), "boolean": (bool,),
         "array": (list,), "object": (dict,), "null": (type(None),)}
ALIASES = {"str": "string", "list": "array", "dict": "object", "bool": "boolean",
           "int": "integer", "float": "number", "字符串": "string", "数组": "array",
           "列表": "array", "对象": "object", "布尔": "boolean", "整数": "integer", "数字": "number"}
PLACEHOLDER = re.compile(r"(?:TBD|TODO|待填(?:写)?)", re.I)


def missing(value):
    if isinstance(value, str):
        return not value.strip() or bool(PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, (list, dict)):
        items = value.values() if isinstance(value, dict) else value
        return all(missing(v) for v in items)
    return value is None


def type_conflict(value, declared):
    # Unknown declarations and prose are not machine-checkable restrictions.
    choices = declared if isinstance(declared, list) else [declared]
    for choice in choices:
        if not isinstance(choice, str):
            return False
        name = choice.strip().lower()
        name = ALIASES.get(name, name)
        if name not in TYPES or type(value) in TYPES[name]:
            return False
        if name == "integer" and type(value) is float and value.is_integer():
            return False
    return bool(choices)


def check_contract(result, case, errors, warnings):
    actual = result.get("case_id")
    if missing(actual):
        errors.append("result.json 缺少有效 case_id")
    elif "case_id" in case and (type(actual) is not type(case["case_id"]) or actual != case["case_id"]):
        errors.append("case_id 与 case.json 不一致")
    specs, required = contract_specs(case.get("output_contract", {}))
    status = result.get("status")
    incomplete = str(status).strip().lower() in {"partial", "failed", "部分完成", "失败"}
    for key in dict.fromkeys([*required, "status", "uncertainties"]):
        if key == "case_id":
            continue
        value = result.get(key)
        if key == "uncertainties" and value == [] and not incomplete:
            continue
        if missing(value):
            errors.append(f"必填字段 {key} 缺失、为空或含占位内容")
    for key, spec in specs.items():
        if key not in result:
            continue
        if type_conflict(result[key], spec.get("type")):
            errors.append(f"{key} 类型与契约不符，应为 {spec['type']}")
        if isinstance(spec.get("enum"), list) and result[key] not in spec["enum"]:
            warnings.append(dict(code="enum_mismatch", field=key, detail="核对本案枚举与拼写"))


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\s\u00ad\u200b\ufeff]+", "", text)
    text = re.sub(r"[‐‑‒–—―−﹣]", "-", text)
    # Join split words while retaining minus signs and numeric range separators.
    return re.sub(r"(?<=[a-z])-(?=[a-z])", "", text)


QUOTE = re.compile(r"(?:quotes?|quotations?|quotedtext|verbatim(?:text)?|excerpts?|"
                   r"original(?:text|sentence|passage)|sourcetext|原文(?:片段|证据)?|"
                   r"原句|引文|短引|摘录|摘引|原文引用)$")
PASS = {"pass", "passed", "verified_sound", "通过", "合规", "无问题", "核验合规"}
SEVERE = {"major", "critical", "high", "重大", "严重", "致命", "高"}


def inspect_node(value, path, quotes, warnings, quoted=False):
    if isinstance(value, list):
        for i, item in enumerate(value):
            inspect_node(item, f"{path}[{i}]", quotes, warnings, quoted)
    elif isinstance(value, dict):
        tags = {str(v).strip().lower() for k, v in value.items() if k.lower() in {
            "finding_type", "type", "classification", "status", "verification_status",
            "verdict", "category", "judgment", "判定", "类型", "状态", "核验状态"}}
        level = str(value.get("severity", value.get("严重度", value.get("严重程度", "")))).strip().lower()
        if ((tags & PASS and level in SEVERE | {"minor", "轻微"}) or
                (tags & {"insufficient_evidence", "improvement_suggestion", "待复核", "建议"}
                 and level in SEVERE)):
            warnings.append(dict(code="severity_conflict", path=path, severity=level,
                                 detail="判断与严重度可能冲突，请核对通过项、待核项或建议的分级"))
        for key, item in value.items():
            name = re.sub(r"[\s_-]", "", key.casefold())
            is_quote = bool(QUOTE.search(name)) or (quoted and name in {"text", "value", "内容"})
            inspect_node(item, f"{path}.{key}", quotes, warnings, is_quote)
    elif quoted and isinstance(value, str) and value.strip():
        quotes.setdefault(value.strip(), path)


def inspect_quotes(index, quotes, warnings):
    # Search all pages, including continuations across page breaks. No line constraints.
    corpus = "\0".join(normalize("\n".join(p["text"] for p in doc["pages"]))
                       for doc in index["documents"])
    if not corpus.strip("\0"):
        warnings.append(dict(code="no_text", detail="索引无可用文本，无法比对引文，请查原件"))
        return
    for text, path in quotes.items():
        if normalize(text.strip('“”"‘’「」')) not in corpus:
            warnings.append(dict(code="quote_not_found", path=path, quote=text[:160],
                                 detail="全文未找到该短引，核对原页、抽取质量与逐字措辞"))


def inspect_signals(stats, result, warnings):
    body = json.dumps(result, ensure_ascii=False)
    compact = normalize(body)
    numbers = set(re.findall(r"\d*\.?\d+", body))
    for check in stats["checks"]:
        raw, label = check["raw"], check.get("id")
        if label and re.search(r"(?<![A-Za-z0-9])" + re.escape(label) + r"(?![A-Za-z0-9])", body):
            continue
        values = set(re.findall(r"\d*\.?\d+", raw))
        if normalize(raw) in compact or (values and values <= numbers):
            continue
        warnings.append(dict(code="unmentioned_signal", signal=check.get("code"),
                             source=check.get("source"), page=check.get("page"), raw=raw[:160],
                             detail="未见涉及此线索的数值，请核对口径后决定是否补充"))


def diagnose(out, case_path, work):
    errors, warnings = [], []
    report = dict(errors=errors, warnings=warnings)
    try:
        result = load_json(out / "result.json")
        if not isinstance(result, dict):
            raise ValueError("顶层须为 JSON 对象")
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"result.json 缺失或非法 | {exc}")
        return report
    try:
        case = load_json(case_path)
        if not isinstance(case, dict) or "case_id" not in case:
            raise ValueError("case.json 缺 case_id")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(dict(code="case_unavailable", detail=f"无法核对个案契约 | {exc}"))
        case = {}
    check_contract(result, case, errors, warnings)
    quotes = {}
    inspect_node(result, "$", quotes, warnings)
    report["unique_quotes"] = len(quotes)
    for filename, inspect, data in (("manuscript_index.json", inspect_quotes, quotes),
                                    ("stats_signals.json", inspect_signals, result)):
        try:
            index = load_json(work / filename)
            if "case_id" in index and "case_id" in case and index["case_id"] != case["case_id"]:
                raise ValueError("个案不同，请重建索引")
            inspect(index, data, warnings)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            warnings.append(dict(code="diagnostic_unavailable", file=filename, detail=str(exc)))
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="read-only delivery directory")
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    report = diagnose(out, args.case, work)
    report["ok"] = not report["errors"]
    try:
        if work == out or out in work.parents:
            raise ValueError("工作目录不可位于交付目录中")
        work.mkdir(parents=True, exist_ok=True)
        save(work / "delivery_check.json", report)
    except (OSError, ValueError) as exc:
        report["warnings"].append(dict(code="diagnostic_not_saved", detail=str(exc)))
    print(json.dumps(dict(ok=report["ok"], errors=report["errors"][:8],
                          warnings=report["warnings"][:5], error_count=len(report["errors"]),
                          warning_count=len(report["warnings"])), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
