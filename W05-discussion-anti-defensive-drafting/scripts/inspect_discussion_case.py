"""Build an offline, source-addressable reading index. Never edit the input."""
from collections import defaultdict
import hashlib
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath


def normal(text):
    if not text.isascii():
        text = unicodedata.normalize("NFKC", text).translate(str.maketrans("−﹣–—", "----"))
    # In inverse units the exponent is not an interval endpoint.
    if "-1" not in text:
        return text
    return re.sub(r"([μmunpk]?(?:g|mol))\s*[·⋅ ]\s*([mμ]?L|kg|h)\s*\^?-1(?!\d)", r"\1/\2", text, flags=re.I)


def canon(token):
    try:
        n = Decimal(token)
        if not n.is_finite() or abs(n.adjusted()) > 100:
            return token
        value = format(n, "f")
        return value.rstrip("0").rstrip(".") if "." in value else value
    except InvalidOperation:
        return token


NUM = r"[+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+\-]?\d+)?"
UNIT = (r"(?:个?百分点|percentage points?\b|[%‰]|(?:[μmunpk]?g|[μmun]?mol|[mμ]?L|kg)(?:[/·](?:[mμ]?L|kg|g|h))?(?![a-z])"
        r"|小时|分钟|天|周|个月|次|组|批|例|份|人|张|毫米|(?:h|min|minutes?|days?|weeks?|months?|hours?|ms|seconds?)\b)")
VALUE = re.compile(r"(?<![A-Za-z0-9.])(" + NUM + r")\s*(" + UNIT + ")?", re.I)
CI = r"(?:置信区间|可信区间|四分位(?:距|数?间距|数范围)|误差(?:范围|区间)|区间|范围|CI\b|CrI\b|IQR\b|interval|range)"
PAIR = re.compile(
    r"(?P<open>[\[(]|" + CI + r"\s*[:=为]?)?\s*(?P<a>" + NUM +
    r")\s*(?P<u1>" + UNIT + r")?\s*(?P<sep>至|到|~|∼|-|±|to\b|,|、)\s*(?P<b>" +
    NUM + r")\s*(?P<u2>" + UNIT + r")?", re.I)
BAND_KEY = re.compile(r"ci(?:[_ ]?\d+%?)?$|iqr|四分位|confidence|interval|range|bounds?|区间|范围|上下限", re.I)
LEVEL = re.compile(r"(?:^|[/_ ])(?:ci|confidence[_ ]interval|置信区间)[_ ]?(\d{2})%?(?!\d)|"
                   r"(\d{2})%?[_ ]?(?:ci|置信区间)(?![a-z])", re.I)
LOW = re.compile(r"(?:^|[_ .])(?:lo|lcl|low|lower|lower_bound|min)$|下限|下界", re.I)
HIGH = re.compile(r"(?:^|[_ .])(?:hi|ucl|high|upper|upper_bound|max)$|上限|上界", re.I)


def quantities(text):
    """Parse paired endpoints first so the separator in 2-4 is never a sign."""
    text = normal(text)
    numbers, pairs, units = [], [], {}

    def add(token, unit=None):
        value = canon(token)
        numbers.append(value)
        if unit:
            unit = re.sub("percentage points?|个百分点", "百分点", unit, flags=re.I)
            unit = re.sub(r"^(minute|hour|second|day|week|month)s$", r"\1", unit, flags=re.I)
            units.setdefault(value, []).append(unit)
        return value

    def singles(part):
        for match in VALUE.finditer(part):
            add(*match.groups())

    pos = 0
    for found in PAIR.finditer(text):
        m = found.groupdict()
        if m["sep"] in (",", "、") and not m["open"]:
            continue
        if found.start() and text[found.start() - 1].isascii() and text[found.start() - 1].isalnum() and not m["open"] and not found[0][0].isspace():
            continue
        singles(text[pos:found.start()])
        a = add(m["a"], m["u1"] or m["u2"])
        b = add(m["b"], m["u2"] or m["u1"])
        pairs.append([a, "±" if m["sep"] == "±" else "至", b])
        pos = found.end()
    singles(text[pos:])
    return numbers, pairs, units


TAGS = {
    "设计与分组": r"设计|分[组层]|随机|盲法|配对|独立|重复|样本|对象|阶段|批|[厂组]|条件|design|sample|group|replicate|stage|plant|\bn\b",
    "比较": r"对照|参照|相比|相对|比较|差|高于|低于|增加|下降|改善|变化|control|compar|effect|estimate|delta",
    "阴性": r"阴性|未[见发检观达]|无显著|不显著|无统计|未能|negative|null\b|non.significant",
    "机制": r"机制|解释|假说|假设|通路|中介|归因|mechanism|hypothesis|explanation",
    "边界与验证": r"限制|局限|仅|范围|边界|放大|规模|外推|验证|复核|功效|效能|把握度|非随机|未测|未做|不能|power|limit|scale|validat|scope",
    "下一步": r"计划|下一步|拟|后续|未来|建议|(?<![a-z])plans?(?![a-z])|next|future|recommend",
}
UNVERIFIED = re.compile(r"待核|未核|待(?:作者)?确认|待查|存疑|疑问|疑虑|未经证实|未经核实|未确认|会不会|猜测|无据|无依据|未证实|未获证实"
                        r"|unverified|unconfirmed|unchecked|open.question|to.(?:verify|check)|pending|speculat|unsupported|not.verified", re.I)
PROPOSAL = re.compile(r"建议|可考虑|设想|proposal|suggestion|recommendation|\b(?:authors?|we) recommends?\b", re.I)
PLAN = re.compile(r"拟[于在将开展]|将[在于采用比较开展]|下一步|后续|未来研究|(?<!按)计划(?!内)|(?<![a-z])plans?(?![a-z])|next.steps?|future.(?:work|stud|research)|we will", re.I)
CONFIRMED = re.compile(r"已(?:证实|确认|核实|知|验证)|记录支持|有据|有依据|实测|研究记录|确证|事实|真实(?:边界|局限)"
                       r"|verified|confirmed|documented|established|evidence.backed|supported|facts?\b", re.I)
META = re.compile(r"^(?:.*_id|id|date|version|source|permission|timestamp|url|doi|ref|references?|citation|path|file|filename|status|编号|日期|版本|来源|出处|文献|索引|序号|标签)$", re.I)
EDITOR = {"task", "task_instruction", "instruction", "instructions", "request", "prompt", "任务", "任务说明", "写作要求"}
CONTROL = {"output_contract", "output_mode", "material_base", "network", "case_version", "metadata", "meta", "schema_version", "config", "output_requirements", "language", "style", "format", "output_format", "locale"}
FILES = {"materials", "research_materials", "files", "attachments", "resources", "documents", "材料", "附件"}
LENGTH = {"length", "word_count", "word_range", "length_target", "target_length", "字数", "篇幅", "字数要求"}
TEXT_TYPES = {".json", ".md", ".markdown", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".jsonl", ".tex", ".rst"}
FILE_REF = re.compile(r"^(?:[^\r\n<>|:*?]+)\.(?:jsonl?|md|txt|csv|tsv|ya?ml|tex|markdown|rst)$", re.I)
WORD_RANGE = re.compile(r"(\d+)\s*(?:-|~|至|到|to|and)\s*(\d+)\s*-?\s*(?:个?(?:中文|英文))?(汉字|字|词|words?|characters?)", re.I)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def declared_path(name):
    return str(PurePosixPath(str(name).replace("\\", "/").removeprefix("/input/")))


BOUNDARY = {
    "nonrandom": r"非随机|未(?:经|作|做|采用|实施|进行)?随机|自行(?:选择|决定)|自选分组|non[- ]?random|not (?:assigned |allocated )?random|self[- ]select|without random|no random|chose[n]? (?:their|its) own",
    "observational": r"观察性|观察研究|observational",
    "cross_sectional": r"横断面|cross[- ]sectional",
    "retrospective": r"回顾性?|retrospect",
    "single_center": r"单(?:一)?(?:中心|机构|院区|站点|场地|校区|工厂)|仅(?:在|来自|纳入)?一(?:家|所|个|处)(?:中心|机构|工厂|学校|医院|场地)|single[- ](?:cent[er]{2}|institution|site|facility|school)|(?:at|from|in) one (?:cent[er]{2}|site|facility|school)",
    "sample_limit": r"小样本|样本(?:量|数)?(?:较少|较小|有限|不足|偏小)|small sample|limited sample|few participants",
    "follow_up": r"随访|追踪期|观察窗|观察期|follow[- ]?up|followed for|observation (?:window|period)",
    "population": r"未(?:覆盖|涉及|纳入|包括)|纳入范围|局限于|限于|仅(?:纳入|限|涵盖|包括|覆盖|涉及)|restricted to|limited to|excluded|only included|did not include|only .{0,60}eligible|(?:for|among|in) [a-z -]+ (?:with|containing) exactly\b",
    "unadjusted": r"未(?:校正|调整)|did not adjust|not adjusted|unadjusted",
    "uncompared": r"未(?:做|开展|进行|检验|比较).{0,18}(?:差异检验|效应差异|两两比较|交互作用)|no pairwise|(?:did not|without) (?:conduct(?:ing)? )?pairwise",
    "test_conditions": r"只在.{1,20}(?:下|中|条件)|仅使用上述|仅在.{1,10}条件|只测试了|仅测试了|只测了|仅考察了|used only|only used|tested only|only tested",
    "measurement": r"未(?:直接)?(?:测量|测定|测得|记录|评估|收集)|没有(?:直接)?测|仅测|测量口径|自报|self[- ]report|(?:not|never) (?:directly )?(?:measure|record|assess|collect)|measured only",
    "validation_scope": r"未(?:验证|复核)|未作验证|[仅只](?:验证|复核)|(?:放大|验证).{0,10}[仅只]|验证范围|validation (?:only|covered)|only .{0,20}(?:validated|verified)",
    "power": r"功效|把握度|检验效能|\bpower(?:ed)?\b",
}
NEGATIVE = (r"阴性|未(?:曾|能)?(?:见|检出|发现|观察到|显示|达到|达|获).{0,16}(?:差异|显著|统计|关联|改善|变化|增加|下降|效应|终点|标准|目标|阈值|效果)"
            r"|无(?:明显|显著|统计学意义|统计).{0,6}差异|差异(?:无|不具)统计|不显著|无统计学意义|无显著|未达标"
            r"|\b(?:null result|null finding|non[- ]?significant|not (?:statistically )?significant|did not (?:differ|reach|meet|detect)|failed to (?:reach|meet|detect)|"
            r"no (?:evidence of (?:a |an )?)?(?:statistically )?(?:significant |detectable |clear |reliable )?(?:between[- ]group )?(?:difference|change|effect|association|reduction|improvement)|not met)\b")
UP = r"高于|更高|升高|上升|增加|提高|增多|延长|大于|多于|(?<!最)高出|比[^，。；]{1,12}高|higher|greater|increas|longer|rose|above"
DOWN = r"低于|更低|下降|减少|降低|缩短|小于|少于|低出|比[^，。；]{1,12}低|lower|less than|smaller|decreas|shorter|reduc(?:ed|tion)|fell"
GROUP = re.compile(
    r"(?:试验|实验|干预|处理|常规|标准|安慰剂|空白|基线|参照|对照|暴露|训练|验证|提示|比较|观察|启用|未启用|[甲乙丙丁A-Z])组|[甲乙丙丁A-Z]厂"
    r"|\b(?:group|site|plant|arm|factory|cohort)\s+[A-Z0-9]\b|\b(?:test|treatment|control|experimental|comparison|reference|intervention|placebo|usual care|standard|trained|untrained|exposed|unexposed) (?:group|arm|cohort)\b", re.I)
STAGE = re.compile(r"第?[一二三四五\d]+阶段|(?:阶段|亚组)[一二三四五\dA-Z甲乙丙丁]+|(?:独立|外部|放大|内部|主)验证|主分析|主试验|筛选阶段|[甲乙丙丁A-Z](?:厂|馆|站|线|院|亚组)"
                   r"|\b(?:stage|phase|site|plant|factory|subgroup)[_ ](?:[\divx]+|[A-Z])\b|screening|(?:independent|external|internal|primary) (?:validation|analysis)", re.I)
SAMPLE = re.compile(r"(?:(?<![a-z])n\s*[:=]|样本量(?:为|是|[:=])?|各(?:有|含|纳入)?|共纳入|sample size (?:of |was )?)\s*(\d+)"
                    r"|(?<![\d.])(\d+)\s*(?:个?(?:独立)?(?:批次|样本|班级|站点|周期|车间|工厂)|名|位|例|人|份|条线|件|台|所"
                    r"|个(?!百分点|月|小时)|(?:(?:independent|new) )?(?:participants|patients|samples|sites|trials|subjects|units|batches|records|students|items|plots|runs|schools|lines|devices|teams|documents|warehouses|queries)\b)", re.I)
PVAL = re.compile(r"(?<![a-z])p(?:[-_ ]?value|值)?\s*([<>=≤≥为]=?)\s*(" + NUM + ")", re.I)
POINT_KEY = re.compile(r"(?:estimate|difference|effect|mean|median|delta|point|rate|点估计|差值|均差|均值|效应量|中位数)$", re.I)


def boundary_concepts(text):
    return [name for name, pattern in BOUNDARY.items() if re.search(pattern, text, re.I)]


def is_negative(text):
    return bool(re.search(NEGATIVE, text, re.I))


def direction(text):
    """Only explicit, unambiguous directional wording. A signed estimate may be a level."""
    if is_negative(text) or re.search(r"未[见有]?增加|并未|并不|not (?:higher|lower)|(?:no|without) (?:increase|decrease)", text, re.I):
        return None
    up, down = (bool(re.search(p, text, re.I)) for p in (UP, DOWN))
    if up != down:
        return "up" if up else "down"


def group_names(text):
    return list(dict.fromkeys(m[0] for m in GROUP.finditer(text)))


def sample_sizes(text):
    text = normal(text)
    return [m[1] or m[2] for m in SAMPLE.finditer(text) if not (m[1] and re.match(r"\s*(?:%|\.\d|个百分点)", text[m.end():]))]


def p_values(text):
    return [{"≤": "<=", "≥": ">=", "为": "="}.get(m[1], m[1]) + canon(m[2]) for m in PVAL.finditer(normal(text))]


def interval_type(text):
    if re.search(r"IQR|四分位|interquartile", text, re.I):
        return "IQR"
    if re.search(r"(?<![a-z])ci(?![a-z])|置信区间|confidence[_ ]interval", text, re.I):
        return "CI"


def compact_status(context, outline):
    # Source labels outrank punctuation. A plan may itself ask a research question.
    if UNVERIFIED.search(context) or re.search(r"(?:^|[/\s])(?:questions?|unresolved|疑虑|待定)(?:$|[/\s:：])", context, re.I):
        return "待核"
    if outline and re.search(r"未报告|未提及|未说明|not reported|unreported|not documented", context, re.I):
        return "待核"
    if PROPOSAL.search(context):
        return "建议"
    if PLAN.search(context) or re.search(r"\bplanned\b|author_next_steps", context, re.I):
        return "计划候选"
    if re.search(r"机制(?:解释|假说)|解释假说|假设性解释|推测|working hypothesis|proposed mechanism|hypothesized", context, re.I):
        return "解释候选"
    if outline and (CONFIRMED.search(context) or re.search(r"依据[：:]|observed", context, re.I)):
        return "提纲待对照"
    if re.search(r"[?？]", context) or (outline and "是否" in context):
        return "待核"
    return "提纲待对照" if outline else "记录候选"


def editorial(tasks, fields):
    """Keep the exact brief clauses alongside normalized editorial metadata."""
    text = "\n".join(tasks)
    language = fields.get("language") or text
    lang = re.search(r"中文|汉语|\bzh\b|英语|英文|English|\ben\b|Chinese", language, re.I)
    code = ("zh" if re.search(r"中文|汉语|zh|Chinese", lang[0], re.I) else "en") if lang else None
    spans = list(WORD_RANGE.finditer(normal(text)))
    ranges = list(dict.fromkeys((int(m[1]), int(m[2])) for m in spans))
    unit = fields.get("unit") or (spans[0][3] if spans else "")
    if unit:
        unit = "words" if re.match("words?|词", unit, re.I) else "characters"
    else:
        unit = "words" if code == "en" else "characters"
    clauses = [p.strip() for p in re.split(r"[，。；\n]|(?<=[.?!])\s+", text) if p.strip()]
    style = fields.get("style") or " / ".join(p for p in clauses if re.search(
        r"文体|风格|学术|期刊|语气|简洁|连贯|正式|人称|journal|academic|style|formal|prose|tone", p, re.I))
    topics = fields.get("topics", []) + [p for p in clauses if re.search(
        r"比较|解释|交代|讨论.{1,8}(?:范围|结果)|验证|机制|衔接|保留|重点|说明|概括|回应|分段|段落|末段|下一步|后续研究"
        r"|include|interpret|discuss\b|explain|compar|address|cover|present|summari[sz]|conclude|close with|paragraph", p, re.I)]
    return dict(language=code or fields.get("language"), style=style or ("论文讨论" if code == "zh" else "Discussion"),
                required_topics=list(dict.fromkeys(topics)), length_unit=unit,
                length_target=list(ranges[0]) if len(ranges) == 1 else None), len(ranges) > 1


def fact_details(row):
    """Attach explicit cues only. Keep source paths for cross-checking associations."""
    text, loc = row["text"], row["at"].split(":L")[0]
    key = loc.rsplit("/", 1)[-1]
    scope = row.get("context", "")
    full = " ".join((scope, text, loc))
    nums = row.get("numbers", [])
    stage = STAGE.search(text) or STAGE.search(full)
    size, pv = sample_sizes(text), p_values(text)
    if re.search(r"^(?:n|n_.*|sample[_ ]?size|样本[量数]|.*(?:人数|例数|批次数))$", key, re.I) and nums:
        size = nums[:1]
    if re.fullmatch(r"p(?:[-_ ]?value|值)?", key, re.I) and nums:
        pv = p_values("p" + ("" if re.match("[<>=≤≥]", text) else "=") + text)
    band = interval_type(key + " " + text) or (interval_type(scope) if row.get("intervals") else None)
    points = []
    if POINT_KEY.search(key):
        points = nums[:1]
    elif nums and not re.search(BOUNDARY["power"], text, re.I):
        point_pattern = (r"(?:差值?|均值|中位数|点估计|估计值|比例|率|比值|高出|降低|增加|下降|为|"
                         r"\b(?:mean|median|estimate|difference|effect|by|was|were|of))\s*(?:为|是|[=:]|of|was)?\s*(" + NUM + r")")
        # Mask intervals and tests by position, even when an endpoint equals the estimate.
        clean = PAIR.sub(" ", PVAL.sub(" ", normal(text)))
        points = [v for m in re.finditer(point_pattern, clean, re.I)
                  if (v := canon(m[1])) in nums and v not in size
                  and not re.match(r"\s*%\s*(?:CI|置信区间|confidence)", clean[m.end():], re.I)]
        if row.get("intervals") and not points:
            ends = {x for a, _, b in row["intervals"] for x in (a, b)}
            points = [v for v in nums if v not in ends and v not in size and v not in {"90","95","99"}
                      and not any(p.lstrip("=<>") == v for p in pv)]
    negative = is_negative(text) or (re.fullmatch(r"(?:significant|显著)", key, re.I) and text.lower() == "false")
    explicit_stage = re.search(r"(?:phase|stage|阶段)=([^=]+?)(?= \w+=|$)", scope, re.I)
    groups = group_names(full)
    if not groups:
        groups = re.findall(r"(?:group|arm|control|comparator|组别|对照)=([^=]+?)(?= \w+=|$)", scope, re.I)
    stage_name = explicit_stage[1] if explicit_stage else (stage[0] if stage else None)
    # Preserve the row label in a fixed-width table, even for unfamiliar group names.
    first_cell = re.match(r"([^\d|\n]+?)\s{2,}(?=[+-]?\d)", normal(text))
    if first_cell and not groups and row.get("intervals"):
        groups = [first_cell[1].strip()]
    info = dict(groups=groups, stage=stage_name, direction=direction(text),
                negative=bool(negative), sample_sizes=size, estimates=points, p_values=pv, interval_type=band)
    return {k: v for k, v in info.items() if v}


def worksheet(anchors):
    facts, limits, questions, plans = [], [], [], []
    for row in anchors:
        text, status = row["text"], row["status"]
        loc = row["at"].split(":L")[0]
        context = " ".join([loc, row.get("context", ""), text])
        if re.fullmatch(r"#+\s*[^。?!？！]*", text) or not re.search(r"\w", text):
            continue
        # A source label is useful for routing, never a substitute for a study record.
        if status == "待核":
            questions.append(dict(row, warning="待核，禁写成缺陷、猜测性免责或既定计划"))
        elif status in ("计划候选", "建议"):
            if re.search(r"合作者|co[- ]?author|collaborator|reviewer|审稿人", context, re.I) and not re.search(
                    r"已采纳|(?<!not )\bapproved\b|(?<!合)作者(?:计划|下一步|建议)|(?<!co[- ])\bauthors?\b", context, re.I):
                continue
            if status == "建议" and not re.search(r"作者|课题组|团队|我们|authors?|we recommend", context, re.I):
                continue
            plans.append(dict(row, commitment="suggestion" if status == "建议" else "plan"))
        elif status == "记录候选":
            item = dict(row, **fact_details(row))
            concepts = boundary_concepts(text)
            if concepts or re.search(r"设计|design|limitations?|boundar|局限|限制|条件|范围|未做|未覆盖|只在|仅使用|限于|未校正|未调整|未检验"
                                     r"|随机分组|(?:not adjust|no pairwise)|仅在", text + " " + loc.rsplit("/", 1)[-1], re.I):
                limits.append(dict(item, concepts=concepts))
            if item.get("numbers") or item.get("negative") or item.get("direction") or not concepts:
                facts.append(item)
    # Link confirmed outline statements back to literal supporting records only.
    # Keep paraphrases in anchors for human reconciliation. Never certify by label.
    for row in anchors:
        if row["status"] != "提纲待对照":
            continue
        core = re.sub(r"^(?:[-* ]+)?(?:【[^】]+】|\[[^\]]+\]|[^:：]{1,18}[:：])\s*", "", row["text"])
        core = core.strip(" 。.\t")
        if len(core) < 4:
            continue
        for item in facts + limits:
            if core.casefold() in item["text"].casefold():
                item.setdefault("outline_refs", []).append({"source": row["source"], "at": row["at"]})
    return dict(verified_facts=facts, real_boundaries=limits, unverified_outline_questions=questions,
                author_next_steps=plans)


def conflicts(facts):
    """Report incompatible values at identical record coordinates, never reconcile."""
    by_key = defaultdict(dict)
    for row in facts:
        path = row["at"].split(":L")[0]
        key = re.split(r"\.(?:json|md|txt)/", path, flags=re.I)[-1]
        key = re.sub(r"^/(?:evidence|records?|data)/", "/", key, flags=re.I)
        if not row.get("numbers"):
            continue
        if not key or not re.fullmatch(NUM, normal(row["text"])):
            # Require identical statement skeletons for prose; no fuzzy pooling.
            key = re.sub(NUM, "#", normal(row["text"]))
            if len(key.strip()) < 6 or "|" in key or not re.search(r"差值|均值|组|率|效应|estimate|difference|mean|group", key, re.I):
                continue
        coord = (key, row.get("stage"), row.get("context", ""))
        by_key[coord][tuple(row["numbers"])] = {"source": row["source"], "at": row["at"], "text": row["text"]}
    return [list(rows.values()) for rows in by_key.values() if len(rows) > 1]


class Index:
    def __init__(self):
        self.tasks, self.modes, self.contracts = [], [], []
        self.fields, self.digests = {}, {}
        self.refs, self.inline, self.issues = set(), set(), []
        self.anchors, self.documents = [], {}
        self.readable = set()

    def anchor(self, src, loc, text, scope="", extra=()):
        text = text.strip()
        if not text or re.fullmatch(r"[-|\s:]+", text):
            return
        outline = bool(re.search(r"outline|提纲|写作大纲|discussion.plan", src + loc, re.I))
        context = " ".join((re.sub(r"discussion.plan", "outline", loc, flags=re.I), scope, text))
        status = compact_status(context, outline)
        tags = [label for label, p in TAGS.items() if re.search(p, context, re.I)]
        clean = re.sub(r"^\s*(?:#{1,6}\s+)?(?:\d+[.、)]\s+|[-*+]\s+)", "", text)
        numbers, pairs, units = quantities(clean)
        if is_negative(text) and "阴性" not in tags:
            tags.append("阴性")
        level = LEVEL.search(normal(loc))
        if level:
            pct = level[1] or level[2]
            numbers.append(pct)
            units.setdefault(pct, []).append("%")
        for pair in extra:
            if pair not in pairs:
                pairs.append(pair)
        if numbers:
            tags.append("数值")
        if pairs:
            tags.append("区间或误差")
        row = dict(source=src, at=loc, status=status, tags=tags, text=text)
        if scope:
            row["context"] = scope
        if numbers:
            row.update(numbers=numbers, intervals=pairs, units=units)
        self.anchors.append(row)

    def prose(self, src, loc, content, scope=""):
        heading, header, band_note = "", "", ""
        for n, line in enumerate(content.splitlines(), 1):
            if not line.strip():
                if header:
                    header, band_note = "", ""
                continue
            if line.lstrip().startswith("#"):
                heading, header, band_note = line.strip(), "", ""
                if re.search(r"^#+\s*(?:待核实?|作者计划|已确认|已证实|局限|unverified|verified|author plan)\s*[:：]\s*\S", heading, re.I):
                    self.anchor(src, f"{loc}:L{n}", heading.lstrip("# "), scope)
                    heading = ""
                continue
            if re.fullmatch(r"(?:design notes|measures|results|site records|methods|study notes)", line.strip(), re.I):
                heading, header, band_note = line.strip(), "", ""
                continue
            if interval_type(line) and not re.search(r"\d", line) and "|" not in line:
                band_note = line
            if re.search(r"\S\s{2,}\S", line) and not re.search(r"\d", line) and band_note:
                header = line
            if "|" in line and not re.search(r"\d|待核|计划|建议|已证|事实|verified|planned|question", re.sub(r"\d+%", "", line), re.I) and re.search(r"组|厂|阶段|均值|指标|来源|状态|group|mean|status|stage|source", line, re.I):
                header = line
                if not re.search(r"\d", line):
                    continue
            context = " ".join(filter(None, (scope, heading, band_note if header else "", header)))
            outline = bool(re.search(r"outline|提纲|写作大纲", src + loc, re.I))
            mixed = outline or UNVERIFIED.search(line) or PROPOSAL.search(line) or PLAN.search(line)
            if mixed:
                # Preserve a labelled item's continuation, but start afresh at a new status.
                parts = re.split(r"(?<=[；;])|(?<=[。！？?!.,，])\s*(?=(?:【|\[)?(?:已证|记录|待核|待查|未核|建议|真实|局限|计划|作者|合作者|下一步|verified|unverified|author|plan|future))", line, flags=re.I)
                if not outline and not UNVERIFIED.search(line) and not PLAN.search(line):
                    parts = [p for s in parts for p in re.split(r"(?<=[。])|(?<=[.!?])\s+(?=[A-Z])", s)]
            elif len(line) < 8000:
                parts = re.split(r"(?<=[。；;])|(?<=[.!?])\s+(?=[A-Z])", line)
            else:
                parts = [line]
            # A row can name its site once, then report estimates in separate sentences.
            site = ""
            for part in parts:
                labels = STAGE.findall(part)
                if labels:
                    site = ""
                self.anchor(src, f"{loc}:L{n}", part, (context + " " + site).strip())
                if not mixed and len(labels) == 1:
                    site = labels[0]

    def material(self, src, loc, name, content):
        name = declared_path(name)
        rel = str(PurePosixPath(src).parent / name)
        if content is None:
            self.refs.add(rel)
            return
        if not str(content).strip() or content in ([], {}):
            self.issues.append(f"空附件 {rel}")
            return
        self.inline.add(rel)
        if isinstance(content, str) and name.lower().endswith(".json"):
            try:
                content = json.loads(content)
            except ValueError:
                self.issues.append(f"内嵌 JSON 无法解析 {rel}")
        control = PurePosixPath(name).name.lower() in ("input.json", "case.json", "task.json")
        self.walk(src, loc + "/" + name, content, not control)

    def walk(self, src, loc, data, evidence=False, scope="", collection=False):
        if isinstance(data, list):
            if len(data) == 2 and BAND_KEY.search(loc.rsplit("/", 1)[-1]) and all(re.fullmatch(NUM, normal(str(x))) for x in data):
                self.anchor(src, loc, dumps(data), scope, [[canon(str(data[0])), "至", canon(str(data[1]))]])
                return
            for i, item in enumerate(data):
                self.walk(src, f"{loc}/{i}", item, evidence, scope, collection)
            return
        if not isinstance(data, dict):
            if data is None:
                return
            val = str(data).strip()
            if collection and FILE_REF.fullmatch(val):
                self.material(src, loc, val, None)
            elif val.startswith(("{", "[")):
                try:
                    nested = json.loads(val)
                except ValueError:
                    self.prose(src, loc, val, scope)
                else:
                    self.walk(src, loc, nested, evidence, scope, collection)
            elif evidence or val:
                self.prose(src, loc, val, scope)
            return

        path = next((data.get(k) for k in ("path", "filename", "file", "name") if isinstance(data.get(k), str) and FILE_REF.fullmatch(data[k])), None)
        if path and (collection or any(k in data for k in ("content", "text", "data", "body"))):
            content = next((data[k] for k in ("content", "text", "data", "body") if k in data), None)
            self.material(src, loc, path, content)
            return
        labels = [str(v) for k, v in data.items() if re.fullmatch(
            r"(?:source[_ -]?)?(?:state|status|type|kind|label)|source|provenance|来源|状态|性质|类型|来源状态|标签", k, re.I) and isinstance(v, str)]
        labels += [f"{k}={v}" for k, v in data.items() if evidence and isinstance(v, str) and re.fullmatch(
            r"stage|phase|site|plant|subgroup|group|arm|control|comparator|outcome|endpoint|metric|unit|measure|阶段|名称|产线|厂|组别|亚组|对照|终点|指标|单位", k, re.I)]
        scope = " ".join(filter(None, [scope] + labels))
        bounds = [next((str(v) for k, v in data.items() if p.search(k) and re.fullmatch(NUM, str(v))), "") for p in (LOW, HIGH)]
        if all(bounds):
            self.anchor(src, loc, "[" + ", ".join(bounds) + "]", scope)
        for key, value in data.items():
            tag = key.lower()
            pos = loc + "/" + key
            if re.fullmatch(r"(?:source[_ -]?)?(?:state|status|type|kind|label)|来源状态|状态|性质|类型|标签", tag) and isinstance(value, str):
                continue
            if tag in EDITOR and isinstance(value, str) and not evidence:
                self.tasks.append(value)
            elif not evidence and tag in {"language", "lang", "locale", "target_language", "语言", "目标语言"}:
                self.fields["language"] = str(value)
            elif not evidence and tag in {"style", "tone", "writing_style", "genre", "文体", "文风", "风格"}:
                self.fields["style"] = str(value)
            elif not evidence and tag in {"required_topics", "required_paragraphs", "themes", "topics", "paragraph_topics", "必需主题", "段落主题", "必须覆盖"}:
                self.fields.setdefault("topics", []).extend(map(str, value if isinstance(value, list) else [value]))
            elif tag in LENGTH and not evidence:
                if isinstance(value, dict) and {"min", "max"} <= value.keys():
                    if value.get("unit"):
                        self.fields["unit"] = str(value["unit"])
                    value = [value["min"], value["max"]]
                if isinstance(value, list) and len(value) == 2:
                    unit = self.fields.get("unit", "words" if "word" in tag else "字")
                    value = f"{value[0]}至{value[1]} {unit}"
                self.tasks.append(f"{key} {value}")
            elif tag == "output_mode" and not evidence:
                self.modes.append(value)
            elif tag == "output_contract" and not evidence:
                self.contracts.append(value)
                if isinstance(value, dict) and value.get("mode"):
                    self.modes.append(value["mode"])
            elif tag in CONTROL or (META.fullmatch(key) and not isinstance(value, (dict, list))) or tag in ("source", "provenance"):
                continue
            elif FILE_REF.fullmatch(key):
                self.material(src, loc, key, value)
            elif tag in FILES:
                self.walk(src, pos, value, True, scope, True)
            elif (collection or re.search("outline|evidence|提纲|研究记录", tag)) and isinstance(value, str) and FILE_REF.fullmatch(value):
                self.material(src, loc, value, None)
            else:
                is_record = evidence or bool(re.search("outline|evidence|records?|results?|data|研究|提纲|证据", tag))
                self.walk(src, pos, value, is_record, scope)

    def read(self, path, name):
        try:
            payload = path.read_bytes()
            raw = payload.decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            self.issues.append(f"{name} 无法读取 ({type(exc).__name__})")
            return
        self.documents[name] = raw
        self.digests[name] = hashlib.sha256(payload).hexdigest()
        if not raw.strip():
            self.issues.append(f"{name} 为空")
            return
        self.readable.add(name)
        base = path.name.lower()
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(raw)
            except ValueError:
                self.issues.append(f"{name} JSON 无法解析，请核对原文")
                self.prose(name, "", raw)
                return
            if data in (None, [], {}, ""):
                self.issues.append(f"{name} 缺少内容")
                return
            self.walk(name, "", data, base not in ("case.json", "input.json", "task.json"))
        elif base in ("task.md", "task.txt", "task-instruction.txt", "instruction.md", "instructions.md"):
            self.tasks.append(raw)
        elif not base.startswith(("output-requirements", "output_contract")):
            self.prose(name, "", raw)

    def finish(self):
        missing = []
        for ref in sorted(self.refs - self.readable - self.inline):
            # Some wrappers key embedded files by basename in a materials object.
            base = PurePosixPath(ref).name
            if base in self.inline and sum(PurePosixPath(r).name == base for r in self.refs) == 1:
                continue
            missing.append(ref)
        meta, ambiguous_length = editorial(self.tasks, self.fields)
        if ambiguous_length:
            self.issues.append("存在多个篇幅要求，按本案指令核实")
        if not any(x["status"] == "记录候选" for x in self.anchors):
            self.issues.append("未识别独立研究记录，请核查内嵌材料及原文")
        if len(set(map(dumps, self.contracts))) > 1:
            self.issues.append("文件契约不一致，核对本案要求")
        sheet = worksheet(self.anchors)
        discrepancies = conflicts(sheet["verified_facts"])
        disputed = {(r["source"], r["at"], r["text"]) for group in discrepancies for r in group}
        if discrepancies:
            self.issues.append("同一口径的数值可能冲突，回查阶段、分组、分析集、单位和勘误。未解决前勿选值或取平均。")
            for key in ("verified_facts", "real_boundaries"):
                sheet[key] = [r for r in sheet[key] if (r["source"], r["at"], r["text"]) not in disputed]
        required = set()
        intervals = set()
        for row in self.anchors:
            if row["status"] == "记录候选" and (row["source"], row["at"], row["text"]) not in disputed:
                required.update(row.get("numbers", []))
                intervals.update(map(tuple, row.get("intervals", [])))
        mode = "natural_text" if "natural_text" in self.modes or not self.modes else self.modes[0]
        contract = next((x for x in self.contracts if x), None)
        has_file = bool(contract and re.search(r"\.(?:json|md|txt)\b", dumps(contract), re.I))
        return dict(tasks=self.tasks, output_mode=mode, output_contract=contract,
                    delivery_mode="explicit_file" if has_file else "natural_text", **meta,
                    missing_materials=missing, issues=self.issues, conflicts=discrepancies,
                    status="review_inputs" if missing or self.issues else "indexed",
                    **sheet,
                    required_numbers=sorted(required), required_intervals=sorted(intervals),
                    files=list(self.documents), sha256=self.digests, anchors=self.anchors, documents=self.documents)


def inside(child, parent):
    return child == parent or parent in child.parents


def identifier(path):
    if path.is_file() and not path.is_symlink():
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(obj, dict):
                return obj.get("case_id")
        except (OSError, ValueError):
            pass
    return None


def write_report(work, name, data, protected=()):
    """Replace only a dedicated work report, never a symlink or a source."""
    work.mkdir(parents=True, exist_ok=True)
    target = work / name
    if target.is_symlink() or target.resolve() in protected or (target.exists() and target.stat().st_nlink > 1):
        raise ValueError("工作报告路径与受保护文件重合")
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inspect(source, work):
    root = source if source.is_dir() else source.parent
    index = Index()
    if not source.exists():
        index.issues.append(f"输入不存在 {source}")
    elif inside(root, work):
        raise ValueError("请使用独立工作目录")
    else:
        paths = [p for p in root.rglob("*") if p.suffix.lower() in TEXT_TYPES and p.is_file()
                 and not p.is_symlink() and inside(p.resolve(), root) and not inside(p.resolve(), work)]
        preferred = root / "case.json"
        case_id = identifier(preferred) or (identifier(source) if source.is_file() else None)
        # A common root may contain sibling case folders. Do not pool their data.
        inputs = [p for p in paths if p.name == "input.json"]
        ids = {p: identifier(p) for p in inputs}
        if len(inputs) == 1 and case_id and ids[inputs[0]] and ids[inputs[0]] != case_id:
            index.issues.append("case.json 与 input.json 的 case_id 不一致，需核实材料归属")
            paths = [p for p in paths if p == preferred]
        elif len(inputs) > 1:
            chosen = [p for p in inputs if (case_id and (ids[p] or p.parent.name) == case_id)
                      or (not case_id and p == source)]
            if len(chosen) != 1:
                index.issues.append("存在多份 input.json，需先定位唯一案例再读取")
            excluded = [p.parent for p in inputs if p not in chosen and p.parent != root]
            paths = [p for p in paths if p == preferred or
                     (len(chosen) == 1 and inside(p, chosen[0].parent) and not any(inside(p, d) for d in excluded)) or
                     ("common" in p.parts and not any(inside(p, q.parent) for q in inputs))]
        for path in sorted(paths, key=lambda x: (x != preferred, x.name != "input.json", str(x))):
            index.read(path, path.relative_to(root).as_posix())
    write_report(work, "discussion_brief.json", index.finish())


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    inspect(args.input.resolve(), args.out.resolve())
