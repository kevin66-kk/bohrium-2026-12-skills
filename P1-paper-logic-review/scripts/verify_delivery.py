#!/usr/bin/env python3
"""Check the delivered JSON in place. Only the work directory receives a diagnostic file."""

import argparse
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import unicodedata


def reject_number(token):
    raise ValueError(f"非法 JSON 数值 {token}")


def finite_float(token):
    value = float(token)
    return value if math.isfinite(value) else reject_number(token)


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 对象含重复键")
    return obj


def read_object(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_number,
                     parse_float=finite_float, object_pairs_hook=unique_keys)
    if not isinstance(obj, dict):
        raise ValueError("JSON 顶层应为对象")
    return obj


def field_items(fields):
    """Yield declarations from a name map, a field list or a list of descriptors."""
    if isinstance(fields, dict):
        for name, spec in fields.items():
            yield name, spec if isinstance(spec, dict) else {"type": spec}
    elif isinstance(fields, list):
        for item in fields:
            if isinstance(item, str) and item.strip():
                name, _, kind = item.partition(":")
                yield name.strip(), {"type": kind.strip()} if kind else {}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("field_name") or item.get("key")
                if isinstance(name, str):
                    yield name, item
                else:
                    yield from field_items(item)


def contract_fields(contract):
    """Only inspect the result's top level. Never impose a finding or evidence schema."""
    if isinstance(contract, str):
        if contract.lstrip().startswith(("[", "{")):
            contract = json.loads(contract)
        else:
            contract = re.split(r"[,，\n]", contract)
    if isinstance(contract, dict) and "result.json" in contract:
        contract = contract["result.json"]

    specs, required = {}, set()
    wrappers = ("properties", "fields", "output_fields", "required_fields", "required")
    if isinstance(contract, dict) and any(isinstance(contract.get(k), (dict, list)) for k in wrappers):
        explicit = any(isinstance(contract.get(k), (dict, list)) for k in ("required", "required_fields"))
        groups = [(contract.get(k), k in {"required", "required_fields"} or
                   (not explicit and k != "properties")) for k in wrappers]
    else:
        groups = [(contract, True)]
    for fields, default_required in groups:
        for name, spec in field_items(fields):
            specs.setdefault(name, {}).update(spec)
            if spec.get("required", default_required) is True and spec.get("optional") is not True:
                required.add(name)
    if isinstance(contract, dict):
        for name in required:
            # Some cases declare required names and their types side by side.
            if name in contract and not specs[name]:
                spec = contract[name]
                specs[name] = spec if isinstance(spec, dict) else {"type": spec}
    return specs, required


TYPES = {
    "string": (str,), "array": (list,), "object": (dict,), "boolean": (bool,),
    "integer": (int,), "number": (int, float), "null": (type(None),),
}
ALIASES = {"str": "string", "list": "array", "dict": "object", "bool": "boolean",
           "int": "integer", "float": "number", "字符串": "string", "数组": "array",
           "对象": "object", "整数": "integer", "数字": "number", "布尔": "boolean"}
PLACEHOLDER = re.compile(
    r"(?:todo|tbd|fixme|tba|placeholder|n/?a|null|待填(?:写|充)?|待补(?:充|全)?|未填(?:写)?|"
    r"请填写|占位(?:符)?|略|示例占位|[.。…?？_—-]+|<[^<>]+>|\{\{[^{}]+\}\})", re.I)


def type_names(spec):
    kinds = spec.get("type")
    if isinstance(kinds, str):
        kinds = kinds.split("|")
    if not isinstance(kinds, list):
        return []
    names = []
    for kind in kinds:
        if not isinstance(kind, str):
            return []
        name = kind.strip().lower()
        if name.endswith("[]") or name.startswith(("list[", "array<")):
            name = "array"
        name = ALIASES.get(name, name)
        if name not in TYPES:  # A prose description is not a type declaration.
            return []
        names.append(name)
    return names


def empty(value):
    if isinstance(value, str):
        return not value.strip() or bool(PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, (list, dict)):
        items = value.values() if isinstance(value, dict) else value
        return all(empty(item) for item in items)
    return value is None


def validate(result, case, errors, warnings):
    try:
        specs, required = contract_fields(case.get("output_contract"))
    except (ValueError, RecursionError):
        specs, required = {}, set()
    if not specs:
        warnings.append("output_contract 未提供或无法识别，请对照题面手查字段。")
    required.update(("case_id", "status", "uncertainties"))
    if "case_id" in result and "case_id" in case:
        actual, expected = result["case_id"], case["case_id"]
        if type(actual) is not type(expected) or actual != expected:
            errors.append(f"case_id 不符，应为 {expected!r}")
    for name in sorted(required | (specs.keys() & result.keys())):
        if name not in result:
            errors.append(f"缺少必填顶层字段 {name}")
            continue
        value, spec = result[name], specs.get(name, {})
        choices = spec.get("enum")
        if isinstance(choices, list) and not any(
                type(value) is type(option) and value == option for option in choices):
            errors.append(f"{name} 枚举冲突，应取 {choices!r} 之一")
        kinds = type_names(spec)
        if kinds and not any(type(value) in TYPES[kind] for kind in kinds):
            errors.append(f"{name} 类型冲突，应为 {' | '.join(kinds)}")
        # No uncertainties or defects can be a genuine result. Never demand invented ones.
        if value == [] and name in {"uncertainties", "findings", "issues", "defects", "changes"}:
            if not spec.get("minItems"):
                continue
        if name in required and empty(value):
            if isinstance(value, str) and value.strip() and isinstance(choices, list) and value in choices:
                continue
            errors.append(f"{name} 为空或占位符")
    if str(result.get("status")).lower() in {"partial", "needs_review", "failed", "部分完成", "待复核"}:
        if result.get("uncertainties") == []:
            warnings.append("uncertainties 为空，请注明受限范围、原因和复核动作。")


# Search text only. Metadata, IDs and the case instructions are never evidence.
def normalize(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\s\u00ad\u200b\ufeff]+", "", text)
    # Join hyphenated words, preserving numerical ranges and minus signs.
    return re.sub(r"(?<=[^\W\d_])[-‐‑–](?=[^\W\d_])", "", text)


def full_text(paper):
    files = {}
    for key in ("pages", "sentences"):
        for row in paper.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get("text"), str):
                files.setdefault(str(row.get("file", "")), []).append(row["text"])
        if files:
            break
    return "\0".join(normalize("\n".join(parts)) for parts in files.values())


QUOTE_FIELD = re.compile(
    r"quote|quotation|excerpt|verbatim|(?:original|source|exact)_?(?:text|sentence)|"
    r"原文|原句|原话|摘录|短引|引文|逐字")
META_FIELD = re.compile(
    r"(?:location|locator|pages?|lines?|section|_?id|quoted_by|support|status|reason|analysis|"
    r"位置|定位|段号|句号|行号|页码|章节|支持度?|来源|注释|归属|类型|核查|分析|说明)$")
CONTEXT = re.compile(r"evidence|source|passage|citation|anchor|证据|依据|出处|来源")
PROPOSAL = re.compile(r"revis|rewrite|replace|suggest|recommend|修订|修改|建议|改写|替换")
QUOTED = re.compile(r'“([^”]+)”|"([^"]+)"|「([^」]+)」|『([^』]+)』|‘([^’]+)’')
LOCATOR = re.compile(
    r"^(?:[\s,，:：;；|·\[\]()（）【】]*"
    r"(?:S\d+|(?:p{1,2}\.?|page|line|L)\s*\d+|第?\s*\d+\s*[页行句])"
    r"(?:[-–]L?\d+)?[\s,，:：;；|·\[\]()（）【】]*)+", re.I)


def observations(node, warnings, path="$", quoted=False, context=False):
    """Find explicit excerpts and same-record severity conflicts at arbitrary depths."""
    if isinstance(node, dict):
        row = {k.lower(): str(v).strip().lower() for k, v in node.items() if isinstance(v, str)}
        passed = {"verified_consistent", "consistent", "pass", "passed", "通过", "一致", "核实一致"}
        severe = {"critical", "high", "major", "severe", "fatal", "严重", "高", "高危", "致命", "重大"}
        verdict = next((v for k, v in row.items()
                        if re.search(r"type|verdict|status|category|classification|judg[e]?ment|结论|判定|类型|状态", k)
                        and v in passed), None)
        level = next((v for k, v in row.items()
                      if re.search(r"severity|严重", k) and v in severe), None)
        if verdict and level:
            warnings.append(f"severity {path} 判定 {verdict} 与严重度 {level} 冲突，请核对。")
        located = context and any(k in node for k in ("page", "section", "location", "页码", "章节", "位置"))
        for name, item in node.items():
            label = name.lower()
            literal = (bool(QUOTE_FIELD.search(label) and not META_FIELD.search(label))
                       or (located and label in {"text", "原文内容"})
                       or (quoted and label in {"text", "content", "abstract", "results", "body", "a", "b", "摘要", "正文"}))
            if PROPOSAL.search(label) and not literal:
                continue
            yield from observations(item, warnings, f"{path}.{name}", literal,
                                    context or bool(CONTEXT.search(label)))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from observations(item, warnings, f"{path}[{i}]", quoted, context)
    elif isinstance(node, str) and (quoted or context):
        matches = list(QUOTED.finditer(node))
        if quoted and not matches:
            text = LOCATOR.sub("", node.strip()).strip()
            if text:
                yield path, text
        for match in matches:
            yield path, match[match.lastindex]


FACETS = {
    "摘要与正文": r"摘要|abstract|summary",
    "引言承诺与交付": r"引言|绪论|研究问题|承诺|introduction|promise|objective|research.question",
    "方法与推断": r"方法|设计|前提|method|design|assumption",
    "图表与文字": r"图表|表格|[图表]\s*\d|数值|统计|table|figure|statistic|numeric",
    "推理与外推": r"因果|推理|论证链|外推|以偏概全|隐含|causal|reasoning|inference|overclaim|generali",
    "引用与学术规范": r"引文|引用|文献|规范|转述|citation|reference|attribution|academic",
}


def check_coverage(case, result, warnings):
    text = json.dumps(result, ensure_ascii=False).lower()
    missing = [label for label, pattern in FACETS.items() if not re.search(pattern, text)]
    for part in (case, case.get("task"), case.get("requirements")):
        if not isinstance(part, dict):
            continue
        for key in ("review_facets", "required_facets", "check_items", "facets"):
            items = part.get(key)
            if not isinstance(items, (dict, list)):
                continue
            for item in items:
                labels = [item.get(k) for k in ("id", "facet_id", "name", "facet")] if isinstance(item, dict) else [item]
                labels = [label for label in labels if isinstance(label, str) and label.strip()]
                if labels and not any(label.lower() in text for label in labels):
                    missing.append(labels[0])
    if missing:
        warnings.append("coverage 未识别以下检查面，请核对覆盖或说明未检范围：" + "、".join(dict.fromkeys(missing)))


def diagnose(result, case, work, warnings):
    check_coverage(case, result, warnings)
    quotes = list(observations(result, warnings))
    if not quotes:
        return 0, 0
    try:
        paper = read_object(work / "paper_map.json")
        if paper.get("case_id") is not None and paper["case_id"] != case.get("case_id"):
            raise ValueError("索引 case_id 与个案不同")
        body = full_text(paper)
        if not body:
            raise ValueError("无可检索的全文")
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        warnings.append(f"quote 无法核对 paper_map.json，请回原件检查。{exc}")
        return 0, 0

    hits, misses = set(), set()
    for path, quote in quotes:
        needle = normalize(quote)
        if not needle or needle in misses or needle in hits:
            continue
        if needle in body:
            hits.add(needle)
        else:
            misses.add(needle)
            warnings.append(f"quote {path} 全文未找到逐字短引 {quote[:100]!r}，请核对原件与提取质量。")
    return len(hits) + len(misses), len(hits)


def write_diagnostic(work, out, case, report):
    """Replace a work file atomically, never follow an existing link into the delivery."""
    target = work / "delivery_check.json"
    if out in target.parents or Path("/app/output").resolve() in target.parents:
        raise ValueError("--work 必须在交付目录之外")
    if target in {case.resolve(), (out / "result.json").resolve()}:
        raise ValueError("诊断文件与案例或交付路径重合")
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        draft = Path(temp) / target.name
        draft.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        draft.replace(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Read result.json here")
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True, help="Index and diagnostic directory")
    args = parser.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    errors, warnings = [], []
    checked = matched = 0
    try:
        case = read_object(args.case)
    except (OSError, ValueError, RecursionError) as exc:
        case = {}
        warnings.append(f"case.json 无法读取，无法比对 case_id 和契约。{exc}")
    try:
        result = read_object(out / "result.json")
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"result.json 缺失、不可读或 JSON 非法。{exc}")
    else:
        validate(result, case, errors, warnings)
        checked, matched = diagnose(result, case, work, warnings)
    report = dict(status="FAIL" if errors else "PASS", errors=errors, warnings=warnings,
                  checked_quotes=checked, matched_quotes=matched)
    try:
        write_diagnostic(work, out, args.case, report)
    except (OSError, ValueError) as exc:
        warnings.append(f"未能保存 delivery_check.json。{exc}")
    print(json.dumps(report, ensure_ascii=sys.stdout.encoding != "utf-8"))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
