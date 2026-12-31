#!/usr/bin/env python3
"""Read the final delivery in place. Only write a diagnostic in the work directory."""
import argparse
import json
import re
import sys
import unicodedata
from bisect import bisect_right
from collections import Counter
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


def check_value(value, spec, path, required, errors):
    """Honor explicit schema constraints. Do not infer required keys from prose."""
    declared = spec.get("type")
    allowed = spec.get("enum")
    if isinstance(allowed, list) and not any(value == item and isinstance(value, bool) == isinstance(item, bool)
                                             for item in allowed):
        errors.append(f"{path} 枚举与契约不符，请核对取值与拼写")
        return
    choices = declared if isinstance(declared, list) else [declared]
    if value is None and (spec.get("nullable") is True or "null" in choices or
            (declared is None and isinstance(allowed, list) and None in allowed) or any(
            isinstance(v, dict) and v.get("type") == "null"
            for k in ("anyOf", "oneOf") if isinstance(spec.get(k), list) for v in spec[k])):
        return
    if type_conflict(value, declared):
        errors.append(f"{path} 类型与契约不符，应为 {declared}")
        return
    if required and (value is None or (isinstance(value, str) and not value.strip())):
        errors.append(f"必填字段 {path} 为空")
    elif isinstance(value, str) and not isinstance(allowed, list) and PLACEHOLDER.fullmatch(value.strip()):
        errors.append(f"{path} 含占位内容")
    if isinstance(value, list):
        minimum = spec.get("minItems")
        if required and type(minimum) is int and len(value) < minimum:
            errors.append(f"必填列表 {path} 缺项，契约要求至少 {minimum} 项")
        item = spec.get("items")
        for i, row in enumerate(value):
            check_value(row, item if isinstance(item, dict) else {}, f"{path}[{i}]",
                        False, errors)
    elif isinstance(value, dict):
        fields, needed = contract_specs(spec) if any(isinstance(spec.get(k), (list, dict, str)) for k in (
            "properties", "required", "fields", "required_fields", "required_keys")) else ({}, [])
        check_fields(value, fields, needed, path + ".", errors)


def check_fields(obj, specs, required, prefix, errors):
    for key in required:
        if key not in obj:
            errors.append(f"缺必填字段 {prefix}{key}")
    for key, value in obj.items():
        check_value(value, specs.get(key, {}), prefix + key, key in required, errors)


def check_contract(result, case, errors):
    actual = result.get("case_id")
    if missing(actual):
        errors.append("result.json 缺少有效 case_id")
    elif "case_id" in case and (type(actual) is not type(case["case_id"]) or actual != case["case_id"]):
        errors.append("case_id 与 case.json 不一致")
    specs, required = contract_specs(case.get("output_contract", {}))
    check_fields(result, specs, required, "", errors)


def normalize(text, source=False):
    # Preserve case (mg/Mg), minus signs and exponents. Allow PDF line wraps.
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"(?<=[A-Za-z])[-‐][ \t]*\r?\n\s*(?=[A-Za-z])", "\x01" if source else "", text)
    text = re.sub(r"[\s\u00ad\u200b\ufeff]+", "", text)
    return re.sub(r"[‐‑‒–—―−﹣]", "-", text)


QUOTE = re.compile(r"(?:quotes?|quotations?|quotedtext|verbatim(?:text)?|excerpts?|"
                   r"original(?:text|sentence|passage)|sourcetext|原文(?:片段|证据)?|"
                   r"原句|引文|短引|摘录|摘引|原文引用)\d*$")
PASS = {"pass", "passed", "verified_sound", "通过", "合规", "无问题", "核验合规"}
LEVELS = {"critical", "major", "minor", "none"}
KINDS = {"factual_or_numerical_error", "methodological_flaw", "reporting_gap",
         "insufficient_evidence", "improvement_suggestion", "verified_sound"}
GAP = {"reporting_gap", "报告缺失", "报告缺口", "缺报"}
DEFECT = GAP | {"factual_or_numerical_error", "methodological_flaw", "事实错误", "数值错误", "方法缺陷"}
PENDING = {"insufficient_evidence", "improvement_suggestion", "pending", "待复核", "证据不足", "建议"}
CRITICAL = {"critical", "致命", "极严重"}
REVISION = re.compile(r"(?:revisions?|revision(?:plan|request|steps?|text|refs?|ids?)|recommendations?|actions?|"
                      r"fix(?:es)?|remediation|corrections?|suggestions?|remedy|recommendedchange|"
                      r"修[订改](?:方案|建议|措施|要求)?|建议|整改措施)$")
GENERIC = re.compile(r"建议|请|作者|进一步|重新|进行|并|应|需[要]?|无需|加以|修改|修订|修正|更正|"
                     r"通过|合规|合理|无问题|无需改动|verified_sound|"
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


def substantive(value):
    return any(not missing(text) and text.strip().lower() not in {"none", "n/a", "not applicable", "暂无", "不适用"}
               and re.search(r"\d|[A-Za-z]{2}|[αβχΔ]|[\u4e00-\u9fff]{2}", GENERIC.sub("", text))
               for text in strings(value))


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
    page = next((fields[k] for k in ("physicalpage", "physicalpages", "物理页", "page", "pages",
                                      "pageno", "pagenumber", "页码", "页")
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


RATIONALE = re.compile(r"(?:reason(?:s|ing)?|rationale|basis|why(?:sound|retain)?|justification|"
                       r"explanation|supportingargument|理由|依据|判断说明|保留说明)$")
EVIDENCE = re.compile(r"(?:evidence|support|citation|sourceref|quote|原文|证据|佐证|引文)(?:s|ids?|refs?|links?|map)?$")
FACETS = {
    "研究设计": r"研究设计|设计|分组|随机|盲法|对照|design|randomi[sz]|blinding|allocation",
    "变量定义": r"变量|结局|暴露|编码|测量|终点定义|variables?|outcome|exposure|measurement|coding",
    "统计方法": r"统计方法|统计分析|统计学|统计模型|检验方法|^方法$|^统计$|建模|statistic(?:s|al methods?|al analys)|model|^methods?$",
    "样本量与检验效能": r"样本|效能|把握度|失访|sample size|power|attrition|enrollment",
    "结果报告": r"结果|显著性|报告规范|统计报告|图表|表\d|效应量|results?|reporting|effect size",
}


def inspect_review(result, warnings):
    quotes, rows = {}, []
    central = keys(result)

    def linked(fields, pattern):
        # Evidence and actions can live in separate ledgers keyed by finding ID.
        ident = fields.get("id", fields.get("findingid"))
        return ident is not None and any(pattern.search(k) and (
            (isinstance(v, dict) and str(ident) in v) or str(ident) in strings(v)) for k, v in central.items())

    def has_basis(fields):
        evidence = any((QUOTE.search(k) or EVIDENCE.search(k)) and not missing(v)
                       for k, v in fields.items()) or linked(fields, EVIDENCE)
        return evidence and any(RATIONALE.search(k) and substantive(v) for k, v in fields.items())

    def visit(value, path, context=None):
        if isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, f"{path}[{i}]", context)
        elif isinstance(value, dict):
            fields = keys(value)
            tags = {v.strip().lower() for k, v in fields.items() if isinstance(v, str) and k in {
                "findingtype", "issuetype", "type", "classification", "status", "verificationstatus",
                "verdict", "category", "judgment", "判定", "类型", "状态", "核验状态"}}
            level = fields.get("severity", fields.get("严重度", fields.get("严重程度")))
            level = level.strip().lower() if isinstance(level, str) else ""
            audit_tag = tags & (DEFECT | KINDS) or (tags & (PASS | PENDING) and
                        fields.keys() & {"facet", "check", "findingtype", "classification", "判定"})
            if path != "$" and (level or audit_tag):
                rows.append((path, fields, tags, level))
            if level in CRITICAL and tags & (GAP | PASS | PENDING):
                warnings.append(dict(code="severity_conflict", path=path, severity=level,
                                     detail="缺报、待核、建议或通过不能证明主估计失效或核心结论被推翻"))
            if tags & DEFECT and not (any(REVISION.search(k) and substantive(v) for k, v in fields.items())
                                      or linked(fields, REVISION)):
                warnings.append(dict(code="missing_revision", path=path,
                                     detail="本项未识别到具体修订，核对是否已指定重算方法、表格字段或应补条款"))
            if tags & PASS and (audit_tag or level) and not has_basis(fields):
                warnings.append(dict(code="missing_retention_basis", path=path,
                                     detail="核对合规项是否有原文证据或对应索引，并说明满足的前提与保留范围"))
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
    if len(rows) >= 2 and all(level in CRITICAL for _, _, _, level in rows):
        warnings.append(dict(code="all_critical", detail="全篇均为 critical，逐条核证对主效应或核心结论的影响"))
    return quotes, rows


def inspect_coverage(result, rows, markdown, warnings):
    """Only check named audit dimensions. Issue-only contracts need not list passes."""
    top = keys(result)
    if str(top.get("status", top.get("runstatus", ""))).lower() in INCOMPLETE or any(top.get(k) for k in (
            "unchecked", "unreviewed", "uncheckeditems", "notchecked", "未检查项", "未检查")):
        return
    audit = re.compile(r"\b(?:audit_?(?:items|rows)|checks|checklist|reviews?|review_?items|"
                       r"assessments?|审查项|检查项)\[", re.I)
    if not any(tags & PASS or audit.search(path) for path, _, tags, _ in rows):
        return
    labels = [v for _, fields, _, _ in rows for k, v in fields.items()
              if k in {"check", "facet", "facets", "domain", "dimension", "aspect", "area", "reviewarea",
                       "检查面", "检查项", "审查面", "维度"}]
    coverage = top.get("coverage", top.get("覆盖范围", {}))
    if isinstance(coverage, dict):
        labels.extend(coverage)
    labels.extend(strings(coverage))
    names = "\n".join(strings(labels)).replace("_", " ").replace("-", " ")
    found = {k for k, pat in FACETS.items() if re.search(pat, names, re.I | re.M)}
    if not found:
        return
    missing_facets = [k for k, pat in FACETS.items() if k not in found and not re.search(pat, markdown, re.I | re.M)]
    if missing_facets:
        warnings.append(dict(code="facet_coverage", missing=missing_facets,
                             detail="未识别这些检查面，按本案范围核对通过、待核或不适用依据"))


def page_text(doc):
    # Keep physical page ends after joining wrapped words, including at page breaks.
    chunks, ends, numbers = [], [], []
    for page in doc["pages"]:
        text = normalize(page["text"], source=True) or "\0"  # never bridge an unreadable page
        if chunks and re.search("[a-zA-Z]-$", chunks[-1]) and re.match("[a-zA-Z]", text):
            chunks[-1] = chunks[-1][:-1] + "\x01"
        ends.append((ends[-1] if ends else 0) + len(text))
        numbers.append(page["page"])
        chunks.append(text)
    return "".join(chunks), ends, numbers


def matching_pages(doc, needle):
    text, ends, numbers = doc
    hits = set()
    if not needle:
        return hits
    pattern = re.escape(needle)
    if "\x01" in text:
        # Only a real end-of-line hyphen can stand for either spelling.
        pattern = re.sub(r"(?<=[A-Za-z])(?=[A-Za-z])", "\x01?", pattern).replace(r"\-", "[-\x01]")
    if re.match(r"\.?\d", needle):
        # Do not turn a signed estimate into a positive value by trimming its sign.
        pattern = r"(?<!^-)(?<![^\d]-)" + pattern
    for m in re.finditer(pattern, text):
        first = bisect_right(ends, m.start())
        last = bisect_right(ends, m.end() - 1)
        hits.update(numbers[first:last+1])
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


COUNT = re.compile(r"(?<![a-z_])(" + "|".join(sorted(LEVELS | KINDS)) +
                   r"|审查项总数|审查项合计|共审查|total[_ ]items)(?:[ \t]*[=:：|][ \t]*|[ \t]+)"
                   r"(\d{1,8})(?!\d|[.，,]\d|[%％])", re.I)
P_NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d{1,3})?"
P_LABEL = re.compile(rf"(?<![a-z_])(?:recomputed[_ ]p|复算(?:后)?\s*p值?)\s*[=:：]\s*"
                     rf"({P_NUMBER})(?![\da-z%％]|[.，,]\d)", re.I)


def paired_p(rows, markdown):
    """Only pair explicit recomputed p values with a unique, line-leading item ID."""
    source, target = {}, {}
    for _, fields, _, _ in rows:
        ident = str(fields.get("id", fields.get("findingid", "")))
        raw = str(fields.get("recomputedp", fields.get("复算p", "")))
        source[ident] = raw if ident not in source and re.fullmatch(P_NUMBER, raw) else None
    for line in markdown.splitlines():
        match = re.match(r"[\s#|+-]*(?:\d+[.)]\s+)?[\[【]?([\w.-]+?)(?=[\]】\s,，:：|、]|\.\s)", line)
        if match and source.get(match[1]):
            plain = re.sub(r'「[^」]*」|“[^”]*”|"[^"]*"', "", line)
            target.setdefault(match[1], []).extend(P_LABEL.findall(plain))
    for ident, values in target.items():
        if len(values) == 1:
            a, b = Decimal(source[ident]), Decimal(values[0])
            if 0 <= a <= 1 and 0 <= b <= 1:
                tolerance = sum(Decimal(".5").scaleb(v.as_tuple().exponent) for v in (a, b))
                yield ident, a, b, abs(a-b) > tolerance


def inspect_report(rows, markdown, report):
    """Compare only explicit, unambiguous totals, never unrelated numbers in quotations."""
    markdown = markdown.replace("*", "").replace("\x60", "")
    expected = {"total_items": len(rows)}
    if all(level in LEVELS for _, _, _, level in rows):
        counts = Counter(level for _, _, _, level in rows)
        expected.update({k: counts[k] for k in LEVELS})
    if all(len(tags & KINDS) == 1 for _, _, tags, _ in rows):
        counts = Counter(k for _, _, tags, _ in rows for k in tags & KINDS)
        expected.update({k: counts[k] for k in KINDS})
    reported = {}
    for label, value in COUNT.findall(markdown) if rows else ():
        key = label.lower() if label.lower() in LEVELS | KINDS else "total_items"
        reported.setdefault(key, set()).add(int(value))
    matched = {k: next(iter(v)) for k, v in reported.items() if k in expected and len(v) == 1}
    differences = {k: {"json": expected[k], "markdown": v} for k, v in matched.items() if v != expected[k]}
    p_ids = []
    for ident, a, b, conflict in paired_p(rows, markdown):
        p_ids.append(ident)
        if conflict:
            differences[ident + ".recomputed_p"] = {"json": str(a), "markdown": str(b)}
    report.update(count_fields_checked=list(matched), p_values_checked=p_ids,
                  report_checked=bool(matched or p_ids))
    if differences:
        report["warnings"].append(dict(code="report_mismatch", differences=differences,
                                       detail="审查记录与报告统计不一致，请核对汇总范围、复算值与交付版本"))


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
    check_contract(result, case, errors)
    quotes, rows = inspect_review(result, warnings)
    report["unique_quotes"] = len({q[0] for q in quotes})
    markdown = ""
    try:
        markdown = (out / "review_report.md").read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError) as exc:
        warnings.append(dict(code="report_unavailable", detail=f"无法比对审查报告 | {exc}"))
    inspect_coverage(result, rows, markdown, warnings)
    inspect_report(rows, markdown, report)
    if quotes:
        filename = "manuscript_index.json"
        try:
            index = load_json(work / filename)
            if "case_id" in index and "case_id" in case and index["case_id"] != case["case_id"]:
                raise ValueError("个案不同，请重建索引")
            inspect_quotes(index, quotes, warnings)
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
        if any(work == path or path in work.parents for path in (out, Path("/app/output").resolve())):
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
