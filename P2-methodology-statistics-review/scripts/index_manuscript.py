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
_RATIO = r"(?:a?OR|a?HR|a?RR|IRR|odds ratio|hazard ratio|risk ratio|relative risk|比值比|风险比|优势比)"
_DIFF = r"(?:r|β|beta|[Δδ]|S?MD|RD|estimate|coefficient|effect(?: size)?|(?:mean |risk )?difference|均值差|差值|回归系数)"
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
_TOTAL = re.compile(r"(?:\b(?:total(?: sample size)?|overall|enrolled|randomized)|总(?:体|计|样本量|人数)|合计|共(?:纳入|入组|招募)?)"
                    + _SIZE, re.I)
_ARM = re.compile(r"(?:\b(?:arm|group)\s*[a-z0-9]+\b|\b(?:intervention|control|treatment|placebo)|(?<![a-z])n_?\d+|"
                  r"(?<![a-z])(?-i:[A-D])(?![a-z])|[\u4e00-\u9fffA-Za-z0-9]{1,6}组)" + _SIZE + r"(?!\s*%)", re.I)
_OTHER_TEST = re.compile(r"(?:one|1)[- ]?(tailed|sided)|adjusted p|p[-_]?adj|for (interaction|trend|heterogeneity)"
                         r"|单侧|单尾|校正后|交互|异质性|趋势检验", re.I)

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
_BOUNDED = re.compile(r"\bage\b|duration|length of stay|concentration|\bBMI\b|weight|non[- ]?negative|"
                      r"年龄|时长|住院天数|浓度|体重|非负|bounded|skewed|偏态|有界", re.I)
_NONRAW_PERCENT = re.compile(r"(?<!un)weighted|standardized rate|multiple responses?|(?<!未)加权|标化率|多选", re.I)

_FLOW_WORDS = {
    "randomized": r"randomi[sz]ed|随机(?:分组|分配|入组)",
    "enrolled": r"enrolled|recruited|入组|纳入",
    "analyzed": r"analy[sz]ed|included in (?:the )?analysis|纳入分析|完成分析|最终分析|分析集",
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
        if segment and (not key or key in segment or key in {"enrolled", "randomized"} or
                        a-last > 100 or s[last:a].count("\n") > 1 or
                        re.search(r"(?:group|arm) [A-Z]|\w组[: ]", s[last:a], re.I)):
            if "analyzed" in segment and ("randomized" in segment or "enrolled" in segment):
                start = "randomized" if "randomized" in segment else "enrolled"
                yield dict(kind="attrition", **span(first, last), stages=segment, baseline=start,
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
    expected, explicit = [], False
    if label == "t":
        paired = bool(re.search(r"(?<![a-z])paired|one[- ]sample|(?<!非)配对|单样本", row, re.I))
        pooled = bool(re.search(r"pooled|(?<!un)equal[- ]variance|Student'?s?|(?<!不)等方差", row, re.I))
        x["hint"] = "配对/单样本 df=n−1；合并方差两独立组 df=n1+n2−2。先核分析单位及 Welch。"
        independent = re.search(r"independent|unpaired|two[- ]sample|独立样本|非配对", row, re.I)
        if n and n > 2 and len(dfs) == 1 and dfs[0] == int(dfs[0]):
            expected = [[n-1]] if paired else [[n-2]] if pooled or independent else [[n-1], [n-2]]
            explicit = paired or pooled
    elif label == "f":
        x["hint"] = "普通独立单因素 ANOVA 才用 df=(k−1,N−k)，查组数、协变量与重复测量校正。"
        if k and n and n > k > 1 and len(dfs) == 2 and not _METHODS["paired"].search(row):
            expected = [[k-1, n-k]]
            explicit = bool(re.search(r"one[- ]way|单因素", row, re.I))
    elif label != "z":
        x["hint"] = "独立性检验按 (行数−1)×(列数−1)，拟合优度另扣估计参数数；不能只用 N 推算。"
        dims = re.search(r"(?<![\d.])(\d{1,3})\s*[×x*]\s*(\d{1,3})(?![\d.])", row, re.I)
        if dims and min(map(int, dims.groups())) >= 2:
            expected, explicit = [[(int(dims[1])-1)*(int(dims[2])-1)]], True
        elif k and k > 1 and re.search(r"binary|dichotom|二分|二元", row, re.I):
            expected = [[k-1]]
    if expected:
        x.update(expected_df=expected, df_matches=dfs in expected, explicit_design=explicit)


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
        if item["kind"] == "statistic" and "df" in item:
            start, end = context(item)
            df_review(item, s[start:end])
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
            parts = [x for x in parts if re.fullmatch(r"[\s=:(\[]*",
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

    for item in items:
        del item["a"], item["b"]
    items.extend(flow_rows(s, span))
    for kind, pattern in _METHODS.items():
        for m in pattern.finditer(s):
            items.append(dict(kind=kind, **span(*m.span())))
    for m in _PLUS_MINUS.finditer(s):
        start, end = context(dict(a=m.start(), b=m.end()))
        row = s[start:end]
        hit = dict(kind="mean_spread", **span(*m.span()), **m.groupdict(),
                   hint="先查 ± 的定义、分布和边界，不能据此推定正态性。")
        if (_METHODS["sd"].search(row) and not _METHODS["sem"].search(row)
                and _BOUNDED.search(row) and _number(m["spread"]) >= 0):
            hit.update(relation=span(start, end), lower_2sd=str(_number(m["mean"])-2*_number(m["spread"])))
            if re.search(r"skewed|偏态", row, re.I):
                hit["hint"] = "文中提及偏态。核对是否同一变量，查分位数、目标参数、变换和稳健性分析。"
        items.append(hit)

    # A total plus at least two labeled arms on one line. Ignore attrition/overlap.
    for row in re.finditer(r"[^\n。]+", s):
        v = row[0]
        equation = _EQUATION.search(v)
        if equation and (equation[1] or equation[3]):
            a, b = row.start()+equation.start(), row.start()+equation.end()
            items.append(dict(kind="sample_total", **span(a, b), total=equation[1] or equation[3],
                              arms=re.split(r"\s*\+\s*", equation[2])))
            continue
        totals = list(_TOTAL.finditer(v))
        if not totals:
            totals = list(re.finditer(rf"^\s*n\s*[=:]\s*({_COUNT})", v, re.I))
        if len(totals) != 1 or re.search(r"lost|miss|withdraw|excluded|overlap|失访|缺失|剔除|重叠", v, re.I):
            continue
        total = totals[0]
        arms = [x for x in _ARM.finditer(v) if x.end() <= total.start() or x.start() >= total.end()]
        if len(arms) >= 2:
            a = row.start() + min(total.start(), arms[0].start())
            b = row.start() + max(total.end(), arms[-1].end())
            items.append(dict(kind="sample_total", **span(a, b),
                              total=total[1], arms=[x[1] for x in arms]))
    return sorted(items, key=lambda x: (x["line"], x["column"]))


def _number(x):
    return Decimal(re.sub(r"\s*[×x*]\s*10\^?", "e", x.replace(",", ""), flags=re.I))


def ci_geometry(x, lo, point, hi):
    """Are symmetric Wald limits possible after rounding? Other CIs can be asymmetric."""
    def bounds(v):
        half = Decimal(".5").scaleb(v.as_tuple().exponent)
        return v-half, v+half
    x["contains_null"] = lo <= x["null"] <= hi
    (a, b), (c, d), (e, f) = map(bounds, (lo, point, hi))
    if x["null"]:
        if min(lo, point, hi) <= 0:
            x["hint"] = "比率在对数尺度须为正；核实零值舍入和区间类型。"
            return
        symmetric = a*e <= d*d and b*f >= c*c
    else:
        symmetric = a+e <= 2*d and b+f >= 2*c
    x["symmetric_at_precision"] = symmetric
    if not symmetric:
        x["hint"] = "按显示精度不对称，先查尺度、舍入及区间算法。轮廓似然或 bootstrap 等可不对称。"


def check_signals(signals):
    """Recompute screening flags only. The reviewer must confirm comparability."""
    warnings = []
    for x in signals:
        def flag(code, reason, confidence="high"):
            loc = x.get("relation", x)
            finding = dict(code=code, reason=reason, confidence=confidence,
                           source=x.get("source"), page=x.get("page"),
                           line=loc["line"], end_line=loc["end_line"], raw=loc["raw"])
            if "related" in x:
                finding["related"] = x["related"]
            if "column" in loc:
                finding["column"] = loc["column"]
            warnings.append(finding)

        if "code" in x:
            flag(x["code"], x["reason"], x["confidence"])
        if x.get("df_matches") is False:
            flag("df_mismatch", f"报告 df={x['df']}，候选自由度 {x['expected_df']}。{x['hint']}",
                 "high" if x["explicit_design"] else "review")
        if x["kind"] == "mean_spread" and _number(x.get("lower_2sd", "0")) < 0:
            flag("bounded_spread", f"均值−2SD={x['lower_2sd']}。若为非负量，查偏态、分位数和模型残差；"
                 "此下界不是观测值，不能据此判错。", "review")
        if x["kind"] == "attrition":
            stages = x["stages"]
            base = _number(stages[x["baseline"]])
            losses = _number(stages.get("lost", "0")) + _number(stages.get("excluded", "0"))
            actual = _number(stages["analyzed"])
            x.update(expected_analyzed=str(base-losses))
            if actual > base or (("lost" in stages or "excluded" in stages) and base-losses != actual):
                flag("attrition_mismatch", f"{base}−{losses}={base-losses}，报告分析 {actual}。{x['hint']}",
                     "review" if len(stages) > 3 or re.search(r"ITT|imput|插补|意向", x["raw"], re.I) else "high")
        if x["kind"] == "p" and not (0 <= _number(x["value"]) <= 1):
            flag("p_out_of_range", "p 超出 [0,1]，复核指数、列对齐及原始输出。")
        if x["kind"] == "percent" and "k" in x:
            k, n, value = map(_number, (x["k"], x["n"], x["value"]))
            tol = Decimal("0.5").scaleb(value.as_tuple().exponent)
            x["computed_percent"] = str(100*k/n) if n else None
            if n == 0 or k > n or abs(100*k-value*n) > n*tol:
                reason = (f"核对分母和加权口径。{k}/{n} 换算为 {x['computed_percent']}%，报告 {value}%。"
                          if n else "分母为零，核对原表缺失标记、列位和分母。")
                flag("percent_mismatch", reason, "review" if x.get("nonraw_context") else "high")
        if x["kind"] == "sample_total":
            total = _number(x["total"])
            subtotal = sum(map(_number, x["arms"]))
            if subtotal != total:
                flag("sample_sum_mismatch", f"分组合计 {subtotal}，总体 {total}。复核各组互斥、穷尽且同一分析集。")
        if x["kind"] != "ci" or "low" not in x:
            continue
        lo, hi = _number(x["low"]), _number(x["high"])
        if lo > hi:
            flag("ci_reversed", f"区间下限 {lo} 大于上限 {hi}，核对原表顺序和正负号。")
            continue
        if "estimate" not in x:
            continue
        point, null = _number(x["estimate"]), x["null"]
        ci_geometry(x, lo, point, hi)
        if not lo <= point <= hi:
            flag("estimate_outside_ci", f"估计 {point} 在 [{lo}, {hi}] 外，复核尺度、区间构造及模型。")
        if "p" not in x or _number(x.get("level", "0")) != 95 or null in (lo, hi):
            continue
        p, op, alpha = _number(x["p"]), x["p_op"], Decimal(".05")
        if not 0 <= p <= 1 or (op == "=" and abs(p-alpha) <= Decimal(".5").scaleb(p.as_tuple().exponent)):
            continue
        sig = (op in ("=", "<", "≤", "<=") and p < alpha) or (op == "<" and p == alpha)
        nonsig = (op in ("=", ">", "≥", ">=") and p > alpha) or (op == ">" and p == alpha)
        if (sig and lo < null < hi) or (nonsig and not lo < null < hi):
            flag("p_ci_conflict", f"若同模型、同调整且双侧检验与区间互为反演，p{op}{p} 与 95% CI [{lo}, {hi}] 对零假设值 {null} 的判断不符。核对舍入。")
    return warnings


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
                   related=related, confidence="review")


# Delimited count tables only. Never infer column boundaries from PDF word order.
_TAB_TOTAL = re.compile(r"(?:total(?: n)?|overall|all|合计|总计|总数|总体|全部)(?:\s*\(.*\))?", re.I)
_TAB_NUM = re.compile(
    r"(?<![\d./])(?:(?P<rate>\d{1,3}(?:\.\d{1,12})?)\s*%|(?P<estimate>[+-]?\d{1,10}\.\d{1,12})|(?P<k>\d{1,10})"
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
                       code=f"table_{axis}_sum_mismatch", confidence="review",
                       reason=f"核对 {field} 的计数是否互斥且穷尽。各项和 {sum(values)}，标示合计 {reported}，排除多选、分层小计及加权。")


def _metric_key(label, context):
    # Preserve explicit strata. An unmatched qualifier is safer than a false pair.
    strata = tuple(sorted(set(re.sub(r"\s+", "", m[0].casefold()) for m in _TAB_CONTEXT.finditer(context))))
    label = _TAB_CONTEXT.sub("", label).strip().casefold().rstrip(" :：=(为共")
    label = re.sub(r"^(?:(?:abstract|results|摘要|结果)\s*:\s*|the |we |本研究|共)", "", label)
    label = re.sub(r"(?:\s+(?:occurred in|was|were|in|of)|发生)$", "", label)
    label = re.sub(r"(?<![a-z])n\s*(?:\(\s*%\s*\))?$", "", label).strip()
    if _TAB_TOTAL.fullmatch(label) or label in {"sample size", "总样本量", "总人数"}:
        label = "total"
    return (label, strata) if 2 <= len(label) <= 48 and re.search(r"[a-z\u4e00-\u9fff]", label) else None


def table_signals(documents):
    """Pair unambiguous equal-label counts across sections or table and prose."""
    hits, records, headers = [], {}, {}

    def remember(key, scope, loc, m):
        if key and m:
            value = (m["k"], m["n"], m["rate"] or m["pct"], m["estimate"])
            records.setdefault(key, {}).setdefault(scope, {})[value] = loc

    for doc in documents:
        source = doc["source"]
        for page in doc["pages"]:
            tabular = set()
            for header, *rows in _table_rows(page, source):
                tabular.update(r[0]["line"] for r in [header, *rows])
                hits.extend(_table_counts(header, rows))
                scope = ("table", source, page["page"], header[0]["line"])
                headers[scope] = header[0]
                for loc, cells in rows:
                    for column, cell in zip(header[1][1:], cells[1:]):
                        m = _TAB_NUM.fullmatch(cell)
                        if not m:
                            continue
                        if re.fullmatch(r"[A-D]", column):
                            column = "group " + column
                        label = cells[0]
                        if _TAB_CONTEXT.fullmatch(label):
                            label = column
                        elif len(cells) > 2 and not (_TAB_TOTAL.fullmatch(column) or _TAB_CONTEXT.search(column)):
                            continue
                        remember(_metric_key(label, cells[0] + " " + column), scope, loc, m)
            section = page.get("start_section", "")
            headings = {s["line"]: s["title"] for s in page.get("sections", [])}
            for i, raw in enumerate(page["text"].split("\n"), 1):
                section = headings.get(i, section)
                if i in tabular or not re.search(r"\d", raw):
                    continue
                loc = dict(source=source, page=page["page"], line=i, end_line=i, raw=raw)
                for clause in re.split(r"[;。]|(?<!\d),|,\s+|\.\s+", raw.translate(_TRANS)):
                    if len(clause) > 500 or re.search(r"\b(?:vs\.?|versus)\b|相比|分别", clause, re.I):
                        continue
                    for m in _TAB_NUM.finditer(clause):
                        prefix = clause[:m.start()].strip()
                        if not prefix or not (m["n"] or m["pct"] or m["rate"] or
                                              re.search(r"[:=为]$|总计$|共$|enrolled$|randomized$| was$", prefix, re.I)):
                            continue
                        remember(_metric_key(prefix, clause), ("text", source, section), loc, m)

    for (label, strata), scopes in records.items():
        # Avoid Cartesian products and mixing multiple competing values in a section.
        unique = [(s, *next(iter(v.items()))) for s, v in scopes.items() if len(v) == 1]
        first = next((item for item in unique if item[0][0] == "text"), None)
        if not first or len(unique) < 2:
            continue
        _, (k, n, p, point), prior = first
        for scope, (k2, n2, p2, point2), loc in unique:
            conflict = (k and k2 and int(k) != int(k2)) or (n and n2 and int(n) != int(n2))
            for left, right in ((p, p2), (point, point2)):
                if not left or not right:
                    continue
                a, b = Decimal(left), Decimal(right)
                tolerance = sum(Decimal("0.5").scaleb(x.as_tuple().exponent) for x in (a, b))
                conflict = conflict or abs(a - b) > tolerance
            if conflict:
                related = [prior, headers[scope]] if scope in headers else [prior]
                hits.append(dict(loc, kind="cross_section", metric=label, strata=list(strata),
                                 related=related, code="cross_section_mismatch", confidence="review",
                                 reason=f"两处 {label} 数值有别，请核分组、时点、分母及分析集是否相同，回查表头与脚注。"))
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
    return dict(checks=checks, signals=signals)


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
    summary = {k: index[k] for k in ("case_id", "contract_fields", "status")}
    summary.update(warnings=index["warnings"][:6], warning_count=len(index["warnings"]))
    docs = index["documents"]
    save(out / "manuscript_index.json", index)
    (out / "texts").mkdir(exist_ok=True)
    full_text = []
    for doc in docs:
        pages = "".join(f"\n=== {doc['source']} | p{p['page']} ===\n{p['text']}\n"
                        for p in doc["pages"])
        save(out / doc["text_file"], pages)
        full_text.append(pages)
    save(out / "manuscript.txt", "".join(full_text))
    stats = collect_signals(docs)
    stats["case_id"] = index["case_id"]
    save(out / "stats_signals.json", stats)
    summary.update(pages={d["source"]: d["page_count"] for d in docs},
                   signals=len(stats["signals"]), checks=len(stats["checks"]),
                   priority_checks=sum(c["confidence"] == "high" for c in stats["checks"]))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"索引失败，请核对输入和路径 | {error}")
