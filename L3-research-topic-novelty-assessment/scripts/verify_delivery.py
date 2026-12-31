"""Read-only checks for a direct delivery. Only the diagnostic belongs in work."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from index_topic_sources import contract_schema, folded, save_work, strict_json


PLACEHOLDER = re.compile(
    r"(?:todo|tbd|tba|fixme|placeholder|to be (?:filled|determined)|"
    r"待填(?:写)?|待补(?:全|充)?|占位(?:符)?|请填写|填入此处|\.{3,}|…+)", re.I)
REVIEW_CHECKS = (
    ("falsifier_missing", r"证伪|判伪|否证|(?<!不能)推翻|拒绝假设|不支持.{0,6}假设|"
     r"falsif|refut|disprov|reject.{0,12}hypothes", "给出足以推翻预期的可观察结果，区分证据不足"),
    ("nearest_baseline_missing", r"(?:最[相接]?近|次近|最强|首选|最相似).{0,12}(?:基线|基准|参照|对照|前作|工作|研究|文献)|"
     r"(?:基线|基准|参照|对照).{0,12}最[相接]?近|(?:nearest|closest|strongest)[_ -].{0,16}"
     r"(?:prior|stud|baseline|compar|work|reference)", "指出最相近的基线和选择理由"),
    ("incomparability_missing", r"(?:不可|不宜|不能|无法|不做|不应|禁止|避免|不具).{0,8}(?:可比|比较|横排|排名|横比|对比|合并|排序)|"
     r"口径(?:差异|不[同一符齐])|不可比|incompar|non[_ -]?compar|incompatible|(?:not|cannot|can't).{0,16}compar",
     "交代哪些数值不可直接横比及原因，若均可比则写明核对依据"),
    ("conflict_missing", r"反[向例证面]|相反|不一致|冲突|矛盾|阴性|负向|无效结果|未复现|未改善|"
     r"conflict|contradict|contrary|opposing|counter[_ -]?(?:evidence|example)|"
     r"(?:negative|null)[_ -]?(?:finding|result|evidence)|discordan", "登记反证及取舍，若未见请说明排查范围"),
)
PREMISE_CHECKS = (
    ("facts_missing", r"事实|有据|已知|已获批|已授权|已(?:证实|确认|落实|核实|核验)|"
     r"(?:材料|原文|文件|约束|题面).{0,5}(?:支持|支撑|证实|给定|明示|明确|限定|规定)|"
     r"\bfacts?\b|(?:^|[_ ])(?:known|confirmed|verified|documented|given|substantiated|evidence[_ -]backed)",
     "标出有材料支撑的前提及定位，区分资源上限和已落实量"),
    ("assumptions_missing", r"(?<!研究)假设|待(?:验|核|定|验证|确认|实测)|尚(?:待|未)确认|未经验证|未获确认|"
     r"assum|unverified|to be (?:checked|verified|confirmed)|pending verification", "指出待验证的可行性假设"),
    ("fallback_missing", r"退路|退回|回退|转为|改为|转向|替代(?:方案|路线)|降级|只保留|仅复核|"
     r"fallback|back[_ -]?up plan|contingenc|plan[_ -]?b|alternative[_ -](?:plan|route)",
     "写明资源或效果不达标时的止损动作及替代路径"),
)
CLAIM = re.compile(
    r"(?:全球|世界|国际)(?:上|范围内)?(?:首次|首创|第一[个项次]?|首[项个篇例])|"
    r"(?:尚|从|此前|至今)?(?:无人|没有人)(?:做过|研究|探讨|提出|报道)|从未有(?:人|研究)|"
    r"(?:全球|国际|世界)(?:范围内|上)?(?:尚无|没有)(?:任何)?(?:研究|先例|报道)|"
    r"填补(?:了)?(?:国内外|全球|国际)(?:研究)?空白|"
    r"(?:已(?:经)?|成功)(?:完成|开展|做完)(?:了)?"
    r"(?:全部|所有|本项|该|上述|这些|相关|真实|验证性|对照|未来|计划中?|拟议|拟开展|拟做|预定|本项目|本提案|的){0,4}(?:实验|试验)|"
    r"(?:实验|试验)已(?:经)?(?:全部)?完成|world(?:wide|['’]s)?[- ]first|first[- ]ever|globally (?:novel|unique)|"
    r"(?:the )?first (?:study|work|research|method) (?:ever )?(?:to|in the world)|"
    r"no (?:one|prior (?:work|study|research)|previous studies)\s+(?:has|have|exists?)|"
    r"(?:we (?:have )?(?:completed|conducted|ran|performed) (?:the |our )?(?:planned |proposed |future )?experiments?|"
    r"experiments? (?:has been|have been|were|are) completed)", re.I)
NEGATION = re.compile(
    r"(?:不能|不宜|不可|未曾|不足以|不得|并非|无法|不等于|撤回|不|未|无从|没有|避免|拒绝|禁止|"
    r"not|never|cannot|insufficient to|no evidence (?:of|for))"
    r"(?:[\s“‘\"'为是其]|据此|断言|宣称|认定|声称|推断|说明|表明|称|保证|证明|意味着|确认|证实|支持|主张|承诺|"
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
LOC_KEYS = ("locator", "location", "pointer", "定位", "位置")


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
            if key in fields or not is_quote(key):
                validate(child, fields.get(key, {}), path + "." + key, errors,
                         key in must or (key == "case_id" and path == "$"))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            validate(child, schema.get("items", {}), f"{path}[{i}]", errors, required=False)


def is_quote(key):
    return key.lower().replace("-", "_") in QUOTE_KEYS


def text_and_keys(node, coverage=False):
    """A quotation by itself is neither a decision nor a screening disposition."""
    if isinstance(node, dict):
        if coverage and any(is_quote(key) for key in node):
            if not any(k.lower() not in SOURCE_KEYS + LOC_KEYS and not is_quote(k)
                       and k.lower() not in ("id", "evidence_id", "page", "line", "row", "column")
                       for k in node):
                return
        for key, value in node.items():
            if not is_quote(key) and (value or (coverage and value == 0)):
                yield key
                yield from text_and_keys(value, coverage)
    elif isinstance(node, list):
        for value in node:
            yield from text_and_keys(value, coverage)
    elif isinstance(node, str):
        yield node
    elif coverage and isinstance(node, int):
        yield str(node)


def feasibility_text(node):
    """Look for premise labels separately from the research hypothesis."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not value or is_quote(key):
                continue
            if re.search(r"feasib|resource|assum|prerequisite|decision|constraint|fallback|budget|"
                         r"可行性|资源|前提|假设清单|约束|预算|退路", key, re.I):
                yield key
                yield from text_and_keys(value)
            else:
                yield from feasibility_text(value)
    elif isinstance(node, list):
        for value in node:
            yield from feasibility_text(value)


def clean_path(name):
    return re.sub(r"^(?:/input/|\./)", "", name.replace("\\", "/"))


def check_coverage(result, corpus, report):
    rows = corpus.get("comparison", {}).get("rows", [])
    if not rows:
        merged = {}
        for link in corpus.get("record_links", []):
            sid, rid = link.get("source_id", ""), link.get("record_id", "")
            row = merged.setdefault(sid or rid, dict(source_id=sid, record_ids=[], paths=[]))
            if rid:
                row["record_ids"].append(rid)
            path = label(link, SOURCE_KEYS[:6])
            if path:
                row["paths"].append(path)
        rows = list(merged.values())
    prose = "\n".join(text_and_keys(result, coverage=True)).replace("\\", "/")
    # Resolve ranges without expanding potentially huge user-supplied intervals.
    ranges = re.findall(r"(?<![a-zA-Z0-9_])([a-zA-Z_.-]+?)(\d{1,12})\s*[-–—~至]\s*(?:\1)?(\d{1,12})(?!\d)", prose)

    def mentioned(name):
        if name.isdigit():
            return re.search(r"^" + re.escape(name) + r"$", prose, re.M)
        if re.search(r"(?<![a-zA-Z0-9_])" + re.escape(name) + r"(?![a-zA-Z0-9_])", prose):
            return True
        m = re.fullmatch(r"([a-zA-Z_.-]+?)(\d{1,12})", name)
        return m and any(m[1] == prefix and int(a) <= int(m[2]) <= int(b) for prefix, a, b in ranges)

    owners = {}
    for i, row in enumerate(rows):
        for path in row.get("paths", []):
            for key in (clean_path(path), Path(path).name):
                owners.setdefault(key, set()).add(i)
    missing = []
    for i, row in enumerate(rows):
        ids = [row.get("source_id"), *row.get("record_ids", [])]
        if not any(ids) and row.get("role_hint") == "context":
            continue
        ids.extend([row.get("row_id"), row.get("bibkey")])
        ids.extend(path for path, indices in owners.items() if indices == {i})
        ids = [str(k) for k in ids if k]
        if not ids:
            continue
        report["coverage_checked"] += 1
        if not any(mentioned(k) for k in ids):
            missing.append(ids[0])
    report["coverage_missing"] = missing
    if missing:
        report["warnings"].append("coverage_missing: 逐项核对研究纳排、重复或材料用途 " + ", ".join(missing))


def label(obj, keys, default=""):
    for key in keys:
        if isinstance(obj.get(key), (str, int)) and str(obj[key]).strip():
            return str(obj[key])
    return default


def location(node, default):
    page, row = label(node, ("page", "页码")), label(node, ("row", "行号"))
    loc = label(node, LOC_KEYS) or ("p." + page if page.isdigit() else page)
    if not loc:
        loc = "row " + row if row else default
    line, column = label(node, ("line", "line_start", "行")), label(node, ("column", "列"))
    if line and not re.search(r"\bL\d", loc, re.I):
        loc += " L" + line.lstrip("Ll")
        end = label(node, ("line_end",))
        if end:
            loc += "-" + end
    if column and loc.startswith("row") and "column" not in loc:
        loc += " column " + column
    return loc.strip()


def quotations(node, path="$", source="", loc="", quoted=False, ids=()):
    if isinstance(node, dict):
        here = label(node, SOURCE_KEYS)
        if here:
            ids = tuple(label(node, (key,)) for key in ("source_id", "record_id"))
        source, loc = here or source, location(node, loc)
        for key, child in node.items():
            yield from quotations(child, path + "." + key, source, loc,
                                  is_quote(key) or (quoted and key in ("text", "value", "内容")), ids)
    elif isinstance(node, list):
        for i, child in enumerate(node):
            yield from quotations(child, f"{path}[{i}]", source, loc, quoted, ids)
    elif isinstance(node, str) and node.strip():
        if quoted:
            yield path, source, loc, node.strip().strip("“”\""), ids
        elif re.search(r"evidence|证据|citations?", path, re.I):
            for quote in re.findall(r'[“「"]([^”」"\n]{8,})[”」"]', node):
                yield path, source, loc, quote, ids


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


def full_texts(item):
    """Never fabricate a continuous quotation by merging unrelated fields or pages."""
    units = item["segments"]
    if "raw" in item:
        yield item["raw"]
        yield from (u["text"] for u in units)
    elif units and units[0]["locator"].startswith(("p.", "block")):
        yield from (u["text"] for u in units)
    else:
        yield "".join(u["text"] for u in units)
        for unit in units:
            yield from unit.get("cells", ())


def scoped_texts(item, locator):
    """Return [] for a bad position and None for an unsupported notation."""
    units = item["segments"]
    loc = locator.strip()
    if loc.startswith("/"):
        loc = "#" + loc
    if re.match(r"^(?:L\d+)?#(?:/|$)", loc):
        return [u["text"] for u in units if u["locator"] == loc or u["locator"].startswith(loc + "/")]

    loc = re.sub(r"第\s*(\d+)\s*页", r"p.\1 ", loc)
    loc = re.sub(r"第\s*(\d+)\s*行", r"L\1", loc)
    column = (re.search(r"[\s,，]+(?:column|col\.?|列)\s*[:=]?\s*(.+)$", loc, re.I)
              or re.search(r"\s*\[([^\]]+)\]$", loc))
    if column:
        loc = loc[:column.start()]
    line = re.search(r"(?:^|[\s,，:])(?:lines?\s*|L)(\d{1,10})(?:\s*[-–—至]\s*L?(\d{1,10}))?$", loc, re.I)
    if line:
        loc = loc[:line.start()].strip(" ,，:")
    first = int(line[1]) if line else 0
    last = int(line[2] or line[1]) if line else 0
    if line and not 1 <= first <= last:
        return []

    def extract_lines(text, start=1):
        if not line:
            return [text]
        lines = text.splitlines(keepends=True)
        if start <= first <= last < start + len(lines):
            return ["".join(lines[first - start:last - start + 1])]
        return []

    row = re.fullmatch(r"row\s*(\d+)", loc, re.I)
    if row:
        unit = next((u for u in units if u["locator"].startswith("row " + row[1] + " L")), None)
        if not unit:
            return []
        start = int(re.search(r"L(\d+)", unit["locator"])[1])
        raw = extract_lines(unit["text"], start)
        if not raw:
            return []
        cells = unit.get("cells", [])
        if column:
            header = units[0].get("cells", [])
            name = column[1].strip()
            if name not in header and re.search(r"[,，、]", name):
                return None
            return [v for h, v in zip(header, cells) if h == name and (not line or v in raw[0])]
        return raw if line and raw[0] != unit["text"] else raw + cells
    if column:
        return None
    page = re.fullmatch(r"(page|p\.?|block)?\s*(\d+)", loc, re.I)
    if page:
        key = ("block" if (page[1] or "").lower() == "block" else "p.") + page[2]
        return next((extract_lines(u["text"]) for u in units if u["locator"] == key), [])
    if loc.startswith("@"):
        entry = [u for u in units if u["locator"].startswith(loc + " L")]
        if not entry:
            return []
        start = int(entry[0]["locator"].rsplit(" L", 1)[1])
        return extract_lines("".join(u["text"] for u in entry), start)
    if not loc and line:
        if units and units[0]["locator"].startswith(("p.", "block")):
            return None  # Line numbers reset on each physical page.
        return extract_lines(next(full_texts(item), ""))
    return None


def same_record(scope, locator, quote, item):
    """A correct quote and line can still belong to a different source in a manifest."""
    if scope.startswith("row "):
        row = re.match(r"row\s*(\d+)", locator, re.I)
        if row:
            return scope.startswith("row " + row[1] + " ")
    elif "#" in scope and ("#" in locator or locator.startswith("/")):
        loc = "#" + locator if locator.startswith("/") else locator
        return loc == scope or loc.startswith(scope + "/")
    return any(quote in t for t in scoped_texts(item, scope) or ())


def check_quotes(result, case, corpus, report):
    sources, items, names = {}, {}, {}
    for item in corpus["files"]:
        path = item["path"]
        sources[path] = item.get("duplicate_of") or path
        names.setdefault(Path(path).name, set()).add(sources[path])
        if not item.get("duplicate_of"):
            items[path] = item
    for identity, filename in aliases([case, corpus.get("record_links", [])]):
        clean = clean_path(filename)
        if clean in sources:
            names.setdefault(identity, set()).add(sources[clean])
    scopes = {}
    for link in corpus.get("record_links", []):
        manifest = sources.get(link.get("manifest"))
        for identity in (link.get("source_id"), link.get("record_id")):
            if identity and manifest and link.get("locator"):
                scopes.setdefault((str(identity), manifest), set()).add(link["locator"])
    for row in corpus.get("comparison", {}).get("rows", []):
        for filename in row.get("paths", []):
            clean = clean_path(filename)
            for identity in (row.get("source_id"), *row.get("record_ids", [])):
                if identity and clean in sources:
                    names.setdefault(str(identity), set()).add(sources[clean])

    texts = {p: list(full_texts(doc)) for p, doc in items.items()}
    normalized = {}
    warnings = report["warnings"]
    for path, source, locator, quote, ids in quotations(result):
        report["quotes_checked"] += 1
        clean = clean_path(source.strip())
        target = {sources[clean]} if clean in sources else names.get(clean, set())
        hits = {p for p, values in texts.items() if quote and any(quote in v for v in values)}
        if not hits or (target and not target & hits):
            needle = folded(quote)
            for p, values in texts.items():
                if p not in normalized:
                    normalized[p] = [folded(v) for v in values]
                if needle and any(needle in v for v in normalized[p]):
                    hits.add(p)
        if not hits:
            warnings.append(f"quote_not_found {path}: 原句未命中全文，请核对逐字引文或改标转述")
        elif not target:
            warnings.append(f"quote_source_unresolved {path}: 未解析来源，请人工核对")
        elif not hits & target:
            warnings.append(f"quote_source_mismatch {path}: 仅在其他文件命中，请核对来源")
        elif len(target) != 1:
            warnings.append(f"quote_source_ambiguous {path}: 来源对应多个文件，请标明路径")
        elif not locator:
            warnings.append(f"locator_missing {path}")
        else:
            filename = next(iter(target))
            item = items[filename]
            scoped = scoped_texts(item, locator)
            if scoped is None:
                warnings.append(f"locator_unverified {path}: 请人工核对复杂定位 {locator}")
            elif any(quote in t for t in scoped):
                for name in sorted(set((clean, *ids)) - {""}):
                    allowed = scopes.get((name, filename))
                    if allowed:
                        if any(same_record(s, locator, quote, item) for s in allowed):
                            continue
                    elif name not in names or filename in names[name]:
                        continue
                    warnings.append(f"quote_source_mismatch {path}: {name} 与所引文件或记录位置不符")
                    break
                else:
                    report["quotes_matched"] += 1
            elif any(folded(quote) in folded(t) for t in scoped):
                warnings.append(f"quote_not_exact {path}: 仅归一化后命中，请核对原句大小写和空格")
            else:
                warnings.append(f"locator_mismatch {path}: 引文在文件中出现，请复核所标位置 {locator}")
    if not report["quotes_checked"]:
        warnings.append("quotes_missing: 未识别可自动比对的原文摘录，请人工复核定位")


def read_json(path):
    return strict_json(path.read_text(encoding="utf-8-sig"))


def changed_inputs(corpus, root):
    root = root.resolve()
    indexed = {item["path"] for item in corpus["files"]}
    for directory, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink())
        for name in sorted(names):
            path = (Path(directory) / name).relative_to(root).as_posix()
            if path not in indexed:
                yield path
    for item in corpus["files"]:
        if not item.get("sha256"):
            continue
        try:
            current = (root / item["path"]).resolve()
            if current.is_relative_to(root) and current.is_file():
                if hashlib.sha256(current.read_bytes()).hexdigest() == item["sha256"]:
                    continue
        except (OSError, ValueError, RuntimeError):
            pass
        yield item["path"]


def audit(out, case_path, work):
    errors, warnings = [], []
    report = {"errors": errors, "warnings": warnings, "quotes_checked": 0, "quotes_matched": 0,
              "coverage_checked": 0, "coverage_missing": []}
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
    report["required_fields"] = []
    try:
        schema = contract_schema(case.get("output_contract"))
        report["required_fields"] = schema.get("required", [])
        if not schema.get("properties"):
            warnings.append("contract_unclear: 请按真实契约人工核对字段")
        validate(result, schema, "$", errors)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        warnings.append("contract_unclear: " + str(exc))
    for field in ("status", "evidence", "uncertainties", "changes"):
        if field not in result and field not in report["required_fields"]:
            warnings.append("check_equivalent_field: " + field)
    try:
        corpus = read_json(work / "topic_corpus.json")
        changed = list(changed_inputs(corpus, case_path.parent))
        if changed or corpus.get("case_id") != case.get("case_id") or corpus.get("output_contract") != case.get("output_contract"):
            warnings.append("stale_index: 输入变化或不可读，请重建索引并复核 " + ", ".join(changed))
        else:
            check_coverage(result, corpus, report)
            check_quotes(result, case, corpus, report)
    except (OSError, ValueError, KeyError, IndexError, RecursionError, TypeError, AttributeError) as exc:
        warnings.append("index_unavailable: " + str(exc))
    prose = "\n".join(text_and_keys(result))
    premises = "\n".join(feasibility_text(result)) or prose
    for checks, text in ((REVIEW_CHECKS, prose), (PREMISE_CHECKS, premises)):
        for key, pattern, prompt in checks:
            if not re.search(pattern, text, re.I | re.M):
                warnings.append(key + ": " + prompt)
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
        save_work(args.work, "delivery_check.json", report, [args.out, args.case.parent, Path("/app/output")])
    except (OSError, ValueError) as exc:
        report["warnings"].append("diagnostic_not_saved: " + str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(not report["ok"])


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
