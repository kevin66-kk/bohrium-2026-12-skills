"""Read a delivery, report structural failures and locate review risks. Never rewrite it."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from inspect_docx_rewrite import FIXED, ID, VERSION, eid, explicit_tokens, locks, strip_marker, write_work

BASE = ("case_id", "result", "evidence", "status", "uncertainties")
PLACEHOLDER = re.compile(
    r"(?i)^(?:[\[<【(]?\s*(?:TODO|TBD|FIXME|PLACEHOLDER|待填写|待填|请填写|此处填入.+|"
    r"待补充|占位符?|示例占位|略去|\.{3,}|…+)\s*[\]>】)]?|"
    r"\{\{[^{}]+\}\}|\$\{[^{}]+\}|<填入[^>]*>|(?:TODO|FIXME)\s*[:：].*)$")
IDS = ("id", "target_id", "edit_id", "segment_id", "passage_id", "label", "number",
       "target", "编号", "目标编号", "段落编号", "目标")
PIDS = ("paragraph_id", "source_paragraph_id", "pid", "段号", "原段号")
TEXT = ("text", "replacement", "replacement_text", "rewritten", "rewritten_text", "rewrite",
        "new_text", "revised_text", "revised", "after", "final_text", "替换稿", "替换文本", "改写稿", "改写后", "改后")
REPL = ("replacements", "rewrites", "rewritten_passages", "replacement_passages", "segments",
        "paragraphs", "passages", "edits", "targets", "items", "逐段替换稿", "替换稿", "改写稿", "段落")
CHECKS = ("fidelity_checks", "fidelity_checklist", "fidelity_table", "fidelity_audit",
          "checklist", "checks", "audit", "核对表", "保真核对表", "保真核对")
CHECK = CHECKS + ("check", "fidelity", "fidelity_check", "核对")
PHRASES = (
    "综上所述", "值得注意的是", "不仅如此", "毋庸置疑", "众所周知", "不言而喻", "总而言之",
    "发挥着至关重要的作用", "具有重要意义", "深远的影响", "在当今", "赋能", "由此可见",
    "it is worth noting", "it should be noted", "plays a pivotal role", "in today's",
    "in conclusion", "delve into", "in the ever-evolving", "underscores the importance"
)
PLAN = r"拟|计划|将要|待验证|尚未|有待|方案|构造|假设|示例|举例|例如|解释|示意|预期|待冻结|未开展|可能|可行性|\b(?:plans?|propos\w*|intend\w*|will|would|illustrat\w*|example|constructed|hypothetical|hypothes\w*|explanation|protocol|not yet|may|might|could)\b"
FINISHED = r"(?<![未尚])已(?:经)?(?:完成|开展|实施|验证|证实|发现|观察|通过|测得|达到|收集|纳入|确定)|(?:开展|实施|验证|发现|观察|完成|收集)了|实测|结果(?:显示|表明|证实)|验证通过|达到验收|\b(?:completed|conducted|validated|demonstrated|established|found|confirmed|observed|collected|tested|showed|revealed)\b"
HEDGE = r"提示|可能|或许|推测|相关|关联|尚不|倾向|不确定|受限|仅限|\b(?:may|might|could|suggest\w*|associat\w*|correlat\w*|perhaps|limited)\b"
ASSERT = r"证明|证实|必然|导致|决定了|引起|造成|普遍|所有|因果|适用于全部|显著|\b(?:prove\w*|confirm\w*|caus\w*|leads? to|led to|demonstrat\w*|universal\w*|always|significant\w*)\b"
NEG = r"未|不(?!仅如此|言而喻)|无|仅(?!如此)|只限|除外|例外|除.+外|\b(?:no|not|never|except|only|unless|without)\b"
DIRECTIONS = ((r"上升|增加|升高|更高|高于|正相关|\b(?:positive\w*|higher|increase\w*)\b",
               r"下降|减少|降低|更低|低于|负相关|\b(?:negative\w*|lower|decrease\w*)\b"),)


def invalid_number(value):
    raise ValueError("non-JSON number " + value)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)


def pick(row, keys, default=None):
    if isinstance(row, dict):
        for key in keys:
            if key in row:
                return row[key]
    return default


def values(obj, path="$"):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from values(value, path + "." + key)
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            yield from values(value, "%s[%s]" % (path, n))
    elif isinstance(obj, str):
        yield path, obj


def required_names(spec):
    if isinstance(spec, dict):
        return [k for k, v in spec.items() if v is not False
                and not (isinstance(v, dict) and v.get("required") is False)]
    if not isinstance(spec, list):
        return []
    names = []
    for item in spec:
        name = item if isinstance(item, str) else pick(item, ("name", "field", "key", "path"))
        if isinstance(name, str) and name.strip() and not (isinstance(item, dict) and item.get("required") is False):
            names.append(name.strip())
    return names


def schema_warnings(obj, schema, base, warnings):
    """Value constraints are advisory. Only missing required fields are fatal."""
    kind = {str: "string", bool: "boolean", int: "integer", float: "number",
            type(None): "null", list: "array", dict: "object"}[type(obj)]
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else [expected]
    if expected and kind not in types and not (kind == "integer" and "number" in types):
        warnings.append("%s 类型 %s 与契约 %s 不符" % (base, kind, expected))
    if "const" in schema and obj != schema["const"]:
        warnings.append(base + " 不符合 const")
    if isinstance(schema.get("enum"), list) and obj not in schema["enum"]:
        warnings.append(base + " 不符合 enum")
    if isinstance(obj, (list, str)):
        for limit in (("minItems", "maxItems") if isinstance(obj, list) else ("minLength", "maxLength")):
            value = schema.get(limit)
            if isinstance(value, int) and (len(obj) < value if limit.startswith("min") else len(obj) > value):
                warnings.append("%s 不符合 %s=%s" % (base, limit, value))
    props = schema.get("properties")
    if (isinstance(obj, dict) and isinstance(props, dict) and schema.get("additionalProperties") is False
            and "patternProperties" not in schema):
        for key in sorted(obj.keys() - props.keys()):
            warnings.append("%s.%s 不在契约允许的属性内" % (base, key))


def validate_contract(data, contract, errors, warnings):
    """Accept schema and list conventions. Descriptions and examples do not impose fields."""
    def require(obj, key, base):
        key = key.removeprefix("$.") if key.startswith("$.") else key
        if isinstance(obj, dict) and key in obj:
            return
        first, sep, rest = key.partition(".")
        if sep and isinstance(obj, dict) and first in obj:
            require(obj[first], rest, base + "." + first)
        else:
            errors.append("缺必填字段 " + base + "." + key)

    def visit(obj, schema, base):
        if not isinstance(schema, dict):
            return
        schema_warnings(obj, schema, base, warnings)
        if isinstance(obj, list) and isinstance(schema.get("items"), dict):
            for i, item in enumerate(obj):
                visit(item, schema["items"], "%s[%d]" % (base, i))
        for key in ("required", "required_fields", "required_keys", "required_top_level",
                    "required_top_level_fields", "required_outer_fields", "required_output_fields",
                    "top_level_required", "required_top_level_keys", "mandatory_fields"):
            for field in required_names(schema.get(key)):
                require(obj, field, base)
        if not isinstance(obj, dict):
            return
        for key in ("required_result_fields", "result_required_fields", "result_required",
                    "required_result_keys"):
            for field in required_names(schema.get(key)):
                require(obj.get("result"), field, base + ".result")
        for key in ("schema", "json_schema", "output_schema", "result.json", "result_json", "top_level"):
            if isinstance(schema.get(key), dict):
                visit(obj, schema[key], base)
        for key in ("fields", "properties"):
            props = schema.get(key)
            if isinstance(props, list):
                props = {name: v for v in props if isinstance(v, dict)
                         for name in [pick(v, ("name", "field", "key"))] if isinstance(name, str)}
            if isinstance(props, dict):
                for field, sub in props.items():
                    if not isinstance(field, str) or not isinstance(sub, dict):
                        continue
                    if sub.get("required") is True:
                        require(obj, field, base)
                    if field in obj:
                        visit(obj[field], sub, base + "." + field)
        for key in ("result", "result_schema"):
            if isinstance(schema.get(key), dict) and "result" in obj:
                visit(obj["result"], schema[key], base + ".result")

    for key in BASE:
        require(data, key, "$")
    if isinstance(contract, list):
        contract = {"required": contract}
    visit(data, contract, "$")
    if not str(data.get("case_id") or "").strip():
        errors.append("缺 case_id")
    for path, text in values(data):
        if PLACEHOLDER.fullmatch(text.strip()):
            errors.append("占位符 " + path)


def rows(obj):
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    if isinstance(obj, dict):
        if pick(obj, IDS) is not None:
            return [obj]
        return [dict(value, id=k) if isinstance(value, dict) else {"id": k, "text": value}
                for k, value in obj.items() if ID.fullmatch(k) or re.fullmatch(r"P\d+", k, re.I)]
    return []


def row_id(row):
    return eid(pick(row, IDS, pick(row, PIDS, "")))


def delta(before, after):
    a = Counter(re.sub(r"\s+", "", x) for x in before)
    b = Counter(re.sub(r"\s+", "", x) for x in after)
    return dict(lost=list((a - b).elements()), added=list((b - a).elements())) if a != b else {}


def flags(src, dst):
    def has(pattern, text):
        return bool(re.search(pattern, text, re.I))

    for phrase in PHRASES:
        if dst.lower().count(phrase) > src.lower().count(phrase):
            yield "新增套语 " + phrase
    if has(PLAN, src) and ((has(FINISHED, dst) and not has(FINISHED, src))
                           or not has(PLAN, dst)):
        yield "复核计划、解释或示例是否成为已完成研究"
    if has(ASSERT, dst) and not has(ASSERT, src):
        yield "新增确定、因果、显著或外推表述"
    if has(HEDGE, src) and not has(HEDGE, dst):
        yield "核查相关、推测或适用边界是否变强"
    if not has(HEDGE, src) and has(HEDGE, dst) and has(ASSERT + "|" + FINISHED + r"|表明|显示", src):
        yield "核查已确认的发现是否被弱化"
    if has(NEG, src) != has(NEG, dst):
        yield "否定、例外或范围词变化"
    for up, down in DIRECTIONS:
        if ((has(up, src) and not has(up, dst) and has(down, dst))
                or (has(down, src) and not has(down, dst) and has(up, dst))):
            yield "核查比较方向及所属对象"


def compare(label, target, row, inv, warnings):
    src, dst = target["original"], strip_marker(pick(row, TEXT))
    original = pick(row, ("original", "original_text", "before", "原文"))
    if isinstance(original, str) and strip_marker(original) != src:
        warnings.append(label + " 输出所引原段与输入不符")
    pid = pick(row, PIDS)
    if pid and pid != target["paragraph_id"]:
        warnings.append("%s 指向 %s，原定位为 %s，核查是否改动未圈定段" %
                        (label, pid, target["paragraph_id"]))
    a, b = locks(src), locks(dst)
    terms = explicit_tokens(inv, label, src)
    a["explicit"] = [v for v in terms for _ in range(src.count(v))]
    b["explicit"] = [v for v in terms for _ in range(dst.count(v))]
    diff = {}
    for key in a:
        change = delta(a[key], b[key])
        if change:
            diff[key] = change
            warnings.append("%s %s 漂移 %s" % (label, key, json.dumps(change, ensure_ascii=False)))
        elif key in ("numbers", "citations") and a[key] != b[key]:
            warnings.append("%s %s 顺序变化，按对象和主张核对归属" % (label, key))
    for issue in flags(src, dst):
        warnings.append(label + " " + issue)
    return dict(id=label, path=target["path"], paragraph_id=target["paragraph_id"],
                unchanged=src == dst, before=a, after=b, differences=diff)


def review(data, inv, md, report):
    warnings = report["warnings"]
    result = data.get("result")
    replacements = rows(pick(result, REPL, result))
    checks = rows(pick(result, CHECKS))
    if not checks:
        checks = [r for r in replacements if pick(r, CHECK)]
    excluded = IDS + PIDS + ("status", "uncertainties", "状态")
    checked = Counter(row_id(r) for r in checks if any(v for k, v in r.items() if k not in excluded))
    changed = rows(data.get("changes", pick(result, ("changes",))))
    explained = {row_id(r) for r in changed if any(v for k, v in r.items() if k not in IDS + PIDS)}
    if "changes" not in data and not pick(result, ("changes",)):
        warnings.append("未识别 changes，按个案契约核查改动说明")
    targets = {t["id"]: t for t in inv.get("targets", [])}
    for row in replacements:
        label, pid = row_id(row), pick(row, PIDS)
        if label in targets or not pid:
            continue
        hits = [t for t in inv.get("candidates", []) if t["id"] == label and t["paragraph_id"] == pid]
        if len(hits) == 1:
            targets[label] = hits[0]
            warnings.append("%s 按 %s 临时比对，需回查作者是否圈定" % (label, pid))
    count = FIXED.get(str(data.get("case_id", "")), 0)
    expected = (["E%02d" % i for i in range(1, count + 1)] if count else
                inv.get("expected_ids", []) or list(targets))
    report["expected_ids"] = expected
    by_id = defaultdict(list)
    for row in replacements:
        by_id[row_id(row)].append(row)
    if not replacements:
        warnings.append("未识别替换稿，核查等义字段或缺失材料")
    if not expected:
        warnings.append("无可靠圈定清单，无法自动确认范围")
    for label in expected:
        if label not in by_id:
            warnings.append(label + " 缺替换稿")
        if not checked[label]:
            warnings.append(label + " 缺保真核对表记录或无法定位")
        elif checked[label] > 1:
            warnings.append(label + " 核对表记录重复")
        if changed and label not in explained:
            warnings.append(label + " 缺对应改动说明或保留理由")
    for label, items in by_id.items():
        if len(items) > 1:
            warnings.append(label + " 存在多份替换稿")
        if label not in expected:
            warnings.append((label or "无编号") + " 替换范围外，疑似改动未圈定段")
        if label not in targets:
            warnings.append(label + " 未找到可对应原段，无法自动比对")
        for row in items:
            text = pick(row, TEXT)
            if not isinstance(text, str) or not text.strip():
                warnings.append(label + " 替换正文缺失或无法识别")
                continue
            if label in targets:
                entry = compare(label, targets[label], row, inv, warnings)
                report["comparisons"].append(entry)
                if entry["unchanged"] and label not in explained:
                    warnings.append(label + " 原文保留，复核授权及具体理由")
            if md and (label not in md or text.strip() not in md):
                warnings.append(label + " 可读文档未找到对应编号或相同替换正文")
    for row in changed + checks:
        label, pid = row_id(row), pick(row, PIDS)
        if label and label not in expected:
            warnings.append(label + " 改动或核对记录超出编号范围")
        if pid and label in targets and pid != targets[label]["paragraph_id"]:
            warnings.append("%s 改动或核对记录指向未匹配段 %s" % (label, pid))
    if replacements and not data.get("evidence"):
        warnings.append("已有替换稿，缺少可追溯的原稿依据")
    report["seen_ids"] = list(by_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    errors, warnings = [], []
    report = dict(version=VERSION, errors=errors, warnings=warnings, comparisons=[], sha256={})
    cache = {}
    for key, path in [("inventory", args.work / "rewrite_inventory.json"), ("case", args.case)]:
        try:
            record = read_json(path)
            if not isinstance(record, dict):
                raise ValueError("expected object")
            cache[key] = record
        except (OSError, ValueError) as exc:
            warnings.append("%s 无法读取 %s" % (key, exc))
    inv, case = cache.get("inventory", {}), cache.get("case", {})
    contract = case.get("output_contract") or inv.get("output_contract", {})
    case_id = case.get("case_id") or inv.get("case_id")
    if case_id and inv.get("case_id") and inv["case_id"] != case_id:
        warnings.append("盘点与 case.json 案例编号不符，需重做盘点")
        inv = {}
    report["input_files"] = inv.get("files", [])
    report["inventory_issues"] = inv.get("issues", [])
    if report["inventory_issues"]:
        warnings.append("核查 inventory_issues 中的材料、批注与定位风险")
    md = ""
    data = None
    for name in ("result.json", "faithful_rewrite.md"):
        path = args.out / name
        try:
            raw = path.read_bytes()
            report["sha256"][name] = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8-sig")
            if name == "result.json":
                data = json.loads(text, parse_constant=invalid_number)
                if not isinstance(data, dict):
                    errors.append("外层非对象，缺必填字段 " + ", ".join(BASE))
            else:
                md = text.strip()
                if not md:
                    warnings.append("可读文档为空")
        except (OSError, ValueError) as exc:
            (errors if name == "result.json" else warnings).append("%s 缺失或无法解析 %s" % (name, exc))
    if isinstance(data, dict):
        validate_contract(data, contract, errors, warnings)
        report["case_id"] = data.get("case_id")
        if case_id and case_id != data.get("case_id"):
            warnings.append("case_id 与当前输入不符")
        review(data, inv, md, report)
    report["errors"] = list(dict.fromkeys(errors))
    report["warnings"] = list(dict.fromkeys(warnings))
    report["structural_ok"] = not errors
    write_work(args.work, "delivery_check.json", report, (args.out,))
    print(json.dumps(dict(errors=len(report["errors"]), warnings=len(report["warnings"]),
                          compared=len(report["comparisons"]))))
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
