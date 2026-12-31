"""Bounded planning arithmetic. Import functions or pass one JSON object on stdin.

No files, configuration, network, or code execution from data. Decimal values in
CLI output are strings. Use native, trusted Python callbacks for custom rules.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext, Inexact
from fractions import Fraction
from itertools import product, combinations_with_replacement
import json
import math
import sys


def D(x):
    """Read a finite decimal without converting through a binary float."""
    if isinstance(x, bool):
        raise ValueError("boolean in numeric input")
    n = Decimal(str(x))
    if not n.is_finite():
        raise ValueError("non-finite number")
    return n


def ceildiv(a, b):
    if D(b) <= 0:
        raise ValueError("positive divisor required")
    return math.ceil(Fraction(D(a)) / Fraction(D(b)))


def grid(lo, hi, step):
    """Inclusive bounds. Never round an off-grid upper endpoint onto the grid."""
    lo, hi, step = map(D, (lo, hi, step))
    if step <= 0:
        raise ValueError("step must be positive")
    last = (Fraction(hi) - Fraction(lo)) // Fraction(step)
    with localcontext() as ctx:
        ctx.traps[Inexact] = True
        return [lo + i * step for i in range(last + 1)]


def levels(spec):
    if isinstance(spec, dict):
        if set(spec) != {"min", "max", "step"}:
            raise ValueError("grid needs min, max, step only")
        return grid(spec["min"], spec["max"], spec["step"])
    if not isinstance(spec, (list, tuple, range)):
        raise ValueError("supply an ordered list or grid")
    return list(dict.fromkeys(spec))


def points(domains):
    for values in product(*(levels(v) for v in domains.values())):
        yield dict(zip(domains, values))


def _equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, str) and isinstance(b, str):
        return a == b  # "01" and "1" can be different categorical labels
    try:
        return D(a) == D(b)
    except (InvalidOperation, ValueError):
        return a == b


def violations(point, domains):
    """Missing or off-grid fields in a supplied candidate. Check coupling separately."""
    bad = []
    for name, spec in domains.items():
        if name not in point:
            bad.append(name)
        elif isinstance(spec, dict):
            x = D(point[name])
            if not (D(spec["min"]) <= x <= D(spec["max"]) and
                    D(spec["step"]) > 0 and
                    (Fraction(x) - Fraction(D(spec["min"]))) % Fraction(D(spec["step"])) == 0):
                bad.append(name)
        elif not any(_equal(point[name], v) for v in levels(spec)):
            bad.append(name)
    return bad


def _scores(rows, goals):
    if not goals or any(v not in ("min", "max") for v in goals.values()):
        raise ValueError("goals must map fields to min or max")
    def loss(value, direction):
        if isinstance(value, Fraction):
            return value if direction == "min" else -value
        number = D(value)
        return number if direction == "min" else number.copy_negate()
    return [tuple(loss(r[k], direction) for k, direction in goals.items()) for r in rows]


def _dominates(a, b):
    return a != b and all(x <= y for x, y in zip(a, b))


def pareto(rows, goals):
    """First nondominated layer in input order. Preserve ties and identifiers."""
    rows = list(rows)
    scores = _scores(rows, goals)
    # Lexicographic predecessors include all possible dominators.
    front = []
    for s in sorted(set(scores)):
        if not any(_dominates(t, s) for t in front):
            front.append(s)
    keep = set(front)
    return [r for r, s in zip(rows, scores) if s in keep]


def layers(rows, goals):
    """All Pareto layers, best first, for small candidate sets."""
    rows = list(rows)
    scores = _scores(rows, goals)
    ranks = {}
    for s in sorted(set(scores)):
        ranks[s] = 1 + max((n for t, n in ranks.items() if _dominates(t, s)), default=-1)
    groups = [[] for _ in range(max(ranks.values(), default=-1) + 1)]
    for r, s in zip(rows, scores):
        groups[ranks[s]].append(r)
    return groups


def _failures(checks, row):
    failed = []
    for name, predicate in (checks or {}).items():
        passed = predicate(row)
        if not isinstance(passed, bool):
            raise ValueError(f"{name} must return True or False, found {passed!r}")
        if not passed:
            failed.append(name)
    return failed


def search(domains, checks=None, evaluate=None, goals=None, pre=None):
    """Filter hard rules, compute metrics once, then rank only feasible points.

    pre and checks map reason -> predicate(row). evaluate(row) returns new fields.
    A pre failure skips evaluation. Counts can overlap across reasons.
    """
    accepted, rejected, counts = [], [], Counter()
    expanded = {k: levels(v) for k, v in domains.items()}
    with localcontext() as ctx:
        ctx.traps[Inexact] = True
        for row in points(expanded):
            failed = _failures(pre, row)
            if not failed:
                if evaluate is not None:
                    extra = evaluate(row.copy())
                    if row.keys() & extra.keys():
                        raise ValueError("computed metric shadows a parameter")
                    row.update(extra)
                failed = _failures(checks, row)
            if failed:
                counts.update(failed)
                rejected.append({"row": row, "failed": failed})
            else:
                accepted.append(row)
    return dict(tested=len(accepted) + len(rejected), feasible=accepted,
                rejected=rejected, fail_counts=dict(counts), infeasible=not accepted,
                empty_domains=[k for k, vals in expanded.items() if not vals],
                front=pareto(accepted, goals) if goals else [])


def bill(items, fixed=0, budget=None):
    """One row per pooled item. Omit pack for proportional rates, e.g. hours.

    price is per pack or per unit. min_packs and fee apply only on purchase.
    Use fixed for unconditional charges. All quantities must share units per row.
    """
    lines, total, seen = [], D(fixed), set()
    if total < 0:
        raise ValueError("negative fixed cost")
    with localcontext() as ctx:
        ctx.traps[Inexact] = True
        for item in items:
            name = item["id"]
            if name in seen:
                raise ValueError(f"aggregate duplicate item {name} before rounding")
            seen.add(name)
            qty, price = D(item["qty"]), D(item["price"])
            stock, fee = D(item.get("stock", 0)), D(item.get("fee", 0))
            need = max(D(0), qty - stock)
            if min(qty, stock, price, fee) < 0:
                raise ValueError("negative quantity or charge")
            size = D(item.get("pack", 1))
            minimum = D(item.get("min_packs", 0))
            if size <= 0 or minimum < 0 or minimum != int(minimum):
                raise ValueError("invalid pack size or minimum")
            if "pack" in item:
                units = max(int(minimum), ceildiv(need, size)) if need else 0
            elif "min_packs" in item:
                raise ValueError("min_packs requires pack")
            else:
                units = need
            applied = fee if need else D(0)
            subtotal = units * price + applied
            total += subtotal
            lines.append(dict(id=name, qty=qty, stock=stock, need=need, pack=item.get("pack"),
                              units=units, price=price, fee=applied, subtotal=subtotal,
                              remaining=stock + units * size - qty))
        cap = D(budget) if budget is not None else None
        return dict(lines=lines, fixed=D(fixed), total=total, budget=cap,
                    slack=None if cap is None else cap - total,
                    within_budget=None if cap is None else total <= cap)


def _names(value):
    if isinstance(value, str):
        return [value]
    return list(dict.fromkeys(value))


def _slot(ready, duration, resources, windows, busy):
    """Earliest common non-preemptive slot. Adjacent windows stay distinct."""
    t = ready
    while True:
        previous = t
        for resource in resources:
            if resource in windows:
                t = next((max(t, a) for a, b in windows[resource]
                          if max(t, a) + duration <= b), None)
                if t is None:
                    return None
            for a, b, _ in busy[resource]:
                if t < b and t + duration > a:
                    t = b
        if previous == t:
            return t


def schedule(tasks, windows=None, deadline=None):
    """DAG critical path, fixed reservations and greedy list scheduling.

    Same time unit and epoch throughout. A failed greedy order is not a proof of
    global infeasibility. Missing windows are unknown, never verified availability.
    """
    with localcontext() as ctx:
        ctx.traps[Inexact] = True
        return _schedule(tasks, windows or {}, deadline)


def _schedule(tasks, windows, deadline):
    windows = {r: sorted((D(a), D(b)) for a, b in w) for r, w in windows.items()}
    if any(a >= b for slots in windows.values() for a, b in slots):
        raise ValueError("empty or reversed booking interval")
    jobs, busy, loads, errors = {}, defaultdict(list), defaultdict(Decimal), []
    for job in tasks:
        name, dur = job["id"], D(job["duration"])
        if name in jobs or dur <= 0:
            raise ValueError("use unique task ids and positive durations")
        resources = _names(job.get("resources", job.get("resource", [])))
        deps = _names(job.get("after", []))
        fixed = D(job["start"]) if "start" in job else None
        release = D(job.get("release", 0))
        jobs[name] = (dur, resources, deps, fixed, release)
        for r in resources:
            loads[r] += dur
            if fixed is not None:
                end = fixed + dur
                if r in windows and not any(a <= fixed and end <= b for a, b in windows[r]):
                    errors.append(f"{name}: outside {r} window")
                for a, b, other in busy[r]:
                    if fixed < b and end > a:
                        errors.append(f"{name}: {r} overlap with {other}")
                busy[r].append((fixed, end, name))

    timeline, chains, pending = {}, {}, dict(jobs)
    while pending:
        name = next((k for k, (_, _, deps, _, _) in pending.items()
                     if all(d in chains for d in deps)), None)
        if name is None:
            raise ValueError(f"cycle or unknown predecessor for {list(pending)}")
        dur, resources, deps, fixed, release = pending.pop(name)
        length, path = max((chains[d] for d in deps), key=lambda p: p[0], default=(D(0), []))
        chains[name] = (length + dur, path + [name])
        if any(d not in timeline for d in deps):
            errors.append(f"{name}: predecessor unscheduled")
            continue
        ready = max([D(0), release] + [timeline[d]["end"] for d in deps])
        if fixed is not None:
            start = fixed
            if start < ready:
                errors.append(f"{name}: starts before ready {ready}")
        else:
            start = _slot(ready, dur, resources, windows, busy)
            if start is None:
                errors.append(f"{name}: no slot for {resources} from {ready}")
                continue
            for r in resources:
                busy[r].append((start, start + dur, name))
        timeline[name] = dict(start=start, end=start + dur, resources=resources)

    length, path = max(chains.values(), key=lambda p: p[0], default=(D(0), []))
    finish = max((v["end"] for v in timeline.values()), default=D(0)) if len(timeline) == len(jobs) else None
    slack = D(deadline) - finish if deadline is not None and finish is not None else None
    if slack is not None and slack < 0:
        errors.append(f"deadline exceeded by {slack.copy_abs()}")
    missing = [r for r in loads if r not in windows]
    return dict(critical_path=path, critical_duration=length, timeline=timeline,
                finish=finish, slack=slack, loads=dict(loads), missing_windows=missing,
                errors=errors, fits=False if errors else None if missing else True)


def _dot(x, y):
    return sum(a * b for a, b in zip(x, y))


def _inverse(matrix):
    """Gauss-Jordan with exact rational arithmetic on a small Gram matrix."""
    n = len(matrix)
    table = [row + [Fraction(i == j) for j in range(n)] for i, row in enumerate(matrix)]
    for i in range(n):
        pivot = next((j for j in range(i, n) if table[j][i]), None)
        if pivot is None:
            raise ValueError("rank deficient history: reduce degree or collect independent levels")
        table[i], table[pivot] = table[pivot], table[i]
        scale = table[i][i]
        table[i] = [v / scale for v in table[i]]
        for j in range(n):
            if j != i and table[j][i]:
                factor = table[j][i]
                table[j] = [a - factor * b for a, b in zip(table[j], table[i])]
    return [row[n:] for row in table]


def _vector(row):
    if not isinstance(row, (list, tuple)):
        row = [row]
    return [Fraction(D(x)) for x in row]


def _features(row, degree):
    values = [Fraction(1)] + row
    if degree == 2:
        values.extend(a * b for a, b in combinations_with_replacement(row, 2))
    return values


def fit(x, y, degree=1):
    """Small OLS model: intercept, main effects, then optionally squares and pairs."""
    X, Y = [_vector(r) for r in x], [Fraction(D(v)) for v in y]
    if degree not in (1, 2) or not X or not X[0] or len(X) != len(Y):
        raise ValueError("need aligned x, y and degree 1 or 2")
    if any(len(r) != len(X[0]) for r in X):
        raise ValueError("inconsistent feature count")
    design = [_features(r, degree) for r in X]
    df = len(X) - len(design[0])
    if df < 1:
        raise ValueError("no residual degrees of freedom for a prediction interval")
    cols = list(zip(*design))
    inv = _inverse([[_dot(a, b) for b in cols] for a in cols])
    rhs = [_dot(a, Y) for a in cols]
    beta = [_dot(a, rhs) for a in inv]
    errors = [v - _dot(r, beta) for v, r in zip(Y, design)]
    s2 = _dot(errors, errors) / df
    deleted = []
    for r, err in zip(design, errors):
        h = _dot(r, [_dot(a, r) for a in inv])
        if h == 1:
            break  # removing this observation loses rank
        deleted.append(err / (1 - h))
    loo = math.sqrt(_dot(deleted, deleted) / len(X)) if len(deleted) == len(X) else None
    return dict(beta=beta, inv=inv, s2=s2, degree=degree, df=df, loo_rmse=loo,
                bounds=[(min(c), max(c)) for c in zip(*X)])


def _student(df, confidence):
    """Two-sided t multiplier. t = sqrt(df)*tan(theta) gives a cos^(df-1) integral."""
    if not 0 < confidence < 1:
        raise ValueError("confidence must lie between zero and one")

    def integral(theta):
        sine, cosine = math.sin(theta), math.cos(theta)
        n = df - 1
        acc = sine if n % 2 else theta
        term = sine * (cosine ** (1 + n % 2))
        for k in range(2 + n % 2, n + 1, 2):
            acc = (term + (k - 1) * acc) / k
            term *= cosine * cosine
        return acc

    lo, hi = 0.0, math.pi / 2
    target = confidence * integral(hi)
    for _ in range(56):
        mid = (lo + hi) / 2
        if integral(mid) < target:
            lo = mid
        else:
            hi = mid
    return math.sqrt(df) * math.tan((lo + hi) / 2)


def predict(model, at, confidence=0.95):
    """Pointwise prediction interval for one new observation under iid Gaussian noise."""
    x = _vector(at)
    if len(x) != len(model["bounds"]):
        raise ValueError("prediction dimension differs from training data")
    r = _features(x, model["degree"])
    h = _dot(r, [_dot(a, r) for a in model["inv"]])
    mean = float(_dot(r, model["beta"]))
    confidence = float(confidence)
    critical = _student(model["df"], confidence)
    width = critical * math.sqrt(model["s2"] * (1 + h))
    flags = []
    if any(v < a or v > b for v, (a, b) in zip(x, model["bounds"])):
        flags.append("outside_training_range")
    if h >= 1:
        flags.append("high_leverage")
    if model["s2"] == 0:
        flags.append("zero_residual_variance_not_proof_of_certainty")
    if model["loo_rmse"] is None:
        flags.append("leave_one_out_rank_loss")
    return dict(estimate=mean, prediction_interval=[mean - width, mean + width],
                confidence=confidence, coefficients=list(map(float, model["beta"])),
                df=model["df"], residual_sd=math.sqrt(model["s2"]), t=critical,
                leverage=float(h), loo_rmse=model["loo_rmse"], warnings=flags)


def surrogate(x, y, at, degree=1, confidence=0.95):
    return predict(fit(x, y, degree), at, confidence)


def _expr(node, row):
    """Small prefix operations for CLI data. A $name references one row field."""
    if isinstance(node, str) and node.startswith("$"):
        return row[node[1:]]
    if not isinstance(node, list):
        return node
    op, *args = node
    if op == "not" and len(args) == 1:
        return not _expr(args[0], row)
    if op in ("and", "or") and args:
        return (all if op == "and" else any)(_expr(v, row) for v in args)
    if op == "if" and len(args) == 3:
        return _expr(args[1] if _expr(args[0], row) else args[2], row)
    if len(args) != 2:
        raise ValueError(f"{op}: expected two operands")
    a, b = (_expr(v, row) for v in args)
    if op in ("==", "!="):
        return _equal(a, b) if op == "==" else not _equal(a, b)
    a, b = D(a), D(b)
    funcs = {"+": Decimal.__add__, "-": Decimal.__sub__, "*": Decimal.__mul__,
             "ceildiv": ceildiv, "<": Decimal.__lt__, "<=": Decimal.__le__,
             ">": Decimal.__gt__, ">=": Decimal.__ge__}
    if op not in funcs:
        raise ValueError(f"unknown operator {op}")
    return funcs[op](a, b)


def _search_cli(domains, checks=None, derive=None, goals=None, pre=None):
    def predicates(rules):
        return {k: (lambda row, expr=v: _expr(expr, row)) for k, v in (rules or {}).items()}

    def evaluate(row):
        metrics = {}
        for k, expr in (derive or {}).items():
            metrics[k] = _expr(expr, {**row, **metrics})
        return metrics
    return search(domains, predicates(checks), evaluate, goals, predicates(pre))


def main():
    commands = dict(search=_search_cli, bill=bill, schedule=schedule, pareto=pareto,
                    layers=layers, surrogate=surrogate, violations=violations)
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'search {"domains":{"x":[1,2,3]},"checks":{"cap":["<=","$x",2]},"goals":{"x":"max"}}'
        ' | bill(items,fixed,budget) | schedule(tasks,windows,deadline) | '
        'pareto/layers(rows,goals) | surrogate(x,y,at,degree,confidence) | violations(point,domains)'))
    parser.add_argument("command", choices=list(commands))
    parser.add_argument("data", nargs="?", help="JSON object, otherwise read stdin")
    args = parser.parse_args()
    try:
        data = json.loads(args.data if args.data is not None else sys.stdin.buffer.read(),
                          parse_float=Decimal, parse_constant=D)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        result = commands[args.command](**data)
        print(json.dumps(result, default=str, allow_nan=False))
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
        parser.error(f"{args.command}: {exc}")


if __name__ == "__main__":
    main()
