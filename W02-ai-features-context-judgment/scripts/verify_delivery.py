"""Read a delivery without repairing it. The only write is an atomic work report."""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


OUTER = ("case_id", "result", "evidence", "status", "uncertainties")
FIELDS = {
    "候选编号": "candidate_id id candidate_no candidate group_id 候选编号 候选ID 编号",
    "表达特征": "feature features observed_feature observed_features expression_feature "
            "observed_expression_feature trigger 表达特征 观察到的表达特征 观察特征 命中特征 特征",
    "结论": "judgment judgement verdict decision conclusion label 判断 判决 结论 二元判断 处理结论",
    "语境功能": "context_function contextual_function function role context_role 语境功能 功能 语境作用",
    "依据": "evidence basis source_evidence original_evidence textual_evidence traceable_evidence "
          "依据 原文依据 可回查依据 可回查原文依据 证据",
    "处理方向": "direction handling_direction handling treatment action edit_direction "
            "processing_direction 处理方向 处理建议 处置方向",
}
QUOTES = set(("quote quotes quote_text exact_quote excerpt original original_text verbatim "
              "text_quote 引文 引句 原文 短引 逐字短引 原文短引 原文摘录 原文引文").split())
QUOTED = re.compile(r'“([^”]+)”|「([^」]+)」|"([^"]+)"')
BLANK = re.compile(r"(?:(?:todo|tbd|fixme|placeholder)(?:\s*[:：].*)?|待填(?:写)?|待补(?:充)?|占位(?:符)?|"
                   r"请填写|\.{3,}|…+|\{\{[^{}]+\}\}|\$\{[^{}]+\}|<[^<>\n]+>)", re.I)
REWRITE_KEY = re.compile(r"(?:(?:full_|suggested_)?(?:rewrite|rewritten|revised|replacement)"
                         r"(?:_text|_paragraph|_manuscript|_draft)?|(?:全文|整段|建议)?"
                         r"(?:改写|重写|改后|修改后|替换|润色)(?:稿|后|版|文本|段落|全文)?)", re.I)
REWRITE_TEXT = re.compile(r"(?:^|[\s|#*。；])(?:全文|整段|建议|以下为)?"
                          r"(?:改写稿|改写后(?:的?完整段落)?|改写如下|重写稿|修改后全文|替换稿|润色稿|"
                          r"改为|改写为|重写为|替换为|修改为|改写|重写|修改后)"
                          r"(?:\s*[:：‘“「\"]|\s*$)", re.M)


def empty(value):
    return value is None or (isinstance(value, str) and not value.strip()) or value in ([], {})


def field(row, name):
    return next((row[key] for key in FIELDS[name].split() if key in row), None)


def required_names(spec):
    """Read declared requirements, never turn prose or optional properties into keys."""
    if isinstance(spec, list):
        spec = {"required": spec}
    if not isinstance(spec, dict):
        return
    for key in ("required", "required_fields", "required_keys", "required_top_level",
                "required_top_level_fields", "required_top_level_keys", "required_outer_fields",
                "top_level_required", "required_json_fields", "required_output_fields",
                "additional_required_fields", "required_result_json_fields",
                "fields", "properties"):
        items = spec.get(key)
        if isinstance(items, dict):
            for name, rule in items.items():
                if (rule is True and key != "properties") or (
                        isinstance(rule, dict) and rule.get("required") is True):
                    yield name
        if isinstance(items, list):
            for item in items:
                if isinstance(item, str) and key not in ("fields", "properties"):
                    yield item
                elif isinstance(item, dict) and item.get("required", key != "fields") is True:
                    name = item.get("name") or item.get("field") or item.get("key")
                    if isinstance(name, str):
                        yield name


def check_contract(value, spec, errors, path="$"):
    if isinstance(value, dict):
        required = list(required_names(spec))
        if path == "$":
            required.extend(OUTER)
        for name in dict.fromkeys(required):
            obj = value
            for segment in [name] if name in value else name.split("."):
                if not isinstance(obj, dict) or segment not in obj:
                    errors.append(f"缺必填字段 {path}.{name}")
                    break
                obj = obj[segment]
        if not isinstance(spec, dict):
            return
        for wrapper in ("schema", "json_schema", "output_schema", "result.json", "result_json", "result_json_schema"):
            if isinstance(spec.get(wrapper), dict):
                check_contract(value, spec[wrapper], errors, path)
        for mapping in (spec.get("properties"), spec.get("fields")):
            if isinstance(mapping, dict):
                for key in mapping.keys() & value.keys():
                    check_contract(value[key], mapping[key], errors, f"{path}.{key}")
        if path == "$" and "result" in value:
            for key in ("result", "result_schema", "required_result_fields", "result_required_fields"):
                if isinstance(spec.get(key), dict) or ("required" in key and isinstance(spec.get(key), list)):
                    check_contract(value["result"], spec[key], errors, "$.result")
    elif isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for i, item in enumerate(value):
            check_contract(item, spec["items"], errors, f"{path}[{i}]")


def scan(value, path, errors, warnings):
    if isinstance(value, dict):
        cid = field(value, "候选编号")
        if isinstance(cid, (str, int)) and path.startswith("$.result"):
            path = f"{path}({cid})"
        for key, child in value.items():
            if REWRITE_KEY.fullmatch(key) and not empty(child):
                warnings.append(f"[改写] {path}.{key} 疑似提供替换稿")
            scan(child, f"{path}.{key}", errors, warnings)
    elif isinstance(value, list):
        for n, child in enumerate(value):
            scan(child, f"{path}[{n}]", errors, warnings)
    elif isinstance(value, str):
        if BLANK.fullmatch(value.strip()):
            errors.append(f"占位符 {path}")
        if REWRITE_TEXT.search(value):
            warnings.append(f"[改写] {path} 疑似提供替换稿")


def rows(obj, known, map_id=None):
    """Accept a list, a nested judgment table, or a mapping by candidate ID."""
    if isinstance(obj, list):
        for item in obj:
            yield from rows(item, known)
    elif isinstance(obj, dict):
        item = {label: field(obj, label) for label in FIELDS}
        if map_id and item["候选编号"] is None:
            item["候选编号"] = map_id
        if item["候选编号"] is not None or item["结论"] is not None or sum(
                val is not None for val in item.values()) >= 2:
            yield item
        else:
            for key, child in obj.items():
                if key not in FIELDS["依据"].split():
                    is_id = key in known or re.fullmatch(r"[\w]+-\d+[\w.-]*", key)
                    yield from rows(child, known, key if is_id else None)


def quotations(value, explicit=False, source="", location=""):
    if isinstance(value, dict):
        source = str(value.get("source", value.get("来源", source))).replace("\\", "/")
        location = str(value.get("location", value.get("paragraph_id", value.get("定位", location))))
        for key, child in value.items():
            yield from quotations(child, key in QUOTES, source, location)
    elif isinstance(value, list):
        for child in value:
            yield from quotations(child, explicit, source, location)
    elif isinstance(value, str):
        if explicit:
            yield value, source, location
        else:
            for match in QUOTED.finditer(value):
                yield next(part for part in match.groups() if part is not None), source, location


def compare_table(markdown, rows_json, warnings):
    """Compare ID/decision pairs when Markdown has a recognizable pipe table."""
    pairs = []
    columns = None
    for line in markdown.splitlines():
        if "|" not in line:
            columns = None
            continue
        cells = [v.strip().strip("* ") for v in
                 re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if all(re.fullmatch(r":?-+:?", s) for s in cells):
            continue
        header = {name: i for i, name in enumerate(cells)}
        keys = [field(header, k) for k in ("候选编号", "结论")]
        if None not in keys:
            columns = keys
        elif columns and len(cells) > max(columns):
            pairs.append(tuple(cells[i] for i in columns))
    if pairs:
        expected = [(str(r["候选编号"]), str(r["结论"])) for r in rows_json]
        for key, count in (Counter(pairs) - Counter(expected)).items():
            warnings.append(f"[判断表] {key[0]} 的「{key[1]}」在表中多出 {count} 次")
        for key, count in (Counter(expected) - Counter(pairs)).items():
            warnings.append(f"[判断表] {key[0]} 的「{key[1]}」在表中缺少 {count} 次")


def check_rows(data, index, warnings, markdown):
    candidates = index.get("candidates") or []
    expected = [str(i) for i in index.get("candidate_ids", [])]
    groups = set()
    for item in candidates:
        if isinstance(item, dict) and "id" in item:
            cid = str(item["id"])
            if cid not in expected:
                expected.append(cid)
            if item.get("group"):
                groups.add(cid)
    corpus = []
    for doc in index.get("documents", []):
        paragraphs = {str(p["id"]): p["text"] for p in doc.get("paragraphs", [])}
        texts = ["\n".join(paragraphs.values())]
        texts.extend(c["text"] for c in doc.get("comments", []))
        corpus.append((str(doc.get("source", "")).replace("\\", "/"), paragraphs, texts))

    def check_quotes(label, evidence):
        for quote, source, location in quotations(evidence):
            if not quote.strip():
                warnings.append(f"[引文] {label} 引文为空")
                continue
            docs = [doc for doc in corpus if doc[0] == source or
                    (source and (doc[0].endswith("/" + source) or source.endswith("/" + doc[0])))]
            if source and not docs and re.search(r"\.(?:docx|md|txt|json)$", source, re.I):
                warnings.append(f"[定位] {label} 来源文件 {source} 不在稿件索引中")
            docs = docs or corpus
            if not any(quote in text for _, _, texts in docs for text in texts):
                reason = "原件未命中" if docs else "原文不可用，无法核对"
                warnings.append(f"[引文] {label} {reason}「{quote}」")
            elif re.fullmatch(r"P\d+", location) and not any(
                    quote in paragraphs.get(location, "") for _, paragraphs, _ in docs):
                warnings.append(f"[定位] {label} 指定段落 {location} 未命中「{quote}」")

    seen = Counter()
    table = list(rows(data.get("result"), expected))
    if markdown:
        compare_table(markdown, table, warnings)
    if not table:
        warnings.append("[六要素] 未识别到逐候选判断清单")
    for n, row in enumerate(table, 1):
        raw_id = row["候选编号"]
        cid = str(raw_id) if not empty(raw_id) else ""
        label = cid or f"第{n}项"
        if cid:
            seen[cid] += 1
        missing = [key for key, value in row.items() if empty(value)]
        if missing:
            warnings.append(f"[六要素] {label} 缺少{'、'.join(missing)}")
        if row["结论"] not in ("应修改", "应保留"):
            warnings.append(f"[二选一] {label} 结论只能为‘应修改’或‘应保留’")
        check_quotes(label, row["依据"])
    check_quotes("外层依据", data.get("evidence"))
    if not expected:
        warnings.append("[清单] 缺输入候选编号，无法核对范围")
    for cid in expected:
        if not seen[cid]:
            warnings.append(f"[遗漏] 缺候选 {cid}")
    for cid, count in seen.items():
        if count > 1:
            kind = "分组" if cid in groups else "候选"
            warnings.append(f"[重复] {kind} {cid} 输出 {count} 次，每个编号只判一次")
        if expected and cid not in expected:
            warnings.append(f"[越界] {cid} 不在输入候选中")
            for group in sorted(groups):
                if re.match(re.escape(group) + r"(?:[-._/（(]|[A-Za-z])", cid):
                    warnings.append(f"[拆组] {cid} 疑似拆分了分组 {group}")


def reject_constant(name):
    raise ValueError(f"JSON 中含非法常量 {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--out", "--case", "--work"):
        parser.add_argument(arg, required=True, type=Path)
    args = parser.parse_args()
    work, out = args.work.resolve(), args.out.resolve()
    if out == work or out in work.parents:
        print("拒绝将诊断写入交付目录", file=sys.stderr)
        return 2

    errors, warnings, digests = [], [], {}

    def read(path, issues, markdown=False):
        try:
            raw = path.read_bytes()
            digests[path.name] = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8-sig")
            if markdown:
                return text
            obj = json.loads(text, parse_constant=reject_constant)
            if not isinstance(obj, dict):
                raise ValueError("顶层须为 JSON 对象")
            return obj
        except (OSError, ValueError, RecursionError) as exc:
            issues.append(f"{path.name} 无法读取或格式非法 ({exc})")
            return None

    case = read(args.case, warnings) or {}
    index = read(work / "candidates_index.json", warnings) or {}
    data = read(out / "result.json", errors)
    md = read(out / "context_judgment.md", warnings, markdown=True)
    if md is not None:
        if not md.strip():
            warnings.append("[判断表] context_judgment.md 为空")
        if REWRITE_TEXT.search(md):
            warnings.append("[改写] context_judgment.md 疑似包含改写稿")
    if data is not None:
        check_contract(data, case.get("output_contract", {}), errors)
        scan(data, "$", errors, warnings)
        expected = case.get("case_id") or index.get("case_id")
        if "case_id" in data and empty(data["case_id"]):
            errors.append("缺 case_id 值")
        elif expected and "case_id" in data and data["case_id"] != expected:
            warnings.append(f"[案例] case_id 与输入 {expected} 不符")
        try:
            check_rows(data, index, warnings, md)
        except (AttributeError, KeyError, TypeError) as exc:
            warnings.append(f"[清单] 输入索引结构异常，部分检查未完成 ({exc})")
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(), "sha256": digests,
              "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=work, delete=False, encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    Path(file.name).replace(work / "delivery_check.json")
    print(f"errors={len(report['errors'])} warnings={len(report['warnings'])}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
