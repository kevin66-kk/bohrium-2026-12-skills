"""Offline review diagnostics. The only output is WORK/delivery_check.json."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path


def first(obj, names, default=None):
    return next((obj[k] for k in names if k in obj), default)


REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields",
            "required_top_level_keys", "required_result_fields", "required_json_fields",
            "required_output_fields", "required_result_json_fields", "must_include", "required_sections")
FIELDS = ("properties", "fields", "output_fields", "result_fields", "result_json_fields")
META = {"$schema", "$id", "$defs", "description", "instructions", "notes", "example",
        "examples", "additionalProperties", "optional", "optional_fields", "definitions",
        "format", "filename", "file", "path", "schema_version", "field_types", "types",
        "required_artifacts", "required_files", "output_files", "artifacts", "result_path"}


def descriptors(raw):
    """Convert a name list, field descriptors or name-to-spec map into a dict."""
    if isinstance(raw, dict):
        return raw.copy()
    if isinstance(raw, str):
        raw = re.split(r"[,，]\s*", raw)
    result = {}
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str):
                name = entry.strip()
                if re.fullmatch(r"[\w.\-]+", name):
                    result[name] = {}
            elif isinstance(entry, dict):
                name = first(entry, ("name", "field", "key", "field_name"))
                if isinstance(name, str):
                    result[name] = entry
                elif len(entry) == 1:
                    result.update(entry)
    return result


def field_specs(contract, root=False):
    """Return declarations and required names. Plain field maps default to required."""
    if not isinstance(contract, dict):
        contract = {"fields": contract} if root else {}
    explicit = first(contract, REQUIRED)
    raw = first(contract, FIELDS)
    if raw is None and root:
        wrapper = first(contract, ("schema", "json_schema", "result.json", "result_json", "result_schema"))
        if isinstance(wrapper, (list, dict)) and explicit is None:
            return field_specs(wrapper, root=True)
        raw = {} if contract.get("type") == "object" or "$schema" in contract else {
            k: v for k, v in contract.items() if k not in META and k not in REQUIRED}
    specs = descriptors(raw)
    types = first(contract, ("field_types", "types"))
    if isinstance(types, dict):
        for key, kind in types.items():
            if not specs.get(key):
                specs[key] = kind
    if isinstance(explicit, (list, dict, str)):
        required = descriptors(explicit)
        for key, value in required.items():
            specs.setdefault(key, value)
    else:
        required = {key: v for key, v in specs.items()
                    if (v.get("required") if isinstance(v, dict) else None) is not False
                    and "properties" not in contract}
    for key, v in specs.items():
        if isinstance(v, dict) and v.get("required") is True:
            required[key] = v
    return specs, list(required)


def contract_fields(contract):
    """Shared with index_corpus. Descriptive prose is not a field list."""
    return field_specs(contract, root=True)[1]


TYPES = {"string": str, "object": dict, "array": list, "integer": int,
         "number": (int, float), "boolean": bool, "null": type(None)}
ALIASES = {"list": "array", "dict": "object", "map": "object", "int": "integer",
           "float": "number", "bool": "boolean", "str": "string", "text": "string",
           "字符串": "string", "数组": "array", "对象": "object", "整数": "integer"}
PLACEHOLDER = re.compile(
    r"(?i)(?:tbd|todo|fixme|placeholder|待填(?:写|充)?|待补(?:充)?|占位(?:符)?|"
    r"your[_ -]\w+|x{3,}|\.{3}|…+|<[^<>\n]+>|\{\{[^{}]+\}\})")


def validate(value, spec, loc, errors, warnings, *, required=True, root=False):
    schema = spec if isinstance(spec, dict) else {}
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        warnings.append(f"CONTRACT {loc}: value outside declared enum")
    declared = schema.get("type", spec if isinstance(spec, str) and not root else None)
    kinds = declared if isinstance(declared, list) else [declared]
    kinds = [ALIASES.get(str(k).lower(), str(k).lower()) for k in kinds if k]
    if value is None:
        choices = first(schema, ("anyOf", "oneOf"), [])
        if ("null" in kinds or schema.get("nullable") is True or
                any(isinstance(c, dict) and c.get("type") == "null" for c in (choices or []))):
            return
        if required or any(k in TYPES for k in kinds):
            errors.append(f"{loc}: null for required or typed field")
        return
    if kinds and all(k in TYPES for k in kinds):
        if not any(isinstance(value, TYPES[k]) and not
                   (isinstance(value, bool) and k in ("number", "integer")) for k in kinds):
            errors.append(f"{loc}: expected {declared}, got {type(value).__name__}")
            return
    if isinstance(value, str) and required:
        if not value.strip() or PLACEHOLDER.fullmatch(value.strip()):
            errors.append(f"{loc}: empty or placeholder")
    elif isinstance(value, dict):
        if required and not value and not root:
            warnings.append(f"CONTRACT {loc}: empty object, check substantive coverage")
        specs, names = field_specs(spec, root)
        if schema.get("additionalProperties") is False and "patternProperties" not in schema:
            for key in sorted(value.keys() - specs.keys()):
                warnings.append(f"CONTRACT {loc}: undeclared property {key}")
        for key in names:
            if key not in value:
                errors.append(f"{loc}.{key}: missing required field")
        for key, subspec in specs.items():
            if key in value:
                validate(value[key], subspec, f"{loc}.{key}", errors, warnings, required=key in names)
    elif isinstance(value, list):
        item_spec = schema.get("items", {})
        for i, item in enumerate(value):
            validate(item, item_spec, f"{loc}[{i}]", errors, warnings, required=required)


RID = ("record_id", "record", "study_id", "recordId", "记录编号", "记录ID", "id")
SOURCE = ("source", "source_path", "source_file", "file", "path", "来源", "文件")
PAGE = ("page", "page_number", "页码")
QUOTES = ("quote", "exact_quote", "excerpt", "verbatim", "source_quote", "direct_quote",
          "verbatim_quote", "quotation", "exact_text", "snippet", "原文", "原文摘录", "引文", "逐字引文")
SCREENING = ("screening", "screenings", "screening_records", "screening_log",
             "screening_table", "screening_decisions", "screening_ledger", "筛选记录", "筛选")
TA = ("title_abstract", "title_abstract_decision", "ta_decision", "ta", "题录级", "题录")
FT = ("full_text", "full_text_decision", "fulltext_decision", "fulltext", "ft", "全文级", "全文")


def path_key(path):
    return re.sub(r"^(?:/input/|\./)", "", str(path).replace("\\", "/").strip())


def normalize(text):
    # Match physical wraps and compatibility ligatures, keeping case and punctuation.
    return "".join(unicodedata.normalize("NFKC", str(text)).split())


def fragment_match(needle, text, path, base, locator):
    """Limit structured matches to the bound row and, if supplied, JSON pointer."""
    if not path.lower().endswith((".json", ".jsonl", ".ndjson")):
        return needle in normalize(text)
    try:
        obj = json.loads(text)
        if locator.startswith("/"):
            base = "" if base == "$" else base
            if locator != base and not locator.startswith(base + "/"):
                return False
            for part in locator[len(base):].split("/")[1:]:
                key = part.replace("~1", "/").replace("~0", "~")
                obj = obj[int(key)] if isinstance(obj, list) and key.isdigit() else obj[key]
        nodes = [obj]
        while nodes:
            v = nodes.pop()
            if isinstance(v, dict):
                nodes.extend(v.values())
            elif isinstance(v, list):
                nodes.extend(v)
            elif needle in normalize(v):
                return True
    except (ValueError, RecursionError, TypeError, KeyError, IndexError):
        return False
    return False


PAGE_RANGE = r"(\d+)(?:\s*[-–—至]\s*(\d+))?"
PAGE_LABEL = r"(?:\bp{1,2}(?:age)?\.?\s*|第\s*)"


def page_span(page, locator, suffix):
    """Reject ambiguous, conflicting and reversed page references."""
    spans = set()
    if page is not None:
        raw = "-".join(map(str, page)) if isinstance(page, list) else str(page)
        match = re.fullmatch(f"(?:{PAGE_LABEL})?{PAGE_RANGE}页?", raw.strip(), re.I)
        if not match:
            return False
        spans.add((int(match[1]), int(match[2] or match[1])))
    for pattern, s in ((r"\bp{1,2}(?:age)?\.?\s*" + PAGE_RANGE, locator),
                       (r"第\s*" + PAGE_RANGE + r"\s*页", locator),
                       ("^page=" + PAGE_RANGE, suffix)):
        for m in re.finditer(pattern, s, re.I):
            spans.add((int(m[1]), int(m[2] or m[1])))
    if not spans:
        return None
    start, end = next(iter(spans))
    return (start, end) if len(spans) == 1 and 1 <= start <= end else False


class Corpus:
    def __init__(self, index):
        self.records = {str(r["id"]): r for r in index.get("records", [])
                        if isinstance(r, dict) and "id" in r}
        self.expected = set(self.records) if "records" in index else None
        self.pages = {}
        self.members = defaultdict(set)
        self.by_name = defaultdict(list)
        for rid, row in self.records.items():
            self.members[path_key(row.get("source", ""))].add(rid)
        for src in index.get("sources", []):
            if not isinstance(src, dict) or "path" not in src:
                continue
            path = path_key(src["path"])
            self.by_name[path.split("/")[-1]].append(path)
            self.pages[path] = {str(p.get("page", i)): normalize(p.get("text", ""))
                                for i, p in enumerate(src.get("pages", []), 1) if isinstance(p, dict)}

    def quote_issue(self, quote, rid, source, page, locator=""):
        row = self.records.get(rid, {})
        path = path_key(source) if source else ""
        path, _, suffix = path.partition("#")
        if path and path not in self.pages and len(self.by_name[path]) == 1:
            path = self.by_name[path][0]
        linked = [path_key(row[k]) for k in ("source", "catalogue_path", "fulltext_path") if row.get(k)]
        if rid and self.records and not row:
            return f"unknown record {rid}"
        if path and path not in self.pages:
            return f"unresolved source {path}"
        if path and linked and path not in linked:
            return f"{path} is not linked to {rid} in index"
        if not rid and self.records:
            return "missing record_id for attribution"
        if not path and not linked:
            return "missing source for attribution"
        span = page_span(page, locator, suffix)
        if span is False:
            return f"invalid or conflicting page references: {page}, {locator}, {suffix}"
        needle = normalize(quote)
        for key in [path] if path else linked:
            pages = self.pages.get(key, {})
            if span and (str(span[0]) not in pages or str(span[1]) not in pages):
                continue
            # A catalogue and embedded full texts can share a physical file.
            fragments = []
            for prefix in ("fulltext", "catalogue"):
                if key == path_key(row.get(prefix + "_path", "")) and row.get(prefix + "_text"):
                    fragments.append((row[prefix + "_text"], row.get(prefix + "_locator", "")))
            structured = key.lower().endswith((".json", ".jsonl", ".ndjson", ".csv", ".tsv", ".bib", ".bibtex"))
            if rid in self.members[key] and (structured or len(self.members[key]) > 1 or fragments):
                fragments.append((row.get("text", ""), row.get("locator", "")))
            if fragments:
                if any(fragment_match(needle, text, key, base, locator) for text, base in fragments):
                    return ""
                continue
            if structured and self.members[key]:
                continue  # Unresolved row in an attached table. Never search all the other records.
            if not span:
                if any(needle in text for text in pages.values()):
                    return "specify physical page for a multi-page source" if len(pages) > 1 else ""
                continue
            start, end = span
            if end - start >= len(pages):
                continue
            selected = [pages.get(str(i)) for i in range(start, end + 1)]
            if all(selected) and needle in "".join(selected):
                return ""
        return f"no verbatim match in {path or rid}" + (f" pages {span}" if span else "")


COUNTS = {
    "total": ("total", "identified", "records_identified", "total_records", "总记录"),
    "duplicates": ("duplicates", "duplicates_removed", "duplicate_records", "去重数", "重复"),
    "screened": ("screened", "records_screened", "title_screened", "题录筛选"),
    "title_excluded": ("title_excluded", "title_abstract_excluded", "ta_excluded",
                       "records_excluded", "题录排除"),
    "full_assessed": ("full_assessed", "full_text_assessed", "fulltext_assessed",
                      "reports_assessed", "全文评估"),
    "included": ("included", "included_records", "studies_included", "纳入"),
    "full_excluded": ("full_excluded", "full_text_excluded", "fulltext_excluded", "全文排除"),
    "unavailable": ("unavailable", "full_text_unavailable", "fulltext_unavailable",
                    "reports_not_retrieved", "全文不可得"),
    "pending": ("pending", "full_pending", "full_text_pending", "全文待定"),
}


def decision(value):
    if isinstance(value, dict):
        value = first(value, ("decision", "result", "status", "判定", "结论"))
    return str(value).strip().lower()


EQUATIONS = (
    ("total", ("duplicates", "screened")),
    ("screened", ("title_excluded", "full_assessed")),
    ("full_assessed", ("included", "full_excluded", "unavailable", "pending")),
)
STAGES = ("title_excluded", "full_excluded")
NA = {"na", "n/a", "none", "", "未进入", "不适用", "未送审"}
EXCLUDE = {"exclude", "excluded", "排除"}
INCLUDE = {"include", "included", "纳入"}
SEND = INCLUDE | {"pass", "retain", "pending", "unclear", "通过", "待定", "送全文", "保留"}
PRIMARY = ("primary_clause", "exclusion_clause", "exclusion_code", "主因条款", "排除条款")
CLAUSES = ("reason_code", "clause_id", "clause", "criterion_id", "rule_id", "primary_reason",
           "条款", "reason", "理由")
ROW_KEYS = ("rows", "records", "decisions", "log")


def screening_tables(obj, standalone=False):
    """Find screening rows and reported flows, distinguishing [] from an absent ledger."""
    tables, flows = [], []

    def scan(node):
        if isinstance(node, list):
            for item in node:
                scan(item)
        elif isinstance(node, dict):
            if sum(natural_number(first(node, a)) is not None for a in COUNTS.values()) >= 3:
                flows.append(node)
            for key, value in node.items():
                if key in SCREENING:
                    table = first(value, ROW_KEYS) if isinstance(value, dict) else value
                    if isinstance(table, list):
                        tables.append(table)
                    if isinstance(value, dict):
                        scan({k: v for k, v in value.items() if k not in ROW_KEYS})
                elif key in ("prisma", "prisma_flow", "PRISMA") and isinstance(value, dict):
                    flows.append({**value, **value["counts"]} if isinstance(value.get("counts"), dict) else value)
                else:
                    scan(value)

    if standalone and isinstance(obj, list):
        return obj, []
    scan(obj)
    if not tables and standalone and isinstance(obj, dict):
        table = first(obj, ROW_KEYS)
        if isinstance(table, list):
            tables.append(table)
    return ([row for table in tables for row in table] if tables else None), flows


def record_id(row):
    rid = first(row, RID)
    return str(rid).strip() if isinstance(rid, (str, int)) and not isinstance(rid, bool) else ""


def duplicate(row):
    return row.get("duplicate_of") not in (None, "") or row.get("is_duplicate") is True


def primary_code(row, stage):
    """Use one explicit primary E-code. A leading code in R1 reasons is also accepted."""
    current = first(row, TA if stage == "title_excluded" else FT)
    nested = current if isinstance(current, dict) else {}
    explicit = {str(v[k]).strip().upper() for v in (row, nested)
                for k in PRIMARY if v.get(k) is not None}
    if explicit:
        code = next(iter(explicit))
        return code if len(explicit) == 1 and re.fullmatch(r"E[1-9]\d*", code) else None
    text = str(first(nested, CLAUSES, first(row, CLAUSES, ""))).strip()
    codes = re.findall(r"(?i)(?<![A-Za-z0-9])E[1-9]\d*(?![A-Za-z0-9])", text)
    return codes[0].upper() if len(codes) == 1 else None


def coverage(ids, expected, warnings):
    if expected is not None:
        missing = sorted(expected - ids.keys())
        unknown = sorted(ids.keys() - expected)
        if missing:
            warnings.append("COVERAGE missing from screening: " + ", ".join(missing))
        if unknown:
            warnings.append("COVERAGE not in index: " + ", ".join(unknown))
    repeated = sorted(rid for rid in ids if ids[rid] > 1)
    if repeated:
        warnings.append("COVERAGE multiple screening rows: " + ", ".join(repeated))


def recount(rows, expected=None):
    """Shared PRISMA ledger arithmetic. Never impute missing decisions or delete rows."""
    warnings = []
    counts = dict.fromkeys(COUNTS, 0)
    counts["total"] = len(rows)
    groups = {stage: Counter() for stage in STAGES}
    valid = [row for row in rows if isinstance(row, dict)]
    ids = Counter(record_id(r) for r in valid if record_id(r))
    retained = {record_id(r) for r in valid if not duplicate(r) and record_id(r)}
    coverage(ids, expected, warnings)
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            warnings.append(f"PRISMA row {i}: expected an object")
            continue
        rid = record_id(row)
        if not rid:
            rid = f"row {i}"
            warnings.append(f"COVERAGE {rid}: missing record_id")
        title, full = first(row, TA), first(row, FT)
        ta, ft = decision(title), decision(full)
        for part, excluded in ((title, ta in EXCLUDE), (full, ft in EXCLUDE),
                               (row, ta in EXCLUDE or ft in EXCLUDE)):
            if (not excluded and isinstance(part, dict) and
                    re.match(r"(?i)^\s*E[1-9]\d*", str(first(part, PRIMARY, "")))):
                warnings.append(f"PRISMA {rid}: exclusion clause on non-exclusion")
        if duplicate(row):
            counts["duplicates"] += 1
            target = str(row.get("duplicate_of", "")).strip()
            if target == rid or target not in retained or ids[target] != 1:
                warnings.append(f"COVERAGE {rid}: invalid duplicate target {target}")
            if ta not in NA or ft not in NA:
                warnings.append(f"PRISMA {rid}: duplicate with screening decisions")
            continue
        counts["screened"] += 1
        if ta in EXCLUDE:
            stage = "title_excluded"
            if ft not in NA:
                warnings.append(f"PRISMA {rid}: title exclusion and full-text decision")
        elif ta in SEND:
            counts["full_assessed"] += 1
            if ft in INCLUDE:
                stage = "included"
            elif ft in EXCLUDE:
                stage = "full_excluded"
            elif ft in ("unavailable", "not_retrieved", "不可得", "全文不可得"):
                stage = "unavailable"
            elif ft in ("pending", "undecided", "待定", "待裁决"):
                stage = "pending"
            else:
                warnings.append(f"PRISMA {rid}: missing or unknown full_text decision")
                continue
        else:
            warnings.append(f"PRISMA {rid}: missing or unknown title_abstract decision")
            continue
        counts[stage] += 1
        if stage in STAGES:
            code = primary_code(row, stage)
            if code:
                groups[stage][code] += 1
            else:
                warnings.append(f"PRISMA {rid}: {stage} needs one primary_clause (E-number)")
    deltas = [counts[left] - sum(counts[k] for k in right) for left, right in EQUATIONS]
    for delta, (left, right) in zip(deltas, EQUATIONS):
        if delta:
            warnings.append(f"PRISMA rows: {left} != {' + '.join(right)} (delta {delta})")
    for stage, group in groups.items():
        if sum(group.values()) != counts[stage]:
            warnings.append(f"PRISMA rows: {stage} exclusions do not cover all decisions")
    return {"counts": counts, "exclusions": groups, "deltas": deltas,
            "ok": not warnings, "warnings": warnings}


def natural_number(value):
    return int(value) if re.fullmatch(r"[0-9]{1,15}", str(value)) else None


def audit_counts(obj, actual, warnings):
    counts = {}
    for name, aliases in COUNTS.items():
        value = natural_number(first(obj, aliases, 0 if name == "pending" else None))
        if value is None:
            warnings.append(f"PRISMA missing or invalid count: {name}")
            continue
        counts[name] = value
        if actual is not None and value != actual["counts"][name]:
            warnings.append(f"PRISMA {name}={value}, screening rows give {actual['counts'][name]}")
    for left, right in EQUATIONS:
        if left in counts and all(k in counts for k in right):
            if counts[left] != sum(counts[k] for k in right):
                warnings.append(f"PRISMA {left} != {' + '.join(right)}")
    groups = first(obj, ("exclusions", "exclusions_by_clause", "exclusion_reasons", "排除分组"), {})
    for stage in STAGES:
        declared = groups.get(stage) if isinstance(groups, dict) else None
        expected = actual["exclusions"][stage] if actual is not None else None
        if declared is None and not counts.get(stage) and not expected:
            continue
        if not isinstance(declared, dict) or any(
                not re.fullmatch(r"E[1-9]\d*", k) or natural_number(v) is None for k, v in declared.items()):
            warnings.append(f"PRISMA missing or invalid exclusions.{stage} by primary clause")
            continue
        by_code = {k: int(v) for k, v in declared.items() if int(v)}
        if sum(by_code.values()) != counts.get(stage):
            warnings.append(f"PRISMA exclusions.{stage}: clause sum differs from count")
        if expected is not None and by_code != dict(expected):
            warnings.append(f"PRISMA exclusions.{stage}: screening rows give {dict(expected)}")


CLAIM = re.compile(
    r"(?:全球|全网|世界)(?:范围内)?(?:文献)?(?:已|均已)?(?:查全|首创|首次|首个|第一|唯一|穷尽|无遗漏|新颖性)|"
    r"(?:查全|穷尽|覆盖|检索了全部)(?:了)?(?:全球|全网|世界)(?:所有|全部)?(?:相关)?文献|"
    r"(?:已(?:经)?(?:完成|开展|验证|实施)了?|完成了)(?:未来|拟议|拟开展|拟定|所提|计划中?)的?(?:全部)?实验|"
    r"(?:未来|拟议|拟开展|拟定|所提|计划中?)的?实验(?:均|都)?已(?:经)?(?:全部)?(?:完成|验证|实施)|"
    r"\b(?:global(?:ly)? (?:complet(?:e|eness)|exhaustive|novel(?:ty)?|first)|first (?:ever|worldwide)|"
    r"world['’]s first|all (?:relevant )?(?:papers|studies|literature) worldwide|"
    r"(?:completed|conducted|performed) (?:the |all |our )*(?:future|planned|proposed) experiments?|"
    r"(?:future|planned|proposed) experiments? (?:were |are |have been |has been )+completed)\b", re.I)
NEGATED = re.compile(
    r"未|不|无从|无法|难以|并非|禁止|避免|不能|勿|"
    r"\b(?:not|no|cannot|never|without|avoid|neither|nor|unable|lack|isn't|don't|didn't)\b", re.I)


def overclaim(text, loc, warnings):
    for clause in re.split(r"[\n。！？；，,;.!?]", text):
        for m in CLAIM.finditer(clause):
            before, after = clause[max(0, m.start()-60):m.start()], clause[m.end():m.end()+40]
            if NEGATED.search(before) or re.match(
                    r"\s*(?:尚未|未|不|无法|难以|无从|并非|(?:is |was |can |are )?(?:not|unknown|unverified)\b)", after, re.I):
                continue
            warnings.append(f"OVERCLAIM {loc}: {m.group()} (review scope and execution status)")


GRADE = ("quality", "quality_grade", "quality_rating", "overall_quality", "overall_grade",
         "grade", "risk_of_bias", "总体质量", "质量等级", "质量")
DOMAINS = ("domains", "dimensions", "quality_domains", "bias_domains", "domain_judgments",
           "维度", "偏倚维度", "逐域判断")
WEIGHT = ("weight", "synthesis_weight", "synthesis_impact", "impact_on_synthesis",
          "weight_rationale", "implication", "contribution", "权重", "权重说明", "对综合的影响")
APPRAISALS = ("quality_assessment", "quality_assessments", "appraisal", "质量评价", "quality")


def substantive(value):
    if isinstance(value, str):
        return bool(value.strip() and not PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, list):
        return any(map(substantive, value))
    if isinstance(value, dict):
        return any(map(substantive, value.values()))
    return False


def quality_fields(row, flags):
    grade = first(row, GRADE)
    if isinstance(grade, str) and substantive(grade):
        flags.add("quality")
    domains = first(row, DOMAINS, row if "Q1" in row else None)
    if isinstance(domains, dict) and any(f"Q{i}" in domains for i in range(1, 6)):
        if all(substantive(domains.get(f"Q{i}")) for i in range(1, 6)):
            flags.add("domains")
    elif substantive(domains):
        flags.add("domains")
    impact = first(row, WEIGHT)
    if substantive(impact) and not re.fullmatch(
            r"(?i)\s*(?:[低中高](?:质量|权重)?|不明|(?:low|medium|high|moderate)(?: quality| weight)?|[\d.%]+)\s*",
            str(impact)):
        flags.add("weight")


def audit_content(result, corpus, warnings):
    rows, flows = screening_tables(result)
    actual = None
    if rows is None:
        warnings.append("COVERAGE no machine-readable screening table found")
        coverage(Counter(), corpus.expected, warnings)
    else:
        actual = recount(rows, corpus.expected)
        warnings.extend(actual["warnings"])
    for flow in flows:
        audit_counts(flow, actual, warnings)
    if not flows:
        warnings.append("PRISMA no machine-readable counts found in result")

    included = {record_id(r) for r in rows or [] if isinstance(r, dict) and not duplicate(r)
                and decision(first(r, FT)) in INCLUDE and record_id(r)}
    assessed = defaultdict(set)
    quoted = set()

    def visit(value, loc, rid="", source="", page=None, locator="", appraisal=False, screening=False):
        if isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, f"{loc}[{i}]", rid, source, page, locator, appraisal, screening)
        elif isinstance(value, str):
            overclaim(value, loc, warnings)
        elif isinstance(value, dict):
            # A generic id may be a claim or evidence label rather than a record.
            local_id = str(value.get("id", ""))
            rid = str(first(value, RID[:-1], local_id if local_id in corpus.records or
                            local_id in included else rid)).strip()
            source = first(value, SOURCE, source)
            page = first(value, PAGE, page)
            locator = str(value.get("locator", locator))
            if rid in included:
                quality_fields(value, assessed[rid])
                if appraisal and substantive(first(value, ("overall", "rating", "等级", "总体"))):
                    assessed[rid].add("quality")
            for key, item in value.items():
                field = f"{loc}.{key}"
                if key in QUOTES and isinstance(item, str):
                    if rid in included and not screening and item.strip():
                        quoted.add(rid)
                        if not source or (page is None and not locator):
                            warnings.append(f"QUOTE {field} ({rid}): check source and locator")
                    if not item.strip():
                        warnings.append(f"QUOTE {field} ({rid}): empty quote")
                    elif corpus.pages:
                        issue = corpus.quote_issue(item, rid, source, page, locator)
                        if issue:
                            warnings.append(f"QUOTE {field} ({rid}): {issue}")
                    continue
                child_id = key if appraisal and key in included else rid
                visit(item, field, child_id, source, page, locator, key in APPRAISALS or child_id != rid,
                      screening or key in SCREENING)

    visit(result, "$")
    for rid in sorted(included):
        if rid not in quoted:
            warnings.append(f"QUOTE {rid}: no structured evidence quote found outside screening")
        missing = sorted({"quality", "domains", "weight"} - assessed[rid])
        if missing:
            warnings.append(f"QUALITY {rid}: check missing assessment or synthesis rationale: {', '.join(missing)}")


def invalid_constant(token):
    raise ValueError(f"non-JSON value {token}")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_constant)


def auxiliary(path, warnings):
    try:
        data = read_json(path)
        if isinstance(data, dict):
            return data
        warnings.append(f"{path.name} is not an object")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"Cannot check {path.name}: {exc}")
    return {}


def check(args, errors, warnings):
    try:
        result = read_json(args.out / "result.json")
    except (FileNotFoundError, IsADirectoryError, ValueError, RecursionError) as exc:
        errors.append(f"Missing or invalid result.json: {exc}")
        return
    if not isinstance(result, dict):
        errors.append("result.json must be an object with case_id")
        return
    case = auxiliary(args.case, warnings)
    contract = case.get("output_contract", {})
    cid = result.get("case_id")
    if not isinstance(cid, (str, int)) or isinstance(cid, bool) or not str(cid).strip():
        errors.append("Missing or invalid case_id")
    elif PLACEHOLDER.fullmatch(str(cid).strip()):
        errors.append("Placeholder case_id")
    elif "case_id" in case and cid != case["case_id"]:
        warnings.append("case_id differs from input")
    validate(result, contract, "$", errors, warnings, root=True)
    if str(result.get("status", "")).strip().lower() in ("draft", "in_progress", "草稿", "进行中"):
        warnings.append("CONTRACT draft status: check unfinished answers before delivery")
    required = contract_fields(contract)
    for field in ("status", "evidence", "uncertainties", "changes"):
        if field not in result and field not in required:
            warnings.append(f"Check contract mapping for {field}")
    index = auxiliary(args.work / "corpus_index.json", warnings)
    corpus = Corpus(index)
    if index.get("case_id") is not None and index["case_id"] != cid:
        warnings.append("case_id differs from index")
    if not corpus.pages:
        warnings.append("QUOTE no indexed pages for verification")
    audit_content(result, corpus, warnings)
    try:
        report = (args.out / "systematic_review.md").read_text(encoding="utf-8-sig")
        if not report.strip():
            warnings.append("Empty systematic_review.md")
        overclaim(report, "systematic_review.md", warnings)
    except (OSError, UnicodeError) as exc:
        warnings.append(f"Cannot read systematic_review.md: {exc}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    errors, warnings = [], []
    try:
        check(args, errors, warnings)
    except (OSError, ValueError, TypeError, RecursionError, KeyError) as exc:
        warnings.append(f"Verification incomplete: {exc}")
    report = {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    try:
        path = args.work / "delivery_check.json"
        if any(path.resolve().is_relative_to(root.resolve()) for root in (args.out, Path("/app/output"))):
            raise OSError("work diagnostics must be outside the delivery directory")
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise OSError("refusing to overwrite linked report")
        args.work.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError, RuntimeError) as exc:
        print(f"Cannot write diagnostics: {ascii(str(exc))}")
        return 1 if errors else 2
    print(f"{len(report['errors'])} errors, {len(report['warnings'])} warnings. See delivery_check.json")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
