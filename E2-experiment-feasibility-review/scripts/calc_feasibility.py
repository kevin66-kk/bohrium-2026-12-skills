"""独立复算，输入同一单位的十进制字符串、整数或 Decimal。只输出 JSON，不读写文件。"""
import argparse
import json
import sys
from collections.abc import Iterable, Mapping
from decimal import (Context, Decimal, DecimalException, DivisionByZero, Inexact,
                     InvalidOperation, Overflow, ROUND_CEILING, localcontext)
from functools import wraps
from graphlib import TopologicalSorter
from itertools import combinations


def _exact(func):
    """Do not round intermediate values or depend on the caller's precision."""
    @wraps(func)
    def run(*args, **kwargs):
        with localcontext(Context(prec=10000, traps=[Inexact, InvalidOperation, DivisionByZero, Overflow])):
            try:
                return func(*args, **kwargs)
            except DecimalException as exc:
                raise ValueError(f"无法精确计算 {exc}") from exc
    return run


def _number(value, signed=False):
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError(f"{value!r} 需提供十进制字符串、整数或 Decimal")
    d = Decimal(value)
    if not d.is_finite() or abs(d.adjusted()) > 1000 or (not signed and d < 0):
        raise ValueError(f"数值越界 {value}")
    return d


@_exact
def charge(quantity, unit_price, pack_size=None, min_packs=0, fixed=0, outsource=0):
    """包价按整包计。省略 pack_size 时按实际数量和最低计费量计。"""
    qty, price, minimum = map(_number, (quantity, unit_price, min_packs))
    if pack_size is not None:
        size = _number(pack_size)
        if not size or minimum != minimum.to_integral_value():
            raise ValueError("包装量须为正，最低包数须为整数")
        whole, tail = divmod(qty, size)
        qty = whole + int(bool(tail))
    billed = max(qty, minimum)
    return dict(billed=billed, subtotal=billed * price + _number(fixed) + _number(outsource))


@_exact
def total(*amounts):
    """按相同单位累加费用或消耗量。"""
    if not amounts:
        raise ValueError("至少需要一个已知分项")
    return sum(map(_number, amounts), Decimal(0))


@_exact
def samples(groups, replicates, points, per_sample, reserve=0, available=None, integer=False):
    """reserve 为额外余量比例。integer=True 时只在最后向上取整。"""
    g, r, p, size, extra = map(_number, (groups, replicates, points, per_sample, reserve))
    if not isinstance(integer, bool) or not size or any(not x or x != x.to_integral_value() for x in (g, r, p)):
        raise ValueError("组、重复、采样点须为正整数，单份用量须为正，integer 须为布尔值")
    need = g * r * p * size * (1 + extra)
    if integer:
        need = need.to_integral_value(rounding=ROUND_CEILING)
    left = None if available is None else _number(available) - need
    return dict(need=need, remaining=left, enough=None if left is None else left >= 0)


def _member(value):
    if isinstance(value, str):
        if not value.strip():
            raise ValueError("空值不能作为参数")
        try:
            return _number(value, signed=True)
        except InvalidOperation:
            return value  # categorical label, exact comparison
    return _number(value, signed=True)


@_exact
def in_domain(value, low=None, high=None, step=None, tolerance=0, allowed=None):
    """中心值满足枚举和从 low 起算的步长，整个容差带位于闭区间内。"""
    if allowed is None and low is None and high is None:
        raise ValueError("需提供允许集合或量程")
    if allowed is not None and (not isinstance(allowed, Iterable) or isinstance(allowed, (str, bytes))):
        raise ValueError("allowed 须为可迭代的候选值集合")
    ok = allowed is None or _member(value) in [_member(v) for v in allowed]
    tol = _number(tolerance)
    if low is None and high is None and step is None and not tol:
        return ok
    x = _number(value, signed=True)
    lo = None if low is None else _number(low, signed=True)
    hi = None if high is None else _number(high, signed=True)
    if lo is not None and hi is not None and lo > hi:
        raise ValueError("量程上下限颠倒")
    if step is not None:
        unit = _number(step)
        if not unit or lo is None:
            raise ValueError("步长须为正且需指定起点 min")
        ok = ok and (x - lo) % unit == 0
    if tol and lo is None and hi is None:
        raise ValueError("核验容差带需指定量程")
    return ok and (lo is None or x - tol >= lo) and (hi is None or x + tol <= hi)


@_exact
def schedule(steps, deadline=None):
    """buffer 在本步末尾占用同一窗口、独占资源并阻塞后继。只查冲突，不改排。"""
    nodes, deps = {}, {}
    if not isinstance(steps, Iterable):
        raise ValueError("需提供步骤列表")
    for step in steps:
        if not isinstance(step, Mapping):
            raise ValueError("每一步须给出 id 和 duration")
        key, after = step.get("id"), step.get("after", [])
        if not isinstance(key, str) or not key.strip() or key in nodes:
            raise ValueError(f"步骤 id 为空或重复 {key!r}")
        if not isinstance(after, (tuple, list)) or not all(isinstance(p, str) for p in after):
            raise ValueError(f"{key} 的 after 需为步骤 id 列表")
        nodes[key], deps[key] = step, after
    unknown = {p for parents in deps.values() for p in parents if p not in nodes}
    if unknown or not nodes:
        raise ValueError(f"排程为空或缺少前驱 {sorted(unknown)}")

    rows, paths, finish = {}, {}, {}
    for key in TopologicalSorter(deps).static_order():
        node = nodes[key]
        start, duration = _number(node.get("start", 0)), _number(node.get("duration"))
        end = _number(node["end"]) if "end" in node else None
        if end is not None and start > end:
            raise ValueError(f"{key} 的窗口起点晚于终点")
        parent = max(deps[key], key=finish.get, default=None)
        chain = []
        if parent is not None and finish[parent] >= start:
            start, chain = finish[parent], paths[parent]
        paths[key] = chain + [key]
        buffer = _number(node.get("buffer", 0))
        stop = finish[key] = start + duration + buffer
        rows[key] = dict(id=key, start=start, duration=duration + buffer, buffer=buffer,
                         finish=stop, end=end, lane=node.get("lane"),
                         slack=None if end is None else end - stop, missed=end is not None and stop > end)

    last = max(nodes, key=finish.get)
    overlaps, conflicts = [], []
    for a, b in combinations(nodes, 2):
        lane = nodes[a].get("lane")
        if lane and lane == nodes[b].get("lane"):
            start, stop = max(rows[a]["start"], rows[b]["start"]), min(finish[a], finish[b])
            if start < stop:
                overlaps.append([a, b])
                conflicts.append(dict(lane=lane, pair=[a, b], start=start, finish=stop, overlap=stop-start))
    slack = None if deadline is None else _number(deadline) - finish[last]
    return dict(timeline=[rows[key] for key in nodes], duration=finish[last],
                critical_path=paths[last], overlaps=overlaps, conflicts=conflicts, time_slack=slack,
                late=None if slack is None else slack < 0)


@_exact
def margin(name, used, limit, relation="<="):
    """上限余量=限额−用量，下限余量=用量−阈值。未知保留 None。"""
    if relation not in ("<=", ">="):
        raise ValueError("仅支持闭区间端点")
    used, limit = (None if x is None else _number(x, signed=True) for x in (used, limit))
    slack = None
    if used is not None and limit is not None:
        slack = limit - used if relation == "<=" else used - limit
    return dict(name=name, used=used, relation=relation, limit=limit, slack=slack,
                deficit=None if slack is None else max(Decimal(0), -slack),
                ok=None if slack is None else slack >= 0)


def _domain_checks(name, value, low=None, high=None, step=None, tolerance=0, allowed=None):
    choices = None if allowed is None or isinstance(allowed, (str, bytes)) else list(allowed)
    if allowed is not None and choices is None:
        raise ValueError("allowed 需提供集合")
    in_domain(value, low, high, step, tolerance, choices)  # validate the entire specification
    if choices is not None:
        yield dict(name=name + ".allowed", used=value, relation="in", limit=choices,
                   ok=in_domain(value, allowed=choices))
    if low is not None or high is not None:
        x, tol = _number(value, signed=True), _number(tolerance)
        if low is not None:
            yield margin(name + ".low", x - tol, low, ">=")
        if high is not None:
            yield margin(name + ".high", x + tol, high)
        if step is not None:
            delta, unit = x - _number(low, signed=True), _number(step)
            remainder = delta % unit
            yield dict(name=name + ".step", used=x, origin=_number(low, signed=True),
                       step=unit, remainder=remainder, ok=not remainder)


_STATES = {"available": True, "pass": True, "unavailable": False, "fail": False,
           "outsourceable": None, "procurement_needed": None, "unverified_missing_info": None,
           "pending": None}


def _branch(costs, steps, stocks, domains, gates, *, budget, deadline, device=None):
    """One complete, co-occurring scenario. Do not merge mutually exclusive alternatives."""
    if not all(isinstance(obj, Mapping) for obj in (stocks, domains, gates)):
        raise ValueError("stocks、domains、gates 须为映射，确证无适用项可填空映射")
    if not isinstance(costs, (list, tuple)) or not costs:
        raise ValueError("列出各费用项，已证实免费填 [0]，未知分项填 None")
    items = [charge(**line) if isinstance(line, Mapping) else
             dict(subtotal=None if line is None else _number(line)) for line in costs]
    known = sum((line["subtotal"] for line in items if line["subtotal"] is not None), Decimal(0))
    cost = known if all(line["subtotal"] is not None for line in items) else None
    timing = schedule(steps, deadline)
    checks = [margin("budget", cost, budget), margin("deadline", timing["duration"], deadline)]
    if cost is None and known > budget:
        checks.append(margin("known_cost", known, budget))
    for row in timing["timeline"]:
        if row["end"] is not None:
            checks.append(margin("window." + row["id"], row["finish"], row["end"]))
    for clash in timing["conflicts"]:
        checks.append(margin("overlap." + "/".join(clash["pair"]), clash["overlap"], 0))
    usage = {}
    for name, pair in stocks.items():
        if not isinstance(pair, (list, tuple)) or len(pair) not in (2, 3):
            raise ValueError("stocks 每项填 [占用,可用量,可选最低需求]")
        used, capacity = pair[:2]
        if isinstance(used, (list, tuple)):
            used = total(*used)
        used = None if used is None else _number(used)
        usage[name] = used
        checks.append(margin("stock." + name, used, None if capacity is None else _number(capacity)))
        if len(pair) == 3:
            checks.append(margin("minimum." + name, used, _number(pair[2]), ">="))
    for name, spec in domains.items():
        checks.extend(_domain_checks("domain." + name, **spec))
    gates = {"science": "unverified_missing_info", "safety": "unverified_missing_info", **gates}
    for name, state in gates.items():
        if state not in _STATES:
            raise ValueError(f"未知门槛状态 {name}={state}")
        checks.append(dict(name="gate." + name, used=state, limit=["pass", "available"],
                           relation="in", ok=_STATES[state]))
    return dict(total_cost=cost, known_cost=known, cost_items=items, usage=usage, device=device,
                budget=budget, deadline=deadline, budget_slack=checks[0]["slack"],
                constraints=checks, **timing)


@_exact
def review(version, branches, budget, deadline):
    """逐版复算。branches 是分支名到完整输入的映射，最坏费用和工期分别取最大值。"""
    if not isinstance(version, str) or not version.strip() or not isinstance(branches, Mapping) or not branches:
        raise ValueError("需提供独立版本标识及至少一个完整分支")
    budget, deadline = _number(budget), _number(deadline)
    rows = {k: _branch(**v, budget=budget, deadline=deadline) for k, v in branches.items()}
    hard, pending = [], []
    for branch, row in rows.items():
        for check in row["constraints"]:
            if check["ok"] is not True:
                (hard if check["ok"] is False else pending).append(dict(branch=branch, **check))

    def worst(field):
        values = [r[field] for r in rows.values()]
        if None in values:
            return None, []
        bound = max(values)
        return bound, [k for k, r in rows.items() if r[field] == bound]

    cost, most = worst("total_cost")
    time, last = worst("duration")
    return dict(version=version, branches=rows, budget=budget, deadline=deadline,
                total_cost=cost, cost_branches=most, duration=time, time_branches=last,
                budget_slack=None if cost is None else budget-cost, time_slack=deadline-time,
                hard_violations=hard, pending=pending,
                decision="infeasible" if hard else ("conditionally_feasible" if pending else "feasible"))


def _fixed_failures(row):
    return [x for x in row["hard_violations"] if x["name"] not in ("budget", "deadline")]


def _proofs(row):
    return {x["name"][5:] for x in row["pending"] if x["name"].startswith("gate.")}


def _requirements(branch):
    return {x["name"]: x for x in branch["constraints"]
            if not x["name"].startswith("overlap.") and x["name"] != "known_cost"}


@_exact
def minimum_remediation(original, revisions=None, *, sample_keys=(), allow_budget=False, allow_delay=False):
    """在已独立复算的授权修订中求非支配解。待补凭证只列条件，永不自动放行。"""
    if isinstance(sample_keys, str):
        raise ValueError("sample_keys 应为样本台账名列表")
    if not isinstance(allow_budget, bool) or not isinstance(allow_delay, bool):
        raise ValueError("放宽预算或工期的开关须为布尔值")
    keys = tuple(sample_keys)
    options, rejected = [], {}
    if revisions and "original" in revisions:
        raise ValueError("original 为原案保留名称")
    for label, row in {"original": original, **(revisions or {})}.items():
        if any(row[k] != original[k] for k in ("version", "budget", "deadline")) or (
                row["branches"].keys() != original["branches"].keys()):
            raise ValueError(f"{label} 串版、上限或分支不一致")
        blockers = _fixed_failures(row) + [x for x in row["pending"] if not x["name"].startswith("gate.")]
        # Treat a proposed sign-off as a required proof even when simulated as complete.
        proofs = sorted(_proofs(original) | _proofs(row))
        cuts, swaps = dict.fromkeys(keys, Decimal(0)), set()
        for branch, old in original["branches"].items():
            new = row["branches"][branch]
            # A revision may not silently drop a control, stock, domain, gate or closing window.
            prev, current = _requirements(old), _requirements(new)
            lost = prev.keys() - current.keys()
            if lost:
                raise ValueError(f"{label} 遗漏原约束 {sorted(lost)}")
            for name, check in prev.items():
                if name.startswith("minimum.") and current[name]["limit"] < check["limit"]:
                    raise ValueError(f"{label} 不得降低科学下限 {name}")
            if old["device"] != new["device"]:
                if not old["device"] or not new["device"]:
                    raise ValueError("换设备须明确原型号与替代型号")
                swaps.add((old["device"], new["device"]))
            for key in keys:
                before, after = old["usage"].get(key), new["usage"].get(key)
                if before is None or after is None:
                    raise ValueError(f"未明确样本数 {key}")
                if after < before and "minimum." + key not in current:
                    raise ValueError(f"缩样须给出科学下限 {key}")
                cuts[key] = max(cuts[key], before-after)
        extra = None if row["budget_slack"] is None else max(Decimal(0), -row["budget_slack"])
        delay = max(Decimal(0), -row["time_slack"])
        if blockers or (extra and not allow_budget) or (delay and not allow_delay):
            rejected[label] = dict(blockers=blockers, budget_add=extra, deadline_add=delay,
                                   proofs=proofs)
            continue
        options.append(dict(option=label, budget_add=extra, deadline_add=delay,
                            sample_cut=cuts, swaps=sorted(swaps), proofs=proofs))

    def dominates(a, b):
        av = (a["budget_add"], a["deadline_add"], len(a["swaps"]), *a["sample_cut"].values())
        bv = (b["budget_add"], b["deadline_add"], len(b["swaps"]), *b["sample_cut"].values())
        return (all(x <= y for x, y in zip(av, bv)) and set(a["proofs"]) <= set(b["proofs"])
                and (av != bv or a["proofs"] != b["proofs"]))

    return dict(minimal=[b for b in options if not any(dominates(a, b) for a in options)],
                rejected=rejected, evaluated=1 + len(revisions or {}))


@_exact
def flip_boundaries(reviews, priority, budget_step, time_step, *, include_pending=False):
    """固定另一上限，按给定最优到最差顺序计算两条零起点离散轴上的首选翻转。"""
    if not isinstance(include_pending, bool):
        raise ValueError("include_pending 须为布尔值")
    reviews = list(reviews)
    ranks = list(priority)
    by_id = {r["version"]: r for r in reviews}
    if not reviews or len(by_id) != len(reviews) or len(ranks) != len(reviews) or set(ranks) != set(by_id):
        raise ValueError("每个独立版本须在优先序中恰好出现一次")
    active = [by_id[k] for k in ranks if not _fixed_failures(by_id[k]) and
              all(include_pending and x["name"].startswith("gate.") for x in by_id[k]["pending"])]
    result = {}
    for name, metric, other, cap, tick in (
            ("budget", "total_cost", "duration", "deadline", budget_step),
            ("deadline", "duration", "total_cost", "budget", time_step)):
        step, current = _number(tick), reviews[0][name]
        if not step or current % step or any(r[name] != current for r in reviews):
            raise ValueError(f"{name} 需共同上限并位于从零起的正步长格点")
        eligible = [r for r in active if r[other] <= r[cap]]

        def pick(limit):
            return next((r["version"] for r in eligible if r[metric] <= limit), None)

        points = set()
        for r in eligible:
            q, tail = divmod(r[metric], step)
            points.add((q + int(bool(tail))) * step)
        flips = []
        for x in sorted(points):
            if x and pick(x-step) != pick(x):
                flips.append(dict(at=x, below=pick(x-step), equal=pick(x), above=pick(x+step)))
        result[name] = dict(current=current, step=step, winner=pick(current), flips=flips,
                            down=max((p["at"]-step for p in flips if p["at"] <= current), default=None),
                            up=min((p["at"] for p in flips if p["at"] > current), default=None))
    return result


def _step(text):
    parts = text.split(":")
    if not 2 <= len(parts) <= 7:
        raise argparse.ArgumentTypeError("步骤写作 id:duration[:after:start:end:lane:buffer]")
    node = {k: v for k, v in zip(("id", "duration", "after", "start", "end", "lane", "buffer"), parts) if v}
    if "after" in node:
        node["after"] = node["after"].split(",")
    return node


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""子命令示例（只替换参数，实际数据须来自当案）
  cost 8 29.95 --pack-size 5 --min-packs 2 --fixed 20.20 --outsource 3
  total 83.10 5.50
  samples 2 3 1 0.1 --reserve 0.1 --available 0.66
  domain -1 --min -2 --max 0 --step 0.5 --tolerance 1 --allowed -1 0
  schedule A:2 B:3 C:1:A,B:4:5:X D:1::4:6:X --deadline 5
步骤顺序为 id:duration[:after:start:end:lane:buffer]，多前驱用逗号隔开。
review 从标准输入读单版 JSON，参数见七维检查表。跨版和修订用 Python 调用
flip_boundaries、minimum_remediation。""")
    commands = parser.add_subparsers(dest="command", required=True)
    cost = commands.add_parser("cost", help="分项费用与整包采购")
    cost.add_argument("quantity")
    cost.add_argument("unit_price", help="单价，整包时填包价")
    cost.add_argument("--pack-size")
    cost.add_argument("--min-packs", default=0)
    cost.add_argument("--fixed", default=0)
    cost.add_argument("--outsource", default=0)
    commands.add_parser("total", help="汇总同单位分项").add_argument("amounts", nargs="+")
    sample = commands.add_parser("samples", help="样本或试剂用量与结余")
    for name in ("groups", "replicates", "points", "per_sample"):
        sample.add_argument(name)
    sample.add_argument("--reserve", default=0, help="额外余量比例，例如 0.1")
    sample.add_argument("--available")
    sample.add_argument("--integer", action="store_true")
    domain = commands.add_parser("domain", help="允许集合、量程、步长与容差")
    domain.add_argument("value")
    domain.add_argument("--min", dest="low")
    domain.add_argument("--max", dest="high")
    domain.add_argument("--step")
    domain.add_argument("--tolerance", default=0)
    domain.add_argument("--allowed", nargs="+")
    plan = commands.add_parser("schedule", help="关键路径、超窗与独占冲突")
    plan.add_argument("steps", nargs="+", type=_step, metavar="STEP",
                      help="id:duration[:after:start:end:lane:buffer]，可留空。如 C:1:A,B:4:5:X:0")
    plan.add_argument("--deadline")
    commands.add_parser("review", help="从 stdin 读 version、branches、budget、deadline，输出分支与违约见证")
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    try:
        if command == "review":
            from scan_feasibility_inputs import _parse
            result = review(**_parse(sys.stdin.buffer.read().decode("utf-8-sig"), parse_float=Decimal))
        elif command == "domain":
            result = dict(ok=in_domain(**args))
        elif command == "total":
            result = dict(total=total(*args["amounts"]))
        else:
            result = {"cost": charge, "samples": samples, "schedule": schedule}[command](**args)
    except (ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
