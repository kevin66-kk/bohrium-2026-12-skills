"""Read the delivery as-is. Only the diagnostic file in --work is written."""
import argparse
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path


def named(spec):
    """Read maps, name lists and lists of field descriptors."""
    if isinstance(spec, dict):
        return spec.copy()
    fields = {}
    for item in spec if isinstance(spec, list) else [spec]:
        if isinstance(item, str):
            name, _, hint = item.partition(":")
            if re.fullmatch(r"[\w-]+", name.strip()):
                fields[name.strip()] = hint.strip()
        elif isinstance(item, dict):
            name = item.get("name") or item.get("field") or item.get("key")
            if isinstance(name, str):
                fields[name] = item
            elif len(item) == 1:
                fields.update(item)
    return fields


def fields(contract):
    """Return field schemas and required names. An explicit required list wins."""
    if isinstance(contract, dict):
        for key in ("result.json", "result_json", "schema", "json_schema", "result_json_fields"):
            if isinstance(contract.get(key), (dict, list)) and not any(
                k in contract for k in ("required", "required_fields", "properties", "fields")
            ):
                return fields(contract[key])
        props = named(contract.get("properties", contract.get("fields", [])))
        for key in ("required", "required_fields", "required_keys", "required_output_fields"):
            if isinstance(contract.get(key), (list, dict, str)):
                required = named(contract[key])
                types = named(contract.get("types", contract.get("field_types", {})))
                for name, hint in required.items():
                    props.setdefault(name, types.get(name, contract.get(name, hint)))
                return props, list(required)
        if "properties" in contract:
            # JSON Schema properties are optional unless explicitly required.
            return props, []
        if "fields" not in contract:
            if contract.get("type") == "object" or "$schema" in contract:
                return {}, []
            meta = {"description", "instructions", "optional", "optional_fields", "notes",
                    "additionalProperties", "format", "filename", "output_path", "example"}
            props = {k: v for k, v in contract.items() if k not in meta}
    elif isinstance(contract, list):
        props = named(contract)
    else:
        return {}, []
    return props, [key for key, spec in props.items() if not (
        isinstance(spec, dict) and (spec.get("required") is False or spec.get("optional") is True)
    )]


def contract_fields(contract):
    return fields(contract)[1]


TYPES = {"string": str, "array": list, "object": dict, "integer": int,
         "number": (int, float), "boolean": bool, "null": type(None)}
ALIASES = {"str": "string", "list": "array", "dict": "object", "int": "integer",
           "float": "number", "bool": "boolean"}
BLANK = re.compile(r"(?i)[<\[{]?\s*(?:todo|tbd|placeholder|fill[_ ]?me|待填[写充]?|占位符?|\.\.\.|…)\s*[>\]}]?")


def check_value(value, spec, path, required, errors):
    desc = spec if isinstance(spec, dict) else {}
    if isinstance(spec, list):
        # A bare list of possible labels can be an enum, not an array requirement.
        kind = "array" if all(isinstance(i, dict) for i in spec) else None
    else:
        kind = desc.get("type", spec)
    names = [s.strip().lower() for s in (kind if isinstance(kind, list) else [kind])
             if isinstance(s, str)]
    names = ["array" if re.fullmatch(r"(?:list|array)\[.+\]|\w+\[\]", s)
             else ALIASES.get(s, s) for s in names]
    if value is None and ("null" in names or desc.get("nullable") is True):
        return
    blank_list = isinstance(value, list) and value and all(
        isinstance(item, str) and BLANK.fullmatch(item.strip()) for item in value)
    blank_string = isinstance(value, str) and (not value.strip() or BLANK.fullmatch(value.strip()))
    if required and (value is None or blank_list or blank_string):
        errors.append(f"placeholder {path}")
        return
    if names and all(n in TYPES for n in names):
        # JSON booleans are distinct from numbers, even in Python.
        actual = "integer" if type(value) is float and value.is_integer() else None
        if not any(n == actual or (isinstance(value, TYPES[n]) and
                   (type(value) is not bool or n == "boolean")) for n in names):
            errors.append(f"type {path} expected {'|'.join(names)}, got {type(value).__name__}")
            return
    if isinstance(value, dict) and (isinstance(desc.get("required"), list) or
                                    any(k in desc for k in ("properties", "required_fields", "fields"))):
        check_object(value, desc, path, errors)
    if isinstance(value, list) and "items" in desc:
        for i, item in enumerate(value):
            check_value(item, desc["items"], f"{path}[{i}]", False, errors)


def check_object(obj, schema, path, errors):
    props, required = fields(schema)
    for key in required:
        if key not in obj:
            errors.append(f"missing {path}.{key}")
    for key, spec in props.items():
        if key in obj:
            check_value(obj[key], spec, f"{path}.{key}", key in required, errors)


LOGS = {"steps", "trace", "research_trace", "execution_log", "tool_calls", "execution_steps",
        "tool_log", "steps_taken", "execution_trace", "log", "logs", "检索日志", "步骤"}


def walk(node, path="$"):
    """Ignore nested tool returns. A search hit is not itself a cited observation."""
    yield path, node
    if isinstance(node, list):
        for i, item in enumerate(node):
            yield from walk(item, f"{path}[{i}]")
    elif isinstance(node, dict):
        for key, item in node.items():
            if key.lower() not in LOGS and key not in QUOTES.split():
                yield from walk(item, f"{path}.{key}")


def pick(row, keys):
    return next((row[k] for k in keys.split() if row.get(k) is not None), None)


def norm(value):
    return " ".join(value.split())


QUOTES = "quote exact_quote verbatim verbatim_quote short_quote direct_quote excerpt snippet original_quote source_quote quoted_text 原文 短引"
FILES = "file path source_file filename file_path source_path document source filename_or_path source_id 文献 文件"
QREF = "subq qid qids subquestion_id subquestion_ids sub_question_id question_id question_ids 子问题"
EREF = "evidence_ids evidence_id evidence_refs evidence_links evidence citations 证据"


def sources(index):
    files = {f["path"]: f for f in index.get("files", [])}
    texts = {}
    for key, file in files.items():
        original = files.get(file.get("duplicate_of"), file)
        texts[key] = {str(page["page"]): page["text"] for page in original.get("pages", [])}
    return texts


def check_quote(row, path, texts, warnings):
    quote = pick(row, QUOTES)
    if not isinstance(quote, str) or not norm(quote):
        return
    where = {}
    for key in ("source", "locator", "location"):
        if isinstance(row.get(key), dict):
            where.update(row[key])
    where.update(row)
    key = str(pick(where, FILES) or "").replace("\\", "/").removeprefix("/input/").removeprefix("./")
    if key not in texts:
        options = [k for k in texts if k.endswith("/" + key)]
        if len(options) == 1:
            key = options[0]
        else:
            warnings.append(f"source_unresolved {path} {key!r}")
            if texts and not any(norm(quote) in norm(t) for doc in texts.values() for t in doc.values()):
                warnings.append(f"quote_not_found {path} 全部索引页均未命中")
            return
    pages = texts[key]
    if not any(t.strip() for t in pages.values()):
        warnings.append(f"quote_unverified {path} {key} 无可核页文")
        return
    hits = {p for p, text in pages.items() if norm(quote) in norm(text)}
    if not hits:
        warnings.append(f"quote_not_found {path} {key} 全文未命中，核原文或解析质量")
        return
    page = pick(where, "page page_number page_no p 页")
    line = pick(where, "line line_start start_line 行")
    if page is None:
        warnings.append(f"locator_missing {path} page")
    elif str(page).isdigit():
        if str(page) not in hits:
            warnings.append(f"locator_mismatch {path} {key} p{page}，命中页 {sorted(hits)}")
        elif str(line).isdigit():
            rows = pages[str(page)].split("\n")
            start = int(line) - 1
            end = pick(where, "line_end end_line")
            stop = int(end) if str(end).isdigit() else start + max(1, len(quote.splitlines()))
            if start < 0 or norm(quote) not in norm(" ".join(rows[start:stop])):
                warnings.append(f"locator_mismatch {path} {key} p{page} L{line}，请核行段")
        elif not line and not pick(where, "paragraph para paragraph_id 段"):
            warnings.append(f"locator_missing {path} line/paragraph")


OVER = re.compile(
    r"全球(?:范围内?)?(?:首次|第一|首创|唯一|首个|查全|完备|新颖|穷尽|无先例|最早|(?:相关)?文献.{0,5}(?:查全|全覆盖))|"
    r"(?:穷尽|覆盖|查全|检索了?)(?:全球|全部|所有|全世界)(?:相关)?(?:研究|论文|文献|来源|资料)|"
    r"(?:已|我们|本项目|本次)(?:经|成功|全部)?(?:完成|实施|开展|做完).{0,12}(?:实验|试验)|"
    r"(?:实验|试验)已(?:经|全部)?(?:完成|验证|成功)|"
    r"\b(?:global(?:ly)? (?:complete\w*|novel\w*|exhaustive\w*|first|unique)|"
    r"world['’]s first|world[- ]first|first in the world|first[- ]ever|"
    r"(?:exhaustive|complete) (?:global )?(?:coverage|search)|"
    r"(?:completed|conducted|performed|ran) (?:\w+ ){0,3}experiments?|"
    r"experiments? (?:\w+ ){0,3}(?:completed|conducted|performed))\b", re.I)
NEG = re.compile(r"未(?!来)|不|无法|没有|难以|避免|并非|禁止|勿|尚无|无从|拒绝|拟|计划|"
                 r"\b(?:no|not|never|neither|nor|cannot|without|future|plan|avoid)\b", re.I)


def overclaim(text):
    for clause in re.split(r"[\n，。！？；,;!?]|\.\s|但|\bbut\b", text):
        for match in OVER.finditer(clause):
            if not NEG.search(clause[max(0, match.start() - 55):match.end() + 8]):
                return True
    return False


def ids(value):
    return {str(x) for x in (value if isinstance(value, list) else [value]) if x}


def review(result, index, steps, warnings):
    texts = sources(index)
    hashes = {f["path"]: f.get("sha256") for f in index.get("files", [])}
    questions, evidence, claims, conflicts = {}, {}, [], []
    for path, obj in walk(result):
        if isinstance(obj, str) and overclaim(obj):
            warnings.append(f"overclaim {path} 请核查全球性或实验完成声明")
        if not isinstance(obj, dict):
            continue
        if re.search(r"(?:sub_?questions?|question_tree|decomposition|子问题)(?:\[|\.)", path, re.I):
            declared = ids(pick(obj, "id " + QREF))
            if declared & questions.keys():
                warnings.append(f"subquestion_mapping {path} 子问题 ID 重复")
            for qid in declared:
                questions[qid] = ids(obj.get("depends_on"))
        if pick(obj, QUOTES):
            check_quote(obj, path, texts, warnings)
            eid = str(pick(obj, "id eid evidence_id") or path)
            if eid in evidence:
                warnings.append(f"evidence_mapping {path} 证据 ID 重复 {eid}")
            evidence[eid] = (path, obj)
        elif re.search(r"\.(?:evidence|evidence_matrix|证据)\[\d+\]$", path, re.I):
            warnings.append(f"evidence_mapping {path} 请核对逐字引文")
        if re.search(r"\.(?:claims?|conclusions?|结论)(?:\[\d+\])?$", path, re.I):
            claims.append((path, obj))
        for key, value in obj.items():
            if re.search(r"conflict|disagree|contradict|冲突|矛盾", key, re.I) and value:
                conflicts.extend(value if isinstance(value, list) else [value])
    if not questions:
        warnings.append("subquestion_mapping 未识别子问题 ID")
    for qid, deps in questions.items():
        if deps - questions.keys():
            warnings.append(f"subquestion_mapping {qid} 前置项未知 {sorted(deps - questions.keys())}")
    try:
        TopologicalSorter(questions).prepare()
    except CycleError as exc:
        warnings.append(f"subquestion_mapping 循环依赖 {exc.args[1]}")
    if not evidence:
        warnings.append("evidence_mapping 未识别可复核的逐字引文")
    if not claims:
        warnings.append("evidence_mapping 请人工核查结论与子问题、证据的对应关系")
    for path, row in [*evidence.values(), *claims]:
        refs = ids(pick(row, QREF))
        if not refs or refs - questions.keys():
            warnings.append(f"subquestion_mapping {path} 缺失或未知 {sorted(refs - questions.keys())}")
        unknown = ids(pick(row, "step_id step_ids trace_id trace_ids")) - steps
        if unknown:
            warnings.append(f"step_mapping {path} 日志中未找到 {sorted(unknown)}")
    claimed = {}
    for path, row in claims:
        refs = ids(pick(row, EREF))
        if not refs or refs - evidence.keys():
            warnings.append(f"evidence_mapping {path} 缺失或未知 {sorted(refs - evidence.keys())}")
        cid = str(pick(row, "id cid conclusion_id claim_id") or path)
        if cid in claimed:
            warnings.append(f"evidence_mapping {path} 结论 ID 重复 {cid}")
        claimed[cid] = refs
    for eid, (path, row) in evidence.items():
        for cid in ids(pick(row, "conclusion_id conclusion_ids claim_id claim_ids")):
            if eid not in claimed.get(cid, set()):
                warnings.append(f"evidence_mapping {path} 请核查 {eid} 与 {cid} 的双向引用")
    if not conflicts:
        warnings.append("conflict_missing 请列出双方证据和差异，或说明未发现冲突的检索依据")
    for item in conflicts:
        if isinstance(item, dict):
            refs = ids(pick(item, EREF))
            docs = {str(pick(evidence[e][1], FILES)) for e in refs & evidence.keys()}
            digests = [hashes[d] for d in docs if hashes.get(d)]
            if len(refs & evidence.keys()) < 2 or refs - evidence.keys():
                warnings.append("conflict_missing 请复核冲突双方的证据 ID")
            if len(set(digests)) < len(digests):
                warnings.append("conflict_duplicate 冲突引文含同内容副本，请核查独立性")
        elif isinstance(item, str) and item.strip("。 .") in {"尚存争议", "存在争议", "有冲突", "有待研究"}:
            warnings.append("conflict_missing 请给出冲突双方的证据和适用范围")
    for field in ("status", "evidence", "uncertainties", "changes"):
        if field not in result:
            warnings.append(f"review {field} 请核对契约中的对应字段")


def invalid_number(token):
    raise ValueError(f"非法 JSON 数值 {token}")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)


def trace_ids(trace, warnings):
    steps = set()
    if not trace.is_file() or not trace.stat().st_size:
        warnings.append(f"missing_artifact {trace.name}")
        return steps
    with trace.open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            try:
                steps.add(str(json.loads(line)["step_id"]))
            except (ValueError, KeyError, TypeError):
                warnings.append(f"trace_invalid {trace.name} L{number}")
    return steps


def diagnose(out, case, work):
    errors, warnings = [], []
    try:
        result = read(out / "result.json")
    except (OSError, ValueError, RecursionError) as exc:
        return [f"invalid_json result.json {exc}"], warnings
    if not isinstance(result, dict):
        return ["type result.json expected object with case_id"], warnings
    if "case_id" not in result:
        errors.append("missing $.case_id")
    else:
        check_value(result["case_id"], {}, "$.case_id", True, errors)
    try:
        data = read(case)
        check_object(result, data.get("output_contract"), "$", errors)
        if "case_id" in data and result.get("case_id") is not None:
            if type(data["case_id"]) is not type(result["case_id"]):
                errors.append(f"type $.case_id expected {type(data['case_id']).__name__}")
            elif result["case_id"] != data["case_id"]:
                warnings.append("case_id_mismatch 请与原 case.json 逐字核对")
    except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        warnings.append(f"case_unavailable {exc}")
    try:
        index = read(work / "research_index.json")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"index_unavailable {exc}")
        index = {}
    try:
        steps = trace_ids(work / "research_trace.jsonl", warnings)
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"trace_unavailable {exc}")
        steps = set()
    try:
        case_file = next((f for f in index.get("files", []) if f.get("role") == "case"), {})
        if case_file.get("sha256") and case.is_file():
            if hashlib.sha256(case.read_bytes()).hexdigest() != case_file["sha256"]:
                warnings.append("stale_index case.json 与索引哈希不同，请重核来源与步骤")
        review(result, index, steps, warnings)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
        warnings.append(f"review_incomplete {exc}")
    try:
        report = out / "deep_research_report.md"
        if not report.is_file() or not report.stat().st_size:
            warnings.append(f"missing_artifact {report.name}")
        else:
            with report.open(encoding="utf-8-sig") as handle:
                for number, line in enumerate(handle, 1):
                    if overclaim(line):
                        warnings.append(f"overclaim {report.name} L{number} 请核查全球性或实验完成声明")
    except (OSError, ValueError) as exc:
        warnings.append(f"report_unavailable {exc}")
    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "case", "work"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    errors, warnings = diagnose(args.out, args.case, args.work)
    report = {"ok": not errors, "errors": list(dict.fromkeys(errors)),
              "warnings": list(dict.fromkeys(warnings))}
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    try:
        work = args.work.resolve()
        if (work.is_relative_to(args.out.resolve()) or work.is_relative_to(Path("/input").resolve())
                or work.name.lower() in {"input", "output"} or work == args.case.resolve().parent):
            raise OSError("work 必须独立于 input 和 output")
        work.mkdir(parents=True, exist_ok=True)
        # Replace this directory entry only. Never follow links to output files.
        tmp = tempfile.NamedTemporaryFile(dir=work, mode="w", encoding="utf-8", delete=False)
        try:
            with tmp:
                tmp.write(payload)
            os.replace(tmp.name, work / "delivery_check.json")
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except OSError as exc:
        print(f"check_write_failed {exc}", file=sys.stderr)
    print(payload, end="")
    return int(bool(errors))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
