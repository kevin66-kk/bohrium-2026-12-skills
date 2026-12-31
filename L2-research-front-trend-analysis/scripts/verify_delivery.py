"""Read result and sources without rewriting any deliverable. Only explicit defects fail."""

import argparse
import json
import re
import unicodedata
from pathlib import Path


def reject_constant(token):
    raise ValueError("invalid JSON number " + token)


def read_json(path, messages):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    except (OSError, ValueError, RecursionError) as exc:
        messages.append(f"[json] {path.name}: {exc}")
        return {}


TYPES = {"str": "string", "text": "string", "list": "array", "dict": "object",
         "map": "object", "int": "integer", "float": "number", "bool": "boolean"}
PY_TYPES = {str: "string", list: "array", dict: "object", int: "integer",
            float: "number", bool: "boolean", type(None): "null"}
PLACEHOLDER = re.compile(
    r"(?:[.]{3}|…+|(?:<+|\[+|\{+|_+)?\s*(?:todo|tbd|placeholder|fill[_ -]?me|"
    r"待填(?:写|充)?|待补(?:充|全)?|占位符?)\s*(?:>+|\]+|\}+|_+)?|\{\{[^{}]+\}\})", re.I)


def accepts(value, spec):
    """Check only unambiguous type declarations, never infer types from examples."""
    kind = spec.get("type") if isinstance(spec, dict) else spec if isinstance(spec, str) else None
    if isinstance(kind, str):
        kind = re.split(r"\s*(?:\||\bor\b)\s*", kind)
    if not isinstance(kind, list) or not all(isinstance(t, str) for t in kind):
        return True
    allowed = set()
    for name in kind:
        type_name = name.strip().lower()
        if type_name.endswith("[]") or re.fullmatch(r"(?:list|array)[<\[].+[>\]]", type_name):
            type_name = "array"
        allowed.add(TYPES.get(type_name, type_name))
    if not allowed or not allowed.issubset(PY_TYPES.values()):
        return True
    if isinstance(spec, dict) and spec.get("nullable"):
        allowed.add("null")
    actual = PY_TYPES[type(value)]
    return (actual in allowed or (actual == "integer" and "number" in allowed)
            or (actual == "number" and "integer" in allowed and value.is_integer()))


def fields(raw):
    """Return {field: descriptor} for name lists, descriptor lists and maps."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and re.fullmatch(r"[\w.-]+(?:\s*[,，]\s*[\w.-]+)*", raw):
        raw = re.split(r"\s*[,，]\s*", raw)
    result = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                name, _, hint = item.partition(":")
                result[name.strip()] = hint.strip()
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key") or item.get("field_name")
                if isinstance(name, str):
                    result[name] = item
                elif len(item) == 1:
                    result.update(item)
    return result


def declarations(spec):
    if not isinstance(spec, dict):
        if isinstance(spec, str) and not re.search("[,，]", spec):
            return {}, set()
        spec = {"fields": spec}
    props = {}
    required = set()
    explicit = False
    for key in ("required", "required_fields", "required_keys", "required_output_fields"):
        if key in spec and not isinstance(spec[key], bool):
            explicit = True
            desc = fields(spec[key])
            required.update(desc)
            props.update(desc)
    for key in ("fields", "properties", "field_types", "types"):
        props.update(fields(spec.get(key)))
    if not explicit and not props:
        for key in ("result.json", "result_json", "output_schema", "json_schema", "schema"):
            if isinstance(spec.get(key), (dict, list)):
                return declarations(spec[key])
        if not any(k in spec for k in ("type", "$ref", "anyOf", "oneOf", "allOf", "properties")):
            meta = {"description", "instructions", "optional", "optional_fields", "notes",
                    "filename", "path", "format", "version", "example", "schema_version",
                    "required", "fields", "types", "field_types", "additionalProperties", "enum",
                    "minProperties", "maxProperties", "patternProperties", "nullable", "examples"}
            if any(key in spec for key in ("description", "required", "optional")):
                meta.update(("name", "field", "key", "field_name"))
            props.update({k: v for k, v in spec.items() if k not in meta})
    default_required = not explicit and not any(k in spec for k in ("properties", "field_types", "types"))
    for name, hint in props.items():
        if name in required and not hint and name in spec:
            hint = props[name] = spec[name]
        opts = hint if isinstance(hint, dict) else {}
        if opts.get("required") is True or (default_required and opts.get("required") is not False
                                            and not opts.get("optional")):
            required.add(name)
    return props, required


def validate(value, spec, path, errors, required=False):
    if isinstance(value, str) and ((required and not value.strip()) or PLACEHOLDER.fullmatch(value.strip())):
        errors.append(f"[placeholder] {path}")
    if not accepts(value, spec):
        errors.append(f"[type] {path}: got {PY_TYPES[type(value)]}")
    if isinstance(value, dict):
        props, must = declarations(spec if isinstance(spec, dict) or path == "$" else {})
        if path == "$":
            must.add("case_id")
        for key in sorted(must - value.keys()):
            errors.append(f"[missing] {path}.{key}")
        for key, child in value.items():
            validate(child, props.get(key), f"{path}.{key}", errors, key in must)
    elif isinstance(value, list):
        item = spec.get("items") if isinstance(spec, dict) else None
        for i, child in enumerate(value):
            validate(child, item, f"{path}[{i}]", errors)


YEAR = re.compile(r"(?<![\d./])(?:1[5-9]|2\d)\d{2}(?!\d|[./]\d)")
QUOTE = re.compile(r'“([^”\n]+)”|「([^」\n]+)」|"([^"\n]+)"|^>\s+(.+)$', re.M)
QUOTE_KEY = re.compile(r"quote|quotation|verbatim|excerpt|exact_text|原文|引文|短引|摘录", re.I)
PROTOCOL = re.compile(
    r"(?<![a-z])(?:protocol|search|quer(?:y|ies)|prospective|planned|proposal)(?![a-z])|"
    r"\b(?:TS|TI|AB|AK|PY)\s*=|TITLE-ABS-KEY\s*\(|检索|补搜|拟议|计划|前瞻|拟于", re.I)
CONFLICT = re.compile(r"冲突|相悖|相反|矛盾|异质|不一致|分歧|反证|conflict|contradic|disagree|inconsisten|mixed evidence", re.I)
BOUNDARY = re.compile(
    r"(?:给定|所给|所提供|现有|当前|本次|输入|本)(?:的|组|批)?(?:语料|材料|文献|样本|证据|数据|来源)|"
    r"仅限|未查全|不外推|不(?:代表|宣称|保证).{0,8}(?:全球|完备|查全)|"
    r"(?:given|provided|supplied|this|current|available|limited to|restricted to|within) "
    r"(?:the )?(?:corpus|sample|materials?|sources?|records?|documents?|evidence|studies)|not exhaustive", re.I)
OVERCLAIM = re.compile(
    r"(?:全球|全世界|世界|国际|全领域|国内外|全网)[^，。；,;]{0,10}?"
    r"(?:查全|首(?:创|次|个|例)|唯一|完备|从未|无人|(?:没有|尚无|绝无)(?:任何)?研究|空白)|"
    r"(?:查全|穷尽|覆盖|检索了?).{0,6}(?:全球|全世界|所有|全部)(?:相关|的|现有|已发表|该领域)*"
    r"(?:论文|文献|研究|成果)|此前无人研究|100\s*%\s*查全|"
    r"global(?:ly)? (?:first|complete(?:ness)?|exhaustive(?:ness)?|novel(?:ty)?)\b|"
    r"world['’]s first|first[- ]ever|"
    r"(?:all|every) (?:relevant |published |available )?(?:studies|papers|literature) worldwide|"
    r"no (?:prior |previous )?(?:research|studies|work) (?:exists?|anywhere|worldwide)|100\s*%\s*recall", re.I)
NEGATED = re.compile(
    r"并非|不(?:是|可|能|代表|主张|声称|保证|宣称|认定|等于|等同|证明|意味|作|足|宜)|"
    r"未(?:能|做|达|曾|声称|宣称|证明|验证|知|必)|不能|无法|难以|避免|无从|不得|勿|"
    r"\b(?:no|not|never|cannot|without|avoid|neither|doesn['’]t|isn['’]t)\b", re.I)


def compact(text):
    return "".join(unicodedata.normalize("NFKC", str(text)).split())


def prose(markdown):
    """Exclude code examples and literal snippets from prose quote recognition."""
    fence = ""
    for line in markdown.splitlines():
        mark = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            if mark and mark[1].startswith(fence) and not line[mark.end():].strip():
                fence = ""
        elif mark:
            fence = mark[1]
        else:
            yield re.sub(r"`[^`\n]*`", " ", line)


def searchable(name, text):
    """Match decoded field contents as well as the exact serialized file text."""
    suffix = Path(name).suffix.casefold()
    variants = [text]
    if suffix in {".json", ".jsonld", ".jsonl", ".ndjson"} and "\\" in text:
        for literal in re.finditer(r'"(?:[^"\\]|\\.)*"', text):
            if "\\" in literal[0]:
                try:
                    variants.append(json.loads(literal[0]))
                except ValueError:
                    pass
    if suffix in {".csv", ".tsv"} and '""' in text:
        variants.append(text.replace('""', '"'))
    return "\0".join(compact(t) for t in variants)


def source_index(corpus):
    pages, names, years, mentions = {}, {}, set(), set()
    for source in corpus.get("sources", []):
        name = source["path"]
        pages[name] = {str(p.get("page", i)): searchable(name, p["text"])
                       for i, p in enumerate(source["pages"], 1)}
        for p in source["pages"]:
            if "year_mentions" in p:
                mentions.update(map(str, p["year_mentions"]))
            else:
                mentions.update(YEAR.findall(p["text"]))
        for alias in (name, Path(name).name, source.get("id"), source.get("source_id")):
            if alias:
                names.setdefault(str(alias), set()).add(name)
    if corpus.get("case_records"):
        pages["case.json"] = {item["locator"]: searchable("case.json", item["text"])
                              for item in corpus["case_records"]}
        names["case.json"] = {"case.json"}
    for record in corpus.get("records", []):
        for alias in (record.get("id"), record.get("original_id")):
            for file in (record.get("source"), record.get("fulltext")):
                if alias and file in pages:
                    names.setdefault(str(alias), set()).add(file)
        for field in ("year", "years", "fulltext_years"):
            years.update(YEAR.findall(str(record.get(field, ""))))
        for obs in record.get("year_evidence", []):
            years.update(YEAR.findall(str(obs.get("year", ""))))
    years.update(str(k) for k, count in corpus.get("year_counts", {}).items() if count)
    return pages, names, years, mentions


def inspect_evidence(data, markdown, corpus, warnings):
    pages, names, years, mentions = source_index(corpus)
    if not pages:
        warnings.append("[quote] 无可用分页原文，请核对原始材料")
    if not years:
        warnings.append("[year] 缺可核实发表年，需人工复查")
    seen, checked, signals = set(), set(), []

    def check_quote(raw, source, page, path):
        q = compact(raw.strip(' \n“”"「」'))
        if not q or not pages or (source, page, q) in seen:
            return
        seen.add((source, page, q))
        files = names.get(source) if source else set(pages)
        if not files:
            warnings.append(f"[quote] {path}: 未识别来源 {source}")
            files = set(pages)
        if not any(q in text for f in files for p, text in pages[f].items() if not page or p == page):
            warnings.append(f"[quote] {path}: {source} {page} 未逐字命中 {raw[:70]}")

    def visit(node, path, key="", source="", page="", planned=False):
        planned = planned or bool(PROTOCOL.search(key))
        if key and node and not planned and not (isinstance(node, str) and
                node.strip().casefold() in ("", "none", "n/a", "na", "null", "无", "暂无")):
            signals.append(key)
        if isinstance(node, dict):
            loc = next((node[k] for k in ("fulltext", "source_file", "file", "filename", "path",
                                         "source", "source_id", "record_id", "文件", "来源")
                        if isinstance(node.get(k), str)), "")
            if loc:
                source = re.sub("^/input/", "", loc.replace("\\", "/"))
            for name in ("page", "page_number", "页码", "页"):
                if name in node:
                    match = re.fullmatch(r"(?:p\.?\s*|第)?(\d+)(?:页)?", str(node[name]), re.I)
                    page = match[1] if match else ""
                    break
            for name, value in node.items():
                visit(value, f"{path}.{name}", name, source, page, planned)
        elif isinstance(node, list):
            for i, child in enumerate(node):
                visit(child, f"{path}[{i}]", key, source, page, planned)
        elif isinstance(node, (str, int, float)):
            text = str(node)
            if QUOTE_KEY.search(key):
                check_quote(text, source, page, path)
            if not planned and (re.search(r"year|年份|发表年", key, re.I) or key in ("date", "日期")):
                checked.update(YEAR.findall(text))
            if not isinstance(node, str) or QUOTE_KEY.search(key):
                return
            if text.strip() and not planned:
                signals.append(text)
            for line in text.splitlines():
                for match in QUOTE.finditer(line):
                    prefix = re.split("[。！？；;]", line[:match.start()])[-1]
                    if not planned and not PROTOCOL.search(prefix):
                        check_quote(next(s for s in match.groups() if s), source, page, path)
                for clause in re.split(r"[。！？；\n;]|(?<!\d)\.(?=\s)", line):
                    for claim in OVERCLAIM.finditer(clause):
                        before = re.split("[，,]", clause[:claim.start()])[-1][-55:]
                        after = clause[claim.end():claim.end() + 30]
                        if not NEGATED.search(before) and not re.match(
                                r"\s*(?:尚?未|不可|无法|尚待|不明|不成立|(?:is |are )?not\b)", after, re.I):
                            warnings.append(f"[overclaim] {path}: {claim[0]}")
                    if not planned and not PROTOCOL.search(clause) and not re.search(
                            r"id$|source|file|path|doi|url", key, re.I):
                        checked.update(YEAR.findall(QUOTE.sub("", clause)))

    visit(data, "$")
    visit("\n".join(prose(markdown)), "trend_analysis.md")
    if not seen and pages:
        warnings.append("[quote] 未识别可逐字核对的引文，检查证据定位")
    missing = checked - years
    if pages and missing - mentions:
        warnings.append("[year] 年份未见于已索引语料，核对引文与时间窗口 " + ", ".join(sorted(missing - mentions)))
    if missing & mentions:
        warnings.append("[year] 原文提及但未标明为发表年，请核实 " + ", ".join(sorted(missing & mentions)))
    if not any(CONFLICT.search(t) for t in signals):
        warnings.append("[conflict] 补充冲突证据或未发现可比冲突的理由")
    if not any(BOUNDARY.search(t) for t in signals):
        warnings.append("[boundary] 声明仅限所给语料，区分已执行与拟议检索")
    return {"quotes_checked": len(seen), "years_checked": sorted(checked)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("out", "case", "work"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    errors, warnings = [], []
    result = read_json(args.out / "result.json", errors)
    case = read_json(args.case, warnings)
    corpus = read_json(args.work / "trend_corpus.json", warnings)
    if not isinstance(case, dict):
        case = {}
    if not isinstance(result, dict):
        errors.append("[type] result.json must be an object with case_id")
        result = {}
    if not errors:
        if "case_id" in result and (result["case_id"] is None or isinstance(result["case_id"], (dict, list, bool))):
            errors.append("[type] case_id")
        elif "case_id" in case and result.get("case_id") != case["case_id"]:
            warnings.append("[case_id] 与输入不符")
        validate(result, case.get("output_contract"), "$", errors)
        for key in ("status", "evidence", "uncertainties", "changes"):
            if key not in result:
                warnings.append(f"[metadata] 未见 {key}，核对契约")
    try:
        markdown = (args.out / "trend_analysis.md").read_text(encoding="utf-8-sig")
        if not markdown.strip():
            warnings.append("[markdown] trend_analysis.md 为空")
    except (OSError, UnicodeError) as exc:
        markdown = ""
        warnings.append(f"[markdown] {exc}")
    report = {"ok": not errors, "errors": errors, "warnings": warnings}
    try:
        report.update(inspect_evidence(result, markdown, corpus, warnings))
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError) as exc:
        warnings.append(f"[corpus] 请人工复核证据 {exc}")
    report["warnings"] = list(dict.fromkeys(warnings))
    target = args.work / "delivery_check.json"
    try:
        if args.out.resolve() in target.resolve().parents or target.is_symlink() or (
                target.exists() and target.stat().st_nlink > 1):
            raise OSError("report path must be a separate work file outside output")
        args.work.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        report["warnings"].append(f"[report] {exc}")
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
