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
    """步骤含 id、duration，可选 after 列表、窗口 start/end、独占 lane。只查冲突，不改排。"""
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
        stop = finish[key] = start + duration
        rows[key] = dict(id=key, start=start, finish=stop, missed=end is not None and stop > end)

    last = max(nodes, key=finish.get)
    overlaps = []
    for a, b in combinations(nodes, 2):
        lane = nodes[a].get("lane")
        if lane and lane == nodes[b].get("lane"):
            if max(rows[a]["start"], rows[b]["start"]) < min(finish[a], finish[b]):
                overlaps.append([a, b])
    return dict(timeline=[rows[key] for key in nodes], duration=finish[last],
                critical_path=paths[last], overlaps=overlaps,
                late=None if deadline is None else finish[last] > _number(deadline))


def _step(text):
    parts = text.split(":")
    if not 2 <= len(parts) <= 6:
        raise argparse.ArgumentTypeError("步骤写作 id:duration[:after:start:end:lane]")
    node = {k: v for k, v in zip(("id", "duration", "after", "start", "end", "lane"), parts) if v}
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
步骤顺序为 id:duration[:after:start:end:lane]，多前驱用逗号隔开。""")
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
                      help="id:duration[:after:start:end:lane]，多前驱用逗号隔开，可留空。如 C:1:A,B:4:5:X")
    plan.add_argument("--deadline")
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    try:
        if command == "domain":
            result = dict(ok=in_domain(**args))
        elif command == "total":
            result = dict(total=total(*args["amounts"]))
        else:
            result = {"cost": charge, "samples": samples, "schedule": schedule}[command](**args)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
