"""Independent exact arithmetic, release gates and artifact consistency checks."""
import argparse
import json
import sys
from pathlib import Path

import evaluate_plans as ev
from scan_feasibility_inputs import contract_fields, load_json
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from graphlib import TopologicalSorter
from math import ceil


def _absent(x):
    return x is None or (isinstance(x, str) and x.strip().lower() in (
        "", "missing", "unknown", "unverified", "unverified_missing_info", "?", "null", "none",
        "缺失", "未写", "待核", "待确认", "未知"))


def _ratio(x, signed=False):
    if _absent(x):
        return None
    value = Decimal(str(x))
    if not value.is_finite() or (not signed and value < 0) or abs(value.adjusted()) > 1000:
        raise ValueError(f"数值不合法 {x!r}")
    return Fraction(value)


def _render(x):
    if x is None:
        return None
    # Only terminating decimals reach this point. Trap accidental rounding.
    with localcontext() as ctx:
        ctx.prec = len(str(x.numerator)) + x.denominator.bit_length() + 1
        ctx.traps[Inexact] = True
        s = format(Decimal(x.numerator) / Decimal(x.denominator), "f")
        return s.rstrip("0").rstrip(".") if "." in s else s


def _exceeds(value, limit):
    return None if value is None or limit is None else value > limit


def _joint(checks):
    if False in checks:
        return False
    return True if checks and None not in checks else None


def _reprice(items):
    rows, amounts = [], []
    for row in items:
        qty = _ratio(row.get("quantity"))
        floor = _ratio(row.get("min_packs", 0))
        if "pack_size" in row:
            pack = _ratio(row["pack_size"])
            if pack == 0:
                raise ValueError("包装规格须大于零")
            if floor is not None and floor.denominator != 1:
                raise ValueError("最小整包数须为整数")
            qty = None if None in (pack, qty) else ceil(qty / pack)
        billed = None if None in (qty, floor) else max(qty, floor)
        unit = _ratio(row.get("unit_price"))
        fee = _ratio(row.get("fixed", 0))
        ext = _ratio(row.get("outsource", 0))
        subtotal = None if None in (unit, billed, fee, ext) else billed * unit + fee + ext
        rows.append({"billed": _render(billed), "subtotal": _render(subtotal)})
        amounts.append(subtotal)
    return rows, sum(amounts) if amounts and None not in amounts else None


def _resample(sample):
    parts = [_ratio(sample.get(k)) for k in ("groups", "replicates", "points", "per_sample", "reserve")]
    if None in parts:
        return None
    if min(parts[:4]) <= 0 or any(f.denominator != 1 for f in parts[:3]):
        raise ValueError("样本组数、重复或采样点不为正整数，或单份用量无效")
    if not isinstance(sample.get("integer", False), bool):
        raise ValueError("integer 须为布尔值")
    count = 1 + parts[-1]
    for factor in parts[:4]:
        count *= factor
    return ceil(count) if sample.get("integer") is True else count


def _retime(steps):
    graph = {s["id"]: s for s in steps}
    if len(graph) != len(steps):
        raise ValueError("步骤编号重复")
    edges = {}
    for node, s in graph.items():
        if not isinstance(node, str) or _absent(node):
            raise ValueError("缺少步骤编号")
        prev = s.get("after")
        if _absent(prev):
            prev = None
        elif not isinstance(prev, list) or not set(prev) <= graph.keys():
            raise ValueError(f"前驱未定义 {node}")
        edges[node] = prev
    order = TopologicalSorter({n: deps or [] for n, deps in edges.items()})
    start, finish, parent, misses = {}, {}, {}, {}
    for node in order.static_order():
        row, deps = graph[node], edges[node]
        earliest = _ratio(row.get("start", 0))
        length = _ratio(row.get("duration"))
        limit = _ratio(row.get("end"))
        t = None
        if deps is not None and earliest is not None and all(finish[d] is not None for d in deps):
            t = earliest
            if deps:
                pred = max(deps, key=finish.get)
                if finish[pred] >= t:
                    t, parent[node] = finish[pred], pred
        start[node] = t
        finish[node] = None if None in (t, length) else t + length
        misses[node] = (_exceeds(finish[node], limit)
                        if "end" in row or finish[node] is None else False)
    path, span = [], None
    if graph and None not in finish.values():
        tail = max(graph, key=finish.get)
        span = finish[tail]
        while tail is not None:
            path.append(tail)
            tail = parent.get(tail)
        path.reverse()
    timeline = [dict(id=n, start=_render(start[n]), finish=_render(finish[n]),
                     missed=misses[n]) for n in graph]
    occupied = {}
    for node, row in graph.items():
        lane = row.get("lane")
        if not _absent(lane) and finish[node] is not None and start[node] < finish[node]:
            occupied.setdefault(lane, []).append(node)
    pairs = []
    index = {n: i for i, n in enumerate(graph)}
    for group in occupied.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if max(start[a], start[b]) < min(finish[a], finish[b]):
                    pairs.append([a, b])
    pairs.sort(key=lambda ab: (index[ab[0]], index[ab[1]]))
    return timeline, span, path, pairs


def _domain_member(value):
    if _absent(value):
        return None
    try:
        return _ratio(value, signed=True)
    except ArithmeticError:
        if isinstance(value, str):
            return value
        raise


def _in_domain(row):
    raw = row.get("value")
    if row.get("allowed") == []:
        return False
    if _absent(raw):
        return None
    checks = []
    tol = _ratio(row.get("tolerance"))
    if tol is None:
        checks.append(None)
    if "min" in row or "max" in row or "step" in row:
        x = _domain_member(raw)
        if isinstance(x, str):
            return False
        lo, hi = (_ratio(row.get(k), signed=True) for k in ("min", "max"))
        checks.append(None if lo is None else x - (tol or 0) >= lo)
        checks.append(None if hi is None else x + (tol or 0) <= hi)
        if "step" in row:
            step = _ratio(row["step"])
            if step == 0:
                raise ValueError("步长须大于零")
            checks.append(None if None in (step, lo) else ((x - lo) / step).denominator == 1)
    if "allowed" in row:
        choices = row["allowed"]
        if _absent(choices):
            checks.append(None)
        elif not isinstance(choices, list):
            raise ValueError("离散域须为列表")
        else:
            options = [_domain_member(v) for v in choices]
            match = _domain_member(raw) in options
            checks.append(None if not match and None in options else match)
    return _joint(checks)


def _capable(row):
    checks = []
    for small, large in (("required", "capacity"), ("precision", "max_error")):
        if small in row or large in row:
            a, b = _ratio(row.get(small)), _ratio(row.get(large))
            checks.append(None if None in (a, b) else a <= b)
    return _joint(checks)


def recompute(plan):
    """Independently derive all numeric decisions from one version's raw ledger."""
    lines, cost = _reprice(plan.get("costs") or [])
    samples = _resample(plan.get("samples") or {})
    times, span, path, pairs = _retime(plan.get("steps") or [])
    return dict(cost_lines=lines, total_cost=_render(cost),
                over_budget=_exceeds(cost, _ratio(plan.get("budget"))),
                sample_total=_render(samples),
                over_samples=_exceeds(samples, _ratio(plan.get("available_samples"))),
                timeline=times, duration=_render(span), critical_path=path,
                late=_exceeds(span, _ratio(plan.get("deadline"))), overlaps=pairs,
                domains=[_in_domain(p) for p in plan.get("parameters") or []],
                fits=[_capable(r) for r in plan.get("resources") or []])


def require(ok, message):
    if not ok:
        raise ValueError(message)


def equal(got, expected, label):
    # JSON booleans, integers and decimal strings must not compare as equivalent.
    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    require(canonical(got) == canonical(expected), label + " 不一致")


def release_gate(row, p, a, key):
    checks = row["checks"]
    require({c["category"] for c in checks} == set(ev.LABELS), key + " 七维未覆盖")
    failed = (any(a[k] for k in ("over_budget", "late", "over_samples", "overlaps"))
              or any(t["missed"] for t in a["timeline"])
              or False in a["domains"] + a["fits"]
              or any(x.get("state") == "unavailable" or x.get("match") is False for x in p["resources"])
              or any(x["status"] == "fail" for x in checks))
    # An explicit release cannot rest on absent evidence, even if a derived flag were wrong.
    uncertain = (any(a[k] is None for k in ("over_budget", "late", "over_samples"))
                 or any(t["missed"] is None for t in a["timeline"])
                 or None in a["domains"] or not p["parameters"] or not p["resources"]
                 or any(_absent(x.get("tolerance")) for x in p["parameters"])
                 or any(x.get("state") != "available" or x.get("match") is not True for x in p["resources"])
                 or any((p["checks"].get(k) or {}).get("status") not in ("pass", "not_applicable")
                        for k in ev.REQUIRED)
                 or any(x["status"] not in ("pass", "not_applicable") for x in checks))
    expected = "infeasible" if failed else "conditionally_feasible" if uncertain else "feasible"
    require(row["verdict"] == expected, f"{key} 结论违背硬约束或缺失闸门，应为 {expected}")
    if failed:
        require(row["blockers"], key + " 未列硬冲突")
    if expected == "conditionally_feasible":
        require(row["conditions"] and all(isinstance(s, str) and s.strip() for s in row["conditions"]),
                key + " 缺解除条件")
    for x in checks:
        if x["status"] in ("unverified_missing_info", "pending"):
            require(isinstance(x.get("action"), str) and x["action"].strip(), key + " 缺具体处置")
    # Same display template as evaluation, fed exclusively with independent quantities.
    equal(row, ev.review(p, a), key + " 逐项检查、算式或条件")


def check_contract(case, result):
    required = contract_fields(case)
    require(required, "未识别 output_contract，须查原始字段")
    for name in ["case_id", "status", "evidence", "uncertainties", *required]:
        require(name in result and result[name] not in (None, ""), f"缺失或未完成契约字段 {name}")
    equal(result["case_id"], case["case_id"], "result.case_id")
    require(result["evidence"] and isinstance(result["uncertainties"], list), "缺证据或不确定性清单")
    schema = case["output_contract"]
    types = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
             "number": (int, float), "boolean": (bool,), "null": (type(None),)}

    def verify(value, spec, path):
        if not isinstance(spec, dict):
            return
        kind = spec.get("type")
        options = kind if isinstance(kind, list) else [kind]
        if options and all(isinstance(t, str) and t in types for t in options):
            require(any(type(value) in types[t] for t in options), path + " 契约类型不符")
        if isinstance(spec.get("enum"), list):
            require(value in spec["enum"], path + " 不属于契约枚举")
        if isinstance(value, dict):
            if isinstance(spec.get("required"), list):
                for key in spec["required"]:
                    if isinstance(key, str):
                        require(key in value, f"{path} 缺少 {key}")
            if isinstance(spec.get("properties"), dict):
                for k, sub in spec["properties"].items():
                    if k in value:
                        verify(value[k], sub, f"{path}.{k}")
        if isinstance(value, list) and isinstance(spec.get("items"), dict):
            for i, v in enumerate(value):
                verify(v, spec["items"], f"{path}[{i}]")

    if isinstance(schema, dict):
        if "properties" in schema:
            verify(result, schema, "result")
        else:
            descriptors = schema.get("fields", schema)
            if isinstance(descriptors, dict):
                for k in required:
                    verify(result[k], descriptors.get(k), k)
    return required


def check_files(root, matrix, manifest):
    recorded = matrix["files"]
    if manifest.is_file():
        inv = load_json(manifest)
        hashes = {x["path"]: x["sha256"] for x in inv["files"] if "sha256" in x}
        equal(recorded, hashes, "扫描清单")
        require(all(s in matrix["issues"] for s in inv["issues"]), "遗漏扫描异常")
        by_source = {}
        for r in inv["plans"]:
            if r.get("structured") and not _absent(r.get("plan_id")) and not _absent(r.get("version")):
                locator = r["path"] + "#" + r["locator"].lstrip("#")
                by_source[locator] = (str(r["plan_id"]).strip(), str(r["version"]).strip())
        omitted = set(by_source.values()) - {(r["id"], r["version"]) for r in matrix["plans"]}
        require(not omitted, f"原件列出的方案版本漏审 {sorted(omitted)}")
        for row in matrix["plans"]:
            own = (row["id"], row["version"])
            for item in row["checks"]:
                # Exact primary anchors only. A later citation can be a comparator or a shared contract.
                first = str(item["source"]).split("→", 1)[0].strip()
                if first in by_source:
                    require(by_source[first] == own, f"{own} 引用了其他版本的原始行 {first}")
    for name, sha in recorded.items():
        file = (root / name).resolve()
        require(root in file.parents and file.is_file() and ev.digest(file) == sha,
                "来源文件缺失、越界或已变化 " + name)


def audit(out, case_path, spec=None):
    out, case_path = out.resolve(), case_path.resolve()
    case = ev.read_case(case_path)
    matrix = ev.native(out / "feasibility_matrix.json")
    result = ev.native(out / "result.json")
    required = check_contract(case, result)
    equal(matrix["case_id"], case["case_id"], "matrix.case_id")
    equal(matrix["case_sha256"], ev.digest(case_path), "case.json SHA-256")
    equal(matrix["boundary"], ev.BOUNDARY, "情景边界")
    require(matrix["changes"], "无变更记录")
    work = out.parent / "work"
    if matrix["spec_sha256"] is not None and not spec:
        default = work / "review_model.json"
        if default.is_file():
            spec = default
    if spec:
        spec = spec.resolve()
        equal(matrix["spec_sha256"], ev.digest(spec), "模型 SHA-256")
    check_files(case_path.parent, matrix, ev.manifest_for(out, spec))
    rows = matrix["plans"]
    require(isinstance(rows, list) and rows, "方案清单为空")
    if spec or matrix["spec_sha256"] is None:
        _, plans, cfg = ev.inputs(case_path, spec)
        for k, value in cfg.get("deliverables", {}).items():
            equal(matrix["deliverables"][k], value, "扩展字段 " + k)
        require(all(s in matrix["issues"] for s in cfg.get("issues", [])), "遗漏模型异常")
    else:
        # A portable artifact can still be recalculated without the authoring directory.
        plans = ev.normalize([x["input"] for x in rows])
    equal([x["input"] for x in rows], plans, "原始分版账本")
    if matrix["spec_sha256"] is not None:
        try:
            originals = ev.normalize(case)
        except (ValueError, TypeError, AttributeError):
            originals = []
        omitted = {(p["id"], p["version"]) for p in originals} - {(p["id"], p["version"]) for p in plans}
        require(not omitted, f"case.json 方案版本漏审 {sorted(omitted)}")
    seen = set()
    for row, p in zip(rows, plans):
        pair = p["id"], p["version"]
        key = " / ".join(pair)
        require(pair not in seen and pair == (row["id"], row["version"]), "版本错配或重复 " + key)
        seen.add(pair)
        a = recompute(p)
        for name, value in a.items():
            equal(row["calculations"][name], value, f"{key} 复算 {name}")
        release_gate(row, p, a, key)
    equal(matrix["comparison"], ev.comparison(rows), "版本比较表")
    expected = ev.assemble(matrix, required)
    equal(result, expected, "result.json 与分版矩阵或契约")
    report = (out / "feasibility_report.md").read_text(encoding="utf-8")
    equal(report, ev.render(matrix), "Markdown 明细、数字或结论")
    return dict(status="PASS", plans=len(rows), fields=required, review_status=result["status"],
                ledger="spec" if spec else "case" if matrix["spec_sha256"] is None else "matrix_only")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--case", type=Path, required=True)
    cli.add_argument("--spec", type=Path)
    args = cli.parse_args(argv)
    try:
        print(json.dumps(audit(args.out, args.case, args.spec), ensure_ascii=False))
        return 0
    except (ValueError, ArithmeticError, TypeError, OSError, KeyError, AttributeError,
            IndexError, RecursionError) as exc:
        print(json.dumps(dict(status="FAIL", error=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
