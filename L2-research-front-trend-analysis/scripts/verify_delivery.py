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
                    # A named descriptor may carry arbitrary metadata. Do not
                    # interpret those keys as required members of the value.
                    result[name] = {"type": None, **item}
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
        if not any(k in spec for k in (
                "type", "$ref", "anyOf", "oneOf", "allOf", "properties")):
            meta = {"description", "instructions", "optional", "optional_fields", "notes",
                    "filename", "path", "format", "version", "example", "schema_version",
                    "required", "fields", "types", "field_types", "additionalProperties", "enum",
                    "minProperties", "maxProperties", "patternProperties", "nullable", "examples"}
            props.update({k: v for k, v in spec.items() if k not in meta})
    default_required = not explicit and not any(k in spec for k in ("properties", "field_types", "types"))
    optional = set(fields(spec.get("optional_fields"))) | set(fields(spec.get("optional")))
    for name, hint in props.items():
        if name in required and not hint and name in spec:
            hint = props[name] = spec[name]
        opts = hint if isinstance(hint, dict) else {}
        if opts.get("required") is True or (default_required and name not in optional
                                            and opts.get("required") is not False and not opts.get("optional")):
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
QUOTE_KEY = re.compile(r"quote(?![_ -]?(?:page|locator|source|id))|quotation|verbatim|excerpt|exact_text|"
                       r"原文(?!页|位置|定位|来源|路径)|引文|短引|摘录", re.I)
PROTOCOL = re.compile(
    r"(?<![a-z])(?:protocol|search|quer(?:y|ies)|prospective|planned|proposal)(?![a-z])|"
    r"\b(?:TS|TI|AB|AK|PY)\s*=|TITLE-ABS-KEY\s*\(|检索|补搜|初检|补检|拟议|计划|前瞻|拟于|"
    r"(?:相?邻年|扩展年份).{0,30}(?:检索|查版本|核查跨年版本)", re.I)
AUDIT_DATE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}(?=\s*(?:离线|本地|逐字|逐源|逐页|实际)*(?:核读|审读|核查|盘点|复核))")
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
    r"已(?:经)?(?:成功|实际|全部)?(?:完成|开展|进行|实施|做)(?:了)?(?:上述|所有|拟议|本次|该|全部|相关|验证性|对照)*实验|"
    r"(?:拟议|本次|上述|该)?实验(?:均|全部)?已(?:经)?(?:完成|做完|执行)|"
    r"we (?:have )?(?:completed|conducted|performed|ran) (?:the |all |these |our |proposed )*experiments?\b|"
    r"experiments? (?:have been |were |are )(?:already )?(?:completed|conducted|performed)\b|"
    r"global(?:ly)? (?:first|complete(?:ness)?|exhaustive(?:ness)?|novel(?:ty)?)\b|"
    r"world['’]s first|first[- ]ever|"
    r"(?:all|every) (?:relevant |published |available )?(?:studies|papers|literature) worldwide|"
    r"no (?:prior |previous )?(?:research|studies|work) (?:exists?|anywhere|worldwide)|100\s*%\s*recall", re.I)
NEGATED = re.compile(
    r"并非|不(?:是|可|能|代表|主张|声称|保证|宣称|认定|等于|等同|证明|意味|作|足|宜|含|涉及)|"
    r"未(?:能|做|达|曾|声称|宣称|主张|证明|验证|知|必)|没有|不能|无法|难以|避免|无从|不得|勿|"
    r"\b(?:no|not|never|cannot|without|avoid|neither|doesn['’]t|isn['’]t)\b", re.I)


def check_claims(clause, path, warnings):
    """Keep a disclaimer across a list of claims but stop at an affirmative clause."""
    previous, negated = 0, False
    for claim in OVERCLAIM.finditer(clause):
        gap = clause[previous:claim.start()]
        before = re.split(r"[，,]|但是?|然而|\b(?:but|yet)\b", gap, flags=re.I)[-1][-60:]
        negated = bool(NEGATED.search(before) or re.search(r"[未不]$", before)) or (negated and bool(re.fullmatch(
            r"(?:[\s，,、/或与及和]|以及|and|or|nor)*", gap, re.I)))
        previous = claim.end()
        after = clause[previous:previous + 30]
        attributed = ("实验" in claim[0] or "experiment" in claim[0].lower()) and re.search(
            r"作者|原论文|原文报告|文献报道|the authors", before, re.I)
        if not negated and not attributed and not re.match(
                r"\s*(?:与否)?(?:尚?未|不可|无法|尚待|尚不明确|不明|不成立|(?:is |are )?not\b)", after, re.I):
            warnings.append(f"[overclaim] {path}: {claim[0]}")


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


def location(node, inherited):
    """Recognize physical page spans, text line spans and case-embedded record paths."""
    for k in ("page", "page_number", "pages", "页码", "页", "locator", "定位"):
        if k not in node:
            continue
        raw = node[k]
        if isinstance(raw, list) and len(raw) == 2 and all(re.fullmatch(r"[0-9]+", str(x)) for x in raw):
            return f"{raw[0]}-{raw[1]}"
        value = str(raw).strip()
        if value == "$" or value.startswith("$/"):
            return value
        lines = re.search(r"第\s*(\d+)(?:\s*[-–—至]\s*(\d+))?\s*行", value)
        if lines:
            return "L" + lines[1] + ("-" + lines[2] if lines[2] else "")
        match = re.search(r"(?i)(?<![a-z])(?P<mark>pp?\.?|pages?|第|L)\s*"
                          r"([0-9]+)(?:\s*[-–—至]\s*(?:L|p\.?)?\s*([0-9]+))?", value)
        if match:
            return ("L" if match[1].upper() == "L" else "") + match[2] + (
                "-" + match[3] if match[3] else "")
        if k not in ("locator", "定位") and re.fullmatch(r"[0-9]+(?:\s*[-–—至]\s*[0-9]+)?页?", value):
            return "-".join(re.findall(r"[0-9]+", value))
    return inherited


def quote_matches(q, name, pages):
    """Never join one source to another or bridge an unreadable page."""
    for page, text in pages[name].items():
        if q in text:
            yield page, page
        if page.isdigit() and str(int(page) - 1) in pages[name] and len(q) > 1:
            previous = str(int(page) - 1)
            left = pages[name][previous][1-len(q):]
            right = text[:len(q)-1]
            if left and right and q in left + right:
                yield previous, page


def json_location(name, locator, originals, embedded):
    """Restrict a quote to the cited JSON value, including an embedded case row."""
    try:
        if name == "case.json":
            root = next(k for k in embedded if locator == k or locator.startswith(k + "/"))
            value = json.loads(embedded[root])
        else:
            root = "$"
            value = json.loads("\f".join(p["text"] for p in originals[name]))
        for part in locator[len(root):].split("/")[1:]:
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list) and part.isdigit():
                value = value[int(part)]
            elif isinstance(value, dict):
                value = value[part]
            else:
                return ""
        return searchable(name, json.dumps(value, ensure_ascii=False))
    except (ValueError, IndexError, KeyError, StopIteration, RecursionError):
        return ""


def first_field(obj, *keys):
    return next((obj[k] for k in keys if k in obj), None)


def count(value):
    if isinstance(value, list):
        return len(value)
    if type(value) is int or isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,15}", value):
        return int(value)
    return None


def identifiers(value):
    if isinstance(value, list) and all(type(v) in (str, int) for v in value):
        return [str(v) for v in value]


def inspect_topics(cell, size, members, path, warnings):
    topics = first_field(cell, "topics", "topic_shares", "topic_n", "主题", "主题占比")
    if not isinstance(topics, (dict, list)):
        return
    for label, info in (topics.items() if isinstance(topics, dict) else enumerate(topics)):
        here = f"[slice] {path}.topics[{label}]"
        if type(info) is int and "topic_n" in cell:
            info = {"n": info}
        if isinstance(info, str) and re.fullmatch(r"\d+\s*/\s*\d+", info):
            n, total = info.split("/")
            info = {"n": n.strip(), "N": total.strip()}
        if not isinstance(info, dict):
            continue
        n = count(first_field(info, "n", "count", "numerator", "分子"))
        denom = count(first_field(info, "N", "denominator", "total", "分母"))
        ids = identifiers(first_field(info, "ids", "member_ids"))
        if denom is not None and denom != size:
            warnings.append(f"{here} 分母 {denom} 与本期 N={size} 不符")
        if n is not None and not 0 <= n <= size:
            warnings.append(f"{here} 分子 {n} 不在 0..{size}")
        if ids is not None and (len(ids) != len(set(ids)) or n is not None and n != len(ids)
                                or members is not None and not set(ids).issubset(members)):
            warnings.append(f"{here} 主题成员与分子或本期 ID 不符")
        pct = info.get("share_pct")
        if type(pct) in (int, float) and (not size or not 0 <= pct <= 100 or
                n is not None and abs(pct - 100 * n / size) > 0.501):
            warnings.append(f"{here} 占比与 n/N 不符，空窗占比应留空")


def inspect_slices(obj, path, warnings):
    """Reconcile only comparable denominators within one analysis or date scenario."""
    keys = {"annual": ("annual", "year_counts", "annual_counts", "yearly", "yearly_counts", "年度分布", "逐年"),
            "windows": ("windows", "window_counts", "time_windows", "time_slices", "时间窗", "分窗")}
    if isinstance(obj.get("counts"), dict) and obj["counts"] and all(
            re.fullmatch(r"[0-9]{4}", k) for k in obj["counts"]):
        keys["annual"] += ("counts",)
    if not any(k in obj for group in keys.values() for k in group):
        return
    included = identifiers(first_field(obj, "included_ids", "study_ids", "纳入ID", "included_studies"))
    total = count(first_field(obj, "included_count", "total_studies", "included_total",
                              "n_included", "纳入数", "纳入研究数", "included_studies", "included_records",
                              "total", "N", "record_count", "total_records", "记录总数"))
    if included is not None:
        if len(included) != len(set(included)) or total is not None and total != len(included):
            warnings.append(f"[slice] {path} 纳入 ID 重复或与纳入总数不符")
        total = len(included)
    unknown = first_field(obj, "unknown_year", "undated", "unknown_year_count", "缺年")
    annual = {}
    for section, aliases in keys.items():
        table = first_field(obj, *aliases)
        if not isinstance(table, (dict, list)):
            continue
        outside = obj.get("outside_" + section)
        extras = [x for x in (unknown, outside) if x is not None]
        n = sum(count(x) or 0 for x in extras)
        ids = [s for x in extras for s in identifiers(x) or []]
        known = all(not count(x) or identifiers(x) is not None for x in extras)
        counted = True
        intervals = []
        for index, cell in (table.items() if isinstance(table, dict) else enumerate(table)):
            where = f"{path}.{section}[{index}]"
            if not isinstance(cell, dict):
                if isinstance(cell, list) and section == "windows":
                    # Robustness reports can list just the two window boundaries.
                    counted = False
                    continue
                cell = {"n": cell}
            members = identifiers(first_field(cell, "ids", "member_ids", "study_ids", "成员"))
            size = count(first_field(cell, "n", "N", "count", "total", "数量", "篇数"))
            if members is not None:
                if size is not None and size != len(members):
                    warnings.append(f"[slice] {where} N={size} 与成员数 {len(members)} 不符")
                ids.extend(members)
                if size is None:
                    size = len(members)
            elif size != 0:
                known = False
            if size is None:
                counted = False
                continue
            if size < 0:
                warnings.append(f"[slice] {where} 计数为负")
            n += size
            inspect_topics(cell, size, members, where, warnings)
            if section == "annual":
                year = count(cell.get("year", cell.get("start", index if isinstance(table, dict) else None)))
                if year is not None and 1000 <= year <= 9999:
                    if year in annual:
                        warnings.append(f"[slice] {where} 年份 {year} 重复")
                    annual[year] = size, members
            else:
                a, b = count(cell.get("start")), count(cell.get("end"))
                if a is None or b is None:
                    continue
                intervals.append((a, b))
                if a > b or b - a + 1 > len(annual):
                    continue
                yearly = [annual[y] for y in range(a, b + 1) if y in annual]
                if len(yearly) == b - a + 1:
                    if size != sum(k for k, _ in yearly):
                        warnings.append(f"[slice] {where} N={size} 与 {a}-{b} 年度加和不符")
                    if members is not None and all(group is not None for _, group in yearly):
                        if set(members) != {i for _, group in yearly for i in group}:
                            warnings.append(f"[slice] {where} 成员与 {a}-{b} 年度 ID 不符")
        intervals.sort()
        if any(a > b or i and a <= intervals[i-1][1] for i, (a, b) in enumerate(intervals)):
            warnings.append(f"[slice] {path}.{section} 检查时间窗倒置或重叠")
        if len(set(ids)) != len(ids):
            warnings.append(f"[slice] {path}.{section} 成员重复，检查切片边界与去重")
        if counted:
            if total is not None and total != n:
                warnings.append(f"[slice] {path}.{section} 加和含缺年、窗外为 {n}，应为 {total}")
            elif total is None:
                total = n
            if known:
                if included is not None and set(included) != set(ids):
                    warnings.append(f"[slice] {path}.{section} 切片、缺年、窗外 ID 与纳入集合不一致")
                elif included is None:
                    included = ids


def inspect_stages(value, path, warnings):
    """Look for a selection and its rationale within each named stage."""
    names = ("stage", "name", "phase", "阶段")
    if isinstance(value, dict):
        value = [value] if any(k in value for k in names) else list(value.values())
    if not isinstance(value, list):
        return False
    reasons = ("reason", "rationale", "selection_reason", "selection_criteria", "selection_basis",
               "criteria", "why", "入选理由", "入选口径", "入选依据", "依据")

    def stated(item):
        if isinstance(item, str):
            return item.strip().casefold() not in ("", "none", "n/a", "无", "暂无", "未提供")
        return bool(item) or type(item) is int

    for i, stage in enumerate(value):
        if not isinstance(stage, dict):
            warnings.append(f"[stage] {path}[{i}] 需核对阶段对应的代表作与入选理由")
            continue
        name = first_field(stage, *names) or i
        reps = first_field(stage, "representatives", "representative_works", "representative",
                           "representative_papers", "representative_ids", "selected", "代表作", "代表性工作")
        choices = reps if isinstance(reps, list) else [reps]
        has_id = any(stated(first_field(rep, "id", "study_id", "record_id", "title", "work", "paper_id",
                                        "citation", "文献", "题名") if isinstance(rep, dict) else rep)
                     for rep in choices)
        if not has_id:
            warnings.append(f"[stage] {path}[{name}] 缺代表作，若无证据请注明未覆盖原因")
        elif not stated(first_field(stage, *reasons)) and not all(
                isinstance(rep, dict) and stated(first_field(rep, *reasons)) for rep in choices):
            warnings.append(f"[stage] {path}[{name}] 需说明代表作入选口径或理由")
    return bool(value)


def inspect_evidence(data, markdown, corpus, warnings):
    pages, names, years, mentions = source_index(corpus)
    if not pages:
        warnings.append("[quote] 无可用分页原文，请核对原始材料")
    if not years:
        warnings.append("[year] 缺可核实发表年，需人工复查")
    seen, checked, signals = set(), set(), []
    staged = False
    originals = {s["path"]: s["pages"] for s in corpus.get("sources", [])}
    embedded = {item["locator"]: item["text"] for item in corpus.get("case_records", [])}
    row_locations = {}
    for record in corpus.get("records", []):
        row_locations.setdefault(record.get("source"), set()).add(record.get("locator"))
    lines = {}

    def check_quote(raw, source, page, path):
        q = compact(raw.strip(' \n“”"「」'))
        if not q or not pages or (source, page, q) in seen:
            return
        seen.add((source, page, q))
        files = ({source} if source in pages else names.get(source, set())) if source else set(pages)
        if not source and QUOTE_KEY.search(path):
            warnings.append(f"[quote] {path}: 缺来源，需补原件定位")
        if source and not files:
            warnings.append(f"[quote] {path}: 未识别来源 {source}")
        elif source and len(files) > 1:
            warnings.append(f"[quote] {path}: {source} 对应多份材料，请用完整相对路径")
        elif source and not page and any(
                len(pages[f]) > 1 or len(row_locations.get(f, ())) > 1 for f in files):
            warnings.append(f"[quote] {path}: {source} 缺页码或记录路径")

        pointer = page.startswith("$")
        if pointer and any(q in json_location(f, page, originals, embedded) for f in files):
            return
        span = re.fullmatch(r"(L?)([0-9]+)(?:-([0-9]+))?", page)
        if span:
            a, b = int(span[2]), int(span[3] or span[2])
            if span[1]:
                for f in files:
                    if f not in lines:
                        lines[f] = "\f".join(p["text"] for p in originals.get(f, [])).splitlines()
                    if 1 <= a <= b <= len(lines[f]) and q in searchable(f, "\n".join(lines[f][a-1:b])):
                        return
        alternatives = []
        for f in sorted(files) + sorted(set(pages) - files):
            for first, last in quote_matches(q, f, pages):
                if f in files and (not page or first == last == page or (
                        span and not span[1] and first.isdigit() and a <= int(first) <= int(last) <= b)):
                    if first != last and not page:
                        warnings.append(f"[quote] {path}: 跨页 {f} p.{first}-{last}，核实连续性并补页码")
                    return
                if len(alternatives) < 3:
                    if f not in files:
                        reason = "跨源"
                    elif pointer:
                        reason = "核对 JSON 路径"
                    else:
                        reason = "核对行号" if page.startswith("L") else "跨页"
                    where = (first if not first.isdigit() else "p." + first) + (
                        "-" + last if last != first else "")
                    alternatives.append(f"{reason} {f} {where}")
            if f not in files and alternatives:
                break
        hint = "；候选 " + "，".join(alternatives) if alternatives else "；全库未命中"
        warnings.append(f"[quote] {path}: {source} {page} 未逐字命中 {raw[:70]}{hint}")

    def visit(node, path, key="", source="", page="", planned=False):
        nonlocal staged
        planned = planned or bool(PROTOCOL.search(key))
        if not planned and not path.endswith("]") and key in (
                "stages", "phases", "evolution_stages", "core_stages", "stage_matrix", "阶段", "演化阶段", "核心阶段"):
            staged = inspect_stages(node, path, warnings) or staged
        if key and node and not planned and not re.search(r"unknown[_-]year", key, re.I) and not (
                isinstance(node, str) and
                node.strip().casefold() in ("", "none", "n/a", "na", "null", "无", "暂无")):
            signals.append(re.sub(r"[_-]+", " ", key))
        if isinstance(node, dict):
            if not planned:
                inspect_slices(node, path, warnings)
            loc = next((node[k] for k in ("fulltext", "source_file", "file", "filename", "path",
                                         "source", "source_id", "record_id", "文件", "来源")
                        if isinstance(node.get(k), str)), "")
            current = re.sub("^/input/", "", loc.replace("\\", "/")) if loc else source
            page = location(node, page if current == source else "")
            source = current
            for name, value in node.items():
                visit(value, f"{path}.{name}", name, source, page, planned)
        elif isinstance(node, list):
            for i, child in enumerate(node):
                visit(child, f"{path}[{i}]", key, source, page, planned)
        elif isinstance(node, (str, int, float)):
            text = str(node)
            if QUOTE_KEY.search(key):
                check_quote(text, source, page, path)
            # Study IDs may themselves contain four-digit strings.
            if (re.search(r"(?:^|_)ids?$", key, re.I) or ".by_direction." in path or
                    key in ("unknown_year", "outside_windows", "outside_annual", "excluded")):
                return
            if not planned and (re.search(r"year|年份|发表年", key, re.I) or key in ("date", "日期")):
                checked.update(YEAR.findall(text))
            if not isinstance(node, str) or QUOTE_KEY.search(key):
                return
            if text.strip() and not planned and key != "warnings":
                signals.append(text)
            for line in text.splitlines():
                for match in QUOTE.finditer(line):
                    prefix = re.split("[。！？；;]", line[:match.start()])[-1]
                    cited_text = next(s for s in match.groups() if s)
                    if not planned and not PROTOCOL.search(prefix) and re.search(r"\w", cited_text):
                        file, where = source, page
                        if path == "trend_analysis.md":
                            context = QUOTE.sub("", line)
                            cited = [f for f in pages if f in context]
                            if len(cited) > 1:
                                local = QUOTE.sub("", line[:match.start()])
                                preceding = [f for f in cited if f in local]
                                if preceding:
                                    cited = [max(preceding, key=local.rfind)]
                                    context = local
                            if len(cited) == 1:
                                file = cited[0]
                                where = location({"locator": context.rpartition(file)[2]}, "")
                        check_quote(cited_text, file, where, path)
                for clause in re.split(r"[。！？；\n;]|(?<!\d)\.(?=\s)", line):
                    check_claims(clause, path, warnings)
                    if not planned and not PROTOCOL.search(clause) and not re.search(
                            r"id$|source|file|path|doi|url|^warnings$", key, re.I):
                        checked.update(YEAR.findall(AUDIT_DATE.sub("", QUOTE.sub("", clause))))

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
    if not staged and not (any(re.search(r"代表作|代表性工作|representative", t, re.I) for t in signals)
                           and any(re.search(r"入选|选作|取舍|rationale|criteria", t, re.I) for t in signals)):
        warnings.append("[stage] 请逐阶段核对代表作、入选口径及未覆盖缘由")
    levels = {"材料事实": r"事实|原文报告|材料显示|\bfacts?\b|\bobservations?\b",
              "推断": r"推断|推论|推测|合理解释|\binferences?\b|\binterpretations?\b",
              "未知": r"未知|无法确定|尚不明确|不能确定|无法判断|\bunknowns?\b|\bunresolved\b"}
    missing_levels = [level for level, rx in levels.items() if not any(
        re.search(rx, t, re.I) for t in signals)]
    if missing_levels:
        warnings.append("[certainty] 需区分材料事实、推断和未知，未识别 " + "、".join(missing_levels))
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
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError, OverflowError) as exc:
        warnings.append(f"[corpus] 请人工复核证据 {exc}")
    report["warnings"] = list(dict.fromkeys(warnings))
    try:
        target = args.work.resolve() / "delivery_check.json"
        output = args.out.resolve()
        if output in target.parents or target.is_symlink() or (
                target.exists() and (not target.is_file() or target.stat().st_nlink > 1)):
            raise OSError("report path must be a separate work file outside output")
        # Also guard the reverse alias: a deliverable linking to the work report.
        for item in output.rglob("*"):
            if item.is_symlink() and (item.resolve() == target or item.resolve() in target.parents):
                raise OSError("output links to the report path")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError, RuntimeError) as exc:
        report["warnings"].append(f"[report] {exc}")
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
