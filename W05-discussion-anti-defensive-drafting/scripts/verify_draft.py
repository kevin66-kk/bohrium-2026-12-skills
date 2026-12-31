"""Read a single draft and optional deliverables. Write only delivery_check.json."""
from collections import Counter, defaultdict
import hashlib
from itertools import combinations
import json
from pathlib import Path, PurePosixPath
import re
import sys

sys.dont_write_bytecode = True
from inspect_discussion_case import (POINT_KEY, STAGE, UNIT, boundary_concepts, direction, group_names,
                                     inside, interval_type, is_negative, normal,
                                     p_values, quantities, sample_sizes, write_report)


HEDGE = r"(?:或许|也许|大概|似乎|可能(?:会)?|有可能|(?:在)?一定程度上|初步|有限度地|倾向于认为|不排除|尚有可能)"
STYLE = {
    "stacked_hedge": (HEDGE + r"[\s、，,]*(?:仅|只|还|仍|也|只是|仅仅|可以|地|能|较为|存在)?[\s、，,]*" + HEDGE +
                      r"|\b(?:may|might|could|perhaps|possibly)\s+(?:also\s+)?(?:possibly|perhaps|potentially|might|may)\b"),
    "strawman": (r"并?非万能|不是万能|(?:不(?:可能|能|足以|会)|无法)(?:彻底|完全|一举)?解决(?:所有|一切|全部)"
                 r"|\b(?:not|never) (?:a )?(?:panacea|cure[- ]all)\b"
                 r"|\b(?:cannot|can't|can not|does not|could not) (?:fully )?solve (?:all\b|every\b|everything\b)"),
    "empty_disclaimer": (r"值得(?:特别)?注意的是|应(?:当)?承认的是|(?:有必要|必须|需要|仍需|应当)(?:格外|特别|十分)?谨慎(?:地)?(?:指出|强调|说明|看待|解读)"
                         r"|(?:虽然|尽管)(?:这些|上述|本研究的)?(?:结果|发现)令人鼓舞"
                         r"|(?:尚|仍)?不能(?:轻易|贸然|过早)(?:下|得出)(?:任何|明确|最终|确切)?(?:定论|结论)"
                         r"|(?:存在|仍有|尚有|考虑到|鉴于)(?:诸多|许多|各种|种种|不可避免的)+(?:局限|不足|限制)"
                         r"|(?:以免|为避免)过度解读|读者须(?:极其|十分|格外)?谨慎解读"
                         r"|\bit (?:is worth noting|(?:should|must) be (?:cautiously )?(?:noted|acknowledged)(?: with caution)?) that\b"
                         r"|\b(?:while|although) these (?:findings|results) are encouraging\b"
                         r"|\b(?:many|numerous|countless|various) (?:inevitable )?(?:limitations|shortcomings)\b"
                         r"|\b(?:with|exercise) (?:extreme|great|the utmost) caution\b"),
    "generic_future": (r"(?:未来|今后|后续|仍|尚|还|有待|需)[仍还尚需有待要通过开展进行用依靠在进一步的]*"
                       r"(?:更多|更大(?:规模)?|大样本|更多大样本|多中心|更大样本|进一步的?)*"
                       r"(?:的)?(?:相关)?(?:研究|实验|数据|样本|证据)(?:来|加以|予以|以|去|进一步|的)*"
                       r"(?:证实|验证|确认|检验|支持|探讨|探索)(?:上述|这些|该|本研究的)?(?:结果|发现|结论)?(?=[，。；,.!！\s]|$)"
                       r"|(?:未来|后续|仍|尚|还)(?:仍|尚|还)?需(?:要)?(?:进一步)?验证[。.]"
                       r"|(?:more|further) research is needed(?=\s*[.!]|$)"
                       r"|大规模[、，,\s]*多中心[、，,\s]*随机"
                       r"|\blarge[-‑– ]scale[,\s]+multi[- ]?cent(?:er|re)[,\s]+randomi[sz]ed\b"),
    "inference_risk": (r"(?:不显著|未检出(?:显著)?差异|阴性结果)[，, ]*(?:即|就|因此|说明|证明|意味着|表明|故)+"
                       r"(?:两组|二者|完全|干预|并)?(?:相同|等效|无效|无差异|没有差异|不存在差异)"
                       r"|(?:未报告|未提及)[^，。；\n]{0,12}[，, ]*(?:因此|可见|说明|证明|故)(?:该研究|本研究)?未"
                       r"|(?<!未能)(?<!未)(?<!不能)(?<!难以)(?<!无法)(?<!没有)(?<!不足以)"
                       r"(?:排除|检出)了?(?:任意|一切|所有)(?:大小的|规模的)?效应"
                       r"|\b(?:non[- ]?significant|not significant|null result)\b[^.;\n]{0,45}"
                       r"\b(?:proves?|demonstrates?|implies|confirms?) (?:equivalence|no effect)\b"),
}
META = (r"(?im)^\s*(?:[#>*\-]+\s*)?(?:好的[，,。!！]|当然(?:可以)?[，,。!！]|以下(?:是|为|给出)|这是(?:为您|一份)|"
        r"讨论(?:正文|初稿|部分)?(?:[：:]|\s*$)|(?:自评|自查|自检|改动|修改说明|核对|来源表|来源对照|证据表|字数|运行记录|检查结果)"
        r"(?:表|说明|清单|结果)?(?:[：:\s|（(]|$)|here (?:is|are)\b|(?:sure|certainly)[,!]"
        r"|(?:discussion(?: draft)?|checklist|word count|self[- ](?:assessment|evaluation)|sources?)(?:\s*$|\s*:))"
        r"|^\s*\|.+\|.*$|\x60{3}|^\s*~{3}|(?:全文|正文|共|约)\s*\d+\s*字\s*[）)]?\s*$"
        r"|\(?\b\d+\s+words\)?\s*$|/app/(?:work|output)/|^\s*(?:[-*#>]+|\d+[.)])\s+\S")
JSON_LEAK = r'[\[{]\s*(?:[{\[]\s*)?["“\x27][^"”\x27\r\n]*["”\x27]\s*[:：,}\]]|[{\[]\s*[}\]]|"(?:discussion|result|case_id|output_mode|self_eval|text)"\s*:'
CI_LABEL = r"(?:置信区间|CI(?![a-z])|confidence interval)"
BAND_LABEL = rf"(?:{CI_LABEL}|IQR(?![a-z])|四分位|interquartile)"
BREAK = re.compile(r"[。；！？;!?\n]+|[.](?=\s|$)")
FUTURE = re.compile(
    r"计划|拟[在于将开展用通过比较]|下一步|将在|我们将|后续|今后|未来|建议|可(?:在|进一步|考虑|通过)|有待"
    r"|\b(?:plan(?:s|ned)?|intend(?:s)?|next|will|future|propos\w+|should|recommend\w+|suggest\w*|(?:is|are) needed)\b", re.I)
COMMIT = re.compile(r"我们将|计划|团队将|作者将|\b(?:will|plan(?:s|ned)? to|intend(?:s)? to)\b", re.I)
LIMITATION = re.compile(
    r"不能排除|无法排除|不排除|不足|未(?:能|做|设置|考虑|控制|测量|测|匹配|纳入|校正|调整|记录)|缺乏|存在|可能受"
    r"|或许|局限|缺陷|偏[差倚]|影响了|混杂|干扰|风险|所限|受制于"
    r"|\b(?:limitation\w*|weakness\w*|bias\w*|confound\w*|flaws?|deficien\w*|unmeasured|uncontrolled|"
    r"unaccounted|unadjusted|may have|might have|could have|(?:rule[ds]?|ruling) out|excluded|"
    r"(?:did not|failed to) (?:adjust|control|measure|account))\b", re.I)


def finding(code, detail):
    return {"code": code, "detail": detail}


def location(row):
    return {key: row[key] for key in ("source", "at", "status") if key in row}


def sentences(text):
    return [s.strip() for s in BREAK.split(text) if s.strip()]


def phrase(text):
    return re.sub(r"[\W_]", "", normal(text).casefold()).replace("centre", "center").replace("randomised", "randomized")


def style_checks(text, errors, warnings, brief=None):
    for code, rule in (("json_leak", JSON_LEAK), ("meta_or_table", META)):
        m = re.search(rule, text)
        if m:
            errors.append(finding(code, m[0].strip()))
    materials = None
    for code, rule in STYLE.items():
        hits = {m[0] for m in re.finditer(rule, text, re.I)}
        if hits and brief and code in ("generic_future", "empty_disclaimer"):
            if materials is None:
                materials = "\n".join(phrase(r["text"]) for r in brief.get("anchors", []))
            hits = {h for h in hits if phrase(h) not in materials}
        if hits:
            warnings.append(finding(code, sorted(hits)))
    clauses = Counter(re.sub(r"^(?:但|然而|不过|且|因此|同时|此外|本研究|我们|仍然|也)+", "", x.strip().lower())
                      for s in sentences(text) for x in re.split("[，,]", s))
    repeated = [c for c, n in clauses.items() if n > 1 and len(c) >= 4 and
                re.search(r"局限|谨慎|不足|样本量|有限|未能|仍需|尚需|尚未|不能|无法|有待|仅限|限制"
                          r"|\b(?:limited|limitations?|caution|small sample|cannot|bias)\b", c)]
    # Repeated caveats can change wording. Avoid grouping unrelated endpoints
    # merely because both have an interval or an inconclusive result.
    seen = set()
    for paragraph in re.split(r"\n\s*\n", text):
        themes = {concept for s in sentences(paragraph) if not FUTURE.search(s)
                  for concept in boundary_concepts(s)}
        themes &= {"single_center", "nonrandom", "retrospective", "sample_limit"}
        repeated.extend(sorted(themes & seen))
        seen.update(themes)
    if repeated:
        warnings.append(finding("repeated_caveat", repeated))


STOP = set(("this that these those their they them with without from between into whether could might would "
            "been have were there more further question pending unverified confirmed author future study work plan "
            "step next suggest recommendation result group test effect impact affect explain influence change "
            "limitation bias confounding possible other factor control consider examine assess").split())


def topics(text):
    """Lexical hints, excluding stock question and disclaimer wording."""
    text = re.sub(r"待核实?|未核实?|是否|会不会|不能排除|无法排除|可能|或许|影响|结果|导致|未报告|未测量|未控制"
                  r"|存在|局限|偏倚|其他|因素|研究|问题|作者|计划|下一步|建议|后续|验证|检验|比较|我们|进一步", " ", text)
    terms = {w[:-1] if w.endswith("s") and w[:-1] in STOP else w
             for w in re.findall(r"[a-z]{4,}", text.lower())} - STOP
    for word in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


def outline_checks(parts, brief, warnings):
    rows = brief.get("anchors", [])
    questions = brief.get("unverified_outline_questions", [r for r in rows if r["status"] == "待核"])
    steps = brief.get("author_next_steps", [])
    approved = {(r["source"], r["at"], r["text"]) for r in steps}
    candidates = questions + [r for r in rows if r["status"] == "建议"
                              and (r["source"], r["at"], r["text"]) not in approved]
    support = brief.get("verified_facts", []) + brief.get("real_boundaries", []) + steps
    known = topics("\n".join(r["text"] for r in support))
    concerns = [(s, topics(s) - known) for s in parts if LIMITATION.search(s) or COMMIT.search(s)]
    for row in candidates:
        topic = topics(row["text"]) - known
        for s, terms in concerns:
            if topic & terms:
                warnings.append(finding("outline_attribution", {
                    **location(row), "draft": s, "terms": sorted(topic & terms),
                    "check": "回查提纲疑问或建议，须有独立依据才可写成局限或计划"}))
                break

    present = set(boundary_concepts("\n".join(parts)))
    missing = {}
    for row in brief.get("real_boundaries", []):
        for concept in sorted(set(row.get("concepts", [])) - present):
            missing.setdefault(concept, location(row))
    if missing:
        warnings.append(finding("missing_boundary", missing))

    next_steps = [s for s in parts if FUTURE.search(s)]
    covered = topics("\n".join(next_steps))
    for row in steps:
        topic = topics(row["text"])
        if not next_steps or (topic and not topic & covered):
            warnings.append(finding("missing_next_step", {**location(row), "text": row["text"]}))


def point_pairs(text):
    """Bind an estimate only to its immediately following interval."""
    result = []
    for part in sentences(text):
        for match in re.finditer(rf"(?:[\d.]+\s*%\s*)?(?:{BAND_LABEL}|可信区间|置信限)", normal(part), re.I):
            prefix, tail = match.string[:match.start()], match.string[match.start():]
            if not re.search(r"\d\s*(?:" + UNIT + r")?[\s,(、:]*$", prefix, re.I):
                continue
            before = quantities(prefix)[0]
            pairs = quantities(tail)[1]
            if len(pairs) > 1 and re.search(r"分别|respectively", tail, re.I):
                values = quantities(prefix.rsplit("分别", 1)[-1])[0]
                if "分别" in prefix and len(values) == len(pairs):
                    result.extend(zip(values, map(tuple, pairs)))
            elif before and pairs:
                result.append((before[-1], tuple(pairs[0])))
    return result


def compact_pairs(text):
    """Read adjacent estimate (lo–hi) cells, including repeated table columns."""
    for m in re.finditer(r"([\d.+-]+\s*(?:" + UNIT + r")?)\s*[(\[]([^()\[\]]+)[)\]]", normal(text), re.I):
        before = quantities(m[1])[0]
        bands = quantities("[" + m[2] + "]")[1]
        if before and len(bands) == 1 and not re.search(r"95%|p\s*[<=>]", m[2], re.I):
            yield before[-1], tuple(bands[0])


def contrast(groups, text):
    # In a fronted "compared with B, A ..." B is the reference.
    order = [g.lower() for g in groups]
    if len(order) == 2 and re.search(r"(?:与|同|较|相对|相比于|比起|compared (?:with|to)|relative to)\s*(?:the\s+)?"
                                     + re.escape(order[0]) + r"\s*(?:相比|比较|而言|[,，])", text, re.I):
        order.reverse()
    return order


def draft_facts(parts):
    """Keep sentence-level numbers, but split mixed directional comparisons."""
    for s in parts:
        sign = direction(s)
        pieces = [s] if sign else re.split(r"[,，]", s)
        for piece in pieces:
            d = sign or direction(piece)
            if d:
                yield piece, contrast(group_names(piece), piece), d, set(quantities(piece)[0])


def bindings(parts):
    """Unambiguous one-group statements only. Shared denominators stay unbound."""
    result = defaultdict(set)
    for s in parts:
        for clause in re.split(r"[,，、]|以及|和|\band\b", s):
            names = group_names(clause)
            if len(names) == 1:
                result[names[0].lower()].update(quantities(clause)[0])
    return result


def outcome_terms(sentence):
    """Look for endpoint names, not shared words like 'significant difference'."""
    cleaned = re.sub(r"未(?:能)?(?:见|检出|发现|观察到|显示|达标?)|不显著|无统计学意义|显著|差异|组间|两组|置信区间"
                     r"|(?:无|没有)(?:明显|统计学意义的?)?|阴性|次要终点"
                     r"|\b(?:differences?|differ|(?:non[- ]?)?significant(?:ly)?|statistically|observed|"
                     r"found|showed|detected|confidence|intervals?|secondary|endpoints?)\b", " ", sentence, flags=re.I)
    return topics(cleaned)


def negative_checks(parts, facts, warnings):
    rows = list({r["text"]: r for r in facts if r.get("negative")}.values())
    if not rows:
        return
    negative = [s for s in parts if is_negative(s)]
    names = outcome_terms("\n".join(negative))
    # A follow-on sentence may report the interval or test of the preceding comparison.
    for i, s in enumerate(parts):
        if i and is_negative(s) and re.match(r"(?:配对)?(?:均差|差值|置信区间|组间差异)|(?:the )?(?:difference|estimate|interval)\b", s, re.I):
            names.update(outcome_terms(parts[i - 1]))
    values = set(quantities("\n".join(negative))[0])
    for row in rows:
        # A single line may carry multiple null results. An unrelated null in
        # another endpoint must not satisfy all of them.
        text = row["text"]
        clauses = [x for x in re.split(r"[,，；;]| and |而", text) if is_negative(x)]
        if len(clauses) < 2:
            clauses = [text]
        for s in clauses:
            terms = outcome_terms(s)
            refs = set(row.get("estimates", [])) | {p.lstrip("<=>") for p in row.get("p_values", [])}
            if len(clauses) > 1:
                refs &= set(quantities(s)[0])
            if not negative or (terms and not terms & names and not refs & values
                                and (refs or len(rows) > 1 or len(clauses) > 1)):
                warnings.append(finding("missing_negative", {**location(row), "text": s}))


def fact_checks(parts, facts, warnings):
    observed = list(draft_facts(parts))
    negative_checks(parts, facts, warnings)
    draft_groups = bindings(parts)
    supported = defaultdict(set)
    for row in facts:
        s = row["text"]
        points = set(row.get("estimates", []))
        groups = contrast(row.get("groups", []), s)
        sign = row.get("direction")
        if sign and not row.get("negative"):
            same = [o for o in observed if points & o[3]]
            if not same and len(groups) == 2:
                same = [o for o in observed if set(groups) == set(o[1])]
            if same:
                # Swapping both verbal order and direction preserves meaning.
                reversed_pair = [len(groups) == 2 and order == groups[::-1] for _, order, _, _ in same]
                if all((o[2] == sign) == rev for o, rev in zip(same, reversed_pair)):
                    code = "group_mismatch" if all(reversed_pair) else "direction_mismatch"
                    warnings.append(finding(code, {**location(row), "source_text": s, "draft": same[0][0]}))
        for group, values in bindings([s]).items():
            supported[group].update(values)
        if len(groups) == 1:
            supported[groups[0]].update(points | set(row.get("sample_sizes", [])))
    # Both values still occur, but in each other's groups.
    for group, other in combinations(sorted(supported.keys() & draft_groups.keys()), 2):
        a, b = supported[group], supported[other]
        x, y = draft_groups[group], draft_groups[other]
        if (a - b - x) & y and (b - a - y) & x:
            warnings.append(finding("group_mismatch", [group, other]))


def band_index(rows):
    """Bind single comparisons only. A sentence can carry both CI and IQR."""
    typed, links = set(), defaultdict(set)
    for row in rows:
        pairs, s = row.get("intervals"), row["text"]
        if not pairs:
            continue
        chunks = re.split(rf"(?={BAND_LABEL})", s, flags=re.I)
        if len(chunks) > 2:
            typed.update((interval_type(c), tuple(b)) for c in chunks[1:] for b in quantities(c)[1])
        elif kind := row.get("interval_type") or interval_type(s):
            typed.update((kind, tuple(b)) for b in pairs)
        if len(pairs) == 1:
            roles = (STAGE.findall(s) or [row.get("stage")], row.get("sample_sizes") or sample_sizes(s),
                     row.get("p_values") or p_values(s), row.get("groups") or group_names(s),
                     re.findall(r"(\d+)%\s*" + CI_LABEL, s, re.I))
            for role, values in zip(("stage", "n", "p", "group", "level"), roles):
                if len(values) == 1 and values[0]:
                    links[role, tuple(pairs[0])].add(values[0].casefold())
    return typed, links


def number_checks(text, parts, brief, warnings):
    numbers, bands, units = quantities(text)
    actual = set(numbers)
    known = set()
    source_units = defaultdict(set)
    source_pairs = defaultdict(set)
    estimates = defaultdict(set)
    rows = brief.get("anchors", [])
    facts = brief.get("verified_facts", [])
    fact_checks(parts, facts, warnings)
    for row in facts:
        if row.get("interval_type") and row.get("intervals"):
            for estimate, pair in compact_pairs(row["text"]):
                source_pairs[pair].add(estimate)
    for row in brief.get("author_next_steps", []):
        known.update(row.get("numbers", []))
    for row in rows:
        if row["status"] in ("待核", "建议"):
            continue
        known.update(row.get("numbers", []))
        if row["status"] != "记录候选":
            continue
        for number, labels in row.get("units", {}).items():
            source_units[number].update(labels)
        if row.get("intervals"):
            for estimate, pair in point_pairs(row["text"]):
                source_pairs[pair].add(estimate)
        parent, _, key = row["at"].split(":L")[0].rpartition("/")
        if POINT_KEY.search(key) and len(row.get("numbers", [])) == 1:
            estimates[(row["source"], parent)].add(row["numbers"][0])
    for row in rows:
        parent = row["at"].rpartition("/")[0]
        points = estimates.get((row["source"], parent))
        if points and row["status"] == "记录候选":
            for pair in row.get("intervals", []):
                source_pairs[tuple(pair)].update(points)
    required = set(brief.get("required_numbers", []))
    missing = sorted(required - actual)
    extra = sorted(actual - known)
    absent = [pair for pair in brief.get("required_intervals", []) if pair not in bands]
    swapped = [[point, pair] for point, pair in sorted(set(point_pairs(text)) | set(compact_pairs(text)))
               if pair in source_pairs and point not in source_pairs[pair]]
    samples = {v for row in facts for v in row.get("sample_sizes", [])}
    # When a value has several roles, an interval endpoint cannot substitute for n.
    other_roles = {n for r in facts for n in r.get("numbers", []) if n not in r.get("sample_sizes", [])}
    missing_n = sorted(samples - set(sample_sizes(text)) - (actual - other_roles))
    missing_p = sorted({v for row in facts for v in row.get("p_values", [])} - set(p_values(text)))
    expected, source = band_index(facts)
    present, draft = band_index({"text": s, "intervals": quantities(s)[1]} for s in parts)
    wrong_types = sorted((k, b) for k, b in expected - present if list(b) in bands)
    # Only flag reciprocal swaps. Missing labels and ambiguous repeats need human review.
    moved = {(role, a, b): pair for role, pair in sorted(source.keys() & draft.keys())
             if len(source[role, pair]) == len(draft[role, pair]) == 1
             for a in source[role, pair] for b in draft[role, pair] if a != b}
    swaps = sorted((k, a, moved[k, a, b], b, moved[k, b, a]) for k, a, b in moved
                   if a < b and (k, b, a) in moved)
    changes = []
    for number, labels in source_units.items():
        if number not in actual:
            continue
        seen = set(units.get(number, []))
        if not seen.intersection(labels) and (seen or labels <= {"%", "‰", "百分点"}):
            changes.append({"value": number, "source": sorted(labels), "draft": sorted(seen)})
    for code, data in (("missing_numbers", missing), ("missing_intervals", absent),
                       ("missing_sample_size", missing_n), ("p_value_mismatch", missing_p),
                       ("interval_type", wrong_types), ("interval_attribution", swaps),
                       ("untraced_numbers", extra), ("unit_mismatch", changes), ("point_interval", swapped)):
        if data:
            warnings.append(finding(code, data))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def file_specs(data, inherited=None):
    """Attach each filename to its own contract, inheriting shared field rules."""
    if isinstance(data, dict):
        spec = {**(inherited or {}), **data}
        for key, value in data.items():
            if re.fullmatch(r".+\.(?:json|txt|md)", key, re.I):
                yield key, {**spec, **(value if isinstance(value, dict) else {})}
            else:
                yield from file_specs(value, spec)
    elif isinstance(data, list):
        for value in data:
            yield from file_specs(value, inherited)
    elif isinstance(data, str) and re.fullmatch(r"[^\r\n<>|:*?]+\.(?:json|txt|md)", data, re.I):
        yield data, inherited or {}


def json_body(obj, spec, name, errors, warnings):
    required = spec.get("required", spec.get("required_fields", []))
    required = [k for k in required if isinstance(k, str)] if isinstance(required, list) else []
    if required and (not isinstance(obj, dict) or any(k not in obj for k in required)):
        errors.append(finding("required_fields", name))
    if isinstance(obj, str) and not required:
        return obj
    if not isinstance(obj, dict):
        return None
    field = next((spec[k] for k in ("body_field", "text_field", "discussion_field", "field")
                  if isinstance(spec.get(k), str)), None)
    if field:
        for key in field.removeprefix("$.").split("."):
            obj = obj.get(key) if isinstance(obj, dict) else None
        return obj
    keys = ("discussion", "discussion_text", "正文", "body", "text", "content", "response", "result")
    for key in [k for k in keys if k in required] or keys:
        if key in obj:
            return obj[key]
    if len(required) == 1 and required[0] in obj:
        return obj[required[0]]
    warnings.append(finding("contract_manual_review", f"{name} 未识别正文字段，请核对契约"))
    return None


def check_files(out, case, brief, draft, errors, warnings):
    contract = brief.get("output_contract")
    if case:
        try:
            obj = read_json(case)
            if isinstance(obj, dict) and obj.get("output_contract"):
                contract = obj["output_contract"]
        except (ValueError, OSError) as exc:
            errors.append(finding("case_unreadable", type(exc).__name__))
    if not contract or contract in ("natural_text", {"mode": "natural_text"}, {"output_mode": "natural_text"}):
        return False
    files = dict(file_specs(contract))
    if not files:
        warnings.append(finding("contract_manual_review", "未识别文件路径，依原契约核查"))
        return False
    for path, spec in sorted(files.items()):
        name = PurePosixPath(path.replace("\\", "/").removeprefix("/app/output/"))
        file = (out / name).resolve()
        name = str(name)
        if not inside(file, out) or not file.is_file():
            errors.append(finding("missing_delivery", name))
            continue
        try:
            if file.suffix.lower() == ".json":
                body = json_body(read_json(file), spec, name, errors, warnings)
            else:
                body = file.read_bytes().decode("utf-8-sig")
            if draft and body != draft:
                errors.append(finding("body_not_matched", name))
        except (ValueError, OSError) as exc:
            errors.append(finding("unreadable_delivery", [name, type(exc).__name__]))
    return True


def length_stats(text, brief):
    unit = brief.get("length_unit") or ("words" if brief.get("language") == "en" else "characters")
    target = brief.get("length_target")
    count = (sum(bool(re.search(r"\w", word)) for word in text.split()) if unit == "words"
             else len(re.sub(r"\s+", "", text)))
    delta = count - min(max(count, target[0]), target[1]) if target else None
    return dict(unit=unit, count=count, target=target, deviation=delta)


def verify(draft, work, out=None, case=None):
    errors, warnings = [], []
    protected = {draft, work / "discussion_brief.json", case}
    if out and inside(work / "delivery_check.json", out):
        raise ValueError("工作报告与交付目录冲突")
    try:
        brief = read_json(work / "discussion_brief.json")
    except (ValueError, OSError) as exc:
        brief = {}
        errors.append(finding("brief_unreadable", type(exc).__name__))
    if brief.get("missing_materials"):
        errors.append(finding("missing_materials", brief["missing_materials"]))
    if brief.get("issues"):
        warnings.append(finding("input_review", brief["issues"]))
    digest = None
    try:
        data = draft.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        raw = data.decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        errors.append(finding("draft_unreadable", type(exc).__name__))
        raw = ""
    text = raw.strip()
    length = length_stats(text, brief)
    if text:
        style_checks(text, errors, warnings, brief)
        if brief:
            parts = sentences(text)
            outline_checks(parts, brief, warnings)
            number_checks(text, parts, brief, warnings)
        if length["deviation"]:
            warnings.append(finding("length_review", length))
    elif draft.is_file():
        errors.append(finding("empty_draft", "没有可核对的正文"))
    checked = out is not None and check_files(out, case, brief, raw, errors, warnings)
    status = "review" if errors or warnings else "ok"
    report = dict(status=status, errors=errors, warnings=warnings, length=length,
                  draft_sha256=digest, file_check_run=checked)
    if brief.get("status") == "review_inputs":
        report.update(status="review_inputs", action="查原文与内嵌附件。确有缺口时明示所缺材料、受影响结论和可写范围，勿补造事实。")
    write_report(work, "delivery_check.json", report, protected)


if __name__ == "__main__":
    import getopt

    usage = "verify_draft.py --draft FILE --work DIR [--out DIR] [--case FILE]"
    try:
        opts, rest = getopt.getopt(sys.argv[1:], "h", ["help", "draft=", "work=", "out=", "case="])
    except getopt.GetoptError as exc:
        sys.exit(f"{exc}\n{usage}")
    if any(k in ("-h", "--help") for k, _ in opts):
        print(usage, __doc__, sep="\n")
        sys.exit()
    paths = {k[2:]: Path(v).resolve() for k, v in opts if v}
    if rest or len(paths) != len(opts) or not {"draft", "work"} <= paths.keys():
        sys.exit(usage)
    verify(**paths)
