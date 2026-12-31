"""Read-only checks of an E3 delivery. Only explicit structural faults block."""
import argparse
import json
import re
import sys
from decimal import Decimal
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
              "optional", "optional_fields", "field_enums", "enums") + explicit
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
            if group in ("field_enums", "enums") and isinstance(spec, list):
                spec = {"enum": spec}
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
            if group in ("field_types", "types", "field_enums", "enums"):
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


def check_value(value, spec, path, required, errors, root=False):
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
    options = schema.get("enum")
    nullable = "null" in kinds or schema.get("nullable") is True or (
        not kinds and isinstance(options, list) and None in options)
    if required and ((value is None and not nullable) or isinstance(value, str) and (
            not value.strip() or MARKER.fullmatch(value.strip()))):
        errors.append(f"placeholder: {path}")
        return
    # Unknown prose descriptions are not type declarations.
    if kinds and all(k in TYPES for k in kinds) and not (value is None and nullable):
        def matches(k):
            if k in ("number", "integer") and isinstance(value, bool):
                return False
            if k == "integer" and isinstance(value, Decimal):
                return value == value.to_integral_value()
            return isinstance(value, TYPES[k])
        if not any(matches(k) for k in kinds):
            errors.append(f"type_conflict: {path} expected {'|'.join(kinds)}, got {type(value).__name__}")
            return
    if isinstance(options, list) and not any(equal_json(value, v) for v in options):
        errors.append(f"enum_conflict: {path} outside {options!r}")
    if isinstance(value, dict):
        fields = field_specs(spec, root=root)
        for name, (child, needed) in fields.items():
            if name in value:
                check_value(value[name], child, f"{path}.{name}", needed, errors)
            elif needed:
                errors.append(f"missing_required: {path}.{name}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            check_value(child, items or {}, f"{path}[{i}]", required and child is not None, errors)
    if required and isinstance(value, (dict, list)) and not value:
        minimum = schema.get("minItems" if isinstance(value, list) else "minProperties")
        if isinstance(minimum, int) and minimum > 0:
            errors.append(f"placeholder: {path} explicitly requires nonempty content")


def equal_json(a, b):
    """JSON booleans are distinct from 0 and 1, including inside enums."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal_json(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal_json(x, y) for x, y in zip(a, b))
    return a == b and isinstance(a, bool) == isinstance(b, bool)


def leaves(value, key=""):
    if isinstance(value, dict):
        for name, child in value.items():
            yield from leaves(child, name)
    elif isinstance(value, list):
        for child in value:
            yield from leaves(child, key)
    elif isinstance(value, str):
        yield key, value


FILE = re.compile(r"([\w.+-]{1,240}\.(?:pdf|csv|tsv|txt|md|xlsx|json|ya?ml))(?![a-z0-9])", re.I)
PAGE = re.compile(r"^[\s#:：,，(（\[]*(?:pp?\.?|pages?|第)\s*[:=.]?\s*(\d+)(?:\s*[-–至]\s*(\d+))?", re.I)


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


def inventory(path, case):
    try:
        index = read_json(path)
        if isinstance(index, dict) and index.get("case_id") == case.get("case_id"):
            return index
    except (OSError, ValueError, ArithmeticError, RecursionError):
        pass
    return {}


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
    found = False

    def check(quote, file, locator):
        nonlocal found
        phrase = "".join(quote.split()).strip('"“”‘’')
        if not phrase:
            return
        found = True
        if not records:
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
                record = options[0]
                span = PAGE.match(locator.strip())
                scans = [p["page"] for p in record.get("pages", []) if p.get("scan_suspected")]
                if not record.get("text") or any(not span or int(span[1]) <= n <= int(span[2] or span[1])
                                                 for n in scans):
                    return  # A missing OCR layer cannot contradict a visual citation.
                source = located_text(record, locator)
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
    for key, value in values:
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
    return found


# Match the inventory's aliases; keep this checker independently callable.
PLAN_IDS = ("candidateid", "planid", "candidateplanid", "proposalid", "candidatecode",
            "候选方案id", "候选id", "方案id", "候选编号", "候选方案编号", "方案编号", "方案号",
            "id", "编号", "code", "label", "name", "名称", "方案", "候选", "候选方案", "plan", "candidate")
PLAN_VERSIONS = ("version", "versionid", "versionno", "versionnumber", "planversion", "candidateversion",
                 "candidateplanversion", "revision", "rev", "ver", "planrev", "版本", "版本号", "方案版本",
                 "候选版本", "候选方案版本", "方案版本号")
ASSESSMENT = re.compile(
    r"assess|evaluat|verdict|feasib|fits|check|review|pass|fail|accept|reject|audit|decision|status|chosen|"
    r"violation|witness|slack|constraint|budget|cost|duration|reason|tradeoff|validat|_ok$|"
    r"评价|评估|结论|可行|合规|满足|通过|淘汰|违约|成本|费用|预算|余量|工期|复核|依据|原因|判定", re.I
)


def identity(row):
    fields = {re.sub(r"[\W_]+", "", k.casefold()): str(v).strip() for k, v in row.items()
              if isinstance(v, (str, int, Decimal)) and not isinstance(v, bool)}
    return field(fields, *PLAN_IDS) or "", field(fields, *PLAN_VERSIONS) or ""


def numeric(x):
    if not isinstance(x, (Decimal, int, str)) or isinstance(x, bool):
        return None
    try:
        value = Decimal(x)
        return value if value.is_finite() else None
    except ArithmeticError:
        return None


def parameters(row):
    """Only original, identically named columns can support a borrowing warning."""
    result = {}
    for key, value in row.items():
        if key in ("values", "parameters", "params", "settings", "original", "point", "参数", "原案") and isinstance(value, dict):
            result.update(parameters(value))
        elif not isinstance(value, (list, dict, bool)) and value not in ("", None):
            result[key.rsplit(".", 1)[-1]] = value
    return result


def same(x, y):
    return x == y or (numeric(x) is not None and numeric(x) == numeric(y))


def label(pair):
    return "/".join(filter(None, pair))


def resolve(value, expected):
    if isinstance(value, dict):
        pair = identity(value)
        if pair in expected:
            return pair
        value = label(pair)
    matches = [pair for pair in expected if str(value) in (*filter(None, pair), label(pair), "@".join(pair))]
    return matches[0] if len(matches) == 1 else None


def versions(rows, result, plan, warnings):
    expected = {identity(r): parameters(r.get("fields", r)) for r in rows
                if isinstance(r, dict) and any(identity(r)) and isinstance(r.get("fields", r), dict)}
    assessed = {}
    if not expected:
        return expected, assessed
    locators = {identity(r): r.get("locator") for r in rows if isinstance(r, dict) and r.get("locator")}
    for path, row in objects(result):
        if not any(ASSESSMENT.search(k) and v is not None and v != "" for k, v in row.items()):
            continue
        if re.search(r"\.(?:tasks?|lines|items|timeline|jobs|工序|明细|recommendation|choice|decision)\b", path):
            continue
        pair = identity(row)
        if pair not in expected:
            pair = resolve(path.rsplit(".", 1)[-1], expected)
        if not pair:
            continue
        assessed.setdefault(pair, row)
        source = expected[pair]
        ref = field(row, "candidate_ref", "original_locator", "candidate_locator")
        if ref in locators.values() and pair in locators and locators[pair] != ref:
            warnings.append(f"cross_version: {label(pair)} references {ref}, expected {locators[pair]}")
        for name, actual in parameters(row).items():
            # Recomputed totals can legitimately differ from claimed costs.
            if name not in source or same(source[name], actual) or re.search(
                    r"cost|price|fee|duration|response|version|^id$|费用|成本|周期|响应|版本", name, re.I):
                continue
            if any(name in other and same(other[name], actual) for other in expected.values()):
                warnings.append(f"cross_version: {label(pair)} {name}={actual}, original {source[name]}")
    # Credit an individual Markdown assessment, never a bare list of IDs.
    missing = expected.keys() - assessed.keys()
    if missing:
        for line in plan.splitlines() + re.split(r"(?m)^#{1,6}\s+", plan)[1:]:
            if not ASSESSMENT.search(line):
                continue
            hits = [p for p in expected if all(re.search(
                r"(?<![A-Za-z0-9])" + re.escape(x) + r"(?![A-Za-z0-9])", line) for x in p if x)]
            if len(hits) == 1:
                missing.discard(hits[0])
    if missing:
        warnings.append("versions: no independent assessment for " + ", ".join(map(label, sorted(missing))))
    return expected, assessed


def exclusive(path, row, warnings):
    branches = field(row, "paths", "branch_costs", "exclusive_costs", "branches", "互斥路径")
    worst = numeric(field(row, "worst_cost", "worst_case_cost", "最坏费用", "最坏成本"))
    if isinstance(branches, dict):
        branches = list(branches.values())
    if not isinstance(branches, list) or not branches or worst is None:
        return
    amounts = [numeric(field(item, "cost", "path_cost", "total_cost", "费用") if isinstance(item, dict)
                       else item) for item in branches]
    if None not in amounts and worst > max(amounts) and worst == sum(amounts):
        warnings.append(f"exclusive: {path} worst_cost={worst} sums alternatives, max={max(amounts)}")


def decision(case, result, plan, expected, assessed, warnings):
    choice = field(result, "recommendation", "choice", "decision", "selected", "recommended",
                   "recommended_point", "recommended_parameters", "推荐", "推荐点", "主推")
    if isinstance(choice, dict):
        selected = field(choice, "selected", "winner_id", "choice", "recommendation")
        if selected is not None:
            choice = selected
    pair = resolve(choice, expected)
    linked = assessed.get(pair, {})
    recommendation = choice if isinstance(choice, dict) else {}
    values = {**expected.get(pair, {}), **parameters(linked), **parameters(recommendation)}
    if any(r.get(k) is False for r in (linked, recommendation)
           for k in ("fits", "feasible", "safety_ok", "eligible", "material_ok", "in_window")):
        warnings.append(f"boundary: selected {label(pair) if pair else 'point'} marked infeasible")
    domains = case.get("domains")
    if isinstance(domains, dict):
        from calc_param_opt import violations
        for name, spec in domains.items():
            if name not in values:
                continue
            try:
                if violations(values, {name: spec}):
                    warnings.append(f"boundary: {name}={values[name]} outside domain")
            except (ArithmeticError, TypeError, ValueError, KeyError):
                continue  # Unsupported domain, no inference.
    for group in ("limits", "floors", "safety_limits", "hard_limits", "material_limits", "caps"):
        rules = case.get(group)
        if not isinstance(rules, dict):
            continue
        for name, spec in rules.items():
            # Honour an explicit minimum or maximum before defaulting to an upper cap.
            side = "min" if group == "floors" else "max"
            explicit = re.fullmatch(r"(min|max)_(.+)|(.+)_(min|max)", name)
            if explicit:
                side = explicit[1] or explicit[4]
                if name not in values:
                    name = explicit[2] or explicit[3]
            elif group == "limits" and name not in values:
                name = re.sub(r"^(?:safety|material|equipment)_", "", name)
            value = numeric(values.get(name))
            if value is None:
                continue
            bounds = spec if isinstance(spec, dict) else {side: spec}
            for side, op in (("min", "<"), ("max", ">")):
                limit = numeric(bounds.get(side))
                if limit is not None and (value < limit if op == "<" else value > limit):
                    warnings.append(f"boundary: {name}={value} {op} {group}.{name} {limit}")

    # Compare only a unique, labelled recommendation. What-if tables are out of scope.
    headings = re.finditer(r"(?im)^[ \t#>*-]*(?:最终|首选)?(?:推荐|主推|选择|choice|recommendation)"
                           r"(?:方案|候选|版本|点)?[ \t:：*为]+([^\s，。,；;*]+)([^\n]*)", plan)
    choices = [(resolve(m[1], expected), m[2]) for m in headings]
    alternate = {p for p, _ in choices if p}
    if pair and len(alternate) == 1 and pair not in alternate:
        warnings.append(f"consistency: JSON {label(pair)} vs Markdown {label(alternate.pop())}")
    # A recommendation paragraph may put cost and finish on the same line.
    for p, tail in choices:
        if p and p == pair and not re.search(r"若|如果|假如|改选|备选|相比|\bif\b", tail, re.I):
            plan += "\n" + re.sub("[，。；,;]", "\n", tail)
    for key, pattern in (("worst_cost", r"最坏(?:费用|成本)|worst[_ ]cost"),
                         ("worst_finish", r"最晚完工|最坏完工|worst[_ ]finish")):
        amount = numeric(recommendation.get(key, linked.get(key, result.get(key))))
        cap = "budget" if key == "worst_cost" else "deadline"
        ceiling = numeric(case.get(cap))
        if cap == "budget" and ceiling is None and isinstance(case.get("tariff"), dict):
            ceiling = numeric(case["tariff"].get(cap))
        if (recommendation or pair) and amount is not None and ceiling is not None and amount > ceiling:
            warnings.append(f"boundary: {key}={amount} > {cap} {ceiling}")
        stated = set(map(Decimal, re.findall(r"(?im)^[ \t#>*-]*(?:推荐(?:点|方案)?)?(?:" + pattern +
                                            r")[ \t:：*=为]+(\d+(?:\.\d+)?)", plan)))
        if amount is not None and len(stated) == 1 and amount not in stated:
            warnings.append(f"consistency: JSON {key}={amount} vs Markdown {stated.pop()}")


def confirmations(result, plan, text, warnings):
    confirmations = " ".join(f"{k} {v}" for _, row in objects(result) for k, v in row.items()
                             if v and re.search(r"confirm|signoff|approval|确认|待核", k, re.I))
    confirmations += "\n" + "\n".join(line for line in plan.splitlines() if re.search(
        r"确认|核|待|签|放行|开机前|负责人|不适用|confirm|check|pending|review|verify|sign.?off", line, re.I))
    for label, pattern in (("safety", "safety|安全"), ("ethics", "ethic|伦理"),
                           ("equipment", "equipment|availability|booking|instrument|设备|预约|仪器|机位"),
                           ("expert", "expert|specialist|专家")):
        if not re.search(pattern, confirmations, re.I):
            warnings.append(f"confirmation: {label} not located")
    missing = []
    for topic, pattern in (("execution", "执行|实验室|试验|实验|experiment|lab work|execution"),
                           ("quote", "报价|quot(?:e|ation)"),
                           ("approval", "审批|获批|批准|许可|approval|approved"),
                           ("measurement", "实测|待测|测量|测得|measur|observ")):
        if not re.search(r"(?:未(?!来)|尚无|无|不|非|待|没有|\bno\b|not|never|without|pending|unapproved)"
                         r"[^。\n]{0,60}(?:" + pattern + r")|(?:" + pattern +
                         r")[^。\n]{0,12}(?:未(?!来)|待|无|不代表|false|pending|not)", text, re.I):
            missing.append(topic)
    if missing:
        warnings.append("scope: prospective disclaimer incomplete for " + ", ".join(missing))
    claim = (r"(?:实验|试验)已(?:执行|完成|开展)|已(?:执行|完成|开展)(?:真实|实际)?(?:实验|试验)(?!方案|规划|设计)|"
             r"已(?:取得|获|通过)(?:正式|安全|伦理|及|供应商|真实)*(?:报价|审批|许可|批准)|"
             r"未来响应已实测|预测值?(?:即|等同于|视为)实测|(?:experiments? (?:were |was )?(?:performed|executed)|"
             r"(?:ethics|safety) approved)\b")
    for part in re.split(r"[。，,；;\n]", text):
        match = re.search(claim, part, re.I)
        if match and not re.search(r"未(?!来)|无|非|不|假设|历史|文献|若|\b(?:no|not|if|historical)\b",
                                   part[:match.start()], re.I):
            warnings.append(f"overclaim: {match[0]}")


def review(result, out, work, case, warnings):
    try:
        plan = (out / "parameter_optimization_plan.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        plan = ""
    if not plan.strip():
        warnings.append("consistency: missing or unreadable parameter_optimization_plan.md")
    index = inventory(work / "opt_inputs.json", case)
    brief = inventory(work / "opt_brief.json", case)
    rows = brief.get("candidates") or case.get("candidates") or index.get("candidate_refs", [])
    expected, assessed = versions(rows, result, plan, warnings)
    decision(case, result, plan, expected, assessed, warnings)
    for path, row in objects(result):
        exclusive(path, row, warnings)
    values = list(leaves(result)) + [("", line) for line in plan.splitlines()]
    text = "\n".join(s for key, s in values if key not in QUOTE_KEYS)
    confirmations(result, plan, text, warnings)
    records = index.get("files", [])
    corpus = "\n".join(str(f.get("text", "")) for f in records)
    quoted = quote_checks(result, values, records, corpus, warnings)
    if not quoted and records and any(f.get("text") for f in records):
        warnings.append("source: no literal quote located")
    if assessed or re.search(r"cost|budget|费用|成本|预算|工期", text, re.I):
        if not re.search(r"\d\s*[+×*÷−]\s*[\d(]|\d\s*[-/]\s*\d[^。\n]{0,20}[=＝]|"
                         r"[=＝]\s*[^。\n]{0,60}[-+×*÷/−]|ceil\(|⌈", text, re.I):
            warnings.append("formula: no substituted calculation located")
        if not re.search(r"单位|元|分钟|小时|秒|天|°|℃|[%¥￥$]|\bunits?\b|(?:\d|\s)"
                         r"(?:CNY|USD|RMB|minutes?|mins?|hours?|h|s|ms|[kM]?Pa|[μm]?L|[kmu]?g|AU)\b", text, re.I
                         ) and not any("unit" in k.lower() for k, _ in values):
            warnings.append("unit: no units located for calculations")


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
                check_value(result["case_id"], {}, "$.case_id", True, errors)
                if "case_id" in case and not equal_json(case["case_id"], result["case_id"]):
                    warnings.append("case_id_mismatch: compare to original case.json")
            check_value(result, case.get("output_contract"), "$", False, errors, root=True)
            try:
                review(result, out, work, case, warnings)
            except (OSError, ValueError, TypeError, KeyError, ArithmeticError, AttributeError, RecursionError, ImportError) as exc:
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
