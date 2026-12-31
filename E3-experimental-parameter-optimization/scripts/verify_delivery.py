"""Read-only checks of an E3 delivery. Only explicit structural faults block."""
import argparse
import json
import re
import sys
from decimal import Decimal, Inexact, localcontext
from pathlib import Path


def read_json(path):
    def invalid(token):
        raise ValueError(f"invalid JSON number {token}")
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_float=Decimal,
                      parse_constant=invalid)


def entries(group):
    if isinstance(group, dict):
        yield from group.items()
    elif isinstance(group, list):
        for field in group:
            if isinstance(field, str):
                yield field, {}
            elif isinstance(field, dict):
                for key in ("name", "key", "field", "field_name"):
                    if isinstance(field.get(key), str):
                        yield field[key], field
                        break
                else:
                    if len(field) == 1:
                        yield from field.items()


def field_specs(contract, root=False):
    """Return name -> (declaration, required). Schema properties default optional."""
    if isinstance(contract, list):
        contract = {"fields": contract}
    if not isinstance(contract, dict):
        return {}
    explicit = ("required", "required_fields", "required_keys", "required_output_fields",
                "required_result_fields", "required_top_level_fields", "required_json_fields")
    groups = ("properties", "fields", "output_fields", "result_json_fields", "field_types", "types",
              "optional", "optional_fields") + explicit
    present = [k for k in groups if isinstance(contract.get(k), (list, dict))]
    if not present:
        if not root:
            return {}
        for wrapper in ("result.json", "result_json", "result_schema", "result_json_schema",
                        "json_schema", "schema"):
            if isinstance(contract.get(wrapper), (dict, list)):
                return field_specs(contract[wrapper], root=True)
        if contract.get("type") == "object":
            return {}
        metadata = {"format", "schema_version", "$schema", "$id", "$ref", "$defs",
                    "description", "instructions", "type", "additionalProperties",
                    "oneOf", "anyOf", "allOf", "file", "filename", "path", "artifacts",
                    "required_artifacts", "required_files", "output_files", "files", "language"}
        contract = {"fields": {k: v for k, v in contract.items() if k not in metadata}}
        present = ["fields"]
    fields = {}
    for group in present:
        default = group in explicit or (group in ("fields", "output_fields", "result_json_fields")
                                        and not any(k in present for k in explicit))
        for name, spec in entries(contract[group]):
            if not name.strip():
                continue
            if isinstance(spec, str):
                spec = {"type": spec}
            if not isinstance(spec, dict):
                spec = {}
            required = spec.get("required", default)
            if not isinstance(required, bool):
                required = default  # a nested list names the object's children
            if spec.get("optional") is True:
                required = False
            old_spec, old_required = fields.get(name, ({}, False))
            if group in ("field_types", "types"):
                required = old_required
            fields[name] = ({**old_spec, **spec}, required or group in explicit)
    return fields


def contract_fields(contract):
    """Top-level names for the input index, including declared optional fields."""
    return list(field_specs(contract, root=True))


MARKER = re.compile(
    r"(?i)(?:todo|tbd|tbc|placeholder|待填(?:写)?|待补充|占位(?:符)?|未填写|"
    r"\.{3,}|…+|_+|<[^<>]+>|\{\{[^{}]+\}\}|\$\{[^{}]+\})"
)
ALIASES = {"dict": "object", "list": "array", "str": "string", "int": "integer",
           "float": "number", "bool": "boolean"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
         "number": (int, Decimal), "integer": int, "null": type(None)}


def check_value(value, spec, path, required, errors, warnings, root=False):
    kind = spec.get("type") if isinstance(spec, dict) else spec
    schema = spec if isinstance(spec, dict) else {}
    items = schema.get("items")
    if isinstance(kind, str):
        match = re.fullmatch(r"(?:array|list)\s*[\[<](\w+)[\]>]", kind.strip(), re.I)
        if match:
            kind, items = "array", match[1]
    kinds = kind if isinstance(kind, list) else [kind]
    kinds = [s.strip().lower() for s in kinds if isinstance(s, str)]
    kinds = [ALIASES.get(s, s) for s in kinds]
    if value is None and ("null" in kinds or schema.get("nullable") is True):
        return
    if required and (value is None or isinstance(value, str) and (
            not value.strip() or MARKER.fullmatch(value.strip()))):
        errors.append(f"placeholder: {path}")
        return
    # Unknown prose declarations and unions involving unknown types are advisory.
    if kinds and all(k in TYPES for k in kinds):
        def matches(k):
            if k in ("number", "integer") and isinstance(value, bool):
                return False
            if k == "integer" and isinstance(value, Decimal):
                return value == value.to_integral_value()
            return isinstance(value, TYPES[k])
        if not any(matches(k) for k in kinds):
            errors.append(f"type_conflict: {path} expected {'|'.join(kinds)}, got {type(value).__name__}")
            return
    if isinstance(value, dict):
        fields = field_specs(spec, root=root)
        if root and not fields:
            warnings.append("contract: no field list recognized, compare case.json manually")
        for name, (child, needed) in fields.items():
            if name in value:
                check_value(value[name], child, f"{path}.{name}", needed, errors, warnings)
            elif needed:
                errors.append(f"missing_required: {path}.{name}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            check_value(child, items or {}, f"{path}[{i}]", required and child is not None,
                        errors, warnings)
    if required and isinstance(value, (dict, list)) and not value:
        minimum = schema.get("minItems" if isinstance(value, list) else "minProperties")
        if isinstance(minimum, int) and minimum > 0:
            errors.append(f"placeholder: {path} explicitly requires nonempty content")
        else:
            warnings.append(f"empty: {path} confirm that zero entries are justified")


def leaves(value, key="", page=""):
    if isinstance(value, dict):
        page = value.get("page", value.get("pages", value.get("page_number", "")))
        for name, child in value.items():
            yield from leaves(child, name, page)
    elif isinstance(value, list):
        for child in value:
            yield from leaves(child, key, page)
    elif isinstance(value, str) or value is True:
        yield key, str(value), page


FILE = re.compile(r"([\w.+-]{1,240}\.(?:pdf|csv|tsv|txt|md|xlsx|json|ya?ml))(?![a-z0-9])", re.I)
PAGE = re.compile(r"^[\s#:：,，(（\[]*(?:pp?\.?|pages?|第)\s*[:=.]?\s*(\d+)(?:\s*[-–至]\s*(\d+))?", re.I)
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)


def objects(value, path="$"):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from objects(child, f"{path}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from objects(child, f"{path}[{i}]")


def field(row, *names):
    return next((row[k] for k in names if k in row and row[k] is not None), None)


def inventory(case_path, work, case, warnings):
    try:
        index = read_json(work / "opt_inputs.json")
        if not isinstance(index["files"], list):
            raise ValueError("expected a file list")
        if index.get("case_id", case.get("case_id")) != case.get("case_id"):
            raise ValueError("stale case index")
    except (OSError, ValueError, ArithmeticError, KeyError, TypeError, RecursionError):
        warnings.append("source: index unavailable, page and identifier checks limited")
        index = {"files": [{"path": p.name} for p in case_path.parent.glob("*") if p.is_file()]}
    return index


QUOTE_KEYS = ("quote", "exact_quote", "short_quote", "verbatim", "excerpt", "原文短引", "短引", "引文", "原文")
INLINE_QUOTE = re.compile(r'“([^”\n]+)”|「([^」\n]+)」|"([^"\n]+)"')
LINE = re.compile(r"(?:lines?|L|第)\s*(\d+)(?:\s*[-–至]\s*L?(\d+))?(?:行)?", re.I)


def located_text(record, locator):
    """Scope a short quote to the specified pointer, page/line or table entry."""
    text = str(record.get("text", ""))
    locator = locator.strip(" #：:，,（([])") if not locator.startswith("/") else locator
    if record["path"].lower().endswith(".json") and locator.startswith("/"):
        node = json.loads(text, parse_float=str)
        for part in locator.split("/")[1:]:
            segment = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", segment):
                node = node[int(segment)]
            elif isinstance(node, dict):
                node = node[segment]
            else:
                raise ValueError("invalid pointer")
        return node if isinstance(node, str) else json.dumps(node, ensure_ascii=False)
    if "sheets" in record and "!" in locator:
        tab, cell = locator.rsplit("!", 1)
        return next(str(row[cell]) for sheet in record["sheets"] if sheet["name"] == tab
                    for row in sheet["rows"] if cell in row)
    page = PAGE.match(locator) if "pages" in record else None
    if page:
        lo, hi = page.groups()
        parts = [entry["text"] for entry in record["pages"]
                 if int(lo) <= int(entry["page"]) <= int(hi or lo)]
        if not parts:
            raise ValueError("unknown page")
        text, locator = "\n".join(parts), locator[page.end():].lstrip("页")
    rows = re.search(r"rows?\s*(\d+)(?:\s*[-–至]\s*(\d+))?", locator, re.I)
    span = rows or LINE.search(locator)
    if span:
        a, b = span.groups()
        lo, hi = int(a), int(b or a)
        lines = record.get("rows") if rows else text.splitlines()
        if not lines or not 1 <= lo <= hi <= len(lines):
            raise ValueError("invalid line range")
        col = re.search(r"col(?:umn)?\s*(\d+)", locator, re.I)
        if rows and col and lo == hi:
            number = int(col[1])
            if not 1 <= number <= len(lines[lo-1]):
                raise ValueError("invalid column")
            return lines[lo-1][number-1]
        return "\n".join(" ".join(line) if isinstance(line, list) else line for line in lines[lo-1:hi])
    return text


def quote_checks(result, values, records, corpus, warnings):
    # Resolve against indexed names only. Never open a path supplied by a result.
    def check(quote, file, locator):
        phrase = "".join(quote.split()).strip('"“”‘’')
        if not phrase:
            return
        source, where = corpus, "indexed text"
        if file:
            name = file.replace("\\", "/").removeprefix("/input/").removeprefix("./")
            options = [r for r in records if r["path"] == name] or [
                r for r in records if r["path"].endswith("/" + name)]
            where = f"{file} {locator}".strip()
            if len(options) != 1:
                warnings.append(f"source: unknown or ambiguous quote location {where}")
                return
            try:
                source = located_text(options[0], locator)
            except (ValueError, TypeError, IndexError, KeyError, StopIteration, RecursionError):
                warnings.append(f"source: unresolved literal quote location {where}")
                return
        if phrase not in "".join(source.split()):
            warnings.append(f"source: literal quote absent from {where}: {quote[:100]}")

    def location(s):
        matches = list(FILE.finditer(s))
        if not matches:
            return "", ""
        end = matches[-1].end()
        prefix = s[:end].replace("\\", "/")
        name = max((r["path"] for r in records if prefix.endswith(r["path"])),
                   key=len, default=matches[-1][1])
        loc = s[end:].strip(" #：:，,（([])）")
        if loc.startswith("/"):
            loc = loc.split()[0].rstrip("，。,:：")
        return name, loc

    for _, row in objects(result):
        for key in QUOTE_KEYS:
            if key not in row:
                continue
            source = row.get("source")
            metadata = {**source, **row} if isinstance(source, dict) else row
            ref = field(metadata, "file", "path", "source_file", "source_path", "filename", "source", "文件", "来源")
            file, loc = location(str(ref or ""))
            point = field(metadata, "locator", "pointer", "json_pointer", "location", "定位")
            if point is not None:
                other, sub = ("", "") if file and str(point).startswith("/") else location(str(point))
                file, loc = other or file, sub if other else str(point)
            page = field(metadata, "page", "page_number", "页")
            line = field(metadata, "line", "line_number", "行")
            if page is not None and not PAGE.match(loc):
                loc = f"p.{page} {loc}"
            if line is not None:
                loc += f" L{line}"
            for quote in row[key] if isinstance(row[key], list) else [row[key]]:
                if isinstance(quote, str):
                    check(quote, file, loc)
    for key, value, _ in values:
        if result is None and key in QUOTE_KEYS:
            check(value, "", "")
        if key in QUOTE_KEYS or not re.search(r'[“「"]', value):
            continue
        for part in re.split(r"[；;\n]", value):
            quotes = list(INLINE_QUOTE.finditer(part))
            for i, m in enumerate(quotes):
                before, after = INLINE_QUOTE.sub("", part[:m.start()]), part[m.end():]
                file, loc = location(before)
                if not file:
                    file, loc = location(after)
                elif not loc.startswith("/"):
                    # A file can be cited once for several line-specific quotes.
                    # For "L2、L3、L4 ...「a」「b」「c」" bind the ordered list.
                    refs = list(LINE.finditer(loc))
                    if len(refs) > 1:
                        runs = re.findall(r"L\d+(?:\s*[、,，]\s*L\d+)+", loc, re.I)
                        ordered = LINE.findall(runs[-1]) if runs else []
                        if len(ordered) == len(quotes) and runs[-1].endswith(refs[-1][0]):
                            line = "L" + ordered[i][0]
                        else:
                            line = refs[-1][0]
                        page = PAGE.match(loc)
                        loc = (page[0] + " " if page else "") + line
                if file or re.search(r"(?:短引|引文|原文|quote)[:： ]*$", before, re.I):
                    check(next(g for g in m.groups() if g), file, loc)


def source_checks(values, case_path, work, case, warnings, result=None, index=None):
    """Check locators against the inventory, never open a path supplied by a result."""
    if index is None:
        index = inventory(case_path, work, case, warnings)
    records = [f for f in index["files"] if isinstance(f, dict) and isinstance(f.get("path"), str)]
    corpus = "\n".join([json.dumps(case, ensure_ascii=False, default=str)] +
                       [f["path"] + "\n" + str(f.get("text", "")) for f in records])
    quote_checks(result, values, records, corpus, warnings)
    corpus = corpus.lower()
    generated = {p.name.lower() for p in work.glob("*") if p.is_file()} if work.is_dir() else set()
    pages = {}
    for f in records:
        name = Path(f["path"]).name.lower()
        numbers = pages.setdefault(name, set())
        for entry in f.get("pages") or []:
            if isinstance(entry, dict) and "page" in entry:
                numbers.add(str(entry["page"]))
    for key, value, page in values:
        if key.lower() in ("source_id", "source_ids", "document_id", "doc_id"):
            if value.lower() not in corpus:
                warnings.append(f"source: unknown input identifier {value}")
        for doi in DOI.findall(value):
            if doi.rstrip(".;)").lower() not in corpus:
                warnings.append(f"source: DOI absent from indexed text {doi}")
        for match in FILE.finditer(value):
            name = match[1].lower()
            if name in ("result.json", "parameter_optimization_plan.md", "opt_inputs.json"):
                continue
            if (name in generated and name not in pages and
                    re.search(r"工作区|中间产物|/app/work/|work(?:space|ing directory)", value[:match.start()], re.I)):
                continue
            if name not in pages:
                # Allow spaces and punctuation inside actual input filenames.
                prefix = value[:match.end()].lower()
                actual = max((p for p in pages if prefix.endswith(p)), key=len, default=None)
                if not actual:
                    warnings.append(f"source: unknown input file {match[1]}")
                    continue
                name = actual
            if pages[name]:
                inline = PAGE.match(value[match.end():])
                refs = inline.groups() if inline else re.findall(r"\d+", str(page))
                for number in refs:
                    if number and number not in pages[name]:
                        warnings.append(f"source: {name} page {number} absent from index")


# Match the inventory's aliases; keep this checker independently callable.
PLAN_IDS = ("candidateid", "planid", "candidateplanid", "proposalid", "candidatecode",
            "候选方案id", "候选id", "方案id", "候选编号", "候选方案编号", "方案编号", "方案号",
            "id", "编号", "code", "label", "name", "名称", "方案", "候选", "候选方案", "plan", "candidate")
PLAN_VERSIONS = ("version", "versionid", "versionno", "versionnumber", "planversion", "candidateversion",
                 "candidateplanversion", "revision", "rev", "ver", "planrev", "版本", "版本号", "方案版本",
                 "候选版本", "候选方案版本", "方案版本号")
PLAN_GROUP = re.compile(r"(?:versioned|original|input)?(?:candidate|proposed|alternative|候选|备选|原始)?"
                        r"(?:plans?|candidates?|versions?|proposals?|方案|候选|版本)(?:ids?|list|versions|列表|清单|版本)?")
ASSESSMENT = re.compile(
    r"assess|evaluat|verdict|feasib|fits|check|review|pass|fail|accept|reject|audit|decision|status|chosen|"
    r"violation|witness|slack|constraint|budget|cost|duration|reason|tradeoff|validat|_ok$|"
    r"评价|评估|结论|可行|合规|满足|通过|淘汰|违约|成本|费用|预算|余量|工期|复核|依据|原因|判定", re.I
)


def identity(row):
    fields = {re.sub(r"[\W_]+", "", k.casefold()): str(v).strip() for k, v in row.items()
              if isinstance(v, (str, int, Decimal)) and not isinstance(v, bool)}
    return field(fields, *PLAN_IDS) or "", field(fields, *PLAN_VERSIONS) or ""


def version_checks(case, index, result, plan, warnings):
    expected = []
    for path, row in objects(case):
        if "output_contract" in path:
            continue
        for key, group in row.items():
            if not PLAN_GROUP.fullmatch(re.sub(r"[\W_]+", "", key.casefold())):
                continue
            if isinstance(group, list):
                for item in group:
                    if isinstance(item, dict):
                        expected.append(identity(item))
                    elif (isinstance(item, (str, int)) and not isinstance(item, bool)
                          and not FILE.search(str(item))):
                        expected.append((str(item), ""))
            elif isinstance(group, dict):
                if any(identity(group)):
                    expected.append(identity(group))
                else:
                    for label, item in group.items():
                        if isinstance(item, dict):
                            pid, ver = identity(item)
                            expected.append((pid or label, ver))
    expected = [pair for pair in expected if any(pair)]
    refs = [r for r in (index.get("candidate_refs") or []) if isinstance(r, dict)]
    structured = [r for r in refs if str(r.get("path", "")).lower().endswith(
        (".json", ".tsv", ".csv", ".xlsx", ".xlsm", ".xml"))]
    if not expected:
        # Prefer structured records to passing mentions in articles and footnotes.
        rows = [r for r in refs if r.get("path") == "case.json"] or structured or refs
        expected = [identity(row) for row in rows if any(identity(row))]
    # Resolve partial labels only through complete pairs explicitly present in the materials.
    by_id, by_version = {}, {}
    for ref in structured:
        pid, ver = identity(ref)
        if pid and ver:
            by_id.setdefault(pid, []).append((pid, ver))
            by_version.setdefault(ver, []).append((pid, ver))
    pairs = []
    for pid, ver in dict.fromkeys(expected):
        if pid and ver:
            pairs.append((pid, ver))
        elif pid:
            pairs.extend(by_id.get(pid, [(pid, "")]))
        else:
            pairs.extend(by_version.get(ver, [("", ver)]))
    expected = list(dict.fromkeys(pairs))
    if not expected:
        expected = [("", f"v{i}") for i in (1, 2, 3)]
    elif len(expected) != 3:
        warnings.append(f"versions: found {len(expected)} candidate identities, check all three against originals")

    matched = set()
    for path, row in objects(result):
        if re.search(r"\.(?:tasks?|lines|items|timeline|jobs|工序|明细)(?:\[|\.|$)", path, re.I):
            continue
        if not any(ASSESSMENT.search(k) and v is not None and v != "" for k, v in row.items()):
            continue
        rid, rev = identity(row)
        keyed = path.rsplit(".", 1)[-1]
        candidates = []
        for pair in expected:
            pid, ver = pair
            if pid and ver:
                ok = pid in (rid, keyed) and (rev == ver or (not rev and ver == keyed))
            else:
                ok = (rid or rev or keyed) == pid if pid else (rev or rid or keyed) == ver
            if ok:
                candidates.append(pair)
        if len(candidates) == 1:
            matched.add(candidates[0])

    # Accept distinct lines/sections, never a bare list of the three names.
    if len(matched) == len(expected):
        return
    sections = re.split(r"(?m)^#{1,6}\s+", plan)
    for line in plan.splitlines() + sections[1:]:
        if not ASSESSMENT.search(line):
            continue
        hits = [pair for pair in expected
                if all(re.search(r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])", line)
                       for token in pair if token)]
        if len(hits) == 1:
            matched.add(hits[0])
    for pair in expected:
        if pair not in matched:
            title = " / ".join(filter(None, pair))
            warnings.append(f"versions: no independent assessment located for {title}")


CLAIM = re.compile(
    r"已(?:经)?(?:完成|开展|实施|执行|进行)(?:了)?(?:本次|真实|实际|现场|实体|实验室|全部){0,3}(?:实验|试验)|"
    r"已(?:经)?(?:获|取得|通过|完成|落实|实际|真实)?[^。，；\n]{0,10}"
    r"(?:审批|批准|获批|许可|审批通过|报价|预[约订]|实测|执行|完成实验|完成试验)|"
    r"(?:实验|试验|测量|现场操作)(?:工作)?已(?:经)?(?:执行|完成|开展|实施)|"
    r"(?:审批|伦理|安全|预约|设备|机时)[^。，；\n]{0,8}已(?:经)?(?:确认|通过|批准|获批|落实)|"
    r"(?:未来响应|未来结果|本次实验|本次试验)[^。，；\n]{0,8}(?:实测|已完成)|"
    r"(?:实际|正式|真实)(?:供应商)?报价(?:为|是|已|[：:])?|供应商(?:已)?(?:给出|提供|出具)(?:了)?正式报价|"
    r"\b(?:approved|approval (?:granted|obtained)|(?:real|actual|formal|official) (?:vendor |supplier )?quot(?:es?|ations?)|"
    r"(?:measured|observed) future (?:responses?|results?|outcomes?)|"
    r"(?:experiments?|trials?|lab work|laboratory work|runs?) (?:\w+ ){0,3}(?:completed|executed|performed|conducted)|"
    r"(?:performed|executed|conducted|completed) (?:the |our )?(?:real |actual |laboratory |lab )?(?:experiments?|trials?|runs?)|"
    r"(?:safety approved|ethics approved|real quote|future response measured|experiment executed) true)\b", re.I
)
NEGATED = re.compile(
    r"未(?!来)|不|无(?:真实|实际|正式|供应商|未来|任何|实测|审批|报价|执行|法)|尚无|没有|严禁|不得|并非|"
    r"非(?:真实|正式|供应商)|待确认|待核|是否|需取得|待取得|若获|假设|历史|文献|"
    r"\b(?:no|not|never|without|pending|unapproved|historical|if|hypothetical)\b", re.I
)


def response_checks(result, text, warnings):
    prediction = r"预测|预估|模型估计|predict|forecast|estimate"
    observation = r"实测|观测|历史|待测|未来测量|measur|observ|histor|future data"
    if re.search(prediction, text) and not re.search(observation, text):
        warnings.append("response: label predictions separately from historical observations and pending measurements")
    for path, row in objects(result):
        for key, val in row.items():
            if not re.fullmatch(r"(?:response|yield|响应|产率)(?:_?value|值)?", key, re.I):
                continue
            if isinstance(val, (dict, list, bool)) or not re.search(r"\d", str(val)):
                continue
            label = " ".join(str(row.get(k, "")) for k in ("type", "kind", "basis", "source", "origin", "label", "口径"))
            if not re.search(prediction + "|" + observation, f"{path} {label} {val}", re.I):
                warnings.append(f"response: {path}.{key} lacks prediction or observation label")
    for part in re.split(r"[。，,；;\n]", text):
        if re.search(r"(?:响应|产率|response|yield)(?:值|结果| score| value)?\s*(?:为|是|[：:=])?\s*[-+]?\d", part):
            if not re.search(prediction + "|" + observation + r"|阈值|目标|计划|假设|target|threshold", part):
                warnings.append(f"response: unlabelled response in {part.strip()[:90]}")
        part = re.sub(r"\s*([=＝])\s*", r"\1", part)
        if re.search(r"(?:预测|估计)(?:值|响应|结果)?(?:即|就是|等同于|当成|算作|视为|为|已|[=＝])"
                     r"(?:真实|已|未来)?(?:实测|观测)|(?:实测|观测)(?:值|响应|结果)?(?:即|就是|等同于|来自|采用|[=＝])"
                     r"(?:模型)?预测|predictions? (?:are|as|=) (?:actual |real )?(?:measurements?|observations?)", part):
            if not NEGATED.search(part):
                warnings.append(f"response: possible prediction/measurement conflation {part.strip()[:90]}")


def numeric(x):
    if not isinstance(x, (Decimal, int, str)) or isinstance(x, bool):
        return None
    try:
        value = Decimal(x)
        return value if value.is_finite() else None
    except ArithmeticError:
        return None


def check_sum(path, parts, total, keys, warnings, fixed=0):
    if isinstance(parts, dict):
        parts = list(parts.values())
    total, fixed = numeric(total), numeric(fixed)
    if not isinstance(parts, list) or not parts or total is None or fixed is None:
        return
    values = [numeric(field(item, *keys) if isinstance(item, dict) else item) for item in parts]
    if None not in values:
        actual = sum(values, fixed)
        if actual != total:
            warnings.append(f"arithmetic: {path} computed {actual}, reported {total}")


def structured_sums(path, row, warnings):
    costs = field(row, "lines", "cost_items", "cost_parts", "cost_components", "cost_breakdown",
                  "costs", "budget_items", "budget_breakdown", "费用明细")
    total = field(row, "total_cost", "cost_total", "total", "总费用", "总成本")
    if costs is None and total is not None:
        costs = field(row, "items", "breakdown")
    fixed = field(row, "fixed", "fixed_cost", "fixed_fee", "固定费")
    # Check subtotal + fixed only when additional non-itemized charges are absent.
    if not any(row.get(k) for k in ("tax", "shipping", "discount", "surcharge", "fee", "rounding")):
        check_sum(f"{path} cost", costs, total, ("subtotal", "amount", "cost", "小计", "金额"),
                  warnings, fixed if fixed is not None else 0)
    # Only explicit additive durations. A list of DAG tasks or machine loads is not a sum.
    mode = str(field(row, "mode", "execution_mode", "strategy", "排程方式") or "").lower()
    parallel = any(row.get(k) for k in ("parallel", "overlap", "concurrent", "timeline", "critical_path", "并行"))
    if not parallel and mode not in ("parallel", "concurrent", "dag", "并行"):
        durations = field(row, "durations", "serial_durations", "duration_parts", "duration_components",
                          "time_parts", "time_breakdown", "串行时长")
        if durations is None and mode in ("serial", "sequential", "串行"):
            durations = field(row, "steps", "tasks")
        length = field(row, "total_duration", "total_time", "duration_total", "总工期", "总时长")
        check_sum(f"{path} duration", durations, length, ("duration", "time", "时长"), warnings)
    if "slack" in row:
        check_sum(f"{path} budget", [total, row["slack"]], row.get("budget"), (), warnings)
        check_sum(f"{path} deadline", [row.get("finish"), row["slack"]], row.get("deadline"), (), warnings)
    if "reserve" in row:
        check_sum(f"{path} worst_cost", [row.get("nominal_cost"), row["reserve"]], row.get("worst_cost"),
                  (), warnings)
    # In the scheduler's ledger, critical_duration excludes waiting and parallel siblings.
    timeline, chain = row.get("timeline"), row.get("critical_path")
    if isinstance(timeline, dict) and isinstance(chain, list) and "critical_duration" in row:
        durations = []
        for name in chain:
            task = timeline.get(str(name))
            if not isinstance(task, dict):
                return  # an unscheduled task has no times to add
            start, end = numeric(task.get("start")), numeric(task.get("end"))
            if start is None or end is None:
                return
            durations.append(end - start)
        check_sum(f"{path} critical_duration", durations, row["critical_duration"], (), warnings)


NUMBER = r"\d{1,55}(?:\.\d{1,55})?"
UNIT = r"(?:万元|元|分钟|小时|秒|天|日|分|CNY|USD|RMB|minutes?|mins?|hours?|hrs?|days?|h|s)"
QUANTITY = NUMBER + "(?:" + UNIT + ")?"
EQUATION = re.compile(rf"(?<![\d.,*/×xX+-])({QUANTITY}(?:[+*×xX-]{QUANTITY}){{1,64}})"
                      rf"=(-?{NUMBER})({UNIT})?(?![\d+*/×xX-]|\.\d)", re.I)
CONTEXT = re.compile(r"成本|预算|费用|金额|合计|总价|机时|用时|工时|工期|时长|cost|time|price|duration|budget|[￥¥$]", re.I)


def equation_checks(key, value, warnings):
    # No eval. Accept only same-unit decimal sums/differences of products.
    compact = re.sub(r"[\s￥¥$]", "", value).replace("＝", "=").replace("＋", "+")
    for match in EQUATION.finditer(compact):
        units = {u.lower() for u in re.findall(UNIT, match[0], re.I)}
        if len(units) > 1 or (not units and not CONTEXT.search(key + value)):
            continue
        left = re.sub(UNIT, "", match[1], flags=re.I)
        actual = Decimal(0)
        for term in re.split(r"(?=[+-])", left):
            product = Decimal(1)
            for factor in re.split(r"[*×xX]", term):
                product *= Decimal(factor)
            actual += product
        if actual != Decimal(match[2]):
            warnings.append(f"arithmetic: {key} {match[0][:160]} computed {actual}")


def arithmetic_checks(result, values, warnings):
    with localcontext() as ctx:
        ctx.prec = 100
        ctx.traps[Inexact] = True
        for path, row in objects(result):
            try:
                structured_sums(path, row, warnings)
            except ArithmeticError:
                warnings.append(f"arithmetic: review decimal precision at {path}")
        for key, value, _ in values:
            if "=" in value or "＝" in value:
                try:
                    equation_checks(key, value, warnings)
                except ArithmeticError:
                    warnings.append("arithmetic: review precision of the reported equation")


def review(result, out, case_path, work, case, warnings):
    try:
        plan = (out / "parameter_optimization_plan.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        plan = ""
    if not plan.strip():
        warnings.append("plan: missing or unreadable parameter_optimization_plan.md")
    values = list(leaves(result)) + [("", line, "") for line in plan.splitlines()]
    index = inventory(case_path, work, case, warnings)
    source_checks(values, case_path, work, case, warnings, result, index)
    version_checks(case, index, result, plan, warnings)
    arithmetic_checks(result, values, warnings)
    for key, value, _ in values:
        statement = key.replace("_", " ") + " " + value
        for part in re.split(r"[。，,；;\n]|、(?=已)|\.\s+|但(?:是)?|\bbut\b", statement, flags=re.I):
            for claim in CLAIM.finditer(part):
                if re.search(r"实验|试验|experiments?", claim[0], re.I) and re.match(
                        r"(?:方案|设计|规划|计划|参数|预算|排程|\s+(?:plan|design|proposal))", part[claim.end():], re.I):
                    continue
                if not NEGATED.search(part[:claim.end()]) and not re.match(
                        r"\s*(?:未(?!来)|待确认|需确认|尚未|不代表|未知|不可用|无效|[：:]?\s*(?:否|无|false|pending))",
                        part[claim.end():], re.I):
                    warnings.append(f"overclaim: check prospective boundary for '{claim[0]}'")
    text = (json.dumps(result, ensure_ascii=False, default=str) + "\n" + plan).lower()
    response_checks(result, text, warnings)
    for label, pattern in (
        ("versions: progression", r"changes?|revis|evolution|调整|演进|变更|改动|取舍"),
        ("stop", r"stop|terminat|convergence|停止|终止|停机|收敛|停搜"),
        ("confirmation: safety", r"safety|安全"),
        ("confirmation: ethics", r"ethic|伦理"),
        ("confirmation: equipment", r"equipment|availability|booking|instrument|设备|预约|仪器"),
        ("confirmation: expert", r"expert|specialist|专家"),
        ("source: evidence", r"sources?|evidence|references?|证据|来源|依据"),
        ("uncertainty", r"uncertain|不确定|区间|误差"),
    ):
        if not re.search(pattern, text):
            warnings.append(f"{label} not found")
    if "status" not in result:
        warnings.append("status: check delivery status")


def verify(out, case_path, work):
    errors, warnings = [], []
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("expected a case object")
    except (OSError, ValueError, ArithmeticError, RecursionError) as exc:
        case = {}
        warnings.append(f"contract: cannot inspect case.json ({exc})")
    try:
        result = read_json(out / "result.json")
    except (OSError, ValueError, ArithmeticError, RecursionError) as exc:
        errors.append(f"invalid_json: result.json ({exc})")
    else:
        if not isinstance(result, dict):
            errors.append("type_conflict: result.json must be an object containing case_id")
        else:
            if "case_id" not in result:
                errors.append("missing_case_id: $.case_id")
            else:
                check_value(result["case_id"], {}, "$.case_id", True, errors, warnings)
                if "case_id" in case and case["case_id"] != result["case_id"]:
                    warnings.append("case_id_mismatch: compare to original case.json")
            check_value(result, case.get("output_contract"), "$", False, errors, warnings, root=True)
            try:
                review(result, out, case_path, work, case, warnings)
            except (OSError, ValueError, TypeError, KeyError, ArithmeticError, AttributeError, RecursionError) as exc:
                warnings.append(f"review: incomplete advisory checks ({exc})")
    return {"ok": not errors, "errors": list(dict.fromkeys(errors)),
            "warnings": list(dict.fromkeys(warnings))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    report = verify(args.out, args.case, args.work)
    try:
        dest = args.work.resolve() / "delivery_check.json"
        protected = {args.out.resolve(), Path("/app/output").resolve()}
        if protected.intersection(dest.resolve().parents) or args.case.resolve() == dest.resolve():
            raise OSError("work report would write inside the delivery or overwrite the case")
        if dest.is_symlink() or (dest.exists() and dest.stat().st_nlink != 1):
            raise OSError("linked report path")
        if dest.resolve() in ((args.out / f).resolve() for f in ("result.json", "parameter_optimization_plan.md")):
            raise OSError("report path aliases a delivery")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                        errors="backslashreplace")
    except OSError as exc:
        print(f"Could not write report: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
