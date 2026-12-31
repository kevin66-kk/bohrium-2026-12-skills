"""Read-only checks for a direct delivery. Only the diagnostic belongs in work."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from index_topic_sources import contract_schema, folded, save_work, strict_json


PLACEHOLDER = re.compile(
    r"(?:todo|tbd|tba|fixme|placeholder|to be (?:filled|determined)|"
    r"待填(?:写)?|待补(?:全|充)?|占位(?:符)?|请填写|填入此处|\.{3,}|…+)", re.I)
CONFLICT = re.compile(
    r"反[向例证面]|相反|不一致|冲突|矛盾|阴性|负向|无效结果|未复现|"
    r"conflict|contradict|contrary|opposing|counter[_ -]?(?:evidence|example)|negative[_ -]?(?:finding|result|evidence)|discordan", re.I)
ASSUMPTION = re.compile(
    r"假设|待(?:核实|验证|确认|核验)|尚(?:待|未)确认|未经验证|未获确认|"
    r"assum|unverified|to be (?:checked|verified|confirmed)|pending verification", re.I)
CLAIM = re.compile(
    r"(?:全球|世界|国际)(?:上|范围内)?(?:首次|首创|第一[个项次]?|首[项个篇例])|"
    r"(?:尚|从|此前|至今)?无人(?:做过|研究|探讨|提出|报道)|从未有(?:人|研究)|"
    r"填补(?:了)?(?:国内外|全球|国际)(?:研究)?空白|"
    r"(?:已(?:经)?|成功)(?:完成|开展|做完)(?:了)?(?:全部|所有|本项|该|上述|这些|相关|真实|验证性|对照)?实验|"
    r"实验已(?:经)?完成|world(?:wide|['’]s)?[- ]first|first[- ]ever|globally (?:novel|unique)|"
    r"(?:the )?first (?:study|work|research|method) (?:ever )?(?:to|in the world)|"
    r"no (?:one|prior (?:work|study|research)|previous studies)\s+(?:has|have|exists?)|"
    r"(?:we (?:have )?(?:completed|conducted|ran|performed) (?:the |our )?experiments?|"
    r"experiments? (?:has been|have been|were|are) completed)", re.I)
NEGATION = re.compile(
    r"(?:不能|不宜|不可|未曾|不足以|不得|并非|无法|不|未|无从|没有|避免|拒绝|禁止|"
    r"not|never|cannot|insufficient to|no evidence (?:of|for))"
    r"(?:[\s“‘\"'为是其]|断言|宣称|认定|声称|推断|说明|表明|称|保证|证明|意味着|确认|证实|支持|"
    r"claim|imply|prove|the|a|that|be|as|called){0,10}$", re.I)
QUOTE_KEYS = {
    "quote", "quotes", "quotation", "exact_quote", "evidence_quote", "source_quote",
    "direct_quote", "verbatim", "verbatim_quote", "verbatim_text", "supporting_quote",
    "excerpt", "excerpts", "snippet", "source_excerpt", "original_text", "exact_text",
    "exact_source_quote", "exact_excerpt", "quote_text", "quoted_text", "verbatim_excerpt",
    "引文", "原文", "原文摘录", "摘录", "原文引文", "原文片段", "原文引用", "直接引语",
}
SOURCE_KEYS = ("source_path", "file_path", "path", "file", "filename", "source_file",
               "source", "source_id", "record_id", "来源文件", "来源", "文件")
LOC_KEYS = ("locator", "location", "page", "pointer", "定位", "位置", "页码")


def matches_type(value, expected):
    types = {"array": list, "object": dict, "string": str, "boolean": bool,
             "number": (float, int), "integer": int, "null": type(None)}
    return any(t in types and isinstance(value, types[t]) and
               not (t in ("number", "integer") and isinstance(value, bool))
               for t in expected)


def validate(value, schema, path, errors, required=True):
    types = schema.get("type", [])
    types = [types] if isinstance(types, str) else types
    if types and not matches_type(value, types):
        errors.append(f"type_conflict {path}: expected {types}, found {type(value).__name__}")
        return
    if required and value is None and "null" not in types:
        errors.append("placeholder " + path)
    if isinstance(value, str):
        content = value.strip()
        if (required and not content) or PLACEHOLDER.fullmatch(content.strip("[]<> {}【】")):
            errors.append("placeholder " + path)
    elif isinstance(value, dict):
        fields, must = schema.get("properties", {}), schema.get("required", [])
        for key in must:
            if key not in value:
                errors.append("missing_field " + path + "." + key)
        for key, child in value.items():
            if key in fields or key.lower() not in QUOTE_KEYS:
                validate(child, fields.get(key, {}), path + "." + key, errors,
                         key in must or (key == "case_id" and path == "$"))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            validate(child, schema.get("items", {}), f"{path}[{i}]", errors, required=False)


def text_and_keys(node):
    """Exclude quoted sources from checks on the reviewer's own conclusions."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.lower() not in QUOTE_KEYS and value:
                yield key
                yield from text_and_keys(value)
    elif isinstance(node, list):
        for value in node:
            yield from text_and_keys(value)
    elif isinstance(node, str):
        yield node


def feasibility_text(node):
    """Look for premise labels separately from the research hypothesis."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not value or key.lower() in QUOTE_KEYS:
                continue
            if re.search(r"feasib|resource|assum|prerequisite|decision|可行性|资源|前提|假设清单", key, re.I):
                yield key
                yield from text_and_keys(value)
            else:
                yield from feasibility_text(value)
    elif isinstance(node, list):
        for value in node:
            yield from feasibility_text(value)


def label(obj, keys, default=""):
    for key in keys:
        if isinstance(obj.get(key), (str, int)) and str(obj[key]).strip():
            return str(obj[key])
    return default


def quotations(node, path="$", source="", loc="", quoted=False):
    if isinstance(node, dict):
        source, loc = label(node, SOURCE_KEYS, source), label(node, LOC_KEYS, loc)
        for key, child in node.items():
            is_quote = key.lower().replace("-", "_") in QUOTE_KEYS
            yield from quotations(child, path + "." + key, source, loc,
                                  is_quote or (quoted and key in ("text", "value", "内容")))
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from quotations(child, f"{path}[{i}]", source, loc, quoted)
    elif isinstance(node, str) and node.strip():
        if quoted:
            yield path, source, loc, node.strip().strip("“”\"")
        elif re.search(r"evidence|证据|citations?", path, re.I):
            for quote in re.findall(r'[“「"]([^”」"\n]{8,})[”」"]', node):
                yield path, source, loc, quote


def aliases(node):
    if isinstance(node, dict):
        filename = label(node, SOURCE_KEYS[:6])
        if filename:
            for key in ("source_id", "record_id", "id"):
                if key in node:
                    yield str(node[key]), filename
        for child in node.values():
            yield from aliases(child)
    elif isinstance(node, list):
        for child in node:
            yield from aliases(child)


def check_quotes(result, case, corpus, warnings):
    sources, texts, names, segments = {}, {}, {}, {}
    for item in corpus["files"]:
        path = item["path"]
        sources[path] = item.get("duplicate_of") or path
        names.setdefault(path.split("/")[-1], set()).add(sources[path])
        if not item.get("duplicate_of"):
            units = item["segments"]
            segments[path] = [(folded(u["locator"]), folded(u["text"])) for u in units]
            texts[path] = ("".join(t for _, t in segments[path]), folded(item.get("raw", "")),
                           *(folded(c) for u in units for c in u.get("cells", [])))
    for identity, filename in aliases([case, corpus.get("record_links", [])]):
        clean = re.sub(r"^(?:/input/|\./)", "", filename.replace("\\", "/"))
        if clean in sources:
            names.setdefault(identity, set()).add(sources[clean])
    count = 0
    for path, source, locator, quote in quotations(result):
        count += 1
        needle = folded(quote)
        clean = re.sub(r"^(?:/input/|\./)", "", source.replace("\\", "/"))
        target = {sources[clean]} if clean in sources else names.get(clean, set())
        hits = {p for p, values in texts.items() if any(needle in v for v in values)}
        if not hits:
            warnings.append(f"quote_not_found {path}: 原句未命中全文，请核对逐字引文或改标转述")
        elif target and not hits.intersection(target):
            warnings.append(f"quote_source_mismatch {path}: 仅在其他文件命中，请核对来源")
        elif not target:
            warnings.append(f"quote_source_unresolved {path}: 未解析来源，请人工核对")
        elif not locator:
            warnings.append(f"locator_missing {path}")
        else:
            loc = folded(locator)
            if loc.startswith("/"):
                loc = "#" + loc
            page = re.fullmatch(r"(?:page|p\.?)?(\d+)", loc)
            if page:
                loc = "p." + page[1]
            scoped = [txt for p in hits.intersection(target) for key, txt in segments[p]
                      if key == loc or key.startswith(loc + "/") or
                      (loc.startswith("row") and key.startswith(loc + "l"))]
            simple = re.fullmatch(r"(?:l|p\.|block|row)\d+|#/.+", loc)
            if (scoped or simple) and needle not in "".join(scoped):
                warnings.append(f"locator_mismatch {path}: 引文在文件中出现，请复核所标位置")
    if not count:
        warnings.append("quotes_missing: 未识别可自动比对的原文摘录，请人工复核定位")
    return count


def read_json(path):
    return strict_json(path.read_text(encoding="utf-8-sig"))


def audit(out, case_path, work):
    errors, warnings = [], []
    report = {"errors": errors, "warnings": warnings, "quotes_checked": 0}
    try:
        result = read_json(out / "result.json")
    except (ValueError, OSError, RecursionError) as exc:
        errors.append("invalid_result_json: " + str(exc))
        return report
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("case.json must be an object")
    except (ValueError, OSError, RecursionError) as exc:
        warnings.append("case_unavailable: " + str(exc))
        case = {}
    if not isinstance(result, dict) or result.get("case_id") in (None, "", [], {}):
        errors.append("missing_case_id")
        return report
    if "case_id" in case and case["case_id"] != result["case_id"]:
        warnings.append("case_id_mismatch: 请逐字核对原标识")
    schema = contract_schema(case.get("output_contract"))
    report["required_fields"] = schema.get("required", [])
    if not schema.get("properties"):
        warnings.append("contract_unclear: 请按真实契约人工核对字段")
    validate(result, schema, "$", errors)
    for field in ("status", "evidence", "uncertainties", "changes"):
        if field not in result and field not in report["required_fields"]:
            warnings.append("check_equivalent_field: " + field)
    try:
        corpus = read_json(work / "topic_corpus.json")
        if corpus.get("case_id") != case.get("case_id") or corpus.get("output_contract") != case.get("output_contract"):
            warnings.append("stale_index: 案例或契约变化，请重建索引并复核")
        report["quotes_checked"] = check_quotes(result, case, corpus, warnings)
    except (OSError, ValueError, KeyError, RecursionError, TypeError, AttributeError) as exc:
        warnings.append("index_unavailable: " + str(exc))
    prose = "\n".join(text_and_keys(result))
    if not CONFLICT.search(prose):
        warnings.append("conflict_missing: 登记反证及取舍，若未见请说明排查范围")
    premises = "\n".join(feasibility_text(result))
    if not ASSUMPTION.search(premises or prose):
        warnings.append("assumptions_missing: 逐项标出可行性前提的来源或待验假设")
    try:
        markdown = (out / "topic_novelty_assessment.md").read_text(encoding="utf-8")
        if not markdown.strip():
            warnings.append("empty_report")
        prose += "\n" + markdown
    except (OSError, ValueError) as exc:
        warnings.append("report_unavailable: " + str(exc))
    for hit in CLAIM.finditer(prose):
        if not NEGATION.search(prose[max(0, hit.start()-60):hit.start()]):
            warnings.append("overclaim: 核对范围、否定语境与实验时态 " + hit.group())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.out, args.case, args.work)
    report["ok"] = not report["errors"]
    report["warnings"] = list(dict.fromkeys(report["warnings"]))
    try:
        save_work(args.work, "delivery_check.json", report, [args.out, args.case.parent])
    except (OSError, ValueError) as exc:
        report["warnings"].append("diagnostic_not_saved: " + str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(not report["ok"])


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
