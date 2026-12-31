#!/usr/bin/env python3
"""Offline spot checks for UTF-8 scientific writing. Read-only, JSON on stdout."""
import argparse
import difflib
import json
import re
import sys
import unicodedata
from decimal import Decimal
from pathlib import Path


def read(path):
    text = Path(path).read_bytes().decode("utf-8")  # Keep CRLF, BOM and final spaces.
    if not text.strip():
        raise ValueError(f"empty input: {path}")
    return text


def bounds(text, spec):
    if spec is None:
        return 0, len(text)
    if not re.fullmatch(r"\d+:\d+", spec):
        raise ValueError("expected START:END")
    start, end = map(int, spec.split(":"))
    if not 0 <= start < end <= len(text):
        raise ValueError("span outside source or empty")
    return start, end


def normalize(text):
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def differences(left, right):
    if left == right:
        return []
    diff = difflib.SequenceMatcher(None, left, right)
    return [dict(kind=op, source=[i, j], candidate=[k, m],
                 before=left[i:j][:48], after=right[k:m][:48])
            for op, i, j, k, m in diff.get_opcodes() if op != "equal"]


def verbatim(source, candidate, args):
    start, end = bounds(source, args.span)
    block = source[start:end]
    exact = block == candidate
    if args.normalize:
        block, candidate = normalize(block), normalize(candidate)
    return dict(issues=differences(block, candidate), exact=exact,
                normalized=args.normalize, span=[start, end])


# For unambiguous prose only. For abbreviations or nested quotations use --span.
ENDING = re.compile(r"""[。！？!?]+[”’」』）》】"')]*|[.]+[”’"')\]]*(?=\s|$)|[\r\n]""")


def first_sentence(text):
    start = len(text) - len(text.lstrip())
    for match in ENDING.finditer(text, start):
        if match[0] in ("\r", "\n"):
            return start, len(text[:match.start()].rstrip())
        if match[0] == "." and re.search(
                r"(?i)\b(?:e\.g|i\.e|fig|dr|mr|mrs|prof|vs|al)\.$", text[:match.end()]):
            continue
        return start, match.end()
    return start, len(text.rstrip())


def span_lock(source, candidate, args):
    start, end = first_sentence(source) if args.first_sentence else bounds(source, args.span)
    after = len(candidate) - (len(source) - end)
    issues = []
    if after < start:
        issues.append(dict(kind="locked_regions_overlap"))
    else:
        for side, original, result in (("prefix", source[:start], candidate[:start]),
                                       ("suffix", source[end:], candidate[after:])):
            if original != result:
                issues.append(dict(kind=side, changes=differences(original, result)))
        if args.first_sentence and first_sentence(candidate) != (start, after):
            issues.append(dict(kind="first_sentence_boundary"))
    return dict(issues=issues, source_span=[start, end], candidate_span=[start, after])


META = re.compile(r"""
    [【\[]\s*(?:skill\b|动作|任务|路由|自检|决策|处理方式|核验|说明|译文|摘录|已启用|已加载)
  | (?:已加载|已启用|已调用)\s*(?:本\s*)?(?:skill|技能|工具|路由|$|[。！!，,：:】\]])
  | (?:决策理由|路由说明|自检报告|核验报告|加载声明)
  | ^\s*(?:`{3}|~{3}|\#{1,6}\s|>\s|(?:好的[，,。！!]\s*)?(?:以下|下面)(?:是|为|给出)(?:您要的|所需的|完整)?(?:英文|中文|忠实|原样)?(?:译文|翻译|摘录|引文|原文))
  | ^\s*(?:\*{0,2})(?:译文|翻译|摘录|原文|说明|任务类型|动作|理由|自检|核验结果|translation|excerpt|note|decision|action|reason|skill)\s*(?:\*{0,2})(?:[:：]|$)
  | ^\s*(?:here(?:'s|\s+is)\s+(?:the\s+)?(?:translation|excerpt)|skill\s+(?:loaded|enabled))
  | ["'](?:decision|action|reason|case_id|request_id)["']\s*:
  | \b(?:VERBATIM_QUOTE|FAITHFUL_TRANSLATE|EXPLAIN_OR_JUDGE_ONLY|TARGETED_EDIT|CLEAN_FOR_SUBMISSION|CLARIFY_FIRST)\b
""", re.I | re.M | re.X)


def hygiene(text):
    return dict(issues=[dict(kind="possible_metadata", offset=m.start(), mark=m[0].strip()[:48])
                        for m in META.finditer(text)])


# Constrain direction to a clause or JSON record whenever the evidence permits.
UP = (r"升高|增加|上升|提高|增大|增长|升至|高于|增至|上调|上涨|↑|"
      r"(?<![a-z-])(?:up|increas(?:e[ds]?|ing)|rose|rise[ns]?|rising|higher|grew|gained)(?![a-z])")
DOWN = (r"降低|下降|减少|减小|下调|低于|降至|下跌|↓|"
        r"(?<![a-z-])(?:down|decreas(?:e[ds]?|ing)|fell|fall(?:en|s|ing)?|lower(?:ed)?|"
        r"reduc(?:e[ds]?|tion)|drop(?:ped|s)?|declined?)(?![a-z])")
FLAT = r"未变|持平|不变|无变化|无差异|\b(?:unchanged|stable|no (?:change|difference))\b"
NULL = (r"无(?:统计学|显著)差异|差异(?:不显著|无统计学意义)|未(?:见|发现|检出)(?:显著)?(?:变化|差异)|"
        r"\b(?:no (?:statistically )?significant (?:change|difference)|not (?:statistically )?significant)\b")
NEG = r"(?:无|未见|没有|未|不)(?:发生|明显|显著)?|(?:no|not|never)\s+(?:a\s+)?(?:significant(?:ly)?\s+)?"
DIRECTION = re.compile(fr"(?P<null>{NULL})|(?P<flat>{FLAT})|(?P<neg>{NEG})?(?:(?P<up>{UP})|(?P<down>{DOWN}))", re.I)

UNITS = (
    r"%(?![a-z])|‰|°[CF]|(?:[fpnumkMGμ]?)(?:mol/L|mol|mAh|Ah|Wh|Hz|Pa|Ω|W|V|A|F|J|N|M|L|l|g|m|s)"
    r"(?:[23])?(?:/(?:[numkμ]?[gLlm]|s|h)(?:[23])?)?|K|dB|bpm|mmHg|rpm|h|min|hr|kDa|Da"
    r"|hours?|days?|weeks?|months?|years?|percent|小时|分钟|天|周|个月|年|秒|毫升|毫克|克|米|度|倍|次"
)
AMOUNT = re.compile(
    r"(?:(?P<op><=|>=|[<>=≤≥])\s*|(?<![A-Za-z0-9_.]))"
    r"(?P<num>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|[+-]?\.\d+(?:[eE][+-]?\d+)?)"
    fr"(?:[ \t]*(?P<unit>{UNITS})(?![A-Za-z]))?"
)
SAMPLE_KEY = re.compile(r"(?:n|n_total|total_n|sample[_ -]?(?:size|count)|participants?|subjects?|patients?|样本量|例数|人数|样本数)", re.I)
SAMPLE_BEFORE = re.compile(r"(?:\bn|\bsample size|样本量|样本数|例数|人数)\s*(?:为|是|of|[:=])?\s*$", re.I)
SAMPLE_AFTER = re.compile(r"\s*(?:例|人|名|个样本|份样本|组样本|(?:participants?|subjects?|patients?|samples?|specimens?)\b)", re.I)
ALIASES = {"percent": "%", "毫克": "mg", "克": "g", "毫升": "mL", "秒": "s", "分钟": "min",
           "小时": "h", "hour": "h", "hours": "h", "hr": "h", "days": "d", "day": "d", "天": "d",
           "week": "wk", "weeks": "wk", "周": "wk", "month": "mo", "months": "mo", "个月": "mo",
           "year": "y", "years": "y", "年": "y", "米": "m"}


def standard(text):
    return unicodedata.normalize("NFKC", text).replace("−", "-")


def directions(text):
    return {("not_" if m["neg"] else "") + m.lastgroup for m in DIRECTION.finditer(text)}


def extract(data):
    numbers, trends = [], set()

    def scan(raw, place, key="", unit="", context=None):
        text = standard(raw)
        for clause in re.split(r"[。；;\n]|(?<!\d)[，,]|[，,](?!\d)|\.(?=\s|$)", text):
            local = directions(clause)
            trends.update(local)
            for m in AMOUNT.finditer(clause):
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
                if isinstance(item, str):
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
    return dict(numbers=numbers, directions=sorted(trends))


def evidence(record, draft, complete):
    ref, out = extract(record), extract(draft)
    issues = []
    if not (ref["numbers"] or ref["directions"]):
        raise ValueError("no supported evidence features")
    if not (out["numbers"] or out["directions"]):
        issues.append(dict(kind="no_draft_features"))

    def compare(actual, expected, prefix):
        for direction in sorted(set(actual["directions"]) - set(expected["directions"])):
            issues.append(dict(kind=prefix + "direction", direction=direction))
        for item in actual["numbers"]:
            hits = [x for x in expected["numbers"] if Decimal(x["value"]) == Decimal(item["value"])]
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
    return dict(issues=issues, evidence=ref, draft=out, complete=complete)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate evidence key")
        obj[key] = value
    return obj


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def run():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("verbatim", "span-lock", "evidence", "hygiene"):
        sub = commands.add_parser(name, allow_abbrev=False)
        if name != "hygiene":
            sub.add_argument("source", help="source text or evidence JSON")
        sub.add_argument("candidate", help="draft text")
        if name == "verbatim":
            sub.add_argument("--span", metavar="START:END")
            sub.add_argument("--normalize", action="store_true", help="NFC and LF only")
        if name == "span-lock":
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument("--span", metavar="START:END")
            group.add_argument("--first-sentence", action="store_true")
        if name == "evidence":
            sub.add_argument("--complete", action="store_true", help="also flag missing features")
    args = parser.parse_args()
    draft = read(args.candidate)
    if args.command == "hygiene":
        return hygiene(draft)
    source = read(args.source)
    if args.command == "verbatim":
        return verbatim(source, draft, args)
    if args.command == "span-lock":
        return span_lock(source, draft, args)
    record = json.loads(source, parse_float=str, parse_int=str, object_pairs_hook=unique,
                        parse_constant=reject_constant)
    if not isinstance(record, (dict, list)):
        raise ValueError("expected an evidence object or array")
    return evidence(record, draft, args.complete)


def reject_constant(value):
    raise ValueError(f"invalid JSON number: {value}")


def main():
    try:
        report = run()
        status = 1 if report["issues"] else 0
    except (ValueError, ArithmeticError, OSError, RecursionError) as error:
        report = dict(issues=[dict(kind="input_error", detail=str(error))])
        status = 2
    result = dict(command=sys.argv[1] if len(sys.argv) > 1 else None, ok=status == 0, **report)
    print(json.dumps(result, ensure_ascii=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
