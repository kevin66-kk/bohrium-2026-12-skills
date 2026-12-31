"""Read a single draft and optional deliverables. Write only delivery_check.json."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path, PurePosixPath
import re
import sys

sys.dont_write_bytecode = True
from inspect_discussion_case import UNIT, inside, normal, quantities, write_report


HEDGE = r"(?:或许|也许|大概|似乎|可能(?:会)?|有可能|(?:在)?一定程度上|初步|有限度地|倾向于认为|不排除|尚有可能)"
STYLE = {
    "stacked_hedge": (HEDGE + r"[\s、，,]*(?:仅|只|还|仍|也|只是|仅仅|可以|地|能|较为|存在)?[\s、，,]*" + HEDGE +
                      r"|(?:may|might|could)\s+(?:possibly|perhaps|potentially)\b"),
    "empty_disclaimer": (r"值得(?:特别)?注意的是|(?:有必要|必须|需要|仍需|应当)(?:格外|特别|十分)?谨慎(?:地)?(?:指出|强调|说明|看待|解读)"
                         r"|(?:尚|仍)?不能(?:轻易|贸然|过早)(?:下|得出)(?:任何|明确|最终|确切)?(?:定论|结论)"
                         r"|(?:存在|考虑到|鉴于)(?:诸多|许多|各种|种种|不可避免的)(?:局限|不足|限制)"
                         r"|(?:以免|为避免)过度解读|it (?:should|must) be (?:cautiously )?noted that"),
    "generic_future": (r"(?:未来|今后|后续|仍|尚|还|有待|需)[仍还尚需有待要通过开展进行用依靠在进一步的]*"
                       r"(?:更多|更大(?:规模)?|大样本|更多大样本|多中心|更大样本|进一步的?)*"
                       r"(?:的)?(?:相关)?(?:研究|实验|数据|样本|证据)(?:来|加以|予以|以|去|进一步|的)*"
                       r"(?:证实|验证|确认|检验|支持|探讨|探索)(?:上述|这些|该|本研究的)?(?:结果|发现|结论)?(?=[，。；,.!！\s]|$)"
                       r"|(?:未来|后续|仍|尚|还)(?:仍|尚|还)?需(?:要)?(?:进一步)?验证[。.]"
                       r"|(?:more|further) research is needed[. ]*$"),
    "inference_risk": (r"(?:不显著|未检出(?:显著)?差异|阴性结果)[，, ]*(?:即|就|因此|说明|证明|意味着|表明|故)+"
                       r"(?:两组|二者|完全|干预|并)?(?:相同|等效|无效|无差异|没有差异|不存在差异)"
                       r"|(?:未报告|未提及)[^，。；\n]{0,12}[，, ]*(?:因此|可见|说明|证明|故)(?:该研究|本研究)?未"
                       r"|(?<!未能)(?<!未)(?<!不能)(?<!难以)(?<!无法)(?<!没有)(?<!不足以)"
                       r"(?:排除|检出)了?(?:任意|一切|所有)(?:大小的|规模的)?效应"),
}
META = (r"(?im)^\s*(?:[#>*\-]+\s*)?(?:好的[，,。!！]|当然(?:可以)?[，,。!！]|以下(?:是|为|给出)|这是(?:为您|一份)|"
        r"讨论(?:正文|初稿|部分)?[：:\s]*$|(?:自评|自查|自检|改动|修改说明|核对清单|来源表|来源对照|证据表|字数|运行记录|检查结果)"
        r"(?:表|说明|清单|结果)?[：:\s|（(]|here (?:is|are)\b|discussion\s*$)"
        r"|(?:^|\n)\s*\|.+\|.*$|(?:^|\n)\s*\x60{3}|(?:全文|正文|共|约)\s*\d+\s*字\s*[）)]?\s*$"
        r"|/app/(?:work|output)/|(?:^|\n)\s*[-*]\s+\S")
JSON_LEAK = r'[\[{]\s*(?:[{\[]\s*)?["“\x27][^"”\x27\r\n]*["”\x27]\s*[:：,}\]]|[{\[]\s*[}\]]|"(?:discussion|result|case_id|output_mode|self_eval|text)"\s*:'
POINT = re.compile(r"(?:estimate|difference|effect|mean|delta|point|点估计|差值|均值|效应量)$", re.I)


def finding(code, detail):
    return {"code": code, "detail": detail}


def style_checks(text, errors, warnings):
    for code, rule in (("json_leak", JSON_LEAK), ("meta_or_table", META)):
        m = re.search(rule, text)
        if m:
            errors.append(finding(code, m[0].strip()))
    for code, rule in STYLE.items():
        hits = [m[0] for m in re.finditer(rule, text, re.I) if m[0]]
        if hits:
            warnings.append(finding(code, sorted(set(hits))))
    clauses = Counter(re.sub(r"^(?:但|然而|不过|且|因此|同时|此外|本研究|我们|仍然|也)+", "", x.strip())
                      for x in re.split(r"[，。！？；,\n]", text))
    repeated = [c for c, n in clauses.items() if n > 1 and len(c) >= 4 and
                re.search("局限|谨慎|不足|样本量|有限|未能|仍需|尚需|尚未|不能|无法|有待|仅限|限制", c)]
    if repeated:
        warnings.append(finding("repeated_caveat", repeated))


def outline_checks(text, rows, warnings):
    """Flag a copied question topic only when used as a limitation or commitment."""
    candidates = [row for row in rows if row["status"] in ("待核", "建议")]
    if not candidates:
        return
    supported = "\n".join(row["text"] for row in rows if row["status"] in ("记录候选", "计划候选"))
    for clause in re.split(r"[；。！？\n]", text):
        if not re.search(r"不能排除|无法排除|不排除|不足|未(?:能|做|设置|考虑|控制|测量)|缺乏|存在|可能受|局限|我们将|我们计划|团队计划", clause):
            continue
        terms = set(re.findall(r"(?=([\u4e00-\u9fff]{4}))", clause))
        terms -= {"本研究的", "本研究中", "本研究未", "无法排除", "不能排除", "研究结果", "研究存在", "我们计划"}
        for row in candidates:
            if any(t in row["text"] and t not in supported for t in terms):
                warnings.append(finding("outline_attribution", {
                    "source": row["source"], "at": row["at"], "status": row["status"],
                    "draft": clause.strip(), "check": "核实提纲用语有无独立证据或作者确认"}))
                break


def point_pairs(text):
    """Only bind an estimate immediately before a confidence interval."""
    result = []
    for part in re.split(r"[。；;\n]", text):
        for match in re.finditer(r"(?i)(?:[\d.]+\s*%\s*)?(?:置信区间|可信区间|CI\b|置信限)", normal(part)):
            prefix, tail = match.string[:match.start()], match.string[match.start():]
            if not re.search(r"\d\s*(?:" + UNIT + r")?[\s,(、:]*$", prefix, re.I):
                continue
            before = quantities(prefix)[0]
            pairs = quantities(tail)[1]
            if before and pairs:
                result.append((before[-1], tuple(pairs[0])))
    return result


def number_checks(text, brief, warnings):
    numbers, bands, units = quantities(text)
    actual = set(numbers)
    known = set()
    source_units = defaultdict(set)
    source_pairs = defaultdict(set)
    estimates = {}
    rows = brief.get("anchors", [])
    for row in rows:
        if row["status"] in ("待核", "建议"):
            continue
        known.update(row.get("numbers", []))
        if row["status"] != "记录候选":
            continue
        for number, labels in row.get("units", {}).items():
            source_units[number].update(labels)
        for estimate, pair in point_pairs(row["text"]):
            source_pairs[pair].add(estimate)
        parent, _, key = row["at"].rpartition("/")
        if POINT.search(key.split(":")[0]) and len(row.get("numbers", [])) == 1:
            estimates[(row["source"], parent)] = row["numbers"][0]
    for row in rows:
        parent = row["at"].rpartition("/")[0]
        point = estimates.get((row["source"], parent))
        if point is not None and row["status"] == "记录候选":
            for pair in row.get("intervals", []):
                source_pairs[tuple(pair)].add(point)
    required = set(brief.get("required_numbers", []))
    missing = sorted(required - actual)
    extra = sorted(actual - known)
    absent = [pair for pair in brief.get("required_intervals", []) if pair not in bands]
    swapped = [[point, pair] for point, pair in point_pairs(text)
               if pair in source_pairs and point not in source_pairs[pair]]
    changes = []
    for number, labels in source_units.items():
        if number not in actual:
            continue
        seen = set(units.get(number, []))
        if not seen.intersection(labels) and (seen or labels <= {"%", "‰", "百分点"}):
            changes.append({"value": number, "source": sorted(labels), "draft": sorted(seen)})
    for code, data in (("missing_numbers", missing), ("missing_intervals", absent),
                       ("untraced_numbers", extra), ("unit_mismatch", changes), ("point_interval", swapped)):
        if data:
            warnings.append(finding(code, data))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def strings(data):
    if isinstance(data, dict):
        for value in data.values():
            yield from strings(value)
    elif isinstance(data, list):
        for value in data:
            yield from strings(value)
    elif isinstance(data, str):
        yield data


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
        return
    names = set()
    for value in strings(contract):
        for name in re.findall(r'(?:/app/output/)?(?:[\w.\-]+/)*[\w.\-]+\.(?:json|txt|md)\b', value, re.I):
            names.add(name.removeprefix("/app/output/"))
    if not names:
        warnings.append(finding("contract_manual_review", "未识别文件路径，依原契约核查"))
        return
    required = contract.get("required", contract.get("required_fields", [])) if isinstance(contract, dict) else []
    contents = []
    for name in sorted(names):
        file = (out / PurePosixPath(name)).resolve()
        if not inside(file, out) or not file.is_file():
            errors.append(finding("missing_delivery", name))
            continue
        try:
            if file.suffix.lower() == ".json":
                obj = read_json(file)
                if isinstance(required, list) and required and (not isinstance(obj, dict) or
                       any(isinstance(k, str) and k not in obj for k in required)):
                    errors.append(finding("required_fields", name))
                contents.extend(strings(obj))
            else:
                contents.append(file.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as exc:
            errors.append(finding("unreadable_delivery", [name, type(exc).__name__]))
    if draft and not any(body.strip() == draft.strip() for body in contents):
        warnings.append(finding("body_not_matched", "按契约核查落盘正文是否与定稿一致"))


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
    try:
        text = draft.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError) as exc:
        errors.append(finding("draft_unreadable", type(exc).__name__))
        text = ""
    if text:
        style_checks(text, errors, warnings)
        if brief.get("anchors"):
            outline_checks(text, brief["anchors"], warnings)
            number_checks(text, brief, warnings)
        target = brief.get("length_target")
        if target:
            size = len(re.sub(r"\s+", "", text))
            if size < target[0] * .90 or size > target[1] * 1.10:
                warnings.append(finding("length_review", "明显偏离编辑目标，核对要求及正文"))
    elif draft.is_file():
        errors.append(finding("empty_draft", "没有可核对的正文"))
    if out is not None:
        check_files(out, case, brief, text, errors, warnings)
    status = "review" if errors or warnings else "ok"
    report = dict(status=status, errors=errors, warnings=warnings)
    if brief.get("status") == "review_inputs":
        report.update(status="review_inputs", action="查原文与内嵌附件。确有缺口时明示所缺材料、受影响结论和可写范围，勿补造事实。")
    write_report(work, "delivery_check.json", report, protected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("draft", "work", "out", "case"):
        parser.add_argument("--" + flag, type=lambda p: Path(p).resolve(), required=flag in ("draft", "work"))
    args = parser.parse_args()
    verify(args.draft, args.work, args.out, args.case)
