"""Index a DW02 input tree without changing the manuscript. Python 3.9+, stdlib."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path


# Keep signs, precision, percentages and the inequality attached to a statistic.
POWER = r"(?:[Ee][+−-]?\d+|[ \t]*[×x][ \t]*10(?:\^?[+−-]\d+|\^\d+|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))"
DEC = rf"(?:\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+){POWER}?"
VALUE = rf"(?:[+−-][ \t]*)?{DEC}(?:[ \t]*[%％‰])?"
NUMBER = re.compile(rf"(?:(?:<=|>=|[<>≤≥≈])[ \t]*)?{VALUE}")
RANGE = re.compile(
    rf"(?<!\d)(?P<a>{VALUE})[ \t]*(?P<sep>±|\+/-|至|到|to|[-−–—~～〜])[ \t]*(?P<b>{VALUE})"
    rf"|(?:[\[(（【]|(?:CI|IQR|置信区间|可信区间|四分位距|范围)[为是：:= ]*)"
    rf"\s*(?P<low>{VALUE})\s*[,，;；]\s*(?P<high>{VALUE})(?:\s*[\])）】])?",
    re.I,
)
COMPARE = re.compile(
    r"对照|比较|相比|相较|相对|组间|两组|各组|基线|参照|差异|差值|均值差|效应量|"
    r"高于|低于|优于|劣于|多于|少于|高出|低出|不同于|增加|减少|提高|降低|下降|上升|"
    r"较|分别为|比.{0,40}(?:组|高|低|少|多)|与.{1,60}(?:组|一致|相似|不同|相当|相关)|"
    r"\b(?:vs\.?|versus|compared|than|control|baseline|difference)\b", re.I)
NEGATIVE = re.compile(
    r"未(?:见|发现|观察到|显示|达|检出|能证实|能排除)|无(?:统计学|显著|明显|差异|效应|改善)|"
    r"不(?:显著|存在显著|具有统计学)|阴性|无效|未改善|未显著|不支持|"
    r"\b(?:no (?:significant |clear )?(?:difference|effect|evidence)|non[- ]?significant|not significant)\b", re.I)
ADVICE = re.compile(
    r"建议|推荐|提议|下一步|后续|今后|未来|有待|有必要|需(?:要)?(?:进一步|开展|验证|扩大)|"
    r"\b(?:future|recommend|warrant|should|further)\w*\b", re.I)
PROTECTED = re.compile(
    r"锁定|逐字|原样|原封|保留|禁止|不得(?!不)|不可修改|只(?:改|允许)|仅(?:限修改|修改|润色)|"
    r"勿改|不改动|翻译|忠实|摘录|引文|字数|verbatim|do not edit|locked|translate", re.I)

# A shared topic suggests a possible repetition. Only the editor can decide
# whether two qualifications actually constrain the same claim.
TOPICS = {
    "allocation": r"非随机|未(?:经|采用|进行|按)?随机|没有随机|不是随机|non[- ]?random|not randomized",
    "design": r"观察性|回顾性|横断面|队列研究|observational|retrospective|cross-sectional",
    "site": r"单(?:一|个|家)?(?:中心|机构|医院|站点)|一家医院|single[- ]cent(?:er|re)",
    "sampling": r"(?:样本量?|例数|样本规模)(?:较?[小少]|有限|不足|偏小)|小样本|small sample",
    "conditions": r"室温|恒温|实验条件|温度为|体外|条件下|环境下|in vitro|room temperature",
    "follow_up": r"随访|观察期|短期|长期(?:效果|影响|疗效|结局)|follow[- ]?up",
    "confounding": r"混杂|混淆因素|confound",
    "bias": r"偏倚|偏差|失访|缺失|盲法|bias|attrition",
    "causality": r"因果|因果性|causal",
    "scope": r"外推|推广至|推广到|普适|泛化|适用范围|generaliz|extrapolat",
    "validation": r"未(?:经|曾|予以)?(?:验证|评估|纳入|测量|考察|检验|涉及|调查|测试|覆盖|涵盖|检测)|not (?:tested|evaluated|validated)",
}
TOPICS = {name: re.compile(pattern, re.I) for name, pattern in TOPICS.items()}
LIMIT = re.compile(
    r"局限|限制|受限|限于|限定|仅|只(?:在|适用|纳入|包括|能说明)|条件下|范围内|"
    r"适用于|入组|排除标准|相关性|关联|不能|无法|不足以|不代表|"
    r"尚不|尚无|并未证实|未能排除|不确定性|仍不(?:清楚|明确)|"
    r"\b(?:limited|only|under|cannot|limitations?|restricted|association|in vitro)\b", re.I)

SOFT = r"(?:可能|或许|也许|大概|似乎|推测|恐怕|或可|某种程度上|在一定程度上|一定程度上|初步|谨慎地)"
PATTERNS = {
    "stacked_hedges": rf"{SOFT}(?:[、，,或 \t]*{SOFT})+|"
                      r"\b(?:may|might|could|possibly|perhaps|potentially|tentatively)\s+(?:also\s+)?(?:possibly|perhaps|potentially|tentatively|suggest that .{0,25}may)\b",
    "ritual_caution": r"(?:我们)?(?:必须|不得不|仍?需(?:要)?|有必要)(?:极其|特别|非常|格外|十分|再三|郑重|再次)?"
                      r"(?:谨慎|慎重|坦诚|客观)?地?(?:指出|强调|承认|说明|注意|提醒|声明)(?:的是)?|"
                      r"值得(?:特别|再次)?(?:注意|强调)的是|不能不说|[务必应需]?谨慎(?:地)?(?:解读|看待|对待|解释)|"
                      r"it (?:must|should) be (?:stressed|noted)|with (?:great|extreme) caution",
    "inflated_denial": r"(?:并非|并不|并不能|不能|不应|不敢|无意|无法|绝非|不意味着|不足以|没有声称)"
                       r"[^，。；\n]{0,55}(?:一切|任何|所有|普遍|普适|完全|绝对|必然|始终|永久|彻底|唯一|毫无|百分之百|100%)|"
                       r"(?:所有|任何|一切|完全|普遍|绝对)[^。；\n]{0,38}(?:并非|并不|并不能|无法断言|尚不可)|"
                       r"(?:does not|cannot)[^.!?\n]{0,55}\b(?:all|every|always|universal|completely)\b",
    "speculative_doubt": r"(?:不能|无法|难以|尚难|不宜|不应|未能|不可|不可能)(?:完全|彻底|充分)?排除|"
                         r"(?:也许|或许|可能)(?:来自|源于|归因于|是由|受到)|"
                         r"(?:或许|可能|也许|难免)(?:还|受到|受|存在|有|与)[^。；\n]{0,48}(?:干扰|影响|偏差|有关|所致)|"
                         r"(?:各种|诸多|种种|潜在的?|未知的?|不可控的?)(?:不可控的?|其他|干扰|不确定|外部)?因素|cannot rule out",
    "empty_retreat": r"(?:尚|还|仍)?(?:有待|需要?|须)(?:在未来|今后|后续)?(?:开展|进行)?(?:进一步|更为|更多|更加)?"
                     r"(?:深入|全面|系统|广泛)?(?:的)?(?:研究|探讨|探索|验证|证实)|"
                     r"仅供参考|不宜过度解读|为时尚早|过于乐观|结论仍需商榷|further research is needed",
}
PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in PATTERNS.items()}


def sentences(text):
    """P counts nonempty blocks, S counts sentences including individual list lines."""
    for p, block in enumerate(re.split(r"(?:\r?\n[ \t]*){2,}", text.strip()), 1):
        lines = re.split(r"(?<=[。！？!?])|(?<=\.)[ \t]+(?=[A-Z])|\r?\n", block)
        for s, sentence in enumerate(filter(None, map(str.strip, lines)), 1):
            yield f"P{p}.S{s}", sentence


def quantities(text):
    values = []
    text = ID_LABEL.sub("", text)
    previous = 0
    for match in NUMBER.finditer(text):
        value = match.group()
        # A hyphen between two positive endpoints is a delimiter, not a sign.
        if value[0] in "-−" and previous and not text[previous:match.start()].strip():
            value = value[1:].lstrip()
        values.append(value)
        previous = match.end()
    return values


def intervals(text):
    text = ID_LABEL.sub("", text)
    for m in RANGE.finditer(text):
        if m["a"]:
            if m["a"] == "10" and re.search(r"[×x]\s*$", text[:m.start()]):
                continue
            yield m.group(), (m["a"], "±" if m["sep"] in ("±", "+/-") else "range", m["b"])
        else:
            yield m.group(), (m["low"], "range", m["high"])


def boundary_topics(text):
    return [key for key, rule in TOPICS.items() if rule.search(text)]


def candidates(text):
    for kind, rule in PATTERNS.items():
        hits = [match.group() for match in rule.finditer(text)]
        if hits:
            yield kind, hits


def relative(name):
    name = str(name).replace("\\", "/")
    for prefix in ("/input/", "./"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name


def declarations(case):
    rows = case.get("materials", [])
    if isinstance(rows, dict):
        rows = [dict(v, material_id=v.get("material_id", v.get("id", k)))
                if isinstance(v, dict) else {"path": v, "material_id": k}
                for k, v in rows.items()]
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, str):
            yield row, ""
        elif isinstance(row, dict):
            path = next((row[k] for k in ("path", "relative_path", "file", "filename", "file_path")
                         if row.get(k)), "")
            ident = row.get("material_id", row.get("id"))
            if path:
                yield str(path), str(ident).strip() if ident is not None else ""


# Explicit labels only. Reference numbers and numbered paragraphs are not IDs.
ID_LABEL = re.compile(
    r'(?im)(?:^[ \t#>*\-"\u0060]*|[（(【\[][ \t]*)(?:(?:material[_ -]?id|材料(?:编号|ID))["* \t]*[:：=]|材料[ \t]+(?=[A-Za-z]+\d))'
    r'[ \t*"\u0060]*([^\s,，。、；;:：\]】"*\u0060()（）]+)')


def read_inputs(root, case_name="case.json"):
    files, hashes, issues = {}, {}, []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            issues.append(f"Skipped symlink: {name}")
        elif path.is_file():
            try:
                raw = path.read_bytes()
                files[name] = raw.decode("utf-8-sig")
                hashes[name] = hashlib.sha256(raw).hexdigest()
            except (OSError, UnicodeError) as exc:
                issues.append(f"{name}: {exc}")
    try:
        case = json.loads(files[case_name])
        if not isinstance(case, dict):
            raise ValueError("Expected case object")
        if not str(case.get("case_id") or "").strip():
            issues.append("Missing input case_id")
    except (KeyError, ValueError) as exc:
        issues.append(f"{case_name}: {exc}")
        case = {}
    declared = {}
    for name, ident in declarations(case):
        key = relative(name)
        if key not in files and "materials/" + key in files:
            key = "materials/" + key
        declared.setdefault(key, []).append((name, ident))
        if key not in files:
            issues.append(f"Missing material: {name}")
    materials = []
    for path, body in files.items():
        if path == case_name or (path not in declared and "/" not in path
                                 and path.lower() in ("task.md", "output-contract.md", "resources.yaml")):
            continue
        stem = Path(path).stem.lower()
        if re.search(r"original|manuscript|draft|原稿|原文", stem):
            role = "original"
        elif re.search(r"evidence|record|data|证据|记录", stem):
            role = "evidence"
        elif re.search(r"instruction|edit|request|task|要求|指令", stem):
            role = "instructions"
        else:
            role = "other"
        rows = declared.get(path, [])
        explicit = [ident for _, ident in rows if ident]
        ids = list(dict.fromkeys(explicit + ID_LABEL.findall(body))) or [rows[0][0] if rows else path]
        materials.append(dict(path=path, role=role, material_id=ids[0], ids=ids))
    return dict(case_id=case.get("case_id"), task=case.get("task", ""), files=files, sha256=hashes,
                materials=materials, issues=issues)


def lock_candidates(data):
    """Only locate simple positional instructions. Complex scope needs reading."""
    roles = {m["path"]: m["role"] for m in data["materials"]}
    cues = []
    for path, text in data["files"].items():
        if roles.get(path, "instructions") != "instructions":
            continue
        if path == "case.json" and isinstance(data["task"], str):
            text += "\n" + data["task"]
        for clause in re.split(r"[。，；,;\r\n]", text):
            if re.search(r"锁定|逐字|原样|保留|不变|原封|勿改|不(?:得|可)改|禁止改", clause):
                cues.append(clause)
    for path, role in roles.items():
        if role != "original":
            continue
        rows = list(sentences(data["files"][path]))
        if not rows:
            continue
        for label, pattern, index in (("标题", "标题|题名", 0), ("末句", "末句|最后一句|结尾句", -1)):
            if any(re.search(pattern, cue) for cue in cues):
                pos, sentence = rows[index]
                yield dict(loc=f"{path}#{pos}", text=sentence, check=label)


def inspect(data):
    anchors = {key: [] for key in ("numbers", "intervals", "comparisons", "boundaries",
                                   "negative_results", "recommendations", "protected")}
    flags, topics = [], defaultdict(list)
    roles = {m["path"]: m["role"] for m in data["materials"]}
    for path, body in data["files"].items():
        role = roles.get(path, "instructions")
        for pos, sentence in sentences(body):
            loc = f"{path}#{pos}"
            row = dict(loc=loc, text=sentence)
            if PROTECTED.search(sentence):
                anchors["protected"].append(row)
            if role == "instructions":
                continue
            values = quantities(sentence)
            if values:
                anchors["numbers"].append(dict(row, values=values))
            spans = [span for span, _ in intervals(sentence)]
            if spans:
                anchors["intervals"].append(dict(row, values=spans))
            for key, rule in (("comparisons", COMPARE), ("negative_results", NEGATIVE),
                              ("recommendations", ADVICE)):
                if rule.search(sentence):
                    anchors[key].append(row)
            tags = boundary_topics(sentence)
            if tags or LIMIT.search(sentence):
                anchors["boundaries"].append(dict(row, topics=tags))
                if role == "original":
                    for tag in tags or [re.sub(r"\W+", "", sentence)]:
                        topics[path, tag].append(row)
            if role == "original":
                for kind, hits in candidates(sentence):
                    flags.append(dict(row, kind=kind, hits=hits))
    for (_, tag), rows in topics.items():
        if len(rows) > 1:
            flags.append(dict(kind="repeated_boundary", topic=tag, occurrences=rows))
    anchors["protected"].extend(lock_candidates(data))
    data.update(anchors=anchors, candidates=flags)
    return data


def write_report(directory, name, data):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if target.is_symlink() or (target.exists() and target.stat().st_nlink > 1):
        raise OSError(f"Refusing to write through a link: {target}")
    target.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Work directory")
    args = parser.parse_args()
    root, work = args.input.resolve(), args.out.resolve()
    if work == root or root in work.parents:
        parser.error("Use a work directory outside the input tree.")
    data = inspect(read_inputs(root))
    write_report(work, "hedging_inventory.json", data)
    print(json.dumps(dict(case_id=data["case_id"], files=len(data["files"]),
                          anchors={k: len(v) for k, v in data["anchors"].items()},
                          candidates=len(data["candidates"]), issues=data["issues"])))


if __name__ == "__main__":
    main()
