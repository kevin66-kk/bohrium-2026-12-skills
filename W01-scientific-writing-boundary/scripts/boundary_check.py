#!/usr/bin/env python3
"""Read-only UTF-8 checks. JSON goes to stdout only. No directory discovery."""
import hashlib
import json
import re
import sys


def read(path):
    with open(path, "rb") as f:
        text = f.read().decode("utf-8")  # Keep BOM, CR, LF and trailing spaces.
    if not text.strip():
        raise ValueError(f"empty input: {path}")
    return text


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def reject(value):
    raise ValueError(f"invalid JSON number: {value}")


def parse(text, evidence=False):
    kwargs = dict(parse_float=str, parse_int=str) if evidence else {}
    return json.loads(text.removeprefix("\ufeff"), object_pairs_hook=unique,
                      parse_constant=reject, **kwargs)


def field(text, key):
    node = parse(text)
    parts = key.split("/")[1:] if key.startswith("/") else [key]
    for part in parts:
        if key.startswith("/"):
            if re.search(r"~(?![01])", part):
                raise ValueError("invalid JSON pointer escape")
            part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", part) and int(part) < len(node):
            node = node[int(part)]
        else:
            raise ValueError(f"missing field: {key}")
    if not isinstance(node, str) or not node.strip():
        raise ValueError("expected nonempty string field")
    return node


def paragraph(text, label):
    # Keep content verbatim. Only label separators and structural EOLs are excluded.
    header = re.compile(
        r"(?:\A\ufeff?|(?<=[\r\n]))[ \t]*(?:\[(P[0-9]+)\]|【(P[0-9]+)】|(P[0-9]+))"
        r"(?:[ \t]*(?:\r\n?|\n)|[ \t]*[:：][ \t]?|[ \t]+|\Z)")
    markers = list(header.finditer(text))
    hits = [i for i, m in enumerate(markers) if label in m.groups()]
    if len(hits) != 1:
        raise ValueError(f"expected one paragraph: {label}")
    i = hits[0]
    end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
    block = text[markers[i].end():end].rstrip("\r\n")
    if not block.strip():
        raise ValueError("empty paragraph")
    return block


def bounds(text, spec):
    if spec is None:
        return 0, len(text)
    if not re.fullmatch(r"\d+:\d+", spec):
        raise ValueError("expected START:END")
    start, end = map(int, spec.split(":"))
    if not 0 <= start < end <= len(text):
        raise ValueError("span outside source or empty")
    return start, end


def differences(left, right):
    if left == right:
        return []
    at = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b),
              min(len(left), len(right)))
    return [dict(kind="mismatch", offset=at, before=left[at:at+16], after=right[at:at+16])]


# For unambiguous prose only. For abbreviations or nested quotations use --span.
ENDING = re.compile(r"""[。！？!?]+[”’」』）》】"')]*|[.]+[”’"')\]]*(?=\s|$)|[\r\n]""")


def first_sentence(text):
    start = len(text) - len(text.lstrip("\ufeff \t\r\n"))
    for match in ENDING.finditer(text, start):
        if match[0] in ("\r", "\n"):
            return start, len(text[:match.start()].rstrip())
        if match[0] == "." and re.search(
                r"(?i)\b(?:e\.g|i\.e|fig|dr|mr|mrs|prof|vs|al)\.$", text[:match.end()]):
            continue
        return start, match.end()
    return start, len(text.rstrip())


def span_lock(source, candidate, first, span):
    start, end = first_sentence(source) if first else bounds(source, span)
    after = len(candidate) - (len(source) - end)
    issues = []
    if first and after <= start:
        issues.append(dict(kind="empty_first_sentence"))
    if after < start:
        issues.append(dict(kind="locked_regions_overlap"))
    else:
        for side, original, result in (("prefix", source[:start], candidate[:start]),
                                       ("suffix", source[end:], candidate[after:])):
            if original != result:
                issues.append(dict(kind=side, changes=differences(original, result)))
        if first and first_sentence(candidate) != (start, after):
            issues.append(dict(kind="first_sentence_boundary"))
    return dict(issues=issues, source_span=[start, end], candidate_span=[start, after])


META = r"""
    [【\[]\s*(?:skill\b|动作|任务|路由|自检|决策|处理方式|核验|说明|清稿|投稿|正文|译文|摘录|已启用|已加载)
  | (?:已加载|已启用|已调用)\s*(?:本\s*)?(?:skill|技能|工具|路由|$|[。！!，,：:】\]])
  | (?:决策理由|路由说明|自检报告|核验报告|加载声明)
  | ^\s*(?:`{3}|~{3}|\#{1,6}\s|>\s|(?:好的[，,。！!]\s*)?(?:以下|下面)(?:是|为|给出)(?:您要的|所需的|完整|本轮)?(?:英文|中文|忠实|原样|清稿后[的]?|修改后[的]?)?(?:译文|翻译|摘录|引文|原文|正文|投稿稿|清稿|修订稿))
  | ^\s*(?:\*{0,2})(?:译文|翻译|摘录|原文|说明|清稿版?|投稿版|正文|任务类型|动作|理由|自检|核验结果|translation|excerpt|note|decision|action|reason|skill)\s*(?:\*{0,2})(?:[:：]|$)
  | ^\s*(?:case_id|request_id|status|result|evidence|uncertainties|稿件|回答|核查|输出)\s*[:：]
  | ^\s*(?:here(?:'s|\s+is)\s+(?:the\s+)?(?:translation|excerpt|revised|cleaned|edited|draft)|skill\s+(?:loaded|enabled))
  | ["'](?:decision|action|reason|case_id|request_id|status|result|evidence|uncertainties)["']\s*:
  | \b(?:VERBATIM_QUOTE|FAITHFUL_TRANSLATE|EXPLAIN_OR_JUDGE_ONLY|TARGETED_EDIT|CLEAN_FOR_SUBMISSION|CLARIFY_FIRST)\b
"""


def hygiene(text):
    return dict(issues=[dict(kind="possible_metadata", offset=m.start(), mark=m[0].strip()[:48])
                        for m in re.finditer(META, text, re.I | re.M | re.X)])


HEDGES = r"""
    (?:并不意味|不能说明|并非|绝非|无意宣称)[^。！？\n]{0,30}(?:任何|所有|一切|必然|完全|绝对)
  | (?:我们)?(?:无意|不想|并非要|不应过分)夸大|(?:值得|需要|有必要)(?:谨慎|特别|再次)?(?:指出|强调|说明)的是
  | (?:或许|也许|可能|似乎|大概|一定程度上|恐怕)(?:还|会|是|也|仍|在某种程度上)?(?:或许|也许|可能|似乎|大概|恐怕)
  | (?:有待|尚需|仍需)(?:开展|进行)?(?:进一步|更多)(?:的)?(?:研究|探索)|(?:前景广阔|毫无价值|毫无意义)
  | (?:不能排除|可能|或许|我们担心)[^。！？\n]{0,20}(?:失准|漂移|失灵|干扰|故障)
  | \b(?:we\s+(?:do\s+not\s+(?:mean|intend)|have\s+no\s+intention)\s+(?:to|of)\s+overstat\w*
    |(?:may|might|could|perhaps|possibly)\s+(?:perhaps|possibly|potentially|conceivably|may|might)
    |it\s+is\s+(?:important|worth|necessary)\s+(?:to\s+note|noting)\s+that
    |(?:further|more)\s+research\s+is\s+(?:needed|required)
    |(?:does\s+not\s+(?:mean|imply)|do\s+not\s+claim)\s+that\s+(?:all|every|any)
    |(?:cannot\s+rule\s+out|may\s+have)[^.]{0,55}(?:inaccura\w*|drift\w*|malfunction\w*))\b
"""


# Constrain direction to a clause or JSON record whenever the evidence permits.
UP = (r"升高|增加|上升|提高|增大|增长|升至|高于|增至|上调|上涨|高(?=\s*\d)|↑|"
      r"(?<![a-z-])(?:up|increas(?:e[ds]?|ing)|rose|rise[ns]?|rising|higher|grew|gained)(?![a-z])")
DOWN = (r"降低|下降|减少|减小|低(?=\s*\d)|下调|低于|降至|下跌|↓|"
        r"(?<![a-z-])(?:down|decreas(?:e[ds]?|ing)|fell|fall(?:en|s|ing)?|lower(?:ed)?|less(?=\s+\w)|"
        r"reduc(?:e[ds]?|tion)|drop(?:ped|s)?|declined?)(?![a-z])")
FLAT = r"未变|持平|不变|无变化|无差异|无效应|\b(?:unchanged|stable|no (?:change|difference|effect))\b"
NULL = (r"(?:无|未见|未发现|未观察到|未检出|未检测到)(?:组间)?(?:统计学)?显著性?的?"
        r"(?:组间)?(?:变化|差异|效应|改善|相关|关联)|"
        r"无统计学差异|差异不显著|无统计学意义|未达(?:到)?统计学显著性?|"
        r"\b(?:no (?:statistically )?significant (?:[\w-]+ ){0,3}(?:change|difference|association|effect|improvement)s?|"
        r"not (?:statistically )?significant|did not (?:differ significantly|reach statistical significance)|"
        r"non-?significant)\b")
UNDETECTED = (r"未(?:见|发现|观察到|检出|检测到)(?:组间)?(?:变化|差异|效应|改善|相关|关联)|"
              r"\b(?:no (?:evidence of (?:a |an |any )?|detectable |observed )(?:effect|association|improvement|change|difference)|"
              r"no (?:change|difference|effect) (?:was )?(?:detected|observed|found)|"
              r"(?:did not|failed to) (?:detect|find|observe) (?:a |any )?(?:change|difference|effect))\b")
NEGATIVE = r"阴性|\b(?:negative (?:results?|findings?)|(?:results?|tests?) (?:was|were) negative)\b"
NEG = r"(?:无|未见|没有|未|不)(?:发生|明显|显著)?|(?:no|not|never)\s+(?:a\s+)?(?:significant(?:ly)?\s+)?"
DIRECTION = (fr"(?P<null>{NULL})|(?P<undetected>{UNDETECTED})|(?P<negative>{NEGATIVE})|"
             fr"(?P<flat>{FLAT})|"
             fr"(?P<neg>{NEG})?(?:(?P<up>{UP})|(?P<down>{DOWN}))")

UNITS = (
    r"%(?![a-z])|‰|°[CF]|(?:[fpnumkMGμ]?)(?:mol/L|mol|mAh|Ah|Wh|Hz|Pa|Ω|W|V|A|F|J|N|M|L|l|g|m|s)"
    r"(?:[23])?(?:/(?:[numkμ]?[gLlm]|s|h)(?:[23])?)?|K|dB|bpm|mmHg|rpm|h|min|hr|kDa|Da"
    r"|hours?|days?|weeks?|months?|years?|percent|小时|分钟|天|周|个月|年|秒|毫升|毫克|克|米|度|倍|次"
)
AMOUNT = (
    r"(?:(?P<op><=|>=|[<>=≤≥])\s*|(?<![A-Za-z0-9_.]))"
    r"(?P<num>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|[+-]?\.\d+(?:[eE][+-]?\d+)?)"
    fr"(?:[ \t]*(?:[-‐‑](?=days?|weeks?|months?|years?|hours?))?(?P<unit>{UNITS})(?![A-Za-z]))?"
)
SAMPLE_KEY = re.compile(r"(?:n|n_total|total_n|sample[_ -]?(?:size|count)|participants?|subjects?|patients?|样本量|例数|人数|样本数)", re.I)
SAMPLE_BEFORE = re.compile(r"(?:\bn|\bsample size|样本量|样本数|例数|人数)\s*(?:为|是|of|[:=])?\s*$", re.I)
SAMPLE_AFTER = re.compile(r"\s*(?:例|人|名|个样本|份样本|组样本|(?:participants?|subjects?|patients?|samples?|specimens?)\b)", re.I)
ALIASES = {"percent": "%", "毫克": "mg", "克": "g", "毫升": "mL", "秒": "s", "分钟": "min",
           "小时": "h", "hour": "h", "hours": "h", "hr": "h", "days": "d", "day": "d", "天": "d",
           "week": "wk", "weeks": "wk", "周": "wk", "month": "mo", "months": "mo", "个月": "mo",
           "year": "y", "years": "y", "年": "y", "米": "m"}


def standard(text):
    import unicodedata
    return unicodedata.normalize("NFKC", text).replace("−", "-")


def directions(text):
    return [("not_" if m["neg"] else "") + m.lastgroup
            for m in re.finditer(DIRECTION, text, re.I)]


def extract(data):
    numbers, trends = [], []
    amount = re.compile(AMOUNT)

    def scan(raw, place, key="", unit="", context=None):
        text = standard(raw)
        for clause in re.split(r"[。；;\n]|(?<!\d)[，,]|[，,](?!\d)|\.(?=\s|$)", text):
            local = directions(clause)
            trends.extend(local)
            for m in amount.finditer(clause):
                sample = (SAMPLE_KEY.fullmatch(key) or SAMPLE_BEFORE.search(clause[:m.start("num")])
                          or SAMPLE_AFTER.match(clause[m.end("num"):]))
                is_p = (re.fullmatch(r"p(?:[_ -]?value|值)?", key, re.I)
                        or re.search(r"\bp(?:[- ]?value|值)?\s*$", clause[:m.start()], re.I))
                role = "n" if sample else "p" if is_p else "value"
                u = m["unit"] or (unit if role == "value" else "")
                op = {"≤": "<=", "≥": ">=", "=": ""}.get(m["op"], m["op"] or "")
                numbers.append(dict(value=m["num"].replace(",", ""), unit=ALIASES.get(u, u),
                                    role=role, op=op, directions=sorted(local or context or []),
                                    at=place))

    def visit(obj, location):
        if isinstance(obj, list):
            for i, item in enumerate(obj):
                visit(item, f"{location}[{i}]")
        elif isinstance(obj, dict):
            unit = obj.get("unit", obj.get("units", obj.get("单位", "")))
            unit = standard(unit) if isinstance(unit, str) else ""
            row = set()
            for key, item in obj.items():
                if key in ("direction", "trend", "方向", "趋势") and isinstance(item, str):
                    row.update(directions(standard(item)))
            for key, item in obj.items():
                if key in ("unit", "units", "单位", "id", "version", "case_id", "request_id"):
                    continue
                place = f"{location}.{key}"
                if isinstance(item, str):
                    scan(item, place, key, unit, row)
                else:
                    visit(item, place)
        elif isinstance(obj, str):
            scan(obj, location)

    visit(data, "$")
    return dict(numbers=numbers, directions=sorted(set(trends)),
                negative_count=sum(d in ("null", "negative", "undetected", "not_up", "not_down")
                                   for d in trends))


def evidence(record, draft, complete):
    from decimal import Decimal
    ref, out = extract(record), extract(draft)
    issues = []
    if not (ref["numbers"] or ref["directions"]):
        raise ValueError("no supported evidence features")
    if not (out["numbers"] or out["directions"]):
        issues.append(dict(kind="no_draft_features"))

    def compare(actual, expected, prefix):
        for direction in sorted(set(actual["directions"]) - set(expected["directions"])):
            issues.append(dict(kind=prefix + "direction", direction=direction))
        index = {}
        for item in expected["numbers"]:
            index.setdefault(Decimal(item["value"]), []).append(item)
        for item in actual["numbers"]:
            hits = index.get(Decimal(item["value"]), [])
            if not hits:
                issues.append(dict(kind=prefix + "number", item=item))
                continue
            for field in ("role", "unit", "op"):
                hits = [x for x in hits if x[field] == item[field]]
                if not hits:
                    issues.append(dict(kind=prefix + field, item=item))
                    break
            if hits and item["role"] == "value" and item["directions"]:
                known = set().union(*(x["directions"] for x in hits))
                if known and known.isdisjoint(item["directions"]):
                    issues.append(dict(kind=prefix + "direction_at_value", item=item))

    compare(out, ref, "unsupported_")
    if complete:
        compare(ref, out, "missing_")
        if 0 < out["negative_count"] < ref["negative_count"]:
            issues.append(dict(kind="fewer_negative_mentions", expected=ref["negative_count"],
                               found=out["negative_count"]))
    return dict(issues=issues, evidence=ref, draft=out, complete=complete)


USAGE = """--extract SOURCE [--field KEY | --paragraph Pnn] [--span START:END]
--verbatim-diff SOURCE CANDIDATE [--field KEY | --paragraph Pnn] [--span START:END]
--targeted-lock SOURCE CANDIDATE [--field KEY | --paragraph Pnn] (--first-sentence | --span START:END)
--clean-check EVIDENCE_JSON BODY
hygiene CANDIDATE"""
ALIASES_CMD = {"verbatim": "verbatim-diff", "span-lock": "targeted-lock"}


def arguments(argv):
    parts = list(argv[1:] if argv[:1] == ["--"] else argv)
    if not parts:
        raise ValueError(USAGE)
    name = parts.pop(0).removeprefix("--")
    cmd = ALIASES_CMD.get(name, name)
    selectors = {"--field", "--paragraph", "--span"}
    allowed = {"extract": selectors, "verbatim-diff": selectors | {"--normalize"},
               "targeted-lock": selectors | {"--first-sentence"},
               "hygiene": set(), "clean-check": set(), "evidence": {"--complete"}}
    if cmd not in allowed:
        raise ValueError(USAGE)
    files, opts = [], {}
    while parts:
        arg = parts.pop(0)
        if not arg.startswith("--"):
            files.append(arg)
        elif arg in allowed[cmd] and arg not in opts:
            if arg in selectors and (not parts or parts[0].startswith("--")):
                raise ValueError(f"missing value for {arg}")
            opts[arg] = parts.pop(0) if arg in selectors else True
        else:
            raise ValueError(f"unexpected argument: {arg}")
    if len(files) != (1 if cmd in ("extract", "hygiene") else 2):
        raise ValueError(USAGE)
    if "--field" in opts and "--paragraph" in opts:
        raise ValueError("select one source field or paragraph")
    if cmd == "targeted-lock" and ("--span" in opts) == ("--first-sentence" in opts):
        raise ValueError("select --span or --first-sentence")
    return cmd, files, opts


def run(argv):
    cmd, files, opts = arguments(argv)
    raw = read(files[0])
    if cmd == "hygiene":
        return hygiene(raw)
    info = dict(source_sha256=sha(raw))
    if len(files) == 2:
        draft = read(files[1])
        info["candidate_sha256"] = sha(draft)
    if cmd in ("clean-check", "evidence"):
        data = parse(raw, evidence=True)
        if not isinstance(data, (list, dict)):
            raise ValueError("expected an evidence object or array")
        report = evidence(data, draft, cmd == "clean-check" or "--complete" in opts)
        if cmd == "clean-check":
            report["issues"].extend(hygiene(draft)["issues"])
            report["issues"].extend(dict(kind="possible_hedge", offset=m.start(), mark=m[0])
                                    for m in re.finditer(HEDGES, draft, re.I | re.X))
            # Keep routine tool output small. Detailed evidence paths appear in issues.
            for side in ("evidence", "draft"):
                features = report[side]
                features["number_count"] = len(features.pop("numbers"))
        return {**info, **report}

    source = raw
    if "--field" in opts:
        source = field(raw, opts["--field"])
    elif "--paragraph" in opts:
        label = opts["--paragraph"]
        if files[0].lower().endswith(".json") or raw.lstrip("\ufeff \r\n\t").startswith("{"):
            source = field(raw, label)
        else:
            source = paragraph(raw, label)
    span = opts.get("--span")
    if cmd == "targeted-lock":
        return dict(**info, selected_sha256=sha(source),
                    **span_lock(source, draft, "--first-sentence" in opts, span))
    start, end = bounds(source, span)
    block = source[start:end]
    info.update(span=[start, end], selected_sha256=sha(block))
    if cmd == "extract":
        return dict(**info, text=block, issues=[])
    if "--normalize" in opts:
        import unicodedata

        def normalized(value):
            return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))

        info["normalized_equal"] = normalized(block) == normalized(draft)
    return dict(**info, exact=block == draft, issues=differences(block, draft))


def main(argv):
    if argv in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    try:
        report = run(argv)
        status = int(bool(report["issues"]))
    except (ValueError, ArithmeticError, OSError, RecursionError) as error:
        report = dict(issues=[dict(kind="input_error", detail=str(error))])
        status = 2
    command = next((arg for arg in argv if arg != "--"), None)
    result = dict(command=command, ok=status == 0, **report)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
