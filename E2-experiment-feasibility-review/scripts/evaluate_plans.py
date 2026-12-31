"""E2. Read a versioned ledger, compute exact quantities and render a review."""
import argparse
import hashlib
import json
import sys
from decimal import Decimal, Inexact, ROUND_CEILING, localcontext
from pathlib import Path

import scan_feasibility_inputs as scanner
from scan_feasibility_inputs import contract_fields, load_json

BOUNDARY = ("本审查仅针对给定版本与组织方前瞻情景。论文支持方法依据；资源、报价、"
            "预约和审批按情景合同核算，不代表真实实验室现状、供应商实时报价、"
            "已获伦理或安全许可，也不代表未来实测响应。变更后须重新核验。")
UNKNOWN = "unverified_missing_info"
ABSENT = {"", "missing", "unverified", "unknown", "null", "none", "?", "缺失", "未写", "待核", "待确认", "未知", UNKNOWN}
LABELS = {"hypothesis": "假设与变量", "controls": "对照组", "resources": "设备与材料",
          "schedule": "时间、预算与样本", "parameters": "参数域与容差",
          "risk": "风险与异常", "ethics": "伦理与安全"}
REQUIRED = ("hypothesis", "controls", "risk", "ethics", "safety")
PASS, FAIL, PENDING = "pass", "fail", "pending"


def missing(x):
    return x is None or (isinstance(x, str) and x.strip().lower() in ABSENT)


def present(x):
    return not missing(x) and x != [] and x != {}


def dec(x, signed=False):
    if missing(x):
        return None
    d = Decimal(str(x))
    if not d.is_finite() or (d < 0 and not signed) or abs(d.adjusted()) > 1000:
        raise ValueError(f"无效数值 {x}")
    return d


def fmt(d):
    if d is None:
        return None
    s = format(d, "f")
    return "0" if not d else s.rstrip("0").rstrip(".") if "." in s else s


def verdict_of(flags):
    return False if False in flags else None if None in flags or not flags else True


def equivalent(a, b):
    try:
        return dec(a, True) == dec(b, True)
    except ArithmeticError:
        return a == b


def in_domain(p):
    x = p.get("value")
    if p.get("allowed") == []:
        return False
    if missing(x):
        return None
    flags = []
    tol = dec(p.get("tolerance"))
    if tol is None:
        flags.append(None)
    if "allowed" in p:
        values = p["allowed"]
        if not missing(values) and not isinstance(values, list):
            raise ValueError("allowed 应为数组")
        match = False if missing(values) else any(equivalent(x, v) for v in values)
        flags.append(None if missing(values) or (not match and any(map(missing, values))) else match)
    if any(k in p for k in ("min", "max", "step")):
        a, b = (dec(p.get(k), True) for k in ("min", "max"))
        try:
            v = dec(x, True)
        except ArithmeticError:
            return False
        flags += [None if a is None else v - (tol or 0) >= a,
                  None if b is None else v + (tol or 0) <= b]
        if "step" in p:
            step = dec(p["step"])
            if step == 0:
                raise ValueError("step 必须为正")
            flags.append(None if None in (step, a) else (v - a) % step == 0)
    return verdict_of(flags)


def fits(r):
    flags = []
    for left, right in (("capacity", "required"), ("max_error", "precision")):
        if left in r or right in r:
            a, b = dec(r.get(left)), dec(r.get(right))
            flags.append(None if None in (a, b) else a >= b)
    return verdict_of(flags)


def charge(c):
    q, u = dec(c.get("quantity")), dec(c.get("unit_price"))
    size, least = dec(c.get("pack_size", 1)), dec(c.get("min_packs", 0))
    fixed, out = dec(c.get("fixed", 0)), dec(c.get("outsource", 0))
    if size == 0:
        raise ValueError("pack_size 必须为正")
    if "pack_size" in c and least is not None and least != int(least):
        raise ValueError("整包计价的 min_packs 须为整数")
    billed = subtotal = None
    if None not in (q, size, least):
        if "pack_size" in c:
            whole, tail = divmod(q, size)
            q = whole + int(bool(tail))
        billed = max(q, least)
        if None not in (u, fixed, out):
            subtotal = billed * u + fixed + out
    return {"billed": fmt(billed), "subtotal": fmt(subtotal)}


def sample_need(s):
    vals = [dec(s.get(k)) for k in ("groups", "replicates", "points", "per_sample", "reserve")]
    if None in vals:
        return None
    g, r, t, v, loss = vals
    if min(g, r, t, v) <= 0 or any(n != int(n) for n in (g, r, t)):
        raise ValueError("组、重复、采样点须为正整数，单份用量须为正")
    n = g * r * t * v * (1 + loss)
    if not isinstance(s.get("integer", False), bool):
        raise ValueError("integer 应为布尔值")
    return n.to_integral_value(rounding=ROUND_CEILING) if s.get("integer") else n


def schedule(steps):
    # Iterate ready nodes; tie breaking is always the original stated order.
    todo = {}
    for node in steps:
        key = node.get("id")
        if not isinstance(key, str) or missing(key) or key in todo:
            raise ValueError("步骤 id 为空或重复")
        todo[key] = node
    order = list(todo)
    rows, paths, finish = {}, {}, {}
    while todo:
        before = len(todo)
        for k, node in list(todo.items()):
            prev = node.get("after")
            if not missing(prev) and not isinstance(prev, list):
                raise ValueError(f"{k}.after 应为数组")
            if not missing(prev) and not all(a in finish for a in prev):
                continue
            start = dec(node.get("start", 0))
            duration = dec(node.get("duration"))
            end = dec(node.get("end"))
            chain = []
            if missing(prev) or start is None or any(finish[a] is None for a in prev):
                start = None
            elif prev:
                parent = max(prev, key=finish.get)
                if finish[parent] >= start:
                    start, chain = finish[parent], paths[parent]
            stop = None if None in (start, duration) else start + duration
            paths[k], finish[k] = chain + [k], stop
            bad = None if stop is None or ("end" in node and end is None) else (
                end is not None and stop > end)
            rows[k] = dict(id=k, start=fmt(start), finish=fmt(stop), missed=bad)
            del todo[k]
        if len(todo) == before:
            raise ValueError("依赖成环或缺少节点 " + ",".join(todo))
    clash = []
    for i, a in enumerate(steps):
        if missing(a.get("lane")):
            continue
        for b in steps[i+1:]:
            x, y = rows[a["id"]], rows[b["id"]]
            if a["lane"] == b.get("lane") and None not in (x["finish"], y["finish"]):
                if max(dec(x["start"]), dec(y["start"])) < min(dec(x["finish"]), dec(y["finish"])):
                    clash.append([a["id"], b["id"]])
    last = max(order, key=finish.get) if order and None not in finish.values() else None
    return [rows[k] for k in order], finish.get(last), paths.get(last, []), clash


def exceeds(n, cap):
    bound = dec(cap)
    return None if n is None or bound is None else n > bound


def calculate(p):
    with localcontext() as ctx:
        ctx.prec = 10000
        ctx.traps[Inexact] = True
        lines = [charge(c) for c in p["costs"]]
        amounts = [dec(c["subtotal"]) for c in lines]
        total = sum(amounts) if amounts and None not in amounts else None
        n = sample_need(p["samples"])
        rows, elapsed, path, clash = schedule(p["steps"])
        return dict(cost_lines=lines, total_cost=fmt(total), over_budget=exceeds(total, p.get("budget")),
                    sample_total=fmt(n), over_samples=exceeds(n, p.get("available_samples")),
                    timeline=rows, duration=fmt(elapsed), late=exceeds(elapsed, p.get("deadline")),
                    critical_path=path, overlaps=clash, domains=[in_domain(x) for x in p["parameters"]],
                    fits=[fits(x) for x in p["resources"]])


def show(x):
    if missing(x):
        return "?"
    if isinstance(x, (list, dict)):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    return str(x)


def check_rows(p, a):
    """A finding always refers to this plan's own row, including negative evidence."""
    rows = []
    loc = p.get("source")
    limits = p.get("limits_source")
    units = p["units"]

    def add(group, item, data, outcome, detail, action, need=()):
        source = data.get("source")
        state = data.get("status", PASS)
        gaps = [k for k in need if not present(data.get(k)) and not (k == "status" and k in data)]
        if not present(source):
            gaps.append("source")
        if outcome == FAIL or state == FAIL:
            outcome = FAIL
        elif gaps or state not in (PASS, PENDING, "not_applicable") or outcome == UNKNOWN:
            outcome = UNKNOWN
        elif state == PENDING:
            outcome = PENDING
        if gaps:
            detail += "；缺 " + ", ".join(gaps)
        row = dict(category=group, item=item, status=outcome, detail=detail,
                   source=source if present(source) else f"{show(loc)} / {item} 原文定位待补")
        if outcome not in (PASS, "not_applicable"):
            row["action"] = data["action"] if present(data.get("action")) else action
        rows.append(row)
        if outcome == FAIL and (gaps or missing(state)):
            rows.append(dict(category=group, item=item + " 证据缺口", status=UNKNOWN,
                             detail=detail, source=row["source"], action="补齐该项原文、状态和判定依据"))

    def test(flag):
        return UNKNOWN if flag is None else PASS if flag else FAIL

    add("hypothesis", "版本", p, PASS, f"{p['id']} / {p['version']}",
        "补交该候选的带版本正文和原文位置")
    actions = dict(hypothesis="研究负责人补录可证伪假设、自变量、结局、混杂与判读阈值",
                   controls="设计负责人提交同批对照、分配、重复及可比性依据",
                   risk="项目负责人签认异常触发阈值、暂停条件、降级与复测记录",
                   ethics="启动前由合规负责人核验覆盖该版本及样本范围的伦理批件或豁免依据",
                   safety="启动前由安全负责人核验该版本风险分级、防护、处置 SOP 与放行记录")
    for key in list(REQUIRED) + sorted(set(p["checks"]) - set(REQUIRED)):
        data = p["checks"].get(key) or {}
        group = "ethics" if key == "safety" else key if key in REQUIRED else data.get("category", "risk")
        if group not in LABELS:
            raise ValueError(f"检查项分类无效 {group}")
        add(group, key, data, data.get("status", UNKNOWN), show(data.get("detail")),
            actions.get(key, f"负责人核实 {key} 并补齐有效条款和验收记录"), ("status", "detail"))

    for group, field in (("resources", "resources"), ("parameters", "parameters"),
                         ("schedule", "costs"), ("schedule", "steps")):
        if not p[field]:
            add(group, field, {}, UNKNOWN, "未提供清单", f"补齐 {field} 清单、计量口径和来源")

    by_step = {s["id"]: s for s in p["steps"]}
    cost_ids = {c.get("id") for c in p["costs"] if present(c.get("id"))}
    for r, ok in zip(p["resources"], a["fits"]):
        name, state = show(r.get("name")), r.get("state")
        numbers = any(k in r for k in ("required", "capacity", "max_error", "precision"))
        status = PASS
        detail = f"{show(state)} · {show(r.get('kind'))} · {show(r.get('detail'))}"
        for left, right, label, op in (("capacity", "required", "可供 / 需求", "≥"),
                                        ("precision", "max_error", "误差 / 容许", "≤")):
            if left in r or right in r:
                x, y = dec(r.get(left)), dec(r.get(right))
                sign = "?" if None in (x, y) else "=" if x == y else ">" if x > y else "<"
                detail += f" · {label}（要求 {op}）{fmt(x) or '?'} {sign} {fmt(y) or '?'}"
        action = f"设备或物料负责人核对 {name} 的状态、型号、容量、精度、附件和有效记录"
        if state == "unavailable" or ok is False or r.get("match") is False:
            status = FAIL
            action = f"暂停使用 {name}，另立版本验证满足规格的替代资源并重算排期和费用"
        elif (state not in ("available", "outsourceable", "procurement_needed")
              or (numbers and ok is None) or r.get("match") is not True
              or r.get("kind") not in ("equipment", "material")):
            status = UNKNOWN
        else:
            if state != "available":
                status = PENDING
                action = (f"启动前核收 {name} 的{'采购到货验收单' if state == 'procurement_needed' else '外协服务确认单'}"
                          f"，锁定费用行 {show(r.get('cost_id'))} 和工期节点 {show(r.get('step_id'))}")
                if r.get("step_id") not in by_step or r.get("cost_id") not in cost_ids:
                    status = UNKNOWN
                    detail += "；未关联费用或交付节点"
            if r.get("kind") == "equipment":
                if "precision" not in r and not present(r.get("precision_na")):
                    status = UNKNOWN
                    detail += "；未给精度或不适用依据"
                node = by_step.get(r.get("booking_id", r.get("step_id")), {})
                if not node or not (node.get("booking") is False or
                                    all(present(node.get(k)) for k in ("lane", "start", "end"))):
                    status = UNKNOWN
                    detail += "；预约窗口待核"
                    action += f"，补 {name} 可用时段和独占通道或免预约条款"
        add("resources", name, r, status, detail, action, ("name", "detail"))

    for c, line in zip(p["costs"], a["cost_lines"]):
        q = show(c.get("quantity"))
        if "pack_size" in c:
            q = f"ceil({q}/{show(c['pack_size'])})"
        detail = (f"max({q}, {show(c.get('min_packs', 0))}) = {show(line['billed'])}；"
                  f"{show(line['billed'])} × {show(c.get('unit_price'))} + {show(c.get('fixed', 0))}"
                  f" + {show(c.get('outsource', 0))} = {show(line['subtotal'])} {show(units.get('cost'))}")
        add("schedule", "费用 " + show(c.get("id")), c, UNKNOWN if line["subtotal"] is None else PASS,
            detail, f"采购负责人核对 {show(c.get('id'))} 数量、最小包装、单价、附加费及有效期", ("id",))

    for s, row in zip(p["steps"], a["timeline"]):
        need = ["duration"]
        if s.get("booking") is True or ("lane" in s and s.get("booking") is not False):
            need.extend(["start", "end", "lane"])
        detail = (f"前驱 {show(s.get('after'))}，窗口 [{show(s.get('start', 0))},"
                  f"{show(s['end']) if 'end' in s else '未设'}]，{show(row['start'])} + "
                  f"{show(s.get('duration'))} = {show(row['finish'])} {show(units.get('time'))}")
        if row["missed"]:
            detail += f" > 关窗 {show(s['end'])}"
        if "lane" in s:
            detail += "，通道 " + show(s["lane"])
        if "detail" in s:
            detail += " · " + show(s["detail"])
        add("schedule", "步骤 " + s["id"], s,
            FAIL if row["missed"] else UNKNOWN if row["missed"] is None else PASS,
            detail, f"排期负责人复核 {s['id']} 的前驱、工时及完整窗口，取得书面时段后重排", need)
    for x, y in a["overlaps"]:
        add("schedule", "独占冲突", by_step[x], FAIL, f"{x} 与 {y} 同时占用 {by_step[x]['lane']}",
            f"重排 {x} 与 {y} 并复核串行后的总工期和窗口")

    sample = p["samples"]
    formula = " × ".join(show(sample.get(k)) for k in ("groups", "replicates", "points", "per_sample"))
    formula += " × (1 + " + show(sample.get("reserve")) + ")"
    if sample.get("integer"):
        formula = "ceil(" + formula + ")"
    add("schedule", "样本来源与用量", sample, UNKNOWN if a["sample_total"] is None else PASS,
        f"{formula} = {show(a['sample_total'])} · {show(sample.get('detail'))}",
        "样本管理员确认合法来源、分组与独立重复、损耗、可用量及保存时限", ("detail",))
    for label, value, cap, over, unit in (
            ("预算", "total_cost", "budget", "over_budget", "cost"),
            ("工期", "duration", "deadline", "late", "time"),
            ("样本", "sample_total", "available_samples", "over_samples", "sample")):
        bound, actual = p.get(cap), a[value]
        status = FAIL if a[over] else UNKNOWN if a[over] is None else PASS
        qualified = ""
        if actual is None:
            if unit == "cost":
                actual = fmt(sum((dec(c["subtotal"]) or Decimal(0) for c in a["cost_lines"]), Decimal(0)))
            if unit == "time":
                actual = fmt(max((dec(c["finish"]) or Decimal(0) for c in a["timeline"]), default=Decimal(0)))
            if unit != "sample":
                qualified = "已知下界 "
                if exceeds(dec(actual), bound):
                    status = FAIL
        sign = ">" if status == FAIL else "≤" if status == PASS else "对照"
        extra = "；关键路径 " + " → ".join(a["critical_path"]) if unit == "time" else ""
        detail = f"{qualified}{show(actual)} {sign} {show(bound)} {show(units.get(unit))}{extra}"
        if not qualified and actual is not None and not missing(bound):
            delta = dec(bound) - dec(actual)
            detail += ("；超限 " if delta < 0 else "；余量 ") + fmt(abs(delta))
        add("schedule", label, dict(source=limits, unit=units.get(unit)), status, detail,
            f"项目负责人核对{label}单位、上限 {show(bound)} 和全部构成，调整后重算至不超限", ("unit",))

    for par, ok in zip(p["parameters"], a["domains"]):
        name = show(par.get("name"))
        fields = ("value", "unit", "min", "max", "step", "allowed", "tolerance")
        detail = " · ".join(f"{k}={show(par[k])}" for k in fields if k in par)
        if not missing(par.get("value")):
            if "min" in par or "max" in par:
                try:
                    v, t = dec(par["value"], True), dec(par.get("tolerance"))
                    lo, hi = dec(par.get("min"), True), dec(par.get("max"), True)
                    if t is not None:
                        detail += f"；实设区间 [{fmt(v-t)}, {fmt(v+t)}]"
                    if lo is not None and v - (t or 0) < lo:
                        detail += f"；{fmt(v-(t or 0))} < {fmt(lo)}"
                    if hi is not None and v + (t or 0) > hi:
                        detail += f"；{fmt(v+(t or 0))} > {fmt(hi)}"
                    step = dec(par.get("step"))
                    if step and lo is not None:
                        detail += f"；步长余数 {fmt((v-lo) % step)}"
                except ArithmeticError:
                    detail += "；取值非数值"
            if isinstance(par.get("allowed"), list):
                membership = in_domain(dict(value=par["value"], allowed=par["allowed"], tolerance=0))
                detail += "；集合" + {None: "待核", True: "命中", False: "未命中"}[membership]
        add("parameters", name, par, test(ok), detail,
            f"方法负责人核验 {name} 的实设值、步长、容差和允许域，另版复核全区间",
            ("name", "value", "unit", "tolerance"))
    return rows


def normalize(raw):
    """Only explicit shared terms propagate. A version never inherits another's ledger."""
    if isinstance(raw, list):
        raw = {"plans": raw}
    data = raw.get("review_model", raw)
    shared = data.get("shared", {})
    if not isinstance(shared, dict) or set(shared) - {
            "budget", "deadline", "available_samples", "units", "limits_source"}:
        raise ValueError("shared 仅支持公共上限、单位和条款来源")
    candidates = next((data[k] for k in ("plans", "candidate_plans", "candidates") if k in data), [])
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("无候选数组，请从原件建立 review_model.json 的 plans")
    plans, seen = [], set()
    for parent in candidates:
        versions = parent.get("versions", [parent])
        if not isinstance(versions, list) or not versions:
            raise ValueError("versions 必须为非空数组")
        for entry in versions:
            p = {**shared, **entry}
            for key, aliases in (("id", ("id", "plan_id", "candidate_id")),
                                 ("version", ("version", "plan_version", "revision"))):
                identity = next((row[k] for row in ([entry, parent] if key == "id" else [entry])
                                 for k in aliases if k in row), None)
                if type(identity) not in (int, str) or missing(identity):
                    raise ValueError(f"缺 {key}，请按原始标识建账")
                p[key] = str(identity).strip()
            pair = p["id"], p["version"]
            if pair in seen:
                raise ValueError(f"重复方案版本 {pair}")
            seen.add(pair)
            for field in ("steps", "resources", "parameters", "costs", "samples", "units", "checks"):
                kind = dict if field in ("samples", "units", "checks") else list
                if missing(p.get(field)):
                    p[field] = kind()
                if not isinstance(p[field], kind) or (kind is list and
                                                      any(not isinstance(v, dict) for v in p[field])):
                    raise ValueError(f"{pair} 的 {field} 应为 {kind.__name__}，须按模板映射")
            ids = [c["id"] for c in p["costs"] if present(c.get("id"))]
            if len(set(ids)) != len(ids):
                raise ValueError(f"{pair} 费用 id 重复，检查重复计费")
            for k, v in list(p["checks"].items()):
                if isinstance(v, str):
                    p["checks"][k] = {"status": v}
                elif v is not None and not isinstance(v, dict):
                    raise ValueError(f"{pair} 检查项 {k} 需提供 status/detail/source")
            plans.append(p)
    return plans


def review(p, numbers):
    with localcontext() as ctx:
        ctx.prec = 10000
        ctx.traps[Inexact] = True
        rows = check_rows(p, numbers)
    blockers = [r["item"] + " · " + r["detail"] for r in rows if r["status"] == FAIL]
    conditions = [r["item"] + " · " + r["action"] for r in rows if r["status"] in (PENDING, UNKNOWN)]
    gaps = [r["item"] + " · " + r["detail"] for r in rows if r["status"] == UNKNOWN]
    verdict = "infeasible" if blockers else "conditionally_feasible" if conditions else "feasible"
    return dict(id=p["id"], version=p["version"], input=p, calculations=numbers, checks=rows,
                verdict=verdict, blockers=blockers, conditions=conditions, uncertainties=gaps)


def comparison(plans):
    return [dict(id=r["id"], version=r["version"], verdict=r["verdict"],
                 total_cost=r["calculations"]["total_cost"], budget=r["input"].get("budget"),
                 duration=r["calculations"]["duration"], deadline=r["input"].get("deadline"),
                 sample_total=r["calculations"]["sample_total"], available_samples=r["input"].get("available_samples"),
                 units=r["input"]["units"], blockers=r["blockers"], conditions=r["conditions"]) for r in plans]


def escape(x):
    return str(x).replace("|", r"\|").replace("\r", " ").replace("\n", " ")


def render(matrix):
    lines = ["# 实验方案可行性审查 · " + escape(matrix["case_id"]), "", BOUNDARY, "",
             "## 版本比较", "", "用量与上限以斜线分隔。问号表示待补，结论只覆盖该行版本。", "",
             "|方案|版本|费用 / 预算|完工 / 截止|样本 / 可用|结论|硬冲突|待解除|",
             "|---|---|---|---|---|---|---|---|"]

    def table(*cols):
        lines.append("|" + "|".join(escape(v) for v in cols) + "|")

    for row in matrix["comparison"]:
        def ratio(a, b, unit):
            return f"{show(row[a])} / {show(row[b])} {show(row['units'].get(unit))}"
        table(row["id"], row["version"], ratio("total_cost", "budget", "cost"),
              ratio("duration", "deadline", "time"), ratio("sample_total", "available_samples", "sample"),
              row["verdict"], len(row["blockers"]), len(row["conditions"]))
    for r in matrix["plans"]:
        lines.extend(["", f"## {escape(r['id'])} · {escape(r['version'])} · {r['verdict']}", "",
                      "|维度|检查项|判定|复核过程|原文 / 合同定位|处置|", "|---|---|---|---|---|---|"])
        for c in r["checks"]:
            table(LABELS[c["category"]], c["item"], c["status"], c["detail"], c["source"], c.get("action", ""))
        if r["blockers"]:
            lines += ["", "**当前版本须停止**", ""] + ["- " + escape(v) for v in r["blockers"]]
        if r["conditions"]:
            lines += ["", "**启动前逐项解除**", ""] + ["- [ ] " + escape(v) for v in r["conditions"]]
    lines.extend(["", "## 复核记录", ""])
    for text in matrix["changes"] + matrix["issues"]:
        lines.append("- " + escape(text))
    return "\n".join(lines) + "\n"


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def native(path):
    # The ledger uses exact numeric strings. Preserve JSON types in case-specific extensions.
    load_json(path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def assemble(matrix, fields):
    rows = matrix["plans"]
    gaps = list(matrix["issues"])
    evidence, conditions, risks = [], [], []
    for r in rows:
        ident = dict(id=r["id"], version=r["version"])
        evidence.append(dict(**ident, source=r["input"].get("source"),
                             findings=[dict(item=x["item"], source=x["source"]) for x in r["checks"]]))
        gaps.extend(f"{r['id']} {r['version']} / {x}" for x in r["uncertainties"])
        conditions.extend(dict(**ident, action=x) for x in r["conditions"])
        risks.extend(dict(**ident, **x) for x in r["checks"] if x["category"] == "risk")
    result = dict(case_id=matrix["case_id"], status="partial" if gaps else "complete",
                  evidence=evidence, uncertainties=gaps, changes=matrix["changes"], boundary=BOUNDARY,
                  plans=rows, comparison=matrix["comparison"], conditions=conditions, risks=risks)
    extra = matrix["deliverables"]
    if result.keys() & extra.keys():
        raise ValueError("deliverables 与自动字段重名 " + str(sorted(result.keys() & extra.keys())))
    result.update(extra)
    aliases = {"plan_reviews": "plans", "candidate_reviews": "plans", "feasibility_matrix": "plans",
               "version_comparison": "comparison", "confirmation_items": "conditions",
               "change_log": "changes", "sources": "evidence"}
    for field in fields:
        if field not in result:
            result[field] = result.get(aliases.get(field))
    unresolved = [k for k in fields if result[k] is None or result[k] == ""]
    if unresolved:
        result["status"] = "partial"
        gaps.append("待按原契约补齐 " + ", ".join(unresolved))
    return result


def read_case(path):
    case = load_json(path)
    if not isinstance(case, dict) or type(case.get("case_id")) not in (int, str) or missing(case["case_id"]):
        raise ValueError("case.json 缺少有效 case_id")
    return case


def inputs(case_path, spec):
    case = read_case(case_path)
    obj = load_json(spec) if spec else case
    if isinstance(obj, dict) and obj.get("case_id", case["case_id"]) != case["case_id"]:
        raise ValueError("case_id 与模型不符")
    config = native(spec or case_path)
    if isinstance(config, list):
        config = {}
    config = config.get("review_model", config)
    return case, normalize(obj), config


def manifest_for(out, spec):
    if spec and (spec.parent / "input_manifest.json").is_file():
        return spec.parent / "input_manifest.json"
    return out.parent / "work" / "input_manifest.json"


def evaluate(args):
    out = args.out.resolve()
    case_path, spec = args.case.resolve(), args.spec.resolve() if args.spec else None
    if case_path.parent == out or case_path.parent in out.parents:
        raise ValueError("结果目录须位于输入目录外")
    case, plans, cfg = inputs(case_path, spec)
    fields = contract_fields(case)
    issues = list(cfg.get("issues", []))
    if not fields:
        issues.append("未识别输出契约，需回读 case.json")
    changes = ["按 (id, version) 分账，原始输入只读，按情景上限逐项复算。"]
    changes.extend(cfg.get("changes", []))
    files = {}
    manifest = manifest_for(out, spec)
    if manifest.is_file():
        inv = load_json(manifest)
        files = {x["path"]: x["sha256"] for x in inv["files"] if "sha256" in x}
        if inv["case_id"] != case["case_id"] or files.get("case.json") != digest(case_path):
            raise ValueError("扫描清单与 case.json 不符，请重新扫描")
        issues.extend(inv.get("issues", []))
    reviews = []
    for p in plans:
        try:
            reviews.append(review(p, calculate(p)))
        except (ValueError, ArithmeticError, TypeError, KeyError) as exc:
            raise ValueError(f"{p['id']} {p['version']} 账本错误 {exc}") from exc
    matrix = dict(case_id=case["case_id"], case_sha256=digest(case_path), files=files,
                  spec_sha256=digest(spec) if spec else None, boundary=BOUNDARY, issues=issues,
                  plans=reviews, comparison=comparison(reviews), changes=changes,
                  deliverables=cfg.get("deliverables", {}))
    target = out / "result.json"
    result = assemble(matrix, fields)
    if args.merge and target.is_file():
        old = native(target)
        if old.get("case_id") != case["case_id"]:
            raise ValueError("拒绝跨案例合并")
        if "plans" in old and [x["input"] for x in old["plans"]] != plans:
            raise ValueError("账本已变化，去掉 --merge 并重新核对契约")
        for k, v in old.items():
            if k not in result or result[k] is None:
                matrix["deliverables"].setdefault(k, v)
        result = assemble(matrix, fields)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in (("feasibility_matrix.json", dump(matrix)), ("feasibility_report.md", render(matrix)),
                       ("result.json", dump(result))):
        dest = out / name
        if dest.is_symlink() or (dest.exists() and dest.stat().st_nlink > 1) or dest == spec:
            raise ValueError(f"禁止覆盖输入或链接 {name}")
        dest.write_text(data, encoding="utf-8")
    print(dump(dict(status=result["status"], verdicts=[(r["id"], r["version"], r["verdict"]) for r in reviews],
                    unresolved=[k for k in fields if result[k] in (None, "")])).strip())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["scan"]:
        return scanner.main(argv[1:])
    if argv[:1] == ["eval"]:
        argv.pop(0)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, required=True)
    cli.add_argument("--spec", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--merge", action="store_true")
    try:
        evaluate(cli.parse_args(argv))
        return 0
    except (ValueError, ArithmeticError, OSError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        print(f"eval failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
