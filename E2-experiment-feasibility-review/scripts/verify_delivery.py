"""Check the case's own result contract. Never generate or edit deliverables."""
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import sys

from scan_feasibility_inputs import contract_spec, load_json, _IDS, _VERSIONS


_PLACEHOLDER = re.compile(
    r"(?i)(?:[-—.…?？_]+|todo|tbd|tba|placeholder|fill[_ ]?me|xxx+|null|undefined|"
    r"待填(?:写|充)?|待补(?:充|全)?|待完善|占位(?:符)?|此处填写.*|<[^<>]+>|\{\{[^{}]+\}\})[：:。!！]*"
)


def empty(value):
    if isinstance(value, str):
        return not value.strip() or bool(_PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, (dict, list)):
        items = value.values() if isinstance(value, dict) else value
        return bool(value) and all(isinstance(v, str) and empty(v) for v in items)
    return value is None  # Zero and false are meaningful results.


TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, Decimal), "boolean": (bool,), "null": (type(None),)}


def check_type(value, spec, path, errors, required=False):
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        spec = {}
    kind = spec.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    if required and empty(value) and not (value is None and "null" in kinds):
        errors.append(f"{path} 为空或占位符")
        return
    if kinds and all(isinstance(k, str) and k in TYPES for k in kinds):
        if not any(type(value) in TYPES[k] for k in kinds):
            errors.append(f"{path} 类型不符，要求 {kind}")
            return
    if isinstance(value, dict):
        props = spec.get("properties", {})
        keys = spec.get("required", [])
        keys = [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []
        for key in keys:
            if key not in value:
                errors.append(f"缺少必填字段 {path}.{key}")
        for key in value:
            if isinstance(props, dict) and (key in props or key in keys):
                check_type(value[key], props.get(key), f"{path}.{key}", errors, key in keys)
    if isinstance(value, list):
        if not value and spec.get("minItems"):
            errors.append(f"{path} 缺必填项")
        for i, item in enumerate(value):
            check_type(item, spec.get("items"), f"{path}[{i}]", errors)


def check_contract(result, case, errors):
    cid = result.get("case_id")
    if type(cid) not in (str, int) or empty(cid) or cid != case.get("case_id", cid):
        errors.append("缺少与原案相符的 case_id")
    required, specs = contract_spec(case)
    check_type(result, dict(required=required, properties=specs), "result", errors)
    return required


def first(row, keys):
    return next((row[k] for k in keys if k in row), None)


def diagnostics(result, work, out, warnings):
    try:
        manifest = load_json(work / "input_manifest.json")
    except (OSError, ValueError):
        manifest = {}
    try:
        md = (out / "feasibility_report.md").read_text(encoding="utf-8-sig").replace("**", "")
    except (OSError, ValueError):
        md = ""
    pairs, strings = {}, []
    quoted = False

    def inspect(node):
        nonlocal quoted
        if isinstance(node, list):
            for v in node:
                inspect(v)
        elif isinstance(node, dict):
            pid = first(node, _IDS + ("id",))
            ver = first(node, _VERSIONS)
            verdict = first(node, ("verdict", "decision", "feasibility", "结论", "判定", "status"))
            if pid is not None and ver is not None and isinstance(verdict, str):
                pairs[str(pid), str(ver)] = verdict
            fees = first(node, ("exclusive_branch_costs", "互斥分支成本"))
            if node.get("mutually_exclusive") is True:
                fees = node.get("branches", fees)
            if isinstance(fees, dict):
                fees = list(fees.values())
            if isinstance(fees, list):
                fees = [f.get("total_cost") if isinstance(f, dict) else f for f in fees]
            worst = first(node, ("worst_cost", "worst_case_cost", "最坏成本", "total_cost"))
            if isinstance(fees, list) and fees and all(type(x) in (int, Decimal) and x >= 0 for x in fees):
                if type(worst) in (int, Decimal) and worst > max(fees) and worst == sum(fees):
                    warnings.append("疑将互斥分支成本相加，请按完整路径取最大值")
            for k, v in node.items():
                if isinstance(v, str) and v.strip() and re.search("quote|excerpt|verbatim|snippet|原文|短引|引文|摘录", k, re.I):
                    quoted = True
                inspect(v)
        elif isinstance(node, str):
            strings.append(node)

    inspect(result)
    text = "\n".join(strings + [md])
    if not quoted and not re.search(r'“[^”]+”|「[^」]+」|"[^"\n]+"|^> .+', text, re.M):
        warnings.append("未见逐字短引，请回查原件")
    if not re.search(r"\d\s*[%)]?\s*[+*/×÷−=＝-]\s*[\d(]|[=＝]\s*\d", re.sub(r"#L\d+-\d+", "", text)):
        warnings.append("未见数值代入算式")
    if isinstance(manifest, dict) and manifest.get("case_id") == result.get("case_id"):
        for p in manifest.get("plans", []):
            if not p.get("structured") or p.get("version") is None:
                continue
            pid, ver = str(p.get("plan_id") or ""), str(p["version"])
            if not pid and not re.search("plan|candidate|方案|候选", p["path"] + p["locator"], re.I):
                continue
            if (pairs and pid and (pid, ver) not in pairs) or (not pairs and
                    not re.search(r"(?<![a-zA-Z0-9])" + re.escape(ver) + r"(?![a-zA-Z0-9.])", text)):
                warnings.append(f"可能遗漏候选版本 {pid} / {ver}，核对 {p['path']}")

    pick = first(result, ("recommendation", "recommended_version", "pick", "start_now", "推荐版本", "推荐"))
    choice = r"[\w.-]+(?: v\d[\w.-]*)?"
    match = re.search(r"(?mi)^(?:#+ *)?(?:推荐(?:版本|方案)?|首选|recommendation)[ ：:]+(" + choice + r") *(?:。|$)", md)
    if (match and isinstance(pick, str) and re.fullmatch(choice, pick)
            and pick != match[1] and len(pick.split()) == len(match[1].split())):
        warnings.append(f"MD 与 JSON 推荐不一致 {match[1]} / {pick}")
    labels = {"可行": "feasible", "有条件可行": "conditionally_feasible", "不可行": "infeasible",
              "无法判定": "undetermined"}
    for line in md.splitlines():
        row = [s.strip() for s in line.strip("|").split("|")]
        if len(row[0].split()) == 2:
            row = row[0].split() + row[1:]
        if len(row) >= 3 and tuple(row[:2]) in pairs:
            a, b = [labels.get(s, s) for s in (pairs[tuple(row[:2])], row[2])]
            if a != b and a in labels.values() and b in labels.values():
                warnings.append(f"MD 与 JSON 结论不一致 {row[0]} / {row[1]}")


def verify(out, case_path, work):
    errors, warnings = [], []
    required = []
    try:
        case = load_json(case_path, parse_float=Decimal)
        if not isinstance(case, dict) or "case_id" not in case:
            raise ValueError("case_id 不可用")
    except (ValueError, OSError, RecursionError, InvalidOperation) as exc:
        print(f"无法核对 case.json，{exc}", file=sys.stderr)
        case = {}
    try:
        result = load_json(out / "result.json", parse_float=Decimal)
        if not isinstance(result, dict):
            raise ValueError("顶层必须为对象")
    except (ValueError, OSError, RecursionError, InvalidOperation) as exc:
        errors.append(f"result.json 不存在、无法读取或 JSON 非法，{exc}")
    else:
        required = check_contract(result, case, errors)
        try:
            if not errors:
                diagnostics(result, work, out, warnings)
        except Exception as exc:  # A broken index must never invalidate the result.
            print(f"辅助核对未完成，{exc}", file=sys.stderr)
    return dict(status="FAIL" if errors else "PASS", required_fields=required,
                errors=errors, warnings=list(dict.fromkeys(warnings)))


def save_report(work, out, report):
    # Replace the directory entry without truncating hard links.
    if work == out or out in work.parents:
        raise ValueError("工作目录必须位于交付目录之外")
    target = work / "delivery_check.json"
    if (out / "result.json").resolve() == target:
        raise ValueError("体检路径与交付文件冲突")
    work.mkdir(parents=True, exist_ok=True)
    temporary = work / (os.urandom(8).hex() + ".tmp")
    with temporary.open("x", encoding="utf-8", errors="backslashreplace") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    # Skip argparse's help formatter imports on the documented invocation.
    if len(sys.argv) == 7 and sys.argv[1::2] == ["--out", "--case", "--work"] and all(
            not s.startswith("-") for s in sys.argv[2::2]):
        out, case, work = map(Path, sys.argv[2::2])
    else:
        import argparse
        parser = argparse.ArgumentParser(description=__doc__)
        for key in ("out", "case", "work"):
            parser.add_argument("--" + key, type=Path, required=True)
        args = parser.parse_args()
        out, case, work = args.out, args.case, args.work
    out, work = out.resolve(), work.resolve()
    report = verify(out, case, work)
    try:
        save_report(work, out, report)
    except (ValueError, OSError) as exc:
        print(f"无法保存工作区体检报告，{exc}", file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
