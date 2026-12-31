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
_TRANS = str.maketrans("，；：％（）［］＝＜＞−–—‐‑﹣～⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹", ",;:%()[]=<>------~-+0123456789")
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d{1,3}|[ \t]*[×x*][ \t]*10\^?[+-]?\d{1,3})?"
_COUNT = r"(?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?!\d|\.\d)"
_CI = r"(?:C\.?I\.?|confidence\s+intervals?|置信区间)(?![a-z])"
_RATIO = r"(?:a?OR|a?HR|a?RR|IRR|odds ratio|hazard ratio|risk ratio|relative risk|比值比|风险比)"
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
                  rf"(?:\s*(?:[=:,]|为|of\b)\s*|\s+)(?P<value>{_NUM})"),
    ("fraction", rf"(?<![\d./])(?P<k>{_COUNT})\s*(?:/|of\b|out of\b)\s*(?P<n>{_COUNT})(?!/)"),
    ("percent", r"(?<![\d.])(?P<value>\d{1,3}(?:\.\d+)?|\.\d+)\s*%"),
)
_STATS = [(k, re.compile(p, re.I)) for k, p in _STATS]
_LINK = re.compile(r"[\s,;:()\[\]|=]*(?:(?:two[- ]?(?:tailed|sided)|双侧|双尾)[\s,;:()\[\]|=]*)?", re.I)
_SIZE = rf"(?:\s*[:=(为])?(?:\s*n\s*[:=])?\s*({_COUNT})"
_TOTAL = re.compile(r"(?:\b(?:total(?: sample size)?|overall|enrolled|randomized)|总(?:体|计|样本量|人数)|合计|共(?:纳入|入组|招募)?)"
                    + _SIZE, re.I)
_ARM = re.compile(r"(?:\b(?:arm|group)\s*[a-z0-9]+\b|\b(?:intervention|control|treatment|placebo)|"
                  r"(?<![a-z])(?-i:[A-D])(?![a-z])|[\u4e00-\u9fffA-Za-z0-9]{1,6}组)" + _SIZE + r"(?!\s*%)", re.I)
_OTHER_TEST = re.compile(r"one[- ]?(tailed|sided)|adjusted p|p[-_]?adj|log\s*[( ]|for (interaction|trend|heterogeneity)"
                         r"|单侧|单尾|校正后|交互|异质性|趋势检验", re.I)


def scan_page(text):
    """Return locatable expressions, joining only tightly adjacent quantities."""
    s = text.translate(_TRANS)
    breaks = [m.start() for m in re.finditer("\n", s)]
    items = []

    def span(a, b):
        return dict(raw=text[a:b], line=bisect_right(breaks, a)+1, end_line=bisect_right(breaks, b-1)+1)

    for kind, pattern in _STATS:
        for m in pattern.finditer(s):
            fields = {k: v.strip() for k, v in m.groupdict().items() if v is not None}
            if kind == "percent" and re.match(r"\s*" + _CI, s[m.end():m.end()+40], re.I):
                continue
            if kind == "statistic" and m["label"] == "or" and "=" not in m[0]:
                continue  # avoid e.g. "5 or 10"
            items.append(dict(kind=kind, a=m.start(), b=m.end(), **span(*m.span()), **fields))

    # A local expression, never a global zip of all estimates, intervals and tests.
    items.sort(key=lambda x: x["a"])
    for i, item in enumerate(items):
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
                item["relation"] = span(min(parts[0]["a"], item["a"]), max(parts[0]["b"], item["b"]))
        elif "low" in item:
            prior_p = neighbor(i, -1, "p")
            stat = neighbor(i-1 if prior_p else i, -1, "statistic")
            if not stat or re.fullmatch(_TEST, stat["label"], re.I):
                continue
            item["estimate"] = stat["value"]
            item["null"] = 1 if re.fullmatch(_RATIO, stat["label"], re.I) else 0
            tests = [x for x in (prior_p, neighbor(i, 1, "p")) if x]
            end = max([item["b"]] + [x["b"] for x in tests])
            item["relation"] = span(stat["a"], end)
            around = s[max(0, stat["a"]-24):end+20]
            if len(tests) == 1 and not _OTHER_TEST.search(around):
                item.update(p_op=tests[0]["op"], p=tests[0]["value"])

    # A total plus at least two labeled arms on one line. Ignore attrition/overlap.
    for row in re.finditer(r"[^\n。]+", s):
        v = row[0]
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
            items.append(dict(kind="sample_total", a=a, b=b, **span(a, b),
                              total=total[1], arms=[x[1] for x in arms]))
    for item in items:
        del item["a"], item["b"]
    return sorted(items, key=lambda x: x["line"])


def _number(x):
    return Decimal(re.sub(r"\s*[×x*]\s*10\^?", "e", x.replace(",", ""), flags=re.I))


def check_signals(signals):
    """Recompute screening flags only. The reviewer must confirm comparability."""
    warnings = []
    for x in signals:
        def flag(code, reason):
            loc = x.get("relation", x)
            warnings.append(dict(code=code, reason=reason, source=x.get("source"), page=x.get("page"),
                                 line=loc["line"], end_line=loc["end_line"], raw=loc["raw"]))

        if x["kind"] == "p" and not (0 <= _number(x["value"]) <= 1):
            flag("p_out_of_range", "p 超出 [0,1]，复核指数、列对齐及原始输出。")
        if x["kind"] == "percent" and "k" in x:
            k, n, value = map(_number, (x["k"], x["n"], x["value"]))
            tol = Decimal("0.5").scaleb(value.as_tuple().exponent)
            if n == 0 or k > n or abs(100*k-value*n) > n*tol:
                flag("percent_mismatch", f"核对分母和加权口径。{k}/{n} 与 {value}% 未能按显示精度相符。")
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
        if not lo <= point <= hi:
            flag("estimate_outside_ci", f"估计 {point} 在 [{lo}, {hi}] 外，复核尺度、区间构造及模型。")
        if "p" not in x or _number(x.get("level", "0")) != 95 or null in (lo, hi):
            continue
        p, op, alpha = _number(x["p"]), x["p_op"], Decimal(".05")
        if not 0 <= p <= 1:
            continue
        sig = (op in ("=", "<", "≤", "<=") and p < alpha) or (op == "<" and p == alpha)
        nonsig = (op in ("=", ">", "≥", ">=") and p > alpha) or (op == ">" and p == alpha)
        if (sig and lo < null < hi) or (nonsig and not lo < null < hi):
            flag("p_ci_conflict", f"若同模型、同调整且双侧检验与区间互为反演，p{op}{p} 与 95% CI [{lo}, {hi}] 对零假设值 {null} 的判断不符。核对舍入。")
    return warnings


def collect_signals(documents):
    signals = []
    for doc in documents:
        for page in doc["pages"]:
            for hit in scan_page(page["text"]):
                signals.append(dict(hit, source=doc["source"], page=page["page"]))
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
    save(out / "stats_signals.json", stats)
    summary.update(pages={d["source"]: d["page_count"] for d in docs},
                   signals=len(stats["signals"]), checks=len(stats["checks"]))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"索引失败，请核对输入和路径 | {error}")
