"""Complete-case exploratory statistics. All effects and intervals are on one scale."""
import itertools
import math
import sqlite3
from contextlib import closing
import warnings
from functools import lru_cache

import numpy as np

try:
    from scipy import stats as sp
except (ImportError, OSError):
    sp = None


# Scalar survival functions for the NumPy-only backend. Use complementary
# tails directly for small probabilities. Incomplete beta by a continued fraction.
def _beta(a, b, x, allow_flip=True):
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    if allow_flip and x > (a + 1) / (a + b + 2):
        return 1.0 - _beta(b, a, 1.0 - x, False)
    log = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    log += a * math.log(x) + b * math.log1p(-x)
    c, d = 1., 1. / (1. - (a + b) * x / (a + 1.))
    v = d
    for k in range(1, 1001):
        z = a + 2 * k
        even = k * (b - k) * x / ((z - 1) * z)
        odd = -(a + k) * (a + b + k) * x / (z * (z + 1))
        for t in (even, odd):
            d = 1. / ((1. + t * d) or 1e-300)
            c = (1. + t / c) or 1e-300
            v *= d * c
        if abs(d * c - 1.) < 1e-13:
            return min(1., max(0., math.exp(log) * v / a))
    raise ArithmeticError("incomplete beta failed to converge")


def _tp(t, df):
    if sp is not None:
        return float(2 * sp.t.sf(abs(t), df))
    return _beta(.5 * df, .5, df / (df + t * t))


def _fp(f, d1, d2):
    if sp is not None:
        return float(sp.f.sf(f, d1, d2))
    return _beta(.5 * d2, .5 * d1, d2 / (d2 + d1 * f))


def _chi(x, df):
    if sp is not None:
        return float(sp.chi2.sf(x, df))
    if x <= 0:
        return 1.
    # Upper gamma recurrence, df positive integer.
    z = .5 * x
    a = .5 if df % 2 else 1.
    q = math.erfc(math.sqrt(z)) if df % 2 else math.exp(-z)
    while a < .5 * df:
        q += math.exp(a * math.log(z) - z - math.lgamma(a + 1))
        a += 1.
    return min(1., q)


@lru_cache(maxsize=1024)
def _critical(df):
    if sp is not None:
        return float(sp.t.ppf(.975, df))
    lo, hi = 0., 16.
    for _ in range(48):
        mid = (lo + hi) / 2
        if _tp(mid, df) > .05:
            lo = mid
        else:
            hi = mid
    return hi


def _t_ci(effect, se, df):
    half = se * _critical(df)
    return [effect - half, effect + half]


def _normal(a):
    if len(a) < 3 or np.ptp(a) == 0:
        return dict(method="unassessed (n < 3 or constant)", p=None)
    if sp is not None and len(a) <= 5000:
        w, p = sp.shapiro(a)
        return dict(method="Shapiro-Wilk", statistic=w, p=p)
    if len(a) < 30:
        return dict(method="unassessed (n < 30 without SciPy)", p=None)
    z = (a - a.mean()) / a.std()
    jb = len(a) * (np.mean(z ** 3) ** 2 + (np.mean(z ** 4) - 3.) ** 2 / 4) / 6
    return dict(method="Jarque-Bera (asymptotic)", statistic=jb, p=_chi(jb, 2))


def _summary(a, total):
    n = len(a)
    keys = ["mean", "sd", "min", "q1", "median", "q3", "max", "ci95"]
    result = dict.fromkeys(keys)
    result.update(n=n, missing=total - n)
    if n:
        result.update(zip(keys[2:7], np.percentile(a, [0, 25, 50, 75, 100])))
        result["mean"] = a.mean()
    if n > 1:
        result["sd"] = a.std(ddof=1)
        result["ci95"] = _t_ci(a.mean(), result["sd"] / math.sqrt(n), n - 1)
    return result


def _ranks(a):
    _, inverse, counts = np.unique(a, return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1.) / 2)[inverse], counts.astype(float)


def _bootstrap(draw, rng, rounds=999):
    values = np.array([draw(rng) for _ in range(rounds)])
    usable = values[np.isfinite(values)]
    if len(usable) < .8 * rounds:
        return None
    return np.percentile(usable, [2.5, 97.5]).tolist()


def _test(kind, method, n, statistic, p, name, effect, interval, ci_method, **details):
    return dict(kind=kind, method=method, n=n, statistic=statistic, p=p, effect_name=name,
                effect=effect, ci95=interval, ci_method=ci_method, **details)


def _anova(samples):
    n, k = sum(map(len, samples)), len(samples)
    mean = sum(a.sum() for a in samples) / n
    between = sum(len(a) * (a.mean() - mean) ** 2 for a in samples)
    within = sum(np.sum((a - a.mean()) ** 2) for a in samples)
    eta2 = between / (between + within) if between + within > 0 else np.nan
    if within <= 0 or n <= k:
        return None, None, eta2
    f = (between / (k - 1)) / (within / (n - k))
    return f, _fp(f, k - 1, n - k), eta2


def _rank_stats(samples):
    ranks, counts = _ranks(np.concatenate(samples))
    n = len(ranks)
    ties = 1 - np.sum(counts ** 3 - counts) / (n ** 3 - n)
    if ties <= 0:
        return np.nan, np.nan, np.nan
    sizes = np.array(list(map(len, samples)))
    sums = np.add.reduceat(ranks, np.cumsum(sizes) - sizes)
    if len(samples) == 2:
        a, b = sizes
        u = sums[0] - a * (a + 1.) / 2
        return u, 2 * u / (a * b) - 1, a * b * (n + 1) * ties / 12
    h = (12 * np.sum(sums ** 2 / sizes) / (n * (n + 1)) - 3 * (n + 1)) / ties
    h = max(0., h)
    return h, h / (n - 1), None


def _compare(samples, method, kind, rng):
    sizes = list(map(len, samples))
    n, k = sum(sizes), len(sizes)
    if min(sizes) < 2 or all(np.ptp(a) == 0 for a in samples):
        raise ValueError("n < 2 in a group or no within-group variation")
    if method in ("student", "welch"):
        a, b = samples
        na, nb = sizes
        va, vb = a.var(ddof=1), b.var(ddof=1)
        if method == "student":
            df = n - 2
            se = math.sqrt(((na - 1) * va + (nb - 1) * vb) / df * (1 / na + 1 / nb))
            label = "Student t"
        else:
            s, t = va / na, vb / nb
            df = (s + t) ** 2 / (s ** 2 / (na - 1) + t ** 2 / (nb - 1))
            se, label = math.sqrt(s + t), "Welch t"
        diff = a.mean() - b.mean()
        return _test(kind, label, n, diff / se, _tp(diff / se, df), "mean difference",
                     diff, _t_ci(diff, se, df), "two-sided t", df=df)

    stat_fun = _anova if method == "anova" else _rank_stats
    def draw(r):
        boot = [a[r.integers(0, len(a), len(a))] for a in samples]
        return stat_fun(boot)[2 if method == "anova" else 1]
    ci = _bootstrap(draw, rng)
    ci_label = "stratified percentile bootstrap (999)"
    if method == "anova":
        f, p, eta = _anova(samples)
        return _test(kind, "ANOVA", n, f, p, "eta squared", eta, ci, ci_label, df=[k-1, n-k])
    stat, effect, variance = _rank_stats(samples)
    if k > 2:
        return _test(kind, "Kruskal-Wallis", n, stat, _chi(stat, k - 1), "rank epsilon squared",
                     effect, ci, ci_label, df=k-1, p_method="tie-corrected asymptotic")
    a, b = sizes
    difference = abs(stat - a * b / 2)
    if n <= 14:
        ranks = _ranks(np.concatenate(samples))[0]
        extreme = sum(abs(sum(c) - a * (n + 1) / 2) >= difference
                      for c in itertools.combinations(ranks, a))
        p, by = extreme / math.comb(n, a), "exact permutation (ties allowed)"
    else:
        p = math.erfc(max(0., difference - .5) / math.sqrt(2 * variance))
        by = "normal approximation, ties and continuity corrected"
    return _test(kind, "Mann-Whitney U", n, stat, p, "rank-biserial r", effect, ci, ci_label,
                 p_method=by)


def _groups(out, rows, cfg, rng, infer):
    g, y = [out["selection"][key] for key in ("group", "y")]
    by = {}
    for row in rows:
        if row[g]:
            by.setdefault(row[g], []).append(row[y])
    levels = sorted(by)
    if len(levels) > 50:
        raise ValueError("more than 50 groups; verify grouping variable")
    samples = [np.array([float(t) for t in by[key] if t]) for key in levels]
    out["group_summary"] = {k: _summary(a, len(by[k])) for k, a in zip(levels, samples)}
    if len(samples) < 2 or min(map(len, samples)) < 2:
        raise ValueError("need at least two groups and two complete cases per group")
    normal = {k: _normal(a) for k, a in zip(levels, samples)}
    f, p, _ = _anova([np.abs(a - np.median(a)) for a in samples])
    out["assumptions"].update(group_normality=normal,
                              variance=dict(method="Levene (median)", statistic=f, p=p))
    if not infer:
        return
    if p is None:
        out["warnings"].append("组内绝对离差无变异，Levene 检验不可估。")
    gaussian = all((test["p"] or 0) >= .05 for test in normal.values())
    equal = p is not None and p >= .05
    method = cfg.get("group_method", "auto")
    two = len(samples) == 2
    if method == "auto":
        if two:
            method = ("student" if equal else "welch") if gaussian else "mannwhitney"
        else:
            method = "anova" if gaussian and equal else "kruskal"
    if method not in (("student", "welch", "mannwhitney") if two else ("anova", "kruskal")):
        raise ValueError("incompatible group_method or group count")
    out["assumptions"]["routing"] = dict(method=method, normal_screen=gaussian,
        equal_variance_screen=equal, override=cfg.get("group_method", "auto") != "auto")
    if not gaussian or not equal:
        out["warnings"].append("组间分布或方差前提未确认。秩检验比较分布，不能直接解释为中位数差。")
    if method == "kruskal" and min(map(len, samples)) < 5:
        out["warnings"].append("Kruskal-Wallis 小组样本不足 5，渐近 p 值可能不可靠。")
    def add(kind, selected, labels, procedure):
        test = _compare(selected, procedure, kind, rng)
        test.update(variables=[g, y], contrast=labels, sizes=list(map(len, selected)))
        out["tests"].append(test)
    add("group", samples, levels, method)
    if not two and cfg.get("pairwise", True):
        if len(samples) > 12:
            out["warnings"].append("分组超过 12，省略两两比较以控制计算量。")
            return
        for i, j in itertools.combinations(range(len(levels)), 2):
            try:
                add("pairwise", [samples[i], samples[j]], [levels[i], levels[j]],
                    "welch" if method == "anova" else "mannwhitney")
            except (ArithmeticError, ValueError) as e:
                out["warnings"].append(f"{levels[i]} vs {levels[j]}: {e}")


def _corr(a, b):
    a, b = a - a.mean(), b - b.mean()
    sa, sb = np.max(np.abs(a)), np.max(np.abs(b))
    if not sa or not sb:
        return np.nan
    a, b = a / sa, b / sb
    return np.clip((a @ b) / (np.linalg.norm(a) * np.linalg.norm(b)), -1., 1.)


def _correlations(out, data, names, rng):
    a, b = data.T
    n = len(a)
    if n < 3 or not np.ptp(a) or not np.ptp(b):
        raise ValueError("n < 3 or constant variable")
    out["assumptions"]["marginal_normality"] = {k: _normal(v) for k, v in zip(names, data.T)}
    out["warnings"].append("Pearson 线性关系与二元正态性需另核对。Spearman 仅描述单调关系。")
    for method in ["Pearson", "Spearman"]:
        def coefficient(x, y):
            if method == "Spearman":
                return _corr(_ranks(x)[0], _ranks(y)[0])
            return _corr(x, y)
        r = coefficient(a, b)
        if not np.isfinite(r):
            raise ValueError("non-finite correlation; verify scale")
        if method == "Spearman" and n <= 8:
            x, y = _ranks(a)[0], _ranks(b)[0]
            x, y = x - x.mean(), y - y.mean()
            observed = abs(x @ y)
            p = sum(abs(x @ perm) >= observed for perm in itertools.permutations(y)) / math.factorial(n)
            by = "exact permutation"
        elif method == "Spearman" and abs(r) >= 1 - 1e-14:
            # At a perfect rank match, a random pairing must preserve all tie
            # blocks. Both directions are attainable only for symmetric sizes.
            counts = _ranks(a)[1]
            tails = 1 + int(np.array_equal(counts, counts[::-1]))
            p = tails * math.exp(sum(math.lgamma(z+1) for z in counts) - math.lgamma(n+1))
            by = "exact permutation (perfect rank match)"
        else:
            p = _tp(r * math.sqrt((n-2)/(1-r*r)), n-2) if abs(r) < 1 else 0.
            by = "two-sided t" if method == "Pearson" else "asymptotic t"
        if method == "Pearson" and n > 3 and abs(r) < 1:
            z, dz = math.atanh(r), 1.959963984540054 / math.sqrt(n - 3)
            ci, how = [math.tanh(z-dz), math.tanh(z+dz)], "Fisher z"
        else:
            def draw(gen):
                ii = gen.integers(0, n, n)
                return coefficient(a[ii], b[ii])
            ci = _bootstrap(draw, rng)
            how = "paired percentile bootstrap (999)"
        out["tests"].append(_test("correlation", method, n, r, p, "r" if method == "Pearson"
            else "rho", r, ci, how, variables=names, p_method=by))


def _ols(out, data, names):
    n, k = data.shape
    if n <= k:
        raise ValueError("no residual degrees of freedom")
    x, y = data[:, :-1], data[:, -1]
    scale = x.std(axis=0)
    if not np.ptp(y) or np.any(scale == 0):
        raise ValueError("constant variable")
    design = np.column_stack((np.ones(n), (x - x.mean(axis=0)) / scale))
    coefficients, _, rank, singular = np.linalg.lstsq(design, y, rcond=None)
    if rank < k:
        raise ValueError("rank deficient design")
    residual = y - design @ coefficients
    sse, sst, df = residual @ residual, np.sum((y - y.mean())**2), n-k
    slopes = coefficients[1:] / scale
    out["ols"] = dict(variables=names, n=n, intercept=coefficients[0] - x.mean(axis=0) @ slopes,
        slopes=dict(zip(names[:-1], slopes)), r2=1-sse/sst, adjusted_r2=1-(sse/df)/(sst/(n-1)),
        residual_df=df, condition_number=singular[0]/singular[-1])
    if sse <= np.finfo(float).eps * sst:
        raise ValueError("effectively perfect fit; suppressing coefficient tests")
    q, r = np.linalg.qr(design)
    inverse = np.linalg.inv(r)
    residual2 = residual ** 2
    total = np.sum((residual2 - residual2.mean()) ** 2)
    lm = n * max(0., 1 - np.sum((residual2 - q @ (q.T @ residual2))**2)/total) if total else None
    bp = _chi(lm, k-1) if lm is not None else None
    out["assumptions"]["ols_residuals"] = dict(normality=_normal(residual),
        koenker_breusch_pagan=dict(statistic=lm, p=bp, df=k-1))
    normal_p = out["assumptions"]["ols_residuals"]["normality"]["p"]
    if normal_p is not None and normal_p < .05:
        out["warnings"].append("残差正态性检验提示偏离，检查异常点和模型形式，小样本系数推断需谨慎。")
    if bp is not None and bp < .05:
        out["warnings"].append("残差检验提示异方差，系数推断改用 HC3 近似。")
        leverage = np.sum(q ** 2, axis=1)
        if np.any(1 - leverage < 1e-10):
            raise ValueError("unit leverage; HC3 unavailable")
        influence = (inverse @ q.T) * (residual / (1 - leverage))
        se, how = np.linalg.norm(influence, axis=1), "HC3 t (approximate)"
    else:
        se, how = np.linalg.norm(inverse, axis=1) * math.sqrt(sse / df), "OLS t"
    out["warnings"].append("OLS 假定均值线性、误差独立且解释变量外生。小样本及异方差可影响区间。")
    for name, slope, err in zip(names[:-1], slopes, se[1:] / scale):
        if not err:
            out["warnings"].append(f"{name} OLS standard error zero")
            continue
        out["tests"].append(_test("ols", "OLS", n, slope/err, _tp(slope/err, df),
            "slope", slope, _t_ci(slope, err, df), how, df=df, variables=names,
            predictor=name, contrast=[name, names[-1]], se=err, r2=out["ols"]["r2"]))


def _fisher(table):
    # Two-sided probability ordering, conditioning on both margins.
    if sp is not None:
        return float(sp.fisher_exact(table)[1])
    a, b, c, d = map(int, table.ravel())
    def choose(n, k):
        return math.lgamma(n+1) - math.lgamma(k+1) - math.lgamma(n-k+1)
    def mass(i):
        return choose(a+c, i) + choose(b+d, a+b-i) - choose(a+b+c+d, a+b)
    ref = mass(a)
    return min(1., math.fsum(math.exp(x) for x in map(mass, range(max(0, a-d), min(a+b, a+c)+1))
                             if x <= ref + 1e-10))


def _contingency(out, rows, names, rng, infer):
    pairs = [tuple(row[k] for k in names) for row in rows if all(row[k] for k in names)]
    n = len(pairs)
    if not n:
        raise ValueError("no complete pairs")
    left, right = zip(*pairs)
    a, x = np.unique(left, return_inverse=True)
    b, y = np.unique(right, return_inverse=True)
    r, c = len(a), len(b)
    if min(r, c) < 2 or r*c > 400:
        raise ValueError("need at least 2 levels per field and at most 400 cells")
    def counts(i, j):
        return np.bincount(i*c + j, minlength=r*c).reshape((r, c))
    table = counts(x, y)
    expected = np.outer(table.sum(axis=1), table.sum(axis=0)) / n
    stat = np.sum((table - expected) ** 2 / expected)
    df = (r-1) * (c-1)
    out["contingency"] = dict(rows=a.tolist(), columns=b.tolist(), observed=table.tolist(),
                              expected=expected.tolist(), n=n, variables=names)
    out["assumptions"]["minimum_expected_count"] = expected.min()
    if not infer:
        return
    method, measure = "Pearson chi-square", "Pearson chi-square"
    if expected.min() >= 5:
        p, how = _chi(stat, df), "asymptotic, no continuity correction"
    elif r == c == 2:
        method, how = "Fisher exact", "two-sided conditional, probability ordering"
        p = _fisher(table)
        # Fisher tests the table probabilities; do not label chi-square as its statistic.
        stat, measure = table[0, 0], "upper left count, margins fixed"
    else:
        extreme = sum(np.sum((counts(x, rng.permutation(y))-expected)**2 / expected)
                      >= stat - 1e-12 for _ in range(1999))
        p, how = (1+extreme)/2000, "fixed-margin permutation, 1999 draws (+1)"
    if r == c == 2:
        prop = table[:, 0] / table.sum(axis=1)
        z = 1.959963984540054
        def wilson(p, size):
            delta = z * math.sqrt(p*(1-p)/size + (z/(2*size))**2)
            center = p + z*z/(2*size)
            return (center - delta)/(1+z*z/size), (center + delta)/(1+z*z/size)
        (l1, u1), (l2, u2) = [wilson(v, m) for v, m in zip(prop, table.sum(axis=1))]
        effect = prop[0] - prop[1]
        ci = [effect - math.hypot(prop[0]-l1, u2-prop[1]),
              effect + math.hypot(u1-prop[0], prop[1]-l2)]
        label, ci_method = f"P({b[0]}|{a[0]}) − P({b[0]}|{a[1]})", "Newcombe-Wilson"
    else:
        effect = math.sqrt(stat / (n * (min(r, c)-1)))
        def draw(gen):
            choice = gen.integers(n, size=n)
            t = counts(x[choice], y[choice])
            e = np.outer(t.sum(axis=1), t.sum(axis=0)) / n
            keep = e > 0
            return math.sqrt(np.sum((t[keep]-e[keep])**2 / e[keep]) / (n * (min(r,c)-1)))
        ci = _bootstrap(draw, rng)
        label, ci_method = "Cramer's V", "paired percentile bootstrap (999)"
    out["tests"].append(_test("categorical", method, n, stat, p, label, effect, ci, ci_method,
                               variables=names, statistic_name=measure, p_method=how))


def _adjust(tests, correction):
    for family in ("primary", "pairwise"):
        ordered = sorted([t for t in tests if (t["kind"] == "pairwise") == (family == "pairwise")
                          and t["p"] is not None], key=lambda t: t["p"])
        m = len(ordered)
        p = np.array([t["p"] for t in ordered])
        if correction == "holm":
            adjusted = np.maximum.accumulate(p * np.arange(m, 0, -1))
        else:
            adjusted = np.minimum.accumulate((p * m / np.arange(1, m+1))[::-1])[::-1]
        for test, adj in zip(ordered, adjusted):
            test.update(family=family, p_adjusted=min(1., float(adj)), family_size=m)


def _number(value):
    try:
        z = float(value)
        return z if math.isfinite(z) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _prepare(rows, fields, cfg, out):
    data = [dict(row) for row in rows]
    numeric, candidate, labels, codes, sequential = [], [], [], [], []
    for field in fields:
        vals = [row[field] for row in rows if row[field] != ""]
        levels = sorted(set(vals))
        values = [_number(v) for v in vals]
        if field in cfg.get("numeric", ()) or (("numeric" not in cfg) and vals and None not in values):
            invalid = values.count(None)
            if invalid:
                out["warnings"].append(f"{field}: {invalid} nonfinite/non-numeric values excluded")
                for row in data:
                    if _number(row[field]) is None:
                        row[field] = ""
            a = np.array([v for v in values if v is not None], dtype=float)
            out["descriptive"][field] = _summary(a, len(rows))
            numeric.append(field)
            unique = np.unique(a)
            if len(unique) < 2:
                continue
            integers = np.all(np.equal(unique, np.floor(unique)))
            if integers and len(unique) == len(a) and np.all(np.diff(unique) == 1):
                sequential.append(field)
            elif integers and 2 <= len(unique) <= 6 and len(a) >= 3*len(unique) and np.all(np.diff(unique) == 1):
                codes.append(field)
            else:
                candidate.append(field)
        else:
            counts = {}
            for value in vals:
                counts[value] = counts.get(value, 0) + 1
            top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:20]
            out["frequencies"][field] = dict(n=len(vals), missing=len(rows)-len(vals),
                                              distinct=len(levels), top=dict(top))
            if 2 <= len(levels) <= 12 and len(vals) >= 2*len(levels):
                labels.append(field)
    warnings_out = out["warnings"]
    if len(numeric) == 1 and not labels and sequential and len(fields) == 1:
        candidate.append(sequential.pop())
    if sequential:
        warnings_out.append("自动选列排除疑似编号（连续且唯一的整数）：" + ", ".join(sequential))
    selected = {k: cfg.get(k) for k in ("x", "y", "group", "categorical")}
    predictors = cfg.get("predictors", [])
    if not isinstance(predictors, list) or len(set(predictors)) != len(predictors):
        raise ValueError("predictors must be a list of distinct fields")
    requested = [v for v in selected.values() if v] + predictors
    for name in requested:
        if name not in fields:
            raise ValueError(f"analysis field absent: {name}")
    for name in [selected["x"], selected["y"], *predictors]:
        if name and name not in numeric:
            raise ValueError(f"analysis requires numeric field: {name}")
    if not selected["x"] and predictors:
        selected["x"] = predictors[0]
    def choose(key, pool):
        if key not in cfg and not selected[key]:
            selected[key] = next((v for v in pool if v not in selected.values() and v not in predictors), None)
    choose("group", labels + codes)
    choose("categorical", labels + codes)
    choose("y", reversed(candidate))
    choose("x", candidate)
    if selected["y"] is None and "y" not in cfg:
        choose("y", [v for v in numeric if v not in sequential])
    if selected["group"] in codes or selected["categorical"] in codes:
        warnings_out.append("低基数连续整数被视为类别，请依据字典确认编码含义。")
    used = [v for v in selected.values() if v]
    if len(set(used)) != len(used) or selected["y"] in predictors:
        raise ValueError("response, x, group and categorical roles must be distinct")
    if any(k not in cfg and selected[k] for k in selected):
        warnings_out.append("自动选列仅供探索，请核对 selection 与字典、分析单位及研究问题。")
    selected["predictors"] = predictors or ([selected["x"]] if selected["x"] else [])
    out["selection"] = selected
    return data


def _safe_json(value, notices):
    if isinstance(value, dict):
        return {k: _safe_json(v, notices) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(v, notices) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        notices.add("数值溢出或未定义的量记为 null。")
        return None
    return value


def _queries(rows, fields, numeric, queries, warnings_out):
    """Reconstruct the locked sample in memory for optional task-specific summaries."""
    def identifier(f):
        return '"' + f.replace('"','""') + '"'
    def policy(action, arg1, arg2, dbname, source):
        allowed = action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ)
        if action == sqlite3.SQLITE_FUNCTION:
            allowed = arg2.lower() not in ('load_extension','random','randomblob','changes',
                                          'total_changes','last_insert_rowid','current_timestamp',
                                          'current_time','current_date','writefile','readfile')
        return sqlite3.SQLITE_OK if allowed else sqlite3.SQLITE_DENY
    outputs = {}
    with closing(sqlite3.connect(':memory:')) as db:
        cols = ', '.join(identifier(k)+(' REAL' if k in numeric else ' TEXT') for k in fields)
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('CREATE TABLE cleaned ('+cols+')')
        db.executemany('INSERT INTO cleaned VALUES ('+','.join('?' for k in fields)+')',
                       ([r[k] or None for k in fields] for r in rows))
        db.execute('PRAGMA query_only=ON')
        db.set_authorizer(policy)
        for name, sql in queries.items():
            obj = outputs[name] = dict(sql=sql, source='cleaned.csv')
            steps = itertools.count()
            db.set_progress_handler(lambda: next(steps)>10000, 1000)
            try:
                cur = db.execute(sql)
                labels = [c[0] for c in cur.description]
                if len(set(labels))!=len(labels):
                    raise ValueError('duplicate output name, use AS')
                data = cur.fetchmany(1001)
                if len(data)>1000:
                    raise ValueError('over 1000 result rows; aggregate or narrow query')
                if any(isinstance(x,bytes) for row in data for x in row):
                    raise ValueError('BLOB result unsupported')
                obj.update(status='ok', columns=labels, n=len(data),
                           rows=[dict(zip(labels,row)) for row in data])
                if not data:
                    warnings_out.append(f'{name}: no matching records')
            except (sqlite3.Error, ValueError, TypeError) as exc:
                obj.update(status='failed', error=str(exc))
                warnings_out.append(f'{name}: query failed: {exc}')
    return outputs


def analyze(rows, fields, cfg):
    """Infer roles conservatively, then fit each requested analysis on its own complete rows."""
    correction = cfg.get("correction", "holm").lower()
    if correction not in ("holm", "bh"):
        raise ValueError("correction must be holm or bh")
    allowed = ["group", "correlation", "ols", "categorical"]
    methods = cfg.get("methods", allowed)
    if not isinstance(methods, list) or set(methods) - set(allowed):
        raise ValueError("methods must be a list drawn from " + str(allowed))
    seed = int(cfg.get("seed", 1729))
    streams = [np.random.default_rng(s) for s in np.random.SeedSequence(seed).spawn(3)]
    infer = cfg.get("independent", True)
    out = dict(descriptive={}, frequencies={}, tests=[], group_summary={}, warnings=[], n=len(rows),
               seed=seed, correction=correction, backend="SciPy" if sp is not None else "NumPy",
               assumptions=dict(independence="user-specified" if "independent" in cfg and infer else
                   ("unverified, exploratory only" if infer else "violated; inference withheld"),
                   alpha=.05, alternatives="two-sided or omnibus", missing="complete per analysis",
                   intervals="pointwise 95%; summary CI is t interval for the mean"))
    if sp is None:
        out["warnings"].append("无 SciPy，使用 NumPy 与标量分布函数，小样本正态性无法核验。")
    if "independent" not in cfg:
        out["warnings"].append("未从设计核实独立性，如有配对、重复测量或聚类，请停用独立样本推断。")
    if not infer:
        out["warnings"].append("独立性不成立，停用推断与均值区间。")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        data = _prepare(rows, fields, cfg, out)
        if cfg.get('queries'):
            try:
                out['queries'] = _queries(data,fields,out['descriptive'],cfg['queries'],out['warnings'])
            except sqlite3.Error as exc:
                out['warnings'].append('query setup failed: '+str(exc))
        x, y, g, c, predictors = [out["selection"][k] for k in ("x","y","group","categorical","predictors")]
        if y and infer:
            out["assumptions"]["response_normality"] = _normal(
                np.array([float(row[y]) for row in data if row[y]]))
        for task, names in zip(allowed, [[g,y], [x,y], predictors+[y], [g,c]]):
            if task not in methods:
                continue
            if not all(names) or len(names) < 2:
                if "methods" in cfg:
                    out["warnings"].append(f"{task}: required roles unavailable")
                continue
            try:
                if task == "group":
                    _groups(out, data, cfg, streams[0], infer)
                elif task == "categorical":
                    _contingency(out, data, names, streams[1], infer)
                elif infer:
                    array = np.array([[float(row[k]) for k in names] for row in data
                                      if all(row[k] for k in names)]).reshape((-1, len(names)))
                    if task == "ols":
                        _ols(out, array, names)
                    else:
                        _correlations(out, array, names, streams[2])
            except (ArithmeticError, ValueError, np.linalg.LinAlgError) as e:
                out["warnings"].append(f"{task}: {e}")
    if not infer:
        for key in ("descriptive", "group_summary"):
            for record in out[key].values():
                record["ci95"] = None
    notices = {str(w.message) for w in caught}
    out = _safe_json(out, notices)
    for t in out["tests"]:
        t["excluded"] = len(rows) - t["n"]
        if t["ci95"] is None or None in t["ci95"]:
            notices.add(t["method"] + " 效应区间不可估，可能有过多退化重抽样。")
        if t["n"] < 10:
            notices.add("极小样本导致区间和检验不稳定。")
        if t["p"] == 0:
            notices.add("p 为 0 表示浮点下溢或理想极限，不能解释为概率严格为零。")
        if t["ci95"] and t["ci95"][0] == t["ci95"][1]:
            notices.add("存在退化效应区间，请核查是否完全分离、完全相关或样本过小。")
    if not out["tests"]:
        notices.add("无可用推断，保留描述与限制。")
    out["warnings"].extend(sorted(notices))
    _adjust(out["tests"], correction)
    return out
