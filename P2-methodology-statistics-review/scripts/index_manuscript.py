#!/usr/bin/env python3
"""Index actual manuscript files offline. Page and line numbers are one-based."""
import argparse
import hashlib
import json
import math
import re
import sys
import tempfile
from bisect import bisect_right
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import stat_check

HIGH = "high_priority_discrepancy"
REVIEW = "verify_in_context"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"重复 JSON 键 {key}")
        obj[key] = value
    return obj


def load_json(path):
    def invalid(value):
        raise ValueError(f"非标准 JSON 数字 {value}")

    def finite(value):
        number = float(value)
        return number if math.isfinite(number) else invalid(value)

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_duplicates,
                      parse_constant=invalid, parse_float=finite)


def save(path, obj):
    data = obj if isinstance(obj, str) else json.dumps(
        obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data.encode("utf-8"))
            f.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def contract_specs(contract):
    """Separate the top-level field inventory from the required subset."""
    specs, required = {}, set()

    def add(name, raw, default):
        if not isinstance(name, str) or not name.strip():
            return
        detail = raw if isinstance(raw, dict) else {"type": raw} if isinstance(raw, str) else {}
        specs.setdefault(name, {}).update(detail)
        if detail.get("required") is True or (default and raw is not False
                and detail.get("required") is not False and detail.get("optional") is not True):
            required.add(name)

    def fields(value, default):
        if isinstance(value, str):
            # Do not turn a sentence describing the output into mandatory keys.
            names = re.split(r"[,，]\s*", value.strip())
            if all(re.fullmatch(r"[\w.-]+", name) for name in names):
                for name in names:
                    add(name, {}, default)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    add(item, {}, default)
                elif isinstance(item, dict):
                    name = item.get("name") or item.get("field") or item.get("field_name") or item.get("key")
                    if isinstance(name, str):
                        add(name, item, default)
                    else:
                        fields(item, default)
        elif isinstance(value, dict):
            for name, detail in value.items():
                add(name, detail, default)

    def collect(value):
        if not isinstance(value, dict):
            fields(value, True)
            return
        req = ("required", "required_fields", "required_keys", "required_output_fields")
        wrappers = ("schema", "json_schema", "result.json", "result_schema")
        groups = ("fields", "output_fields", "properties", "optional_fields", "field_types", "types")
        present = {k for k in req + groups + wrappers if isinstance(value.get(k), (dict, list))}
        present.update(k for k in req if isinstance(value.get(k), str) and value[k] != "boolean")
        if not present:
            if value.get("type") != "object" and "$schema" not in value:
                fields(value, True)
            return
        for key in wrappers:
            if key in present:
                collect(value[key])
        for key in req:
            if key in present:
                fields(value[key], True)
        for key in groups:
            if key in present:
                default = key in ("fields", "output_fields") and not present.intersection(req)
                fields(value[key], default)

    collect(contract)
    return specs, [name for name in specs if name in required]


HEADER = re.compile(
    r"^#{1,6}\s*\S|^(?:\d+(?:\.\d+)*[.)、]?\s+|[一二三四五六七八九十]+、)\D.{0,75}$|"
    r"^(?:(?:materials? (?:and|&) )?methods?|abstract|introduction|background|"
    r"(?:statistical|data) analys[ei]s|study design|outcomes?|participants|sample size|"
    r"results?|discussion|limitations?|conclusions?|references|supplement(?:ary)?|appendix|"
    r"摘要|引言|前言|背景|研究设计|(?:材料与|对象与|研究)?方法|统计(?:学)?(?:分析|方法)|"
    r"样本量|结果|讨论|结论|参考文献|附录)(?:\s*$|[:：.。])", re.I)
LABEL = re.compile(r"(?:(?<![a-z])(?:supplementary\s+)?(?:table|tab\.|figure|fig\.?)|[图表])"
                   r"\s*(?:[A-Z]?\d+(?:[.-]\d+)*[a-z]?|[IVX]+(?![a-z])|[一二三四五六七八九十]+)", re.I)
TRUNCATED = re.compile(r"(?i)\[(?:[^\]\n]{0,32}truncated[^\]\n]{0,32}|[^\]\n]{0,12}已截断)\]|"
                       r"<<\s*truncated\s*>>|正文已截断|全文已截断")
PAGINATION = re.compile(r"(?im)^\s*(?:page\s+(\d+)\s*(?:of|/)\s*(\d+)|"
                        r"第\s*(\d+)\s*页\s*[,，/]?\s*共\s*(\d+)\s*页)\s*$")


def pdf_pages(data, warn):
    """Keep page positions even on a failed page. Try the next engine on failure."""
    faults, best, engine = [], [], ""
    for module in ("pymupdf", "fitz", "pypdf"):
        if module == "fitz" and engine == "pymupdf":
            continue
        doc = None
        try:
            lib = __import__(module)
            if module == "pypdf":
                from io import BytesIO
                doc = lib.PdfReader(BytesIO(data))
                if doc.is_encrypted and not doc.decrypt(""):
                    raise ValueError("encrypted PDF")
                count = len(doc.pages)
            else:
                doc = lib.open(stream=data, filetype="pdf")
                if doc.needs_pass:
                    raise ValueError("encrypted PDF")
                if doc.is_repaired:
                    warn("pdf_repaired", "解析器修复过文档，检查完整性")
                count = doc.page_count
            if count <= 0:
                raise ValueError("PDF 无页")
            if best and count != len(best):
                warn("page_count", f"解析器页数不一致 {len(best)} / {count}")
            if not engine:
                engine = module
            for i in range(count):
                if i < len(best) and best[i].strip():
                    continue
                if i >= len(best):
                    best.append("")
                try:
                    text = (doc.pages[i].extract_text() if module == "pypdf"
                            else doc[i].get_text("text")) or ""
                    best[i] = text
                    if text.strip() and module not in engine:
                        engine += "+" + module
                except Exception as exc:
                    faults.append(f"{module} p{i+1} {exc}")
            if all(p.strip() for p in best):
                break
        except Exception as exc:
            faults.append(f"{module} {exc}")
        finally:
            if doc is not None and hasattr(doc, "close"):
                doc.close()
    if not best:
        warn("pdf_unreadable", "无法解析 PDF，检查依赖、加密及文件损坏 " + " | ".join(faults))
    elif faults and any(not p.strip() for p in best):
        warn("pdf_fallback", " | ".join(faults))
    return engine or "unavailable", best


def index_file(path, source, warnings):
    def warn(code, detail, page=None):
        warnings.append(dict(source=source, page=page, code=code, detail=str(detail)))

    item = dict(source=source, pages=[], page_count=0, parser="unavailable")
    try:
        data = path.read_bytes()
        item.update(sha256=digest(data), bytes=len(data))
        ext = path.suffix.lower()
        pdf = ext == ".pdf" or b"%PDF-" in data[:32]
        if pdf:
            if b"%%EOF" not in data[-4096:]:
                warn("pdf_eof", "缺少文件尾标记，可能截断")
            item["parser"], texts = pdf_pages(data, warn)
        elif ext in {".txt", ".text", ".md", ".markdown", ".json", ".jsonl", ".csv", ".tsv", ".tex"}:
            encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            try:
                text = data.decode(encoding)
            except UnicodeDecodeError:
                encoding = "gb18030"
                text = data.decode(encoding)
                warn("encoding", "试用 GB18030，需核对编码")
            if "\x00" in text:
                raise ValueError("含 NUL，需确认编码或文件类型")
            if ext == ".json":
                try:
                    json.loads(text)
                except ValueError as exc:
                    warn("json_invalid", f"原文保留，检查截断 {exc}")
            item["parser"], texts = encoding, text.split("\f")
        else:
            warn("unsupported", "未解析，若为相关材料请单独检查")
            return item
    except (OSError, ValueError, RuntimeError) as exc:
        warn("unreadable", exc)
        return item

    item["page_count"] = len(texts)
    section = ""
    for number, text in enumerate(texts, 1):
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.split("\n")
        page = dict(page=number, text=text, line_count=len(lines), start_section=section,
                    sections=[], refs=[])
        item["pages"].append(page)
        if not text.strip():
            warn("no_text", "空页或扫描件，无可用文本层，需核看原页", number)
        elif pdf and len(re.sub(r"[\W\d_]", "", text)) < 10:
            warn("sparse_text", "文本极少，检查图表、页眉页脚或扫描层", number)
        if "\ufffd" in text or re.search(r"(?:\(cid:\d+\)){2,}", text):
            warn("glyphs", "存在疑似解码丢字", number)
        if TRUNCATED.search(text):
            warn("truncation_marker", "检测到截断标记，需核查原件", number)
        for m in PAGINATION.finditer(text):
            current, total = map(int, (m[1], m[2]) if m[1] else (m[3], m[4]))
            if total > len(texts) or current != number:
                warn("pagination", f"印刷页 {current}/{total} 与物理页不符，检查缺页或偏移", number)
        for i, line in enumerate(lines, 1):
            value = line.strip()
            if HEADER.match(value):
                section = value.lstrip("#").strip()
                page["sections"].append(dict(line=i, title=section))
            for m in LABEL.finditer(line):
                page["refs"].append(dict(line=i, label=m[0]))
    return item


# One input character per normalized character: all offsets still address the original.
_TRANS = str.maketrans("，；：％（）［］＝＜＞−–—‐‑﹣～⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉＋",
                       ",;:%()[]=<>------~-+01234567890123456789+")
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d{1,3}|[ \t]*[×x*][ \t]*10\^?[+-]?\d{1,3})?"
_COUNT = r"(?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?!\d|\.\d)"
_CI = r"(?:C\.?I\.?|confidence\s+intervals?|置信区间)(?![a-z])"
_RATIO = r"(?:a?OR|a?HR|a?RR|IRR|odds ratio|hazard ratio|risk ratio|relative risk|比值比|风险比|优势比|相对危险度)"
_DIFF = r"(?:r|β|beta|[Δδ]|S?MD|RD|estimate|coefficient|effect(?: size)?|(?:mean |risk )?difference|均数差|均值差|差值|效应量|回归系数)"
_TEST = r"(?:t|f|z|[χx]\s*(?:\^?2|²)|chi[- ]?(?:squared?|\^?2)|卡方)"
_STATS = (
    ("p", rf"(?<![a-z])p(?:[- ]?value|[-_]?adj(?:usted)?|值)?\s*(?P<op><=|>=|[<>=≤≥])\s*(?P<value>{_NUM})"),
    ("n", rf"(?<![a-z])n\s*[=:]\s*(?P<value>{_COUNT})"),
    ("df", r"(?<![a-z])(?:d\.?f\.?|自由度)(?:\s*[=:为])?\s*(?P<value>\d+(?:\.\d+)?)"),
    ("ci", rf"(?<![a-z\d.])(?:(?P<level>\d{{1,2}}(?:\.\d+)?)\s*%\s*)?{_CI}"
           rf"(?:(?:\s*[=:,为])?(?:\s*[\[(])?\s*(?P<low>{_NUM})\s*(?:,|;|-|~|to|至|到)\s*(?P<high>{_NUM})(?:\s*[\])])?)?"),
    ("statistic", rf"(?<![a-z])(?P<label>{_TEST}|{_RATIO}|{_DIFF})(?![a-z])"
                  rf"(?:\s*\((?P<df>\s*\d+(?:\.\d+)?(?:\s*,\s*\d+(?:\.\d+)?)?\s*)\))?"
                  rf"(?:(?:\s*(?:[=:,]|为|of\b)\s*|\s+)(?P<value>{_NUM}))?"),
    ("fraction", rf"(?<![\d./])(?P<k>{_COUNT})\s*(?:/|of\b|out of\b)\s*(?P<n>{_COUNT})(?!/)"),
    ("percent", r"(?<![\d.])(?P<value>\d{1,3}(?:\.\d+)?|\.\d+)\s*%"),
)
_STATS = [(k, re.compile(p, re.I)) for k, p in _STATS]
_LINK = re.compile(r"[\s,;:()\[\]|=]*(?:(?:two[- ]?(?:tailed|sided)|双侧|双尾)[\s,;:()\[\]|=]*)?", re.I)
_SIZE = rf"(?:\s*[:=(为])?(?:\s*n\s*[:=])?\s*({_COUNT})"
_TOTAL = re.compile(r"(?:\b(?:total(?: sample size)?|overall|enrolled|randomi[sz]ed)|总(?:体|计|样本量|人数)|合计|(?:共|共计)?(?:纳入|入组|招募)|共)"
                    + _SIZE, re.I)
_ARM = re.compile(r"(?:\b(?:arm|group)\s*[a-z0-9]+\b|\b(?:intervention|control|treatment|placebo)|(?<![a-z])n_?\d+|"
                  r"(?<![a-z])(?-i:[A-D])(?![a-z])|[\u4e00-\u9fffA-Za-z0-9]{1,6}组)" + _SIZE + r"(?!\s*%)", re.I)
_IN_ARM = re.compile(rf"(?<![\d./])({_COUNT})\s+(?:participants? |patients? )?in (?:the )?"
                     r"(?:(?:group|arm) [a-z0-9]+|intervention|control|treatment|placebo)\b", re.I)
_OTHER_TEST = re.compile(r"(?:one|1)[- ]?(tailed|sided)|adjusted p|p[-_]?adj|for (interaction|trend|heterogeneity)"
                         r"|单侧|单尾|校正后|交互|异质性|趋势检验|non[- ]?inferior|非劣|equivalence|等效检验", re.I)

# Method terms are search anchors. Co-occurrence alone never establishes a flaw.
_METHODS = {
    "sd": r"(?<![a-z])S\.?D(?![a-z])|standard deviations?|标准差",
    "sem": r"(?<![a-z])S\.?E(?:\.?M)?(?![a-z])|standard errors?(?: of the mean)?|标准误(?:差)?",
    "paired": r"(?<![a-z])paired\b|repeated[- ]measure(?:ment)?s?|within[- ](?:subject|patient)|(?<!非)配对|重复测量|自身对照",
    "independent_test": r"(?:independent(?:[- ]samples?)?|unpaired|two[- ]sample)\s+t[- ]?tests?|独立样本|非配对检验",
    "correlation_control": r"mixed[- ](?:effects?|models?)|\bGEE\b|per[- ](?:subject|patient|participant|meter) means?|"
                           r"cluster[- ]robust|混合效应|广义估计|个体均值",
    "multiplicity": r"multiple (?:comparisons|testing|endpoints)|post[- ]hoc|pairwise comparisons|"
                    r"\d+\s+(?:comparisons|hypotheses|tests)|多重(?:检验|比较)|两两比较|多个终点",
    "unadjusted": r"(?:no|without) (?:\w+ ){0,3}(?:adjustment|correction)|unadjusted p|未(?:作|做|经|进行)?(?:多重比较)?校正",
    "adjustment": r"Bonferroni|Holm\b|Benjamini|Tukey|Dunnett|\bF(?:DR|WER)\b|gatekeeping|层级检验|控制错误率",
    "sidedness": r"(?:one|two|1|2)[- ]?(?:sided|tailed)|[单双][侧尾]",
    "missing_data": r"missing(?: data| values?)?|imput(?:ation|ed)|complete[- ]case|\b(?:MCAR|MAR|MNAR|LOCF)\b|"
                    r"失访|缺失|插补|完整案例",
    "sensitivity": r"sensitivity analys[ei]s|robustness checks?|敏感性分析|稳健性检验",
}
_METHODS = {k: re.compile(v, re.I) for k, v in _METHODS.items()}
_PLUS_MINUS = re.compile(rf"(?<![\d.])(?P<mean>{_NUM})\s*(?:±|\+/-)\s*(?P<spread>{_NUM})", re.I)
_DISPERSION = re.compile(rf"(?<![a-z])(?P<label>SD|SEM|标准差|标准误)\s*[:=为]\s*(?P<value>{_NUM})", re.I)
_BOUNDED = re.compile(r"\bage\b|duration|length of stay|concentration|\bBMI\b|weight|non[- ]?negative|"
                      r"年龄|时长|住院天数|浓度|体重|非负|bounded|skewed|偏态|有界", re.I)
_NONRAW_PERCENT = re.compile(r"(?<!un)weighted|standardized rate|multiple responses?|(?<!未)加权|标化率|多选", re.I)

_FLOW_WORDS = {
    "total": r"(?:total\s+)?(?-i:N)\s*(?=[:=])|总样本量|总人数",
    "randomized": r"randomi[sz]ed|随机(?:分组|分配|入组)",
    "enrolled": r"enrolled|recruited|入组|纳入",
    "analyzed": r"analy[sz]ed|included in (?:the )?analysis|(?:最终)?纳入分析|完成分析|最终分析|分析集",
    "lost": r"lost(?: to follow[- ]?up)?|drop[- ]?outs?|dropped out|withdr(?:ew|awn|awals?)|失访|脱落|退出",
    "excluded": r"excluded|exclusions?|剔除|排除",
}
_FLOW_LABEL = "(?<![a-z])(?:" + "|".join(f"(?P<{k}>{v})" for k, v in
               sorted(_FLOW_WORDS.items(), key=lambda p: p[0] != "analyzed")) + ")(?![a-z])"
_FLOW_VALUE = rf"(?:\(\s*)?(?:n\s*[:=]\s*)?(?P<count>{_COUNT})(?!\s*(?:%|:\s*\d))"
_FLOW_AFTER = re.compile(_FLOW_LABEL + r"\s*(?:(?:[:=]|were|共|了|为)\s*)?" + _FLOW_VALUE, re.I)
_FLOW_BEFORE = re.compile(r"(?<![\d./])" + _FLOW_VALUE +
                          r"\s*(?:(?:participants?|patients?|subjects?|[例人名])\s*)?(?:(?:were|was)\s*)?" +
                          _FLOW_LABEL, re.I)
_EQUATION = re.compile(rf"(?<![a-z])n\s*[=:]\s*(?:({_COUNT})\s*(?:=|\()\s*)?"
                       rf"({_COUNT}(?:\s*\+\s*{_COUNT})+)(?:\s*=\s*({_COUNT}))?", re.I)


def flow_rows(s, span):
    """Link only nearby, uniquely named stages. Never assume enrollment = randomization."""
    # A subject count can follow its label or precede it. Do not use it twice.
    stages = sorted((m.start(), m.end(), next(k for k in _FLOW_WORDS if m[k]), m["count"])
                    for pattern in (_FLOW_AFTER, _FLOW_BEFORE)
                    for m in pattern.finditer(s) if "\n" not in m[0])
    segment = {}
    last = 0
    for a, b, key, value in stages + [(len(s), len(s), None, None)]:
        if a < last:
            continue
        if segment and (not key or key in segment or key in {"enrolled", "randomized", "total"} or
                        a-last > 100 or s[last:a].count("\n") > 1 or
                        (re.search(r"(?:group|arm) [A-Z]|\w组[: ]", s[last:a], re.I)
                         and not (len(segment) == 1 and len(_ARM.findall(s[last:a])) >= 2))):
            start = next((k for k in ("randomized", "enrolled", "total") if k in segment), None)
            if "analyzed" in segment and start:
                yield dict(kind="attrition", **span(first, last), stages=segment, baseline=start,
                           retained=bool(re.search(r"\bITT\b|intention.to.treat|imput|插补|意向",
                                                   s[s.rfind("\n", 0, first)+1:last+60].split("。")[0], re.I)),
                           hint="逐组查互斥流失、排除时间与分析集。ITT 或插补可能保留失访者。")
            segment = {}
        if not key:
            break
        if not segment:
            first = a
        last = b
        segment[key] = value
        yield dict(kind="flow_stage", **span(a, b), stage=key, count=value)


def df_review(x, row):
    """Return a conditional df comparison only when the design permits one."""
    if "df" not in x or not re.fullmatch(_TEST, x["label"], re.I):
        return
    label = x["label"].lower()
    dfs = list(map(Decimal, re.split(r"\s*,\s*", x["df"])))
    if re.search(r"Welch|Satterthwaite|mixed|adjusted|cluster|regression|unequal|混合|校正|回归|聚类|方差不齐", row, re.I):
        x["hint"] = "自由度可能依赖模型、方差或校正，查原输出，勿套整数公式。"
        return
    ns = re.findall(rf"(?<![a-z])n_?\d*\s*[:=]\s*({_COUNT})", row, re.I)
    n = int(_number(ns[0])) if len(ns) == 1 else None
    if not ns:
        counts = re.findall(rf"(?<![\d.])({_COUNT})\s*(?:participants?|patients?|subjects?|pairs?|例|人|对)", row, re.I)
        if len(counts) == 1:
            n = int(_number(counts[0]))
    if len(ns) in (2, 3) and re.search(r"n_?1\s*=|group|arm|组|two[- ]sample", row, re.I):
        parts = [int(_number(v)) for v in ns]
        n = sum(parts) if len(ns) == 2 else parts[0] if sum(parts[1:]) == parts[0] else None
    k_hit = re.search(r"(?<![a-z])k\s*=\s*(\d{1,3})|(\d{1,3})\s*(?:groups?|arms?|组)", row, re.I)
    k = int(k_hit[1] or k_hit[2]) if k_hit else None
    expected, explicit, formula = [], False, ""
    if label == "t":
        paired = bool(re.search(r"(?<![a-z])paired|one[- ]sample|(?<!非)配对|单样本", row, re.I))
        pooled = bool(re.search(r"pooled|(?<!un)equal[- ]variance|Student'?s?|(?<!不)等方差", row, re.I))
        x["hint"] = "配对/单样本 df=n−1；合并方差两独立组 df=n1+n2−2。先核分析单位及 Welch。"
        independent = re.search(r"independent|unpaired|two[- ]sample|独立样本|非配对", row, re.I)
        if n and n > 2 and len(dfs) == 1 and dfs[0] == int(dfs[0]):
            expected = [[n-1]] if paired else [[n-2]] if pooled or independent else [[n-1], [n-2]]
            explicit = paired or pooled
            formula = " 或 ".join(f"{n}−{n-v}={v}" for v, in expected)
    elif label == "f":
        x["hint"] = "普通独立单因素 ANOVA 才用 df=(k−1,N−k)，查组数、协变量与重复测量校正。"
        if k and n and n > k > 1 and len(dfs) == 2 and not _METHODS["paired"].search(row):
            expected = [[k-1, n-k]]
            explicit = bool(re.search(r"one[- ]way|单因素", row, re.I))
            formula = f"({k}−1, {n}−{k})=({k-1}, {n-k})"
    elif label != "z":
        x["hint"] = "独立性检验按 (行数−1)×(列数−1)，拟合优度另扣估计参数数；不能只用 N 推算。"
        dims = re.search(r"(?<![\d.])(\d{1,3})\s*[×x*]\s*(\d{1,3})(?![\d.])", row, re.I)
        if dims and min(map(int, dims.groups())) >= 2:
            expected, explicit = [[(int(dims[1])-1)*(int(dims[2])-1)]], True
            formula = f"({dims[1]}−1)×({dims[2]}−1)={expected[0][0]}"
        elif k and k > 1 and re.search(r"binary|dichotom|二分|二元", row, re.I):
            expected = [[k-1]]
            formula = f"({k}−1)×(2−1)={k-1}"
    if expected:
        x.update(expected_df=expected, df_matches=dfs in expected, explicit_design=explicit, formula="df="+formula)


def scan_page(text):
    """Return locatable expressions, joining only tightly adjacent quantities."""
    s = text.translate(_TRANS)
    breaks = [m.start() for m in re.finditer("\n", s)]
    items = []

    def span(a, b):
        line = bisect_right(breaks, a)
        return dict(raw=text[a:b], line=line+1, end_line=bisect_right(breaks, b-1)+1,
                    column=a-(breaks[line-1] if line else -1))

    def context(item):
        left, right = max(0, item["a"]-240), min(len(s), item["b"]+240)
        start = max(s.rfind("\n", left, item["a"]), s.rfind("。", left, item["a"])) + 1
        end = re.search(r"[\n。]", s[item["b"]:right])
        return max(start, left), item["b"]+end.start() if end else right

    for kind, pattern in _STATS:
        for m in pattern.finditer(s):
            fields = {k: v.strip() for k, v in m.groupdict().items() if v is not None}
            if kind == "percent" and re.match(r"\s*" + _CI, s[m.end():m.end()+40], re.I):
                continue
            if kind == "statistic":
                if m["label"] == "or" and "=" not in m[0]:
                    continue  # avoid e.g. "5 or 10"
                if not m["value"] and not (m["df"] and re.fullmatch(_TEST, m["label"], re.I)):
                    continue
            items.append(dict(kind=kind, a=m.start(), b=m.end(), **span(*m.span()), **fields))

    # A local expression, never a global zip of all estimates, intervals and tests.
    items.sort(key=lambda x: x["a"])
    for i, item in enumerate(items):
        if item["kind"] == "statistic" and re.fullmatch(_TEST, item["label"], re.I):
            start, end = context(item)
            row = s[start:end]
            if "df" not in item:
                df = re.match(r"[\s,;(]*?(?:d\.?f\.?|自由度)\s*[=:为]?\s*(\d+(?:\.\d+)?)",
                              s[item["b"]:end], re.I)
                if df:
                    item["df"] = df[1]
            if "df" in item:
                df_review(item, row)
                if item.get("expected_df"):
                    item["relation"] = span(start, end)
        if item["kind"] not in ("percent", "ci"):
            continue
        def neighbor(j, step, kind):
            k = j + step
            if 0 <= k < len(items) and items[k]["kind"] == kind:
                gap = s[items[min(j, k)]["b"]:items[max(j, k)]["a"]]
                if _LINK.fullmatch(gap) and gap.count("\n") <= 1:
                    return items[k]

        if item["kind"] == "percent":
            parts = [x for x in (neighbor(i, -1, "fraction"), neighbor(i, 1, "fraction")) if x]
            parts = [x for x in parts if re.fullmatch(r"[\s=,:(\[]*",
                     s[min(x["b"], item["b"]):max(x["a"], item["a"])])]
            if len(parts) == 1:
                item.update(k=parts[0]["k"], n=parts[0]["n"])
                start, end = context(item)
                if _NONRAW_PERCENT.search(s[start:end]):
                    item["nonraw_context"] = True
                a, b = min(parts[0]["a"], item["a"]), max(parts[0]["b"], item["b"])
                if s[b:b+1] in (")", "]") and re.search(r"[\[(]", s[a:b]):
                    b += 1
                item["relation"] = span(a, b)
        elif "low" in item:
            prior_p = neighbor(i, -1, "p")
            stat = neighbor(i-1 if prior_p else i, -1, "statistic")
            if not stat or re.fullmatch(_TEST, stat["label"], re.I):
                continue
            item["estimate"] = stat["value"]
            ratio = bool(re.fullmatch(_RATIO, stat["label"], re.I))
            log = re.search(r"(?:log|ln|对数)\s*\(?\s*$", s[max(0, stat["a"]-12):stat["a"]], re.I)
            item["null"] = int(ratio and not log)
            item["scale"] = "log" if item["null"] else "linear"
            tests = [x for x in (prior_p, neighbor(i, 1, "p")) if x]
            end = max([item["b"]] + [x["b"] for x in tests])
            item["relation"] = span(stat["a"], end)
            around = s[max(s.rfind("\n", 0, stat["a"])+1, stat["a"]-60):end+30].split("\n\n")[0]
            if "\n" not in item["relation"]["raw"]:
                around = around.split("\n")[0]
            if len(tests) == 1 and not _OTHER_TEST.search(around):
                item.update(p_op=tests[0]["op"], p=tests[0]["value"])
            if re.search(r"bootstrap|profile likelihood|percentile|自助法|轮廓似然|百分位", around, re.I):
                item["non_wald"] = True

    for item in items:
        del item["a"], item["b"]
    items.extend(flow_rows(s, span))
    for kind, pattern in _METHODS.items():
        for m in pattern.finditer(s):
            items.append(dict(kind=kind, **span(*m.span())))
    for m in _DISPERSION.finditer(s):
        # In "mean ± SD: −5 ± 3" the signed number is the mean.
        if (_number(m["value"]) < 0 and not re.search(r"(?:±|\+/-)\s*$", s[max(0, m.start()-16):m.start()])
                and not re.match(r"\s*(?:±|\+/-)", s[m.end():m.end()+16])):
            items.append(dict(kind="dispersion", **span(*m.span()), **m.groupdict(),
                              code="negative_spread", priority=HIGH,
                              reason="SD 或 SEM 不能为负。核对负号、错位及原始输出。"))
    for m in _PLUS_MINUS.finditer(s):
        start, end = context(dict(a=m.start(), b=m.end()))
        row = s[start:end]
        hit = dict(kind="mean_spread", **span(*m.span()), **m.groupdict(),
                   hint="先查 ± 的定义、分布和边界，不能据此推定正态性。")
        if _number(m["spread"]) < 0 and (_METHODS["sd"].search(row) or _METHODS["sem"].search(row)):
            hit.update(relation=span(start, end), code="negative_spread", priority=REVIEW,
                       reason="± 后为负数，核实符号、列位与离散量定义。")
        if (_METHODS["sd"].search(row) and not _METHODS["sem"].search(row)
                and _BOUNDED.search(row) and _number(m["spread"]) >= 0):
            hit.update(relation=span(start, end), lower_2sd=str(_number(m["mean"])-2*_number(m["spread"])))
            if re.search(r"skewed|偏态", row, re.I):
                hit["hint"] = "文中提及偏态。核对是否同一变量，查分位数、目标参数、变换和稳健性分析。"
        items.append(hit)

    # A total plus at least two labeled arms. Bound the arm list before later losses.
    for row in re.finditer(r"[^\n。]+", s):
        if "±" in row[0] or "+/-" in row[0]:
            pair = _inline_means(row[0], span(*row.span()))
            if pair:
                items.append(pair)
        v = re.split(r"\blost\b|miss|withdraw|excluded|失访|缺失|剔除|排除", row[0], maxsplit=1, flags=re.I)[0]
        equation = _EQUATION.search(v)
        if equation and (equation[1] or equation[3]):
            a, b = row.start()+equation.start(), row.start()+equation.end()
            items.append(dict(kind="sample_total", **span(a, b), total=equation[1] or equation[3],
                              arms=re.split(r"\s*\+\s*", equation[2])))
            continue
        totals = list(_TOTAL.finditer(v))
        if not totals:
            totals = list(re.finditer(rf"(?:^\s*n|(?<![a-z])N)\s*[=:]\s*({_COUNT})", v))
        if len(totals) != 1 or re.search(r"overlap|重叠", v, re.I):
            continue
        total = totals[0]
        arms = [x for x in _ARM.finditer(v) if x.end() <= total.start() or x.start() >= total.end()]
        if not arms:
            arms = [x for x in _IN_ARM.finditer(v) if x.start() >= total.end()]
        if len(arms) >= 2:
            a = row.start() + min(total.start(), arms[0].start())
            b = row.start() + max(total.end(), arms[-1].end())
            items.append(dict(kind="sample_total", **span(a, b),
                              total=total[1], arms=[x[1] for x in arms]))
    return sorted(items, key=lambda x: (x["line"], x["column"]))


def _number(x):
    return Decimal(re.sub(r"\s*[×x*]\s*10\^?", "e", x.replace(",", ""), flags=re.I))


def screen_ci(x, flag):
    """Use CI inversion for the decision. A Wald calculation is only a conditional estimate."""
    lo, hi = _number(x["low"]), _number(x["high"])
    if lo > hi:
        flag("ci_reversed", f"区间下限 {lo} 大于上限 {hi}，核对原表顺序和正负号。")
        return
    if "estimate" not in x:
        return
    point, null = _number(x["estimate"]), x["null"]
    x["contains_null"] = lo <= null <= hi
    x["formula"] = (f"L×U={lo}×{hi}={lo*hi} vs {point}²={point**2}" if null else
                    f"(L+U)/2=({lo}+{hi})/2={(lo+hi)/2} vs {point}")
    if not lo <= point <= hi:
        flag("estimate_outside_ci", f"估计 {point} 在 [{lo}, {hi}] 外，复核尺度、区间构造及模型。",
             REVIEW if x.get("non_wald") else HIGH)
    if null and min(lo, point, hi) <= 0:
        flag("ratio_scale", "比率对数化须为正，检查是否已取对数、舍入为零或列错位。", REVIEW)
        return
    level = _number(x.get("level", "0"))
    try:
        # An unlabeled interval permits checking the midpoint only.
        r = stat_check.ci(point, lo, hi, ratio=bool(null), level=level/100 if level else ".95")
        x["symmetric_at_precision"] = r["symmetric"]
        if level and r["symmetric"] and not x.get("non_wald"):
            x["if_wald"] = {k: r[k] for k in ("se", "z", "p", "formula", "warning") if k in r}
    except (ArithmeticError, ValueError) as exc:
        x["hint"] = str(exc)
    if "p" in x and 0 < level < 100:
        p, op, alpha = _number(x["p"]), x["p_op"], 1-level/100
        if 0 <= p <= 1:
            conflict = stat_check._conflict((op, p), alpha, x["contains_null"], null in (lo, hi))
            x["conflict"] = conflict
            if conflict:
                flag("p_ci_conflict", f"{level}% CI [{lo}, {hi}] 对零效应 {null} 的判断与 p{op}{p} "
                     f"在 α={alpha} 下不符。须同对比、同调整且双侧检验与区间互为反演，核对舍入。",
                     REVIEW if x.get("non_wald") or level != 95 else HIGH)
                return
    if (x.get("symmetric_at_precision") is False and lo <= point <= hi
            and not x.get("non_wald") and null not in (lo, hi)):
        flag("ci_asymmetry", "按显示精度不对称，核对尺度与算法。轮廓似然或 bootstrap 区间可不对称。", REVIEW)


def check_signals(signals):
    """Attach calculations to evidence, surface only discrepancies or contextual checks."""
    checks = []
    for x in signals:
        def flag(code, reason, priority=HIGH):
            loc = x.get("relation", x)
            finding = dict(code=code, reason=reason, priority=priority,
                           source=x.get("source"), page=x.get("page"),
                           line=loc["line"], end_line=loc["end_line"], raw=loc["raw"])
            for field in ("related", "formula", "metric", "strata", "if_wald"):
                if field in x:
                    finding[field] = x[field]
            if "column" in loc:
                finding["column"] = loc["column"]
            if x.get("priority") != HIGH:
                x["priority"] = priority
            checks.append(finding)

        if "code" in x and x["kind"] != "method_review":
            flag(x["code"], x["reason"], x["priority"])
        if x.get("df_matches") is False:
            flag("df_mismatch", f"报告 df={x['df']}。{x['hint']}", HIGH if x["explicit_design"] else REVIEW)
        if "lower_2sd" in x:
            x["formula"] = f"{x['mean']}−2×{x['spread']}={x['lower_2sd']}"
            if _number(x["lower_2sd"]) < 0:
                flag("bounded_spread", "若为非负量，查偏态、分位数和模型残差。此下界不是观测值。", REVIEW)
        if x["kind"] == "attrition":
            stages = x["stages"]
            base, actual = _number(stages[x["baseline"]]), _number(stages["analyzed"])
            lost, excluded = (_number(stages.get(k, "0")) for k in ("lost", "excluded"))
            expected = base-lost-excluded
            x.update(expected_analyzed=str(expected), formula=f"{base}−{lost}−{excluded}={expected} vs {actual}")
            if actual > base or (("lost" in stages or "excluded" in stages) and expected != actual):
                flag("attrition_mismatch", x["hint"],
                     REVIEW if x["retained"] or len(stages) > 3 or x["baseline"] == "total" else HIGH)
        if x["kind"] == "p" and not (0 <= _number(x["value"]) <= 1):
            flag("p_out_of_range", "p 超出 [0,1]，复核指数、列对齐及原始输出。")
        if (x["kind"] == "statistic" and "df" in x and "value" in x and
                re.fullmatch(_TEST, x["label"], re.I) and x["label"].lower() not in {"t", "z"}
                and _number(x["value"]) < 0):
            flag("negative_statistic", "常规 F 或 χ² 统计量不能为负，核对原符号与列位。")
        if x["kind"] == "percent" and "k" in x:
            k, n, value = map(_number, (x["k"], x["n"], x["value"]))
            tol = Decimal("0.5").scaleb(value.as_tuple().exponent)
            pct = str(100*k/n) if n else None
            x.update(computed_percent=pct, formula=f"100×{k}/{n}={pct}% vs {value}% (±{tol})"
                     if n else f"{k}/0 未定义")
            if n == 0 or k > n or abs(100*k-value*n) > n*tol:
                flag("percent_mismatch", "核对未加权个体分母、事件是否重复及表头列位。",
                     REVIEW if x.get("nonraw_context") else HIGH)
        if x["kind"] == "sample_total":
            total = _number(x["total"])
            subtotal = sum(map(_number, x["arms"]))
            x.update(arm_sum=str(subtotal), formula=f"{'+'.join(x['arms'])}={subtotal} vs {total}")
            if subtotal != total:
                flag("sample_sum_mismatch", "复核各组是否互斥、穷尽且同一分析集。")
        if x["kind"] == "ci" and "low" in x:
            screen_ci(x, flag)
        if "formula" in x or x["kind"] == "ci" and "low" in x:
            x.setdefault("priority", REVIEW)
    return sorted(checks, key=lambda c: c["priority"] != HIGH)


def method_reviews(hits):
    """Make one compact, falsifiable prompt per topic, with the underlying anchors."""
    first = {}
    test_lines = {(h["page"], h["line"]) for h in hits if h["kind"] == "p"}
    for item in hits:
        first.setdefault(item["kind"], item)
        if item["kind"] == "sidedness":
            side = "one_sided" if re.match("one|1|单", item["raw"], re.I) else "two_sided"
            if (item["page"], item["line"]) not in test_lines:
                first[side] = item  # prefer general method statements to individual tests
            else:
                first.setdefault(side, item)
    for code, topic, others, reason in (
        ("dispersion_review", "sd", ["sem"], "SD 描述离散，SEM 描述均值精度。查同一列与图注是否混标，独立等权时 SEM=SD/√n。"),
        ("dependence_review", "paired", ["independent_test", "correlation_control"],
         "先区分组间、组内和不同终点，查是否先对个体汇总或已建模相关性。"),
        ("multiplicity_review", "multiplicity", ["unadjusted", "adjustment"],
         "核对预设主要比较族、探索性标注、校正方法及对应区间。未命中校正词不代表未实施。"),
        ("missingness_review", "missing_data", ["sensitivity"],
         "逐组查缺失机制、分析集和敏感性分析，区分未报告与未实施。"),
        ("sidedness_review", "one_sided", ["two_sided"],
         "并见单侧与双侧。对照样本量、分析计划、主要对比、区间置信水平与报告阈值，允许不同假设使用不同侧数。"),
    ):
        if topic not in first or (topic in {"sd", "paired", "one_sided"} and others[0] not in first):
            continue
        if topic == "one_sided" and all((first[k]["page"], first[k]["line"]) in test_lines
                                        for k in ("one_sided", "two_sided")):
            continue  # separate p values can refer to different hypotheses
        related = [{k: first[key][k] for k in ("raw", "source", "page", "line", "end_line")}
                   for key in others if key in first]
        yield dict(first[topic], kind="method_review", code=code, reason=reason,
                   related=related, priority=REVIEW)


# Delimited count tables only. Never infer column boundaries from PDF word order.
_TAB_TOTAL = re.compile(r"(?:total(?: n)?|overall|all|合计|总计|总数|总体|全部)(?:\s*\(.*\))?", re.I)
_TAB_NUM = re.compile(
    r"(?<![\d./])(?:(?P<rate>\d{1,3}(?:\.\d{1,12})?)\s*%|(?P<estimate>[+-]?\d{0,10}\.\d{1,12}|[+-]\d{1,10})|(?P<k>\d{1,10})"
    r"(?:\s*/\s*(?P<n>\d{1,10}))?(?:\s*\(\s*(?P<pct>\d{1,3}(?:\.\d{1,12})?)\s*%?\s*\))?)"
    r"(?!\d|\.\d|/|,\d{3}\b)")
_TAB_CONTEXT = re.compile(
    r"\b(?:group|arm)\s*[a-z0-9]{1,3}\b|\b(?:control|intervention|placebo|treatment|adjusted|unadjusted|"
    r"baseline|itt|pp)\b|(?:day|week|month|year)\s*\d+|\d+\s*[- ]?(?:days?|weeks?|months?|years?)|"
    r"[A-D甲乙丙丁]组|(?:干预|对照|治疗|安慰剂|实验|试验)组|未调整|已调整|基线|第?\d+\s*[天周月年]", re.I)


def _table_rows(page, source):
    """Yield header + rectangular rows and retain physical line locations."""
    import csv
    rows = []
    for i, line in enumerate(page["text"].split("\n") + [""], 1):
        cells = []
        if "|" in line:
            cells = line.strip().strip("|").split("|")
            if all(re.fullmatch(r"\s*:?-+:?\s*", v) for v in cells):
                continue
        elif "\t" in line:
            cells = line.split("\t")
        elif source.lower().endswith(".csv") and "," in line:
            try:
                cells = next(csv.reader([line], strict=True))
            except csv.Error:
                pass
        if rows and len(cells) != len(rows[0][1]):
            if len(rows) >= 2:
                yield rows
            rows = []
        if len(cells) >= 2:
            loc = dict(source=source, page=page["page"], line=i, end_line=i, raw=line)
            rows.append((loc, [v.strip().translate(_TRANS) for v in cells]))


def _mean_pair(loc, groups, reported=None, pooled=False):
    """Conditional on independent groups. Test compatibility over rounding intervals."""
    try:
        n, m, s, k, u, v = (x for group in groups for x in group)
        a, b = int(n), int(k)
        r = stat_check.ttest(a, m, s, b, u, v, pooled=pooled)
        formula = (f"{r['method']}: n=({a},{b}), SD=({s},{v}), SE={r['se']:.7g}, "
                   f"t=({m}−{u})/{r['se']:.7g}={r['t']:.7g}, df={r['df']:.7g}, p={r['p']:.7g}")
        x = dict(loc, kind="mean_pair", formula=formula, calculated=r, priority=REVIEW,
                 hint="只在两独立组、样本 SD、未调整均值差对零的双侧检验下适用。须核对组序与方差假设。")
        if reported is not None:
            d, e, f, g, h = map(Decimal, (m, s, u, v, reported))
            dm, ds, du, dv, dt = map(stat_check._half_unit, (d, e, f, g, h))
            # Bound |t| conservatively. Reversing the group order changes only its sign.
            def se(s1, s2):
                return stat_check.ttest(a, 0, s1, b, 0, s2, pooled=pooled)["se"]
            lo = float(max(0, abs(d-f)-dm-du))/se(e+ds, g+dv)
            hi = float(abs(d-f)+dm+du)/se(max(0, e-ds), max(0, g-dv))
            if float(abs(h)+dt) < lo-1e-10 or float(abs(h)-dt) > hi+1e-10:
                x.update(code="mean_t_mismatch", reason=f"舍入后 |t| 候选范围 [{lo:.5g}, {hi:.5g}]，"
                         f"报告 t={h}。"+x["hint"])
        return x
    except (ArithmeticError, ValueError):
        return None


def _inline_means(row, loc):
    if not _METHODS["sd"].search(row) or any(_METHODS[k].search(row) for k in ("sem", "paired")):
        return
    ns = re.findall(r"(?<![a-z])n_?\d*\s*[=:]\s*(\d+)\b", row, re.I)
    pairs = _PLUS_MINUS.findall(row)
    t = re.search(r"(?<![a-z])t(?:\s*\([\d. ]+\))?\s*=\s*([+-]?\d+(?:\.\d+)?)", row, re.I)
    if len(ns) == len(pairs) == 2 and t:
        pooled = bool(re.search(r"pooled|(?<!un)equal[- ]variance|等方差", row, re.I))
        return _mean_pair(loc, [(n, *p) for n, p in zip(ns, pairs)], t[1], pooled)


def _table_statistics(header, rows):
    """Use named columns only. Preserve the header and every contributing row."""
    labels = [s.casefold().split("(")[0].strip() for s in header[1]]

    def field(*names):
        indices = [i for i, name in enumerate(labels) if name in names]
        return indices[0] if len(indices) == 1 else None

    n, mean, sd = field("n", "人数", "样本量"), field("mean", "均值", "均数"), field("sd", "sample sd", "标准差")
    if len(rows) == 2 and None not in (n, mean, sd) and labels[0] in {"arm", "group", "组别", "组"}:
        pair = _mean_pair(rows[0][0], [(c[n], c[mean], c[sd]) for _, c in rows])
        if pair:
            pair["related"] = [header[0], rows[1][0]]
            yield pair
    effects = [(i, name) for i, name in enumerate(labels) if re.fullmatch(_RATIO+"|"+_DIFF, name, re.I)]
    intervals = [(i, m[1]) for i, name in enumerate(labels)
                 if (m := re.fullmatch(r"(\d{2})\s*%\s*"+_CI, name, re.I))]
    p_col = field("p", "p value", "p-value", "p值")
    for loc, cells in rows:
        if len(effects) == len(intervals) == 1:
            (est, label), (ci, level) = effects[0], intervals[0]
            bounds = re.fullmatch(rf"[\[(]?\s*({_NUM})\s*(?:,|;|-|~|to|至|到)\s*({_NUM})\s*[\])]?",
                                  cells[ci], re.I)
            if bounds and re.fullmatch(_NUM, cells[est]):
                null = int(bool(re.fullmatch(_RATIO, label, re.I)))
                hit = dict(loc, kind="ci", level=level, estimate=cells[est], low=bounds[1], high=bounds[2],
                           null=null, scale="log" if null else "linear", related=[header[0]])
                if p_col is not None and not _OTHER_TEST.search(header[0]["raw"]+" "+loc["raw"]):
                    p = re.fullmatch(rf"(?:p\s*)?(<=|>=|[<>=≤≥])?\s*({_NUM})", cells[p_col], re.I)
                    if p:
                        hit.update(p_op=p[1] or "=", p=p[2])
                yield hit
        for j, cell in enumerate(cells):
            m = _TAB_NUM.fullmatch(cell)
            if not (m and m["pct"]):
                continue
            # A literal fraction with a % sign is already checked in scan_page.
            if m["n"] and "%" in cell:
                continue
            explicit = re.search(r"(?<![a-z])n\s*=\s*(\d+)\b", header[1][j], re.I)
            size = m["n"] or (explicit[1] if explicit else cells[n] if n is not None and n != j else "")
            if size.isdigit() and ("%" in cell or "%" in header[1][j]):
                yield dict(loc, kind="percent", k=m["k"], n=size, value=m["pct"], related=[header[0]],
                           nonraw_context=not m["n"] or bool(_NONRAW_PERCENT.search(header[0]["raw"])))


def _table_counts(header, rows):
    """Require explicit total labels and only counts in every operand."""
    labels = header[1][1:]
    data = [[_TAB_NUM.fullmatch(v) for v in cells[1:]] for _, cells in rows]
    for axis in ("row", "column"):
        names = labels if axis == "row" else [cells[0] for _, cells in rows]
        totals = [i for i, name in enumerate(names) if _TAB_TOTAL.fullmatch(name)]
        if not 3 <= len(names) <= 100 or len(totals) != 1 or len(set(names)) != len(names):
            continue
        t = totals[0]
        vectors = data if axis == "row" else zip(*data)
        for i, vector in enumerate(vectors):
            if not all(m and m["k"] for m in vector):
                continue
            values = [int(m["k"]) for m in vector]
            reported = values.pop(t)
            if sum(values) == reported:
                continue
            if axis == "row":
                loc, field = rows[i][0], rows[i][1][0]
                related = [header[0]]
            else:
                loc, field = rows[t][0], labels[i]
                related = [header[0]] + [r[0] for j, r in enumerate(rows) if j != t]
            yield dict(loc, kind="table_sum", axis=axis, field=field, related=related,
                       code=f"table_{axis}_sum_mismatch", priority=REVIEW,
                       formula=f"{'+'.join(map(str, values))}={sum(values)} vs {reported}",
                       reason=f"核对 {field} 的计数是否互斥且穷尽。各项和 {sum(values)}，标示合计 {reported}，排除多选、分层小计及加权。")


_SCALE = {
    "kg": ("mass", 1000), "g": ("mass", 1), "mg": ("mass", .001), "μg": ("mass", 1e-6),
    "l": ("volume", 1), "ml": ("volume", .001), "μl": ("volume", 1e-6),
    "m": ("length", 1), "cm": ("length", .01), "mm": ("length", .001),
    "s": ("time", 1), "ms": ("time", .001), "min": ("time", 60), "h": ("time", 3600),
    "g/l": ("mass/volume", 1), "mg/l": ("mass/volume", .001), "mg/dl": ("mass/volume", .01),
    "g/dl": ("mass/volume", 10), "μg/ml": ("mass/volume", .001), "ng/ml": ("mass/volume", 1e-6),
    "mmol/l": ("mol/volume", 1), "μmol/l": ("mol/volume", .001),
    "mmhg": ("pressure", 1), "kpa": ("pressure", 7.50062),
}
_UNIT = re.compile(r"(?<![a-z])(?:" + "|".join(sorted(_SCALE, key=len, reverse=True)) +
                   r")(?![a-z/])", re.I)
_CAPTION = re.compile(r"^\s*#*\s*(" + LABEL.pattern + r")(?!\d)[.:、\s-]*", re.I)
_N_LABEL = re.compile(r"(?:total(?: n)?|overall|n|sample size|总样本量|样本量|总人数|总计|合计|共)", re.I)


def _metric_key(label, context):
    # Preserve explicit strata. An unmatched qualifier is safer than a false pair.
    strata = tuple(sorted(set(re.sub(r"\s+", "", m[0].casefold()) for m in _TAB_CONTEXT.finditer(context))))
    label = _TAB_CONTEXT.sub("", label).strip().casefold().rstrip(" :：=(为共")
    label = re.sub(r"^(?:(?:abstract|results|摘要|结果)\s*:\s*|the |we |本研究|共)", "", label)
    label = re.sub(r"(?:\s+(?:occurred in|was|were|in|of)|发生)$", "", label).strip()
    if _N_LABEL.fullmatch(label):
        label = "total"
    else:
        label = re.sub(r"(?<![a-z])n\s*(?:\(\s*%\s*\))?$", "", label).strip()
    return (label, strata) if 2 <= len(label) <= 48 and re.search(r"[a-z\u4e00-\u9fff]", label) else None


def _metric_value(m, unit):
    # Retain precision and distinguish percentages from continuous values and counts.
    point = m["estimate"] or (m["k"] if not (m["n"] or m["pct"]) else None)
    return m["k"], m["n"], m["rate"] or m["pct"], point, unit


def _compare(a, b):
    k, n, rate, point, unit = a
    k2, n2, rate2, point2, unit2 = b
    for field, u, v in (("分母", n, n2), ("分子", k, k2)):
        if u and v and not (unit or unit2) and int(u) != int(v):
            return f"{field if n or n2 or rate or rate2 else '计数'} {u} vs {v}"
    for u, v, suffix in ((rate, rate2, "%"), (point, point2, "")):
        if not (u and v):
            continue
        x, y = Decimal(u), Decimal(v)
        dx, dy = (Decimal(".5").scaleb(z.as_tuple().exponent) for z in (x, y))
        if unit and unit2 and unit != unit2 and not suffix:
            (a_dim, scale), (b_dim, scale2) = _SCALE[unit], _SCALE[unit2]
            if a_dim != b_dim:
                return f"单位 {u} {unit} vs {v} {unit2}，不可直接比较"
            f, g = Decimal(str(scale)), Decimal(str(scale2))
            if abs(x*f-y*g) > dx*f + dy*g:
                return f"单位换算 {u}×{f}={x*f} vs {v}×{g}={y*g}"
        elif abs(x-y) > dx+dy:
            return f"{u}{suffix} vs {v}{suffix}"


def table_signals(documents):
    """Compare unambiguous metric values. Captions are separate from body text."""
    hits, records, headers = [], {}, {}

    def remember(label, context, scope, loc, m, tail=""):
        # A unit belongs to the value, to its label or to a table column heading.
        label = label.replace("µ", "μ")
        unit = _UNIT.match(tail.lstrip().replace("µ", "μ")) or _UNIT.search(label)
        if not unit and scope[0] == "table":
            unit = _UNIT.search(context.replace("µ", "μ"))
        key = _metric_key(_UNIT.sub("", label).rstrip(" ()[]:="), context)
        if key:
            value = _metric_value(m, unit[0].casefold() if unit else "")
            records.setdefault(key, {}).setdefault(scope, {})[value] = loc

    for doc in documents:
        source = doc["source"]
        for page in doc["pages"]:
            tabular = set()
            for header, *rows in _table_rows(page, source):
                tabular.update(r[0]["line"] for r in [header, *rows])
                hits.extend(_table_counts(header, rows))
                hits.extend(_table_statistics(header, rows))
                scope = ("table", source, page["page"], header[0]["line"])
                headers[scope] = header[0]
                for loc, cells in rows:
                    for column, cell in zip(header[1][1:], cells[1:]):
                        m = _TAB_NUM.fullmatch(_UNIT.sub("", cell).strip())
                        if not m:
                            continue
                        if re.fullmatch(r"[A-D]", column):
                            column = "group " + column
                        label = cells[0]
                        if _TAB_CONTEXT.fullmatch(label):
                            label = column
                        elif len(cells) > 2 and not (_TAB_TOTAL.fullmatch(column) or _TAB_CONTEXT.search(column)):
                            continue
                        remember(label, cells[0]+" "+column+" "+cell, scope, loc, m)
            section, caption = page.get("start_section", ""), None
            headings = {s["line"]: s["title"] for s in page.get("sections", [])}
            for i, raw in enumerate(page["text"].split("\n"), 1):
                section = headings.get(i, section)
                if i in tabular or i in headings or not raw.strip():
                    caption = None
                if i in tabular:
                    continue
                loc = dict(source=source, page=page["page"], line=i, end_line=i, raw=raw)
                line = raw.translate(_TRANS)
                title = _CAPTION.match(line)
                if title:
                    caption = ("caption", source, page["page"], i)
                    headers[caption] = loc
                    line = line[title.end():]
                if not re.search(r"\d", line):
                    continue
                scope = caption or ("text", source, section)
                for clause in re.split(r"[;。]|(?<!\d),|,\s+|\.\s+", line):
                    if len(clause) > 500 or re.search(r"\b(?:vs\.?|versus)\b|相比|分别", clause, re.I):
                        continue
                    for m in _TAB_NUM.finditer(clause):
                        prefix = clause[:m.start()].strip()
                        if not prefix or not (m["n"] or m["pct"] or m["rate"] or
                                              re.search(r"[:=为]$|总计$|共$|enrolled$|randomized$| was$| were$", prefix, re.I)):
                            continue
                        remember(prefix, clause, scope, loc, m, clause[m.end():])

    for (label, strata), scopes in records.items():
        # Values within one section must be unambiguous. Group identical conflicts.
        unique = [(s, *next(iter(v.items()))) for s, v in scopes.items() if len(v) == 1]
        first = next((item for item in unique if item[0][0] == "text"), None)
        if not first or len(unique) < 2:
            continue
        _, base, prior = first
        differences = {}
        for scope, value, loc in unique:
            diff = _compare(base, value)
            if not diff:
                continue
            if diff not in differences:
                hit = dict(loc, kind="cross_section", metric=label, strata=list(strata),
                           related=[prior], code="cross_section_mismatch", priority=REVIEW, formula=diff,
                           reason=f"核 {label} 的组别、时点、单位、分母和分析集，查表头与脚注。")
                differences[diff] = hit
                hits.append(hit)
            else:
                differences[diff]["related"].append(loc)
            if scope in headers and headers[scope] != loc:
                differences[diff]["related"].append(headers[scope])
    return hits


def collect_signals(documents):
    signals = []
    for doc in documents:
        start = len(signals)
        for page in doc["pages"]:
            for hit in scan_page(page["text"]):
                signals.append(dict(hit, source=doc["source"], page=page["page"]))
        signals.extend(method_reviews(signals[start:]))
    signals.extend(table_signals(documents))
    checks = [dict(flag, id=f"N{i}") for i, flag in enumerate(check_signals(signals), 1)]
    return dict(checks=checks, scope="预复算仅供定位，优先级不代表缺陷或严重度。先核原文与分析口径。", signals=signals)


def build_index(root):
    case_path = root / "case.json"
    case = load_json(case_path)
    if not isinstance(case, dict) or case.get("case_id") in (None, ""):
        raise ValueError("case.json 缺 case_id")
    contract = case.get("output_contract", {})
    specs, required = contract_specs(contract)
    warnings, docs, hashes = [], [], {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        if root not in path.resolve().parents:
            warnings.append(dict(source=name, code="external", detail="链接超出输入目录"))
            continue
        if name in {"case.json", "task.md", "environment/resources.yaml"}:
            try:
                hashes[name] = digest(path.read_bytes())
            except OSError as exc:
                warnings.append(dict(source=name, code="unreadable", detail=str(exc)))
            continue
        doc = index_file(path, name, warnings)
        hashes[name] = doc.get("sha256")
        doc["text_file"] = f"texts/{len(docs)+1:04d}.txt"
        docs.append(doc)
    if not docs:
        warnings.append(dict(source="", code="no_documents", detail="未发现独立稿件，请检查输入清单"))
    return dict(case_id=case["case_id"], contract_fields=list(specs), required_fields=required,
                contract_types={k: spec.get("type") for k, spec in specs.items()},
                contract_enums={k: spec["enum"] for k, spec in specs.items() if isinstance(spec.get("enum"), list)},
                status="partial" if warnings else "ok", warnings=warnings,
                input_sha256=hashes, task_sha256=hashes.get("task.md"),
                case_sha256=hashes.get("case.json"), output_contract=contract,
                documents=docs)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    delivery = Path("/app/output").resolve()
    if not root.is_dir() or root == out or out in root.parents or root in out.parents:
        ap.error("输入和工作目录须相互独立")
    if out == delivery or delivery in out.parents or (out / "texts").resolve().parent != out:
        ap.error("请使用独立的工作目录，勿写入交付目录")
    out.mkdir(parents=True, exist_ok=True)
    index = build_index(root)
    summary = {k: index[k] for k in ("case_id", "contract_fields", "required_fields", "status")}
    summary.update(warnings=index["warnings"][:6], warning_count=len(index["warnings"]))
    docs = index["documents"]
    save(out / "manuscript_index.json", index)
    (out / "texts").mkdir(exist_ok=True)
    full_text = []
    for doc in docs:
        pages = "".join(f"\n=== {doc['source']} | p{p['page']} ===\n{p['text']}\n"
                        for p in doc["pages"])
        save(out / doc["text_file"], pages)
        for p in doc["pages"]:
            full_text.append(f"\n=== {doc['source']} | p{p['page']} ===\n")
            full_text.extend(f"L{i}\t{line}\n" for i, line in enumerate(p["text"].split("\n"), 1))
    save(out / "manuscript.txt", "".join(full_text))
    stats = collect_signals(docs)
    stats["case_id"] = index["case_id"]
    save(out / "stats_signals.json", stats)
    summary.update(pages={d["source"]: d["page_count"] for d in docs},
                   signals=len(stats["signals"]), checks=len(stats["checks"]),
                   priority_checks=sum(c["priority"] == HIGH for c in stats["checks"]))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"索引失败，请核对输入和路径 | {error}")
