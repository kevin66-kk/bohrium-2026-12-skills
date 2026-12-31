"""Check the case's own result contract. Never generate or edit deliverables."""
import argparse
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
import tempfile

from scan_feasibility_inputs import contract_spec, load_json


_PLACEHOLDER = re.compile(
    r"(?i)(?:[-—.…?？_]+|todo|tbd|tba|placeholder|fill[_ ]?me|xxx+|null|undefined|"
    r"待填(?:写|充)?|待补(?:充|全)?|待完善|占位(?:符)?|此处填写.*|<[^<>]+>|\{\{[^{}]+\}\})[：:。!！]*"
)


def empty(value):
    if isinstance(value, str):
        return not value.strip() or bool(_PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, (dict, list)):
        return all(empty(v) for v in (value.values() if isinstance(value, dict) else value))
    return value is None  # Zero and false are meaningful results.


TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, Decimal), "boolean": (bool,), "null": (type(None),)}


def same_value(a, b):
    # JSON true and 1 are distinct, including inside enumerated objects.
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def check_type(value, spec, path, errors):
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    kind = spec.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    if kinds and all(isinstance(k, str) and k in TYPES for k in kinds):
        if not any(type(value) in TYPES[k] for k in kinds):
            errors.append(f"{path} 类型不符，要求 {kind}")
            return
    choices = spec.get("enum")
    if isinstance(choices, list) and not any(same_value(value, v) for v in choices):
        errors.append(f"{path} 不在契约枚举 {choices} 中")
    props = spec.get("properties")
    if isinstance(value, dict) and isinstance(props, dict):
        for key, sub in props.items():
            if key in value:
                check_type(value[key], sub, f"{path}.{key}", errors)
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            check_type(item, spec["items"], f"{path}[{i}]", errors)


def check_contract(result, case, errors, warnings):
    cid = result.get("case_id")
    if type(cid) not in (str, int) or not str(cid).strip():
        errors.append("result.case_id 缺失或无效")
    elif "case_id" in case and not same_value(cid, case["case_id"]):
        errors.append("result.case_id 与 case.json 不符")
    required, specs = contract_spec(case)
    if not specs:
        warnings.append("未识别 output_contract 字段，按原件核对交付要求")
    for key in dict.fromkeys([*required, "status", "uncertainties"]):
        if key not in result:
            errors.append(f"缺少必填字段 result.{key}")
        elif key == "uncertainties" and key not in required and result[key] == []:
            continue  # An explicit empty list may mean there are no unresolved items.
        elif empty(result[key]):
            errors.append(f"result.{key} 为空或占位符")
    for key, spec in specs.items():
        if key in result:
            check_type(result[key], spec, f"result.{key}", errors)
    if not (result.get("sources") or result.get("evidence")):
        warnings.append("请核实 evidence 或 sources 是否给出可复查的来源")
    if "changes" not in result:
        warnings.append("请核实 changes 是否记录变更及复算依据")
    return required


_FILE = re.compile(r"(?<![\w./-])[\w./-]+\.(?:pdf|md|txt|csv|tsv|json|ya?ml|xlsx)(?![a-z0-9])", re.I)
_QUOTE = re.compile(r'“([^”]+)”|「([^」]+)」|"([^"]+)"')
_QUOTE_KEYS = {"quote", "quotation", "excerpt", "short_quote", "verbatim", "snippet",
               "source_quote", "original_quote", "exact_quote", "原文", "引文", "短引", "原文短引", "摘录"}
_CLAIM = re.compile(
    r"(?:已(?:经)?(?:获(?:得)?|取得|通过|拿到).{0,15}(?:审批|批准|批件|许可|真实报价)|"
    r"(?:审批|伦理|许可|安全审查).{0,6}已(?:经)?(?:通过|获批|批准|取得|获得)|"
    r"(?:已.{0,5}实测.{0,8}未来|未来.{0,10}已.{0,4}实测)|"
    r"(?:ethics|safety|IRB).{0,12}(?:approved|approval (?:obtained|granted))|"
    r"(?:measured future|future .{0,16}(?:already )?measured))", re.I)
_NEGATION = re.compile(r"不代表|不等于|并非|未曾|不能|不得|并未|不构成|并不|并无|若|假设|\b(?:not|no|never)\b", re.I)


def compact(text):
    return "".join(text.split())


def diagnostics(result, work, warnings):
    """Best-effort hints only. Text is read from the scan, never a result-supplied path."""
    try:
        manifest = load_json(work / "input_manifest.json")
        if not isinstance(manifest, dict) or manifest.get("case_id") != result.get("case_id"):
            raise ValueError("清单 case_id 不匹配")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"无法核对扫描清单，{exc}")
        manifest = {}
    files = {f["path"]: f for f in manifest.get("files", [])}
    cache, cited, pairs = {}, set(), set()
    by_name = {}
    for name in files:
        by_name.setdefault(name.rsplit("/", 1)[-1], []).append(name)
    special = [name for name in files if not _FILE.fullmatch(name)]

    def source_text(name):
        if name not in cache:
            cache[name] = ""
            try:
                path = (work / files[name]["text"]).resolve()
                if work in path.parents:
                    cache[name] = compact(path.read_text(encoding="utf-8-sig"))
            except (KeyError, OSError, ValueError):
                pass
        return cache[name]

    def references(s):
        if not files or "." not in s:
            return set()
        s = s.replace("\\", "/").replace("/input/", "")
        refs = set()
        # Include paths containing spaces before looking for unknown filenames.
        for name in special:
            if name in s:
                refs.add(name)
                s = s.replace(name, " ")
        for match in _FILE.finditer(s):
            name = match[0].removeprefix("./")
            hits = [name] if name in files else by_name.get(name, [])
            if not hits:
                # In Chinese prose the filename may immediately follow a verb.
                name = re.sub(r"^(?:详见|见|根据|依据|参见|引自|来自|参考|查阅)", "", name)
                hits = [name] if name in files else by_name.get(name, [])
            if len(hits) == 1:
                refs.add(hits[0])
            elif hits:
                warnings.append(f"引用文件重名，请给出相对路径 {name}")
            else:
                warnings.append(f"引用文件未见于输入清单 {name}")
        cited.update(refs)
        return refs

    def quote(text, refs):
        needle = compact(text.strip(' “”。「」"'))
        if needle and files and not any(needle in source_text(f) for f in (refs or files)):
            where = "、".join(sorted(refs)) if refs else "已提取原文"
            warnings.append(f"短引未在 {where} 中匹配，请回查原件 “{text[:80]}”")

    def inspect(node, context=(), key=""):
        if isinstance(node, dict):
            pid = next((node[k] for k in ("plan_id", "candidate_id", "id", "方案编号") if k in node), None)
            ver = next((node[k] for k in ("version", "version_id", "plan_version", "candidate_version_id",
                                          "revision", "版本") if k in node), None)
            if pid is not None and ver is not None:
                pairs.add((str(pid), str(ver)))
            local = set()
            if any(k.lower() in _QUOTE_KEYS for k in node):
                for k, value in node.items():
                    if k.lower() not in _QUOTE_KEYS and isinstance(value, str):
                        local.update(references(value))
            for k, value in node.items():
                inspect(value, local or context, k.lower())
        elif isinstance(node, list):
            for value in node:
                inspect(value, context, key)
        elif isinstance(node, str):
            if key in _QUOTE_KEYS:
                quote(node, context)
                return
            refs = references(node)
            if refs or key in {"evidence", "source", "sources", "证据", "来源"}:
                for m in _QUOTE.finditer(node):
                    quote(m[m.lastindex], refs or context)
            for clause in re.split(r"[。！？；;\n]", node):
                match = _CLAIM.search(clause)
                if match and not _NEGATION.search(clause[:match.start()]):
                    warnings.append(f"可能越界声明 “{match[0]}”，请区分情景、真实审批与未来实测")

    inspect(result)
    text = json.dumps(result, ensure_ascii=False, default=str)
    paired_ids = {p for p, _ in pairs}

    def mentioned(token):
        return re.search(r"(?<![a-zA-Z0-9])" + re.escape(str(token)) + r"(?![a-zA-Z0-9])", text)

    for rec in manifest.get("plans", []):
        pid, version = rec.get("plan_id"), rec.get("version")
        ids = [x for x in (pid, version, rec.get("label")) if x is not None and str(x).strip()]
        missing_pair = (str(pid) in paired_ids and version is not None and
                        (str(pid), str(version)) not in pairs)
        if missing_pair or any(not mentioned(x) for x in ids):
            warnings.append(f"可能遗漏候选版本 {' / '.join(map(str, ids))}，核对 {rec['path']}")
    for rec in manifest.get("contracts", []):
        path = rec["path"]
        if path not in cited and path not in {"task.md", "case.json"}:
            warnings.append(f"未提及资源或约束文件 {path}，请核对相关性")


def verify(out, case_path, work):
    errors, warnings = [], []
    required = []
    try:
        case = load_json(case_path, parse_float=Decimal)
        if not isinstance(case, dict) or "case_id" not in case:
            raise ValueError("case_id 不可用")
    except (ValueError, OSError, RecursionError, InvalidOperation) as exc:
        warnings.append(f"无法核对 case.json，{exc}")
        case = {}
    try:
        result = load_json(out / "result.json", parse_float=Decimal)
        if not isinstance(result, dict):
            raise ValueError("顶层必须为对象")
    except (ValueError, OSError, RecursionError, InvalidOperation) as exc:
        errors.append(f"result.json 不存在、无法读取或 JSON 非法，{exc}")
    else:
        required = check_contract(result, case, errors, warnings)
        try:
            diagnostics(result, work, warnings)
        except Exception as exc:  # A broken index must never invalidate the result.
            warnings.append(f"辅助核对未完成，请回查原件，{exc}")
    return dict(status="FAIL" if errors else "PASS", required_fields=required,
                errors=errors, warnings=list(dict.fromkeys(warnings)))


def save_report(work, out, report):
    # Replace only the work report, never follow a stale symlink or truncate a hard link.
    if work == out or out in work.parents:
        raise ValueError("工作目录必须位于交付目录之外")
    target = work / "delivery_check.json"
    if (out / "result.json").resolve() == target:
        raise ValueError("体检路径与交付文件冲突")
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", errors="backslashreplace",
                                     dir=work, delete=False) as f:
        temporary = Path(f.name)
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")
    try:
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "case", "work"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    report = verify(out, args.case, work)
    try:
        save_report(work, out, report)
    except (ValueError, OSError) as exc:
        report["warnings"].append(f"无法保存工作区体检报告，{exc}")
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
