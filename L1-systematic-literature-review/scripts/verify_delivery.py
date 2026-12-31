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
        raw = {k: v for k, v in contract.items() if k not in META and k not in REQUIRED
               and not (k == "type" and v == "object")}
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


def fragment_match(needle, text, path):
    """Compare decoded JSON values too, e.g. escaped line breaks or Unicode."""
    if needle in normalize(text):
        return True
    if path.lower().endswith((".json", ".jsonl", ".ndjson")):
        try:
            nodes = [json.loads(text)]
        except (ValueError, RecursionError):
            return False
        while nodes:
            v = nodes.pop()
            if isinstance(v, dict):
                nodes.extend(v.values())
            elif isinstance(v, list):
                nodes.extend(v)
            elif isinstance(v, str) and needle in normalize(v):
                return True
    return False


class Corpus:
    def __init__(self, index):
        self.records = {str(r["id"]): r for r in index.get("records", [])
                        if isinstance(r, dict) and "id" in r}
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

    def quote_issue(self, quote, rid, source, page):
        row = self.records.get(rid, {})
        path = path_key(source) if source else ""
        path, _, suffix = path.partition("#")
        if path and path not in self.pages and len(self.by_name[path]) == 1:
            path = self.by_name[path][0]
        linked = [path_key(row[k]) for k in ("source", "catalogue_path", "fulltext_path") if row.get(k)]
        issue = f"unknown record {rid}" if rid and self.records and not row else ""
        if path and path not in self.pages:
            return f"unresolved source {path}"
        if path and linked and path not in linked:
            issue = f"{path} is not linked to {rid} in index"
        paths = [path] if path else linked or self.pages
        if not page and suffix.startswith("page="):
            page = suffix[5:]
        match = re.fullmatch(r"(?i)(?:p(?:age)?\.?\s*|第)?(\d+)页?", str(page))
        number = match.group(1) if match else None
        needle = normalize(quote)
        for key in paths:
            pages = self.pages.get(key, {})
            if number and number not in pages:
                continue
            # A catalogue and an attached report can share one physical file.
            fragments = []
            attachment = row.get("fulltext_path") or row.get("source", "")
            if row.get("fulltext_text") and key == path_key(attachment):
                fragments.append(row["fulltext_text"])
            if row.get("catalogue_text") and key == path_key(row.get("catalogue_path")):
                fragments.append(row["catalogue_text"])
            structured = key.lower().endswith((".json", ".jsonl", ".ndjson"))
            if rid in self.members[key] and (structured or len(self.members[key]) > 1 or fragments) and row.get("text"):
                fragments.append(row["text"])
            if fragments:
                if any(fragment_match(needle, fragment, key) for fragment in fragments):
                    return issue
            elif any(needle in text for text in ([pages[number]] if number else pages.values())):
                return issue
        reason = f"no verbatim match in {path or rid or 'corpus'}" + (f" p.{number}" if number else "")
        return f"{issue}. {reason}" if issue else reason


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


def tally(rows, warnings):
    """Count only explicit decisions. Never silently resolve pending cases."""
    counts = Counter(total=len(rows))
    missing = []
    retained = {str(first(row, RID)) for row in rows
                if not row.get("duplicate_of") and row.get("is_duplicate") is not True}
    for row in rows:
        if row.get("duplicate_of") or row.get("is_duplicate") is True:
            if str(row.get("duplicate_of")) not in retained:
                warnings.append(f"COVERAGE {first(row, RID)}: verify duplicate target")
            counts["duplicates"] += 1
            continue
        counts["screened"] += 1
        ta, ft = decision(first(row, TA)), decision(first(row, FT))
        if ta in ("exclude", "excluded", "排除"):
            counts["title_excluded"] += 1
            if ft not in ("na", "n/a", "none", "", "未进入", "不适用"):
                warnings.append(f"PRISMA {first(row, RID)}: title exclusion and full-text decision")
            continue
        if ta not in ("pass", "include", "included", "retain", "pending", "通过", "纳入", "待定"):
            missing.append(first(row, RID))
            continue
        counts["full_assessed"] += 1
        if ft in ("include", "included", "纳入"):
            counts["included"] += 1
        elif ft in ("exclude", "excluded", "排除"):
            counts["full_excluded"] += 1
        elif ft in ("unavailable", "not_retrieved", "不可得", "全文不可得"):
            counts["unavailable"] += 1
        elif ft in ("pending", "undecided", "待定", "待裁决"):
            counts["pending"] += 1
        else:
            missing.append(first(row, RID))
    if missing:
        warnings.append(f"PRISMA unresolved or unrecognized decisions: {missing}")
        return None
    return counts


def audit_counts(obj, actual, warnings):
    counts = {}
    for name, aliases in COUNTS.items():
        value = first(obj, aliases, 0 if name == "pending" else None)
        if re.fullmatch(r"[0-9]{1,15}", str(value)):
            counts[name] = int(value)
            if actual is not None and counts[name] != actual[name]:
                warnings.append(f"PRISMA {name}={value}, screening rows give {actual[name]}")
        else:
            warnings.append(f"PRISMA missing or invalid count: {name}")
    for left, right in (("total", ["duplicates", "screened"]),
                        ("screened", ["title_excluded", "full_assessed"]),
                        ("full_assessed", ["included", "full_excluded", "unavailable", "pending"])):
        if left in counts and all(k in counts for k in right):
            if counts[left] != sum(counts[k] for k in right):
                warnings.append(f"PRISMA {left} != {' + '.join(right)}")


def audit_screening(rows, flows, corpus, warnings):
    ids = Counter(str(first(r, RID)) for r in rows if first(r, RID) is not None)
    if corpus.records:
        missing = sorted(corpus.records.keys() - ids.keys())
        unknown = sorted(ids.keys() - corpus.records.keys())
        if missing:
            warnings.append("COVERAGE missing from screening: " + ", ".join(missing))
        if unknown:
            warnings.append("COVERAGE not in index: " + ", ".join(unknown))
    repeated = sorted(rid for rid in ids if ids[rid] > 1)
    if repeated:
        warnings.append("COVERAGE multiple screening rows: " + ", ".join(repeated))
    actual = tally(rows, warnings) if rows and not repeated else None
    for flow in flows:
        audit_counts(flow, actual, warnings)
    if not flows:
        warnings.append("PRISMA no machine-readable counts found in result")


CLAIM = re.compile(
    r"(?:全球|全网|世界)(?:文献)?(?:查全|首创|首次|首个|第一|唯一|穷尽|无遗漏)|"
    r"(?:查全|穷尽|覆盖全部)(?:了)?(?:全球|全网|世界)(?:所有)?文献|"
    r"(?:已|完成了)(?:经)?(?:完成|开展|验证|实施)?(?:了)?(?:未来|拟议|拟开展|计划中?的)实验|"
    r"(?:未来|拟议|计划中?的)实验(?:均|都)?已(?:经)?(?:全部)?(?:完成|验证|实施)|"
    r"\b(?:global(?:ly)? (?:complet(?:e|eness)|exhaustive|novel(?:ty)?|first)|"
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


def audit_content(result, corpus, warnings):
    rows, flows = [], []

    def visit(value, loc, rid="", source="", page=None):
        if isinstance(value, list):
            for i, item in enumerate(value):
                visit(item, f"{loc}[{i}]", rid, source, page)
        elif isinstance(value, str):
            overclaim(value, loc, warnings)
        elif isinstance(value, dict):
            # A generic id may refer to a claim or table, not a bibliographic record.
            local_id = str(value.get("id", ""))
            rid = str(first(value, RID[:-1], local_id if local_id in corpus.records else rid))
            source = first(value, SOURCE, source)
            page = first(value, PAGE, page)
            if page is None and "locator" in value:
                match = re.search(r"(?i)(?:\bp(?:age)?\.?\s*|第\s*)(\d+)", str(value["locator"]))
                if match:
                    page = match.group(1)
            if sum(first(value, a) is not None for a in COUNTS.values()) >= 3:
                flows.append(value)
            for key, item in value.items():
                field = f"{loc}.{key}"
                if key in SCREENING:
                    table = first(item, ("rows", "records", "decisions", "log")) if isinstance(item, dict) else item
                    if isinstance(table, list):
                        rows.extend(row for row in table if isinstance(row, dict))
                if key in QUOTES and isinstance(item, str):
                    if item.strip() and corpus.pages:
                        issue = corpus.quote_issue(item, rid, source, page)
                        if issue:
                            warnings.append(f"QUOTE {field} ({rid}): {issue}")
                    continue
                visit(item, field, rid, source, page)

    visit(result, "$")
    audit_screening(rows, flows, corpus, warnings)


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
    except (FileNotFoundError, ValueError, RecursionError) as exc:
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
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise OSError("refusing to overwrite linked report")
        args.work.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"Cannot write diagnostics: {ascii(str(exc))}")
        return 1 if errors else 2
    print(f"{len(report['errors'])} errors, {len(report['warnings'])} warnings. See delivery_check.json")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
