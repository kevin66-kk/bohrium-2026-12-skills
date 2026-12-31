#!/usr/bin/env python3
"""Read the final delivery in place. Only write a diagnostic in the work directory."""
import argparse
import json
import re
import sys
import unicodedata
from bisect import bisect_right
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True
from index_manuscript import contract_specs, load_json, save


TYPES = {"string": (str,), "number": (int, float), "integer": (int,), "boolean": (bool,),
         "array": (list,), "object": (dict,), "null": (type(None),)}
ALIASES = {"str": "string", "list": "array", "dict": "object", "bool": "boolean",
           "int": "integer", "float": "number", "字符串": "string", "数组": "array",
           "列表": "array", "对象": "object", "布尔": "boolean", "整数": "integer", "数字": "number"}
PLACEHOLDER = re.compile(r"(?:TBD|TODO|待填(?:写)?|待补充|<placeholder>)", re.I)
INCOMPLETE = {"partial", "failed", "部分完成", "失败"}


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


def check_value(value, spec, path, required, errors, warnings):
    """Honor explicit schema constraints. Do not infer required keys from prose."""
    declared = spec.get("type")
    choices = declared if isinstance(declared, list) else [declared]
    if value is None and (spec.get("nullable") is True or "null" in choices or any(
            isinstance(v, dict) and v.get("type") == "null"
            for k in ("anyOf", "oneOf") if isinstance(spec.get(k), list) for v in spec[k])):
        return
    if type_conflict(value, declared):
        errors.append(f"{path} 类型与契约不符，应为 {declared}")
        return
    if required and (value is None or (isinstance(value, str) and missing(value))):
        errors.append(f"必填字段 {path} 为空或含占位内容")
    if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        warnings.append(dict(code="enum_mismatch", field=path, detail="核对本案枚举与拼写"))
    if isinstance(value, list):
        minimum = spec.get("minItems")
        if required and not value and type(minimum) is int and minimum > 0:
            errors.append(f"必填列表 {path} 为空，契约要求至少 {minimum} 项")
        elif required and not value and minimum is None and path in {
                "audit_rows", "audit_items", "checks", "assessments", "审查项"}:
            warnings.append(dict(code="empty_review", field=path,
                                 detail="逐项审查记录为空，核对是否应列出通过或待复核项"))
        item = spec.get("items")
        for i, row in enumerate(value):
            check_value(row, item if isinstance(item, dict) else {}, f"{path}[{i}]",
                        required, errors, warnings)
    elif isinstance(value, dict) and any(isinstance(spec.get(k), (list, dict))
                                        for k in ("properties", "required", "fields")):
        fields, needed = contract_specs(spec)
        check_fields(value, fields, needed, path + ".", errors, warnings)


def check_fields(obj, specs, required, prefix, errors, warnings):
    for key, spec in specs.items():
        if key not in obj:
            if key in required:
                errors.append(f"缺必填字段 {prefix}{key}")
            continue
        check_value(obj[key], spec, prefix + key, key in required, errors, warnings)


def check_contract(result, case, errors, warnings):
    actual = result.get("case_id")
    if missing(actual):
        errors.append("result.json 缺少有效 case_id")
    elif "case_id" in case and (type(actual) is not type(case["case_id"]) or actual != case["case_id"]):
        errors.append("case_id 与 case.json 不一致")
    specs, required = contract_specs(case.get("output_contract", {}))
    check_fields(result, specs, required, "", errors, warnings)
    incomplete = str(result.get("status")).strip().lower() in INCOMPLETE
    for key in ("status", "uncertainties"):
        if (key not in result and key not in required) or (
                key == "uncertainties" and incomplete and missing(result.get(key))):
            warnings.append(dict(code="missing_context", field=key,
                                 detail="按个案允许的形式交代运行状态、局限及所需补件"))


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
GAP = {"reporting_gap", "报告缺失", "报告缺口", "缺报"}
DEFECT = GAP | {"factual_or_numerical_error", "methodological_flaw", "事实错误", "数值错误", "方法缺陷"}
PENDING = {"insufficient_evidence", "improvement_suggestion", "pending", "待复核", "证据不足", "建议"}
CRITICAL = {"critical", "致命", "极严重"}
SEVERE = CRITICAL | {"major", "high", "重大", "严重", "高"}
REVISION = re.compile(r"(?:revisions?|revisionplan|recommendations?|actions?|fix(?:es)?|remediation|"
                      r"corrections?|suggestions?|remedy|修[订改](?:方案|建议|措施)?|建议|整改措施)$")
GENERIC = re.compile(r"建议|请|作者|进一步|重新|进行|并|应|需[要]?|无需|加以|修改|修订|修正|更正|"
                     r"重算|复算|计算|补[充报]|完善|说明|信息|相关|细节|内容|核对|核查|检查|"
                     r"复核|确认|明确|保留|原文|结果|问题|统计方法|分析|有关|表述|细化|处理|改进|"
                     r"\b(?:please|revise|fix|correct|recheck|check|verify|recalculate|clarify|report|"
                     r"improve|add|provide|more|the|and|details?|analysis|results?|accordingly)\b", re.I)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings(item)


def concrete_revision(fields):
    for name, value in fields.items():
        if not REVISION.search(name):
            continue
        for text in strings(value):
            if not missing(text) and re.search(r"\d|[A-Za-z]{2}|[\u4e00-\u9fff]{2}", GENERIC.sub("", text)):
                return True
    return False


def keys(obj):
    return {re.sub(r"[\s_-]", "", key.casefold()): value for key, value in obj.items()}


def location(fields):
    """Take only explicit file/page hints next to the quote, never a table number."""
    where = next((fields[k] for k in ("location", "locator", "evidencelocation", "位置", "定位")
                  if k in fields), None)
    if isinstance(where, dict):
        fields = {**keys(where), **fields}
    source = next((fields[k] for k in ("source", "file", "filename", "sourcefile", "文件", "来源")
                   if isinstance(fields.get(k), str)), "")
    page = next((fields[k] for k in ("page", "pages", "pageno", "pagenumber", "页码", "页")
                 if k in fields), None)
    if isinstance(where, str):
        match = re.match(r"([^,，;\n]+?\.(?:pdf|txt|md|csv|tsv|jsonl?|tex|markdown))\b", where, re.I)
        if match:
            source = source or match[1]
            where = where[match.end():]
        hint = re.search(r"(?:\bpp?\.?|\bpages?|第)\s*(\d+(?:\s*[-–]\s*\d+)?)", where, re.I)
        if page is None and hint:
            page = hint[1]
    pages = set()
    for part in page if isinstance(page, list) else [page]:
        m = re.fullmatch(r"(?:pp?\.?|pages?|第)?\s*(\d{1,6})(?:\s*[-–]\s*(\d{1,6}))?\s*页?",
                         str(part).strip(), re.I)
        if m:
            start, end = int(m[1]), int(m[2] or m[1])
            if 0 <= end - start < 1000:
                pages.update(range(start, end + 1))
    return source, tuple(sorted(pages))


def inspect_review(result, warnings):
    quotes, seen, rows = {}, set(), []

    def visit(value, path, context=None):
        if isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, f"{path}[{i}]", context)
        elif isinstance(value, dict):
            fields = keys(value)
            tags = {v.strip().lower() for k, v in fields.items() if isinstance(v, str) and k in {
                "findingtype", "issuetype", "type", "classification", "status", "verificationstatus",
                "verdict", "category", "judgment", "判定", "类型", "状态", "核验状态"}}
            level = str(fields.get("severity", fields.get("严重度", fields.get("严重程度", "")))).strip().lower()
            seen.update(tags)
            if fields.get("verifiedsound"):
                seen.add("verified_sound")
            if level or tags & (DEFECT | PASS | PENDING):
                rows.append("\n".join(strings(value)))
            if ((tags & PASS and level in SEVERE | {"minor", "轻微"}) or
                    (tags & PENDING and level in SEVERE) or (tags & GAP and level in CRITICAL) or
                    (tags & DEFECT and level in {"none", "无"})):
                warnings.append(dict(code="severity_conflict", path=path, severity=level,
                                     detail="核对判定与分级，critical 须有使主估计失效或推翻核心结论的确证"))
            if tags & DEFECT and not concrete_revision(fields):
                warnings.append(dict(code="missing_revision", path=path,
                                     detail="本项未识别到具体修订，核对是否已指定重算方法、表格字段或应补条款"))
            for key, item in value.items():
                name = re.sub(r"[\s_-]", "", key.casefold())
                nested = None
                if QUOTE.search(name) or (context and name in {"text", "value", "内容"}):
                    src, pages = location(fields)
                    nested = src or (context and context[0]) or "", pages or (context and context[1]) or ()
                visit(item, f"{path}.{key}", nested)
        elif context and isinstance(value, str) and value.strip():
            quotes.setdefault((value.strip(), *context), path)

    visit(result, "$")
    if seen & (DEFECT | PENDING) and not seen & PASS and not seen & INCOMPLETE:
        warnings.append(dict(code="missing_verified_sound",
                             detail="未识别到合规保留判断。有原文依据且契约允许时说明通过范围，无需凑数"))
    return quotes, rows


def page_text(doc):
    # Keep physical page ends after joining wrapped words, including at page breaks.
    chunks, ends, numbers = [], [], []
    for page in doc["pages"]:
        text = normalize(page["text"]) or "\0"  # never bridge an unreadable page
        if chunks and re.search("[a-z]-$", chunks[-1]) and re.match("[a-z]", text):
            chunks[-1] = chunks[-1][:-1]
            ends[-1] -= 1
        ends.append((ends[-1] if ends else 0) + len(text))
        numbers.append(page["page"])
        chunks.append(text)
    return "".join(chunks), ends, numbers


def matching_pages(doc, needle):
    text, ends, numbers = doc
    hits = set()
    pos = text.find(needle)
    while pos >= 0 and needle:
        first = bisect_right(ends, pos)
        last = bisect_right(ends, pos + len(needle) - 1)
        hits.update(numbers[first:last+1])
        pos = text.find(needle, pos + 1)
    return hits


def inspect_quotes(index, quotes, warnings):
    docs = {d["source"]: page_text(d) for d in index["documents"]}
    if not any(doc[0].strip("\0") for doc in docs.values()):
        warnings.append(dict(code="no_text", detail="索引无可用文本，无法比对引文，请查原件"))
        return
    for (text, src, pages), path in quotes.items():
        needle = normalize(text.strip('“”"‘’「」'))
        matches = {s: hits for s, doc in docs.items() if (hits := matching_pages(doc, needle))}
        if not matches:
            warnings.append(dict(code="quote_not_found", path=path, quote=text[:160],
                                 detail="全文未找到该短引，核对原页、抽取质量与逐字措辞"))
            continue
        source = src.strip().replace("\\", "/").casefold().removeprefix("/input/").removeprefix("./")
        targets = {s for s in docs if s.casefold() == source}
        if not targets:
            targets = {s for s in docs if s.casefold().endswith("/" + source)}
        if not targets and not re.search(r"\.(?:pdf|txt|md|csv|tsv|jsonl?|tex|markdown)$", source):
            targets = set(docs)  # free-text citations are not file identifiers
        context = dict(path=path, quote=text[:160], source=src, pages=pages,
                       found={s: sorted(hits)[:8] for s, hits in list(matches.items())[:5]})
        if targets.isdisjoint(matches):
            warnings.append(dict(code="quote_source_mismatch", **context,
                                 detail="该短引仅在其他文件命中，请核对来源或文本层"))
        elif pages and not any(matches[s].intersection(pages) for s in targets.intersection(matches)):
            warnings.append(dict(code="quote_page_mismatch", **context,
                                 detail="引文命中其他物理页，核对印刷页偏移与跨页位置"))


def inspect_signals(stats, review, warnings):
    result, rows = review
    body = "\0".join(strings(result))
    compact = normalize(body)

    # Match a computation within a single finding, never scattered page and item IDs.
    def numbers(text):
        return {Decimal(v) for v in re.findall(r"\d*\.?\d+", text)}

    local = [nums for row in rows + body.split("\0") if len(nums := numbers(row)) >= 2]
    for check in stats["checks"]:
        if check.get("confidence", "high") != "high":
            continue
        raw, label = check["raw"], check.get("id")
        if label and re.search(r"(?<![A-Za-z0-9])" + re.escape(label) + r"(?![A-Za-z0-9])", body):
            continue
        spans = [raw] + [x["raw"] for x in check.get("related", [])]
        values = numbers("\n".join(spans))
        if all(normalize(s) in compact for s in spans) or (
                len(values) >= 2 and any(values <= group for group in local)):
            continue
        warnings.append(dict(code="unmentioned_signal", signal=check.get("code"), id=label,
                             source=check.get("source"), page=check.get("page"),
                             line=check.get("line"), raw=raw[:160],
                             detail="未识别到此数值线索的回查记录，核对口径后再决定是否列入"))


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
    quotes, rows = inspect_review(result, warnings)
    report["unique_quotes"] = len({q[0] for q in quotes})
    for filename, inspect, data in (("manuscript_index.json", inspect_quotes, quotes),
                                    ("stats_signals.json", inspect_signals, (result, rows))):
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
