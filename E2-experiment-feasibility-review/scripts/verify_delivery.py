"""Check the case's own result contract. Never generate or edit deliverables."""
import argparse
import csv
from decimal import Context, Decimal, Inexact, InvalidOperation, Overflow, localcontext
import io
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


def nullable(spec):
    kind, choices = spec.get("type"), spec.get("enum")
    return (kind == "null" or (isinstance(kind, list) and "null" in kind) or spec.get("nullable") is True
            or (not kind and isinstance(choices, list) and None in choices))


def empty(value, spec=None):
    spec = {"type": spec} if isinstance(spec, str) else spec if isinstance(spec, dict) else {}
    if isinstance(value, str):
        return not value.strip() or bool(_PLACEHOLDER.fullmatch(value.strip()))
    if isinstance(value, dict):
        props = spec.get("properties")
        props = props if isinstance(props, dict) else {}
        return all(empty(v, props.get(k)) for k, v in value.items())
    if isinstance(value, list):
        return all(empty(v, spec.get("items")) for v in value)
    return value is None and not nullable(spec)  # Zero and false are meaningful results.


TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, Decimal), "boolean": (bool,), "null": (type(None),)}


def same_value(a, b):
    # JSON true and 1 are distinct, including inside enumerated objects.
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def check_type(value, spec, path, errors, warnings, mandatory=False):
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        spec = {}
    kind = spec.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    choices = spec.get("enum")
    if value is None and nullable(spec):
        return
    if mandatory and empty(value, spec):
        # Empty collections can be meaningful (e.g. no changes or no open issues).
        if value == [] and ("array" in kinds or path == "result.uncertainties") and not spec.get("minItems"):
            if path != "result.uncertainties":
                warnings.append(f"{path} 为空数组，请核实是否符合本案要求")
        elif value == {} and "object" in kinds and not spec.get("minProperties"):
            warnings.append(f"{path} 为空对象，请核实是否符合本案要求")
        else:
            errors.append(f"{path} 为空或占位符")
    if kinds and all(isinstance(k, str) and k in TYPES for k in kinds):
        integral = "integer" in kinds and isinstance(value, Decimal) and value == value.to_integral_value()
        if not integral and not any(type(value) in TYPES[k] for k in kinds):
            errors.append(f"{path} 类型不符，要求 {kind}")
            return
    if isinstance(choices, list) and not any(same_value(value, v) for v in choices):
        warnings.append(f"{path} 不在契约枚举 {choices} 中")
    if isinstance(value, dict):
        props, required = spec.get("properties"), spec.get("required")
        props = props if isinstance(props, dict) else {}
        required = [k for k in required if isinstance(k, str)] if isinstance(required, list) else []
        for key in dict.fromkeys([*required, *props]):
            if key in value:
                check_type(value[key], props.get(key), f"{path}.{key}", errors, warnings, key in required)
            elif key in required:
                errors.append(f"缺少必填字段 {path}.{key}")
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            check_type(item, spec["items"], f"{path}[{i}]", errors, warnings)


def check_contract(result, case, errors, warnings):
    cid = result.get("case_id")
    if type(cid) not in (str, int) or empty(cid):
        errors.append("result.case_id 缺失或无效")
    elif "case_id" in case and not same_value(cid, case["case_id"]):
        errors.append("result.case_id 与 case.json 不符")
    required, specs = contract_spec(case)
    if not specs:
        warnings.append("未识别 output_contract 字段，按原件核对交付要求")
    for key in required:
        if key not in result:
            errors.append(f"缺少必填字段 result.{key}")
    for key, spec in specs.items():
        if key in result:
            check_type(result[key], spec, f"result.{key}", errors, warnings, key in required)
    for key in ("status", "uncertainties"):
        if key not in required and empty(result.get(key)) and not (key == "uncertainties" and result.get(key) == []):
            warnings.append(f"请核实 result.{key} 是否完整")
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
    r"(?:已(?:经)?(?:获(?:得)?|取得|通过|拿到|收到|确认).{0,15}?(?:审批|批准|批件|许可|报价)|"
    r"(?:审批|伦理|许可|安全审查|报价).{0,6}已(?:经)?(?:通过|获批|批准|取得|获得|生效|签发|确认)|"
    r"(?:已(?:经)?(?:实际|真实)?(?:开展|完成|进行|实施|执行).{0,6}(?:实验|试验|实测)|"
    r"(?:实验|试验)已(?:经)?(?:完成|开展|执行)|"
    r"已(?:经)?(?:正式|真实)?获批|(?:系|为|确认|属于|取得|收到|拿到)(?:供应商)?(?:正式|真实)(?:报价|批件|许可)|"
    r"(?:供应商|厂商)已(?:经)?(?:出具|提供|确认).{0,8}报价)|"
    r"(?:已.{0,5}实测.{0,8}未来|未来.{0,10}已.{0,4}实测)|"
    r"(?:ethics|safety|IRB).{0,12}(?:approved|approval (?:obtained|granted))|"
    r"(?:obtained|received|confirmed).{0,20}(?:quote|quotation|approval|permit)|"
    r"(?:quote|quotation|approval|permit).{0,16}(?:obtained|granted|received|issued)|"
    r"(?:experiment|trial).{0,16}(?:completed|performed|conducted)|"
    r"(?:completed|performed|conducted).{0,16}(?:experiment|trial)|"
    r"(?:measured future|future .{0,16}(?:already )?measured))", re.I)
_NEGATION = re.compile(r"不代表|不等于|并非|未(?!来)|不能|不得|不构成|不意味|不表示|不宣称|并不|并无|不是|若|假设|"
                       r"\b(?:not|no|never|if|without)\b", re.I)


def compact(text):
    return "".join(text.split())


def fragment(text, locator, name=""):
    """Restrict a quote to a recognized locator. Leave unknown notations to manual review."""
    loc = locator.strip().lstrip("#")
    if loc.startswith("/"):
        try:
            node = json.loads(text, parse_float=str)
            for part in loc[1:].split("/"):
                key = part.replace("~1", "/").replace("~0", "~")
                node = node[int(key)] if isinstance(node, list) and key.isdigit() else node[key]
            return node if isinstance(node, str) else json.dumps(node, ensure_ascii=False)
        except (ValueError, KeyError, IndexError, TypeError):
            return ""
    page = re.fullmatch(r"p\.?(\d+)(?:[: ](L[\dL-]+))?", loc, re.I)
    if page:
        part = text.partition(f"[p.{int(page[1])}]\n")[2]
        text, loc = part.partition("\n[p.")[0], page[2] or ""
    lines = re.fullmatch(r"L(\d+)(?:-L?(\d+))?(?::C(\d+))?", loc, re.I)
    if lines:
        first, last = int(lines[1]), int(lines[2] or lines[1])
        if not 0 < first <= last:
            return ""
        block = "\n".join(text.splitlines()[first-1:last])
        if not lines[3]:
            return block
        # The scanner counts physical lines, including quoted newlines in CSV/TSV.
        limit = csv.field_size_limit()
        try:
            csv.field_size_limit(max(limit, len(block)))
            column = int(lines[3]) - 1
            delimiter = "\t" if name.lower().endswith(".tsv") else ","
            rows = csv.reader(io.StringIO(block, newline=""), delimiter=delimiter, strict=True)
            return "\n".join(row[column] for row in rows if 0 <= column < len(row))
        except csv.Error:
            return ""
        finally:
            csv.field_size_limit(limit)
    cell = re.fullmatch(r"(.+)!([A-Z]+\d+)", loc)
    if cell:
        sheet = text.partition(f"[sheet: {cell[1]}]\n")[2].partition("\n[sheet: ")[0]
        for row in sheet.splitlines():
            for field in row.split("\t"):
                if field.startswith(cell[2] + "="):
                    return field
        return ""
    return text


def citations(result, work, manifest, warnings):
    """Best-effort hints only. Text is read from the scan, never a result-supplied path."""
    files = {f["path"]: f for f in manifest.get("files", [])}
    cache, cited = {}, set()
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
                    cache[name] = path.read_text(encoding="utf-8-sig")
            except (KeyError, OSError, ValueError):
                pass
        return cache[name]

    def references(s, location=""):
        if not files or "." not in s:
            return set()
        s = s.replace("\\", "/").replace("/input/", "")
        refs = set()

        def record(name, suffix):
            anchor = re.match(r"#([^\s,，。；;“”\"'()]+)", suffix)
            refs.add((name, anchor[1] if anchor else location))
            cited.add(name)

        # Include paths containing spaces before looking for unknown filenames.
        for name in special:
            if name in s:
                record(name, s.partition(name)[2])
                s = s.replace(name, " ")
        for match in _FILE.finditer(s):
            name = match[0].removeprefix("./")
            hits = [name] if name in files else by_name.get(name, [])
            if not hits:
                # In Chinese prose the filename may immediately follow a verb.
                name = re.sub(r"^(?:详见|见|根据|依据|参见|引自|来自|参考|查阅)", "", name)
                hits = [name] if name in files else by_name.get(name, [])
            if len(hits) == 1:
                record(hits[0], s[match.end():])
            elif hits:
                warnings.append(f"引用文件重名，请给出相对路径 {name}")
            else:
                warnings.append(f"引用文件未见于输入清单 {name}")
        return refs

    def quote(text, refs):
        needle = compact(text.strip(' “”。「」"'))
        search = refs or ((name, "") for name in files)
        if needle and files and not any(needle in compact(fragment(source_text(f), loc, f)) for f, loc in search):
            where = "、".join(name + ("#" + loc if loc else "") for name, loc in sorted(refs)) or "已提取原文"
            warnings.append(f"短引未在 {where} 中匹配，请回查原件 “{text[:80]}”")

    def inspect(node, context=(), key=""):
        if isinstance(node, dict):
            local = set()
            if any(k.lower() in _QUOTE_KEYS for k in node):
                loc = next((node[k] for k in ("locator", "location", "定位") if isinstance(node.get(k), str)), "")
                for k, value in node.items():
                    if k.lower() not in _QUOTE_KEYS and isinstance(value, str):
                        local.update(references(value, loc))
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
            for clause in re.split(r"[。！？；;\n]|[.?!]\s+|但|然而|不过", node):
                for match in _CLAIM.finditer(clause):
                    if not _NEGATION.search(clause[:match.end()]):
                        warnings.append(f"可能越界声明 “{match[0]}”，请区分情景、真实实验、正式报价与审批")

    inspect(result)
    for rec in manifest.get("contracts", []):
        path = rec["path"]
        if path not in cited and path not in {"task.md", "case.json"}:
            warnings.append(f"未提及资源或约束文件 {path}，请核对相关性")


def field(row, *keys):
    return next((row[k] for k in keys if k in row), None)


def label(value):
    return str(value).strip() if type(value) in (str, int, Decimal) else ""


def number(value):
    """No floats, inferred units, expressions or approximations."""
    raw_number = label(value)
    if not raw_number:
        return None
    try:
        d = Decimal(raw_number)
        if d.is_finite() and abs(d.adjusted()) <= 1000 and len(d.as_tuple().digits) <= 3000:
            return d
    except InvalidOperation:
        pass
    return None


def arithmetic(row, path, green, warnings):
    """Check local equalities only. Never add costs or times across plans or branches."""
    def amount(*keys):
        return number(field(row, *keys))

    def compare(name, reported, actual):
        if reported is not None and reported != actual:
            warnings.append(f"{path} {name}算术不一致，填报 {reported}，复算 {actual}")

    def bound(name, used, limit, slack, relation="<="):
        if relation not in {"<=", "<", "≤", ">=", ">", "≥"}:
            return
        expected = None
        if used is not None and limit is not None:
            expected = used - limit if relation in {">=", ">", "≥"} else limit - used
            compare(name + "余量", slack, expected)
        margin = expected if expected is not None else slack
        if green and margin is not None and (margin < 0 or (not margin and relation in {"<", ">"})):
            warnings.append(f"{path} 标为 feasible 却有硬约束违约，{name}余量 {margin}")

    cost = amount("total_cost", "cost_total", "cost", "总成本", "费用元", "总费用", "总价")
    duration = amount("duration", "makespan", "total_time", "total_duration", "工期", "完成小时")
    bound("预算", cost, amount("budget_limit", "budget_cap", "budget", "预算上限", "预算", "预算元"),
          amount("budget_slack", "budget_remaining", "预算余量", "预算结余"))
    bound("工期", duration, amount("deadline", "time_limit", "工期上限", "截止时间", "截止小时"),
          amount("time_slack", "deadline_slack", "工期余量", "时间余量"))
    start, finish = amount("start", "开始"), amount("finish", "完成")
    if start is not None and duration is not None:
        compare("工期起止", finish, start + duration)
    bound("预约窗", finish, amount("end", "window_end", "关窗"), amount("window_slack", "窗口余量"))
    bound(label(field(row, "name", "constraint", "名称")) or "约束",
          amount("used", "need", "占用", "用量"), amount("limit", "available", "上限", "可用量"),
          amount("slack", "remaining", "余量"), label(field(row, "relation", "op", "关系")) or "<=")
    items = field(row, "cost_items", "cost_breakdown", "cost_components", "费用明细", "费用分项")
    if isinstance(items, (list, dict)) and items and cost is not None:
        parts = [number(field(v, "subtotal", "amount", "cost", "小计", "金额") if isinstance(v, dict) else v)
                 for v in (items.values() if isinstance(items, dict) else items)]
        if None not in parts:
            compare("预算分项合计", cost, sum(parts))
    timeline = field(row, "timeline", "排程")
    if isinstance(timeline, list) and timeline and duration is not None:
        finishes = [number(field(s, "finish", "完成")) if isinstance(s, dict) else None for s in timeline]
        if None not in finishes:
            compare("工期与末步完工", duration, max(finishes) - (start or 0))
    # For complete branch ledgers compare each maximum independently. Never add alternatives.
    branches = field(row, "branches", "分支")
    if isinstance(branches, (list, dict)) and branches:
        rows = branches.values() if isinstance(branches, dict) else branches
        for keys, stated, name in [(("total_cost","费用元"), cost, "最坏分支费用"),
                                   (("duration","完成小时"), duration, "最坏分支工期")]:
            parts = [number(field(part, *keys)) if isinstance(part, dict) else None for part in rows]
            if None not in parts:
                compare(name, stated, max(parts))


_PIDS = ("plan_id", "candidate_id", "方案编号", "方案id", "候选id")
_VERSIONS = ("version", "version_id", "plan_version", "candidate_version", "candidate_version_id",
             "plan_version_id", "revision", "版", "版本", "版本号")
_VERDICTS = {
    "feasible": {"feasible", "可行", "通过", "可启动"},
    "conditionally_feasible": {"conditionally_feasible", "有条件可行", "条件可行", "待核"},
    "infeasible": {"infeasible", "不可行", "不通过"},
}
_REVISIONS = {"changes", "revisions", "alternatives", "remediation", "minimum_remediation",
              "proposed_plan", "修订", "修订建议", "整改", "替代方案", "最小整改"}
_BLOCKS = {"hard_violations", "hard_constraint_violations", "violations", "hard_failures",
           "failed_constraints", "blockers", "overlaps",
           "hard_fail", "violated", "missed", "late", "over_budget", "硬约束违约", "硬冲突", "超支", "逾期"}
_GAPS = {"evidence_gaps", "evidence_gap", "missing_evidence", "pending_evidence", "missing_info", "pending_approvals",
         "pending_approval", "approval_pending", "procurement_needed", "pending", "证据缺口", "缺证", "待采购", "待审批"}
_UNREADY = {"outsourceable", "procurement_needed", "unverified_missing_info", "pending_approval",
            "待审批", "待采购", "待外协", "需采购", "待核实", "在审"}


def contradictions(row, path, warnings):
    for key, value in row.items():
        if key in _REVISIONS or key in _QUOTE_KEYS:
            continue
        state = label(value).lower()
        flags = {label(v).lower() for v in value} if isinstance(value, list) else {state}
        active = bool(value) and state not in {"none", "false", "0", "无", "否", "不涉及", "无缺口"}
        if (flags & {"unavailable", "不具备"} or (key in _BLOCKS and active) or
                (key in {"status","state","状态"} and state in {"violated","hard_fail","违约","硬失败"}) or
                (key in {"ok", "enough", "domain_ok", "hard_constraints_met", "within_budget",
                         "within_deadline", "合规", "满足"} and value is False)):
            warnings.append(f"{path} 标为 feasible 却有硬约束违约，请核对 {key} {state[:80]}")
        if (flags & _UNREADY or (key in _GAPS and active) or
                (key in {"verified", "evidence_complete"} and value is False) or
                (key in {"approval_status", "resource_status", "evidence_status", "审批状态", "status", "used"} and
                 state in {"unknown", "pending", "unverified", "missing", "待核", "未批"})):
            trigger = ", ".join(sorted(flags & _UNREADY)) or state[:80]
            warnings.append(f"{path} 标为 feasible 却有证据缺口或待落实事项，请核对 {key} {trigger}")


def decisions(result, manifest, warnings):
    expected, seen, owners = {}, {}, {}
    for rec in manifest.get("plans", []):
        pid, ver = label(rec.get("plan_id")), label(rec.get("version"))
        pid = pid or label(rec.get("label"))
        if pid or ver:
            expected.setdefault((pid, ver), rec)
        if pid and ver:
            owners.setdefault(ver, set()).add(pid)
    ids = {p for p, _ in expected if p}
    versions = {v for _, v in expected if v}

    def visit(node, path, pid="", ver="", green=False, revision=False, candidate=False):
        if isinstance(node, list):
            for i, part in enumerate(node):
                visit(part, f"{path}[{i}]", pid, ver, green, revision, candidate)
            return
        if not isinstance(node, dict):
            return
        row = {k.lower(): v for k, v in node.items()}
        own_pid, own_ver = label(field(row, *_PIDS)), label(field(row, *_VERSIONS))
        candidate = candidate or own_pid or own_ver or label(row.get("id"))
        pid, ver = own_pid or pid, own_ver or ver
        verdict = label(field(row, "decision", "verdict", "feasibility", "feasibility_status", "conclusion",
                              "adjudication", "判定", "评审结论", "结论", "裁决", "可行性", "status")).lower().replace(" ", "_")
        status = next((k for k, choices in _VERDICTS.items() if verdict in choices), None)
        if status:
            pid = pid or label(row.get("id"))
            if candidate and (pid or ver) and not revision:
                seen.setdefault((pid, ver), []).append(status)
            green = status == "feasible"
            path += "(" + "/".join(x for x in (pid, ver) if x) + ")" if pid or ver else ""
        green = green and row.get("hard") is not False and not revision
        if green:
            contradictions(row, path, warnings)
        arithmetic(row, path, green, warnings)
        for key, value in node.items():
            alt = revision or key.lower() in _REVISIONS
            child_pid, child_ver = pid, ver
            keyed = key in versions or key in ids
            if keyed:
                if key in versions:
                    child_ver = key
                else:
                    child_pid = key
                if isinstance(value, str):
                    value = {"decision": value}
            if isinstance(value, (dict, list)):
                wrapped = not status and key.lower() in {"assessment", "review", "decision", "评审", "裁决"}
                visit(value, f"{path}.{key}", child_pid, child_ver, green, alt, keyed or wrapped)

    with localcontext(Context(prec=10000, traps=[Inexact, InvalidOperation, Overflow])):
        visit(result, "result")
    for (pid, ver), statuses in seen.items():
        if len(statuses) > 1:
            warnings.append(f"候选版本 {pid} {ver} 重复裁决，请核对 {' / '.join(statuses)}")
    seen_ids, seen_versions = {p for p, _ in seen}, {v for _, v in seen}
    for (pid, ver), rec in expected.items():
        # A bare version can identify a row only if it does not occur under several plans.
        if not pid and ver and any(p and v == ver for p,v in expected):
            continue  # A prose mention duplicates the more specific plan/version key.
        if pid and ver:
            found = (pid, ver) in seen or (len(owners[ver]) == 1 and ("", ver) in seen)
        elif rec.get("label"):
            found = pid in seen_ids or pid in seen_versions
        else:
            found = (pid and pid in seen_ids) or (ver and ver in seen_versions)
        if not found:
            name = " / ".join(x for x in (pid, ver) if x)
            warnings.append(f"可能遗漏候选版本 {name} 的独立裁决，核对 {rec.get('path', '')}")


def diagnostics(result, work, warnings):
    try:
        manifest = load_json(work / "input_manifest.json")
        if not isinstance(manifest, dict) or manifest.get("case_id") != result.get("case_id"):
            raise ValueError("清单 case_id 不匹配")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"无法核对扫描清单，{exc}")
        manifest = {}
    for check, args in ((decisions, (result, manifest)), (citations, (result, work, manifest))):
        try:
            check(*args, warnings)
        except Exception as exc:  # Auxiliary failures must never invalidate the result.
            warnings.append(f"{check.__name__} 辅助核对未完成，请回查原件，{exc}")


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
        diagnostics(result, work, warnings)
    return dict(status="FAIL" if errors else "PASS", required_fields=required,
                errors=errors, warnings=list(dict.fromkeys(warnings)))


def save_report(work, out, report):
    # Replace only the work report, never follow a stale symlink or truncate a hard link.
    if work == out or out in work.parents or any(
            p.name.lower() == "output" and p.parent.name.lower() == "app" for p in (work, *work.parents)):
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
