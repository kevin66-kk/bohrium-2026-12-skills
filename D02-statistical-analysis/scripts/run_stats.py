"""One analysis per directory. The config saved with the output is replayable."""
import argparse
import csv
import io
import itertools
import json
import math
import platform
import sqlite3
import warnings as pywarnings
from collections import defaultdict
from html import escape
from pathlib import Path
import numpy as np
from inspect_sources import load_source, number, is_missing

try:
    import scipy
    import scipy.stats as st
except (ImportError, OSError):
    st = None

rng = None
Z = 1.959963984540054


def plain(x):
    if isinstance(x, (list, tuple, np.ndarray)):
        return [plain(v) for v in x]
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, np.generic):
        x = x.item()
    return None if isinstance(x, float) and not math.isfinite(x) else x


def interval(values):
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    return np.quantile(x, [.025, .975]).tolist() if len(x) else None


# Regularized incomplete beta via a continued fraction for the NumPy-only route.
def ibeta(a, b, x):
    if x <= 0 or x >= 1:
        return float(x >= 1)
    if x > (a+1)/(a+b+2):
        return 1-ibeta(b, a, 1-x)
    front = math.exp(math.lgamma(a+b)-math.lgamma(a)-math.lgamma(b)
                     + a*math.log(x) + b*math.log1p(-x))
    c, d = 1., 1/(1-(a+b)*x/(a+1))
    h = d
    for i in range(1, 501):
        j = a+2*i
        for u in (i*(b-i)*x/((j-1)*j), -(a+i)*(a+b+i)*x/(j*(j+1))):
            d = 1/((1+u*d) or 1e-300)
            c = (1+u/c) or 1e-300
            h *= c*d
        if abs(c*d-1) < 2e-14:
            break
    return max(0., min(1., h*front/a))


def t_p(t, df):
    return float(2*st.t.sf(abs(t), df)) if st else ibeta(df/2, .5, df/(df+t*t))


def t_crit(df):
    if st:
        return float(st.t.ppf(.975, df))
    lo, hi = 0., 32.
    for _ in range(60):
        m = (lo+hi)/2
        if t_p(m, df) > .05:
            lo = m
        else:
            hi = m
    return hi


def f_p(F, df1, df2):
    return float(st.f.sf(F, df1, df2)) if st else ibeta(df2/2, df1/2, df2/(df2+df1*F))


def chi_p(x, df):
    if st:
        return float(st.chi2.sf(x, df))
    # Integer df: recurse from shape 1/2 or 1 for the gamma survival function.
    a, z = (.5 if df % 2 else 1.), x/2
    p = math.erfc(math.sqrt(z)) if df % 2 else math.exp(-z)
    while a < df/2 and z:
        p += math.exp(a*math.log(z)-z-math.lgamma(a+1))
        a += 1
    return min(p, 1.)


def normality(x):
    if not st or len(x) < 3 or np.ptp(x) == 0:
        return dict(method="unavailable", statistic=None, p=None)
    fn = st.shapiro if len(x) <= 5000 else st.normaltest
    s, p = fn(x)
    return dict(method="Shapiro-Wilk" if fn == st.shapiro else "D'Agostino K²",
                statistic=float(s), p=float(p) if np.isfinite(p) else None)


def adjust(tests):
    families = defaultdict(list)
    for t in tests:
        t.update(p_holm=None, p_bh=None)
        if t['p'] is not None and np.isfinite(t['p']):
            families[t['family']].append(t)
    for rows in families.values():
        rows.sort(key=lambda r: r['p'])
        m, holm, bh = len(rows), 0., 1.
        for i, t in enumerate(rows):
            t['p_holm'] = holm = max(holm, min(1., (m-i)*t['p']))
        for i in reversed(range(m)):
            t = rows[i]
            t['p_bh'] = bh = min(bh, m*t['p']/(i+1))


def ranks(x):
    if st:
        return st.rankdata(x)
    _, idx, counts = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(counts)-(counts-1)/2)[idx]


def corr(x, y):
    a, b = x-x.mean(), y-y.mean()
    scale = math.sqrt(float(a@a)*float(b@b))
    return float(np.clip((a@b)/scale, -1, 1)) if scale else np.nan


def association(x, y, label, B, warnings):
    n = len(x)
    if n < 3 or min(np.ptp(x), np.ptp(y)) == 0:
        warnings.append("有效对 n < 3 或列零方差，相关和回归不可估。")
        return {}, []
    df = n-2
    a = x-x.mean()
    sxx = a@a
    slope = float(a@(y-y.mean())/sxx)
    intercept = float(y.mean()-slope*x.mean())
    e = y-(intercept+slope*x)
    h = 1/n+a*a/sxx
    r = corr(x, y)
    rx, ry = ranks(x), ranks(y)
    rho = corr(rx, ry)
    boot = []
    for _ in range(B):
        idx = rng.integers(n, size=n)
        u, v = x[idx], y[idx]
        if np.ptp(u) and np.ptp(v):
            d = u-u.mean()
            boot.append([corr(u, v), corr(ranks(u), ranks(v)), d@(v-v.mean())/(d@d)])
    if len(boot) < .9*B:
        warnings.append("部分重抽样为常数而不可估，Bootstrap 区间不稳定。")
    ci = [interval([row[i] for row in boot]) for i in range(3)]
    fisher = None
    if n > 3 and abs(r) < 1:
        fisher = np.tanh(np.arctanh(r)+np.array([-1, 1])*Z/math.sqrt(n-3))
    else:
        warnings.append("n≤3 或完全相关，Fisher z 区间不可估。")
    # Rank permutations keep ties intact. Exact over permutations of labels for tiny n.
    if n <= 8:
        p_s = sum(abs(corr(rx, np.array(v))) >= abs(rho)-1e-13
                  for v in itertools.permutations(ry))/math.factorial(n)
        sp_method = "exact permutation"
    elif n < 500 or not st:
        p_s = (1+sum(abs(corr(rx, rng.permutation(ry))) >= abs(rho)-1e-13
                     for _ in range(B)))/(B+1)
        sp_method = "permutation +1"
    else:
        p_s = float(st.spearmanr(x, y).pvalue)
        sp_method = "asymptotic t"
    def result(method, stat, p, effect, value, bounds, kind, bci, dof):
        return dict(method=method, contrast=label, statistic=stat, df=dof, p=p,
                    effect=effect, estimate=value, ci95=bounds, ci_method=kind,
                    bootstrap_ci95=bci, family="association",
                    direction="正 / positive" if value > 0 else "负 / negative" if value < 0 else "0")
    t = r*math.sqrt(df/(1-r*r)) if abs(r) < 1 else None
    pearson_p = t_p(t, df) if t is not None else 0.
    tests = [
        result("Pearson", r, pearson_p, "r", r, fisher if fisher is not None else ci[0],
               "Fisher z" if fisher is not None else "bootstrap", ci[0], df),
        result("Spearman", rho, p_s, "rho", rho, ci[1], "bootstrap", ci[1],
               df if sp_method == "asymptotic t" else None)]
    tests[1]['p_method'] = sp_method
    diagnostics = dict(r_squared=r*r, adjusted_r_squared=1-(1-r*r)*(n-1)/df,
                       slope=slope, intercept=intercept, bootstrap_valid=len(boot),
                       max_leverage=max(h), residual_normality=None, koenker_bp=None, hc3_se=None)
    if max(h) >= 1-1e-12 or np.linalg.norm(e) < 1e-12*np.linalg.norm(y-y.mean()):
        warnings.append("完全拟合或杠杆值为一，HC3 与残差推断不可用。")
        return diagnostics, tests
    bp = corr(x, e*e)
    if math.isfinite(bp):
        diagnostics["koenker_bp"] = dict(statistic=n*bp*bp, df=1, p=chi_p(n*bp*bp, 1))
        if diagnostics["koenker_bp"]["p"] < .05:
            warnings.append("残差提示异方差，报告 HC3 并核查影响点。")
    diagnostics["residual_normality"] = normality(e)
    se = math.sqrt(float(np.sum((a*e/(1-h))**2)))/sxx
    diagnostics["hc3_se"] = se
    if se > 0:
        tests.append(result("OLS HC3", slope/se, t_p(slope/se, df), "slope", slope,
                            [slope-t_crit(df)*se, slope+t_crit(df)*se], "HC3 t", ci[2], df))
    else:
        warnings.append("HC3 标准误为零，斜率检验不可估。")
    return diagnostics, tests


def fisher_sparse(table, B):
    """Two-sided conditional test. Sum tables as or less probable, fixed margins."""
    if table.shape == (2, 2) and st:
        return "Fisher exact", float(st.fisher_exact(table)[1]), None
    rows, cols = table.sum(1).tolist(), table.sum(0).tolist()
    n = sum(rows)
    lf = [math.lgamma(i+1) for i in range(n+1)]
    base = sum(lf[i] for i in rows+cols)-lf[n]
    observed = sum(lf[i] for i in table.flat)
    visits = 0

    def visit(i, j, rem, c, score):
        nonlocal visits
        visits += 1
        if visits > 100000:
            raise OverflowError
        if i == len(rows)-1:
            score += sum(lf[k] for k in c)
            return math.exp(base-score) if score >= observed-1e-9 else 0.
        if j == len(c)-1:
            if rem > c[j]:
                return 0.
            return visit(i+1, 0, rows[i+1], c[:j]+[c[j]-rem], score+lf[rem])
        return math.fsum(visit(i, j+1, rem-k, c[:j]+[c[j]-k]+c[j+1:], score+lf[k])
                         for k in range(max(0, rem-sum(c[j+1:])), min(rem, c[j])+1))
    try:
        p = visit(0, 0, rows[0], cols, 0.)
        return "Fisher exact", min(1., p), None
    except OverflowError:
        a = np.repeat(np.arange(len(rows)), rows)*len(cols)
        b = np.repeat(np.arange(len(cols)), cols)
        logfact = np.array(lf)
        hits = sum(logfact[np.bincount(a+rng.permutation(b))].sum() >= observed-1e-9
                   for _ in range(B))
        p = (1+hits)/(1+B)
        return "Fisher Monte Carlo", p, math.sqrt(p*(1-p)/(B+1))


def contingency(x, y, label, B, warnings):
    a, b = list(dict.fromkeys(x)), list(dict.fromkeys(y))
    if len(x) < 3 or min(len(a), len(b)) < 2 or max(len(a), len(b)) > 50:
        warnings.append("样本不足、单一类别或类别过多，先核对分类口径。")
        return {}, []
    m = np.zeros((len(a), len(b)), dtype=int)
    for u, v in zip(x, y):
        m[a.index(u), b.index(v)] += 1
    n = int(m.sum())
    expected = np.outer(m.sum(1), m.sum(0))/n
    df = (len(a)-1)*(len(b)-1)
    chi = float(np.sum((m-expected)**2/expected))
    diag = dict(row_levels=a, column_levels=b, observed=m, expected=expected,
                row_totals=m.sum(1), row_proportions=m/m.sum(1)[:, None],
                pearson_chi2=chi, df=df, min_expected=expected.min())
    if expected.min() < 5:
        method, p, se = fisher_sparse(m, B)
        if se is not None:
            diag["mc_se"] = se
            warnings.append("固定边际枚举过大，改报 Fisher 条件模拟 p 及模拟标准误。")
    else:
        method, p = "Pearson chi-square", chi_p(chi, df)
    v = math.sqrt(chi/n/(min(m.shape)-1))
    sampled = rng.multinomial(n, m.ravel()/n, size=B).reshape(B, *m.shape)
    exp = sampled.sum(1)[:, None, :]*sampled.sum(2)[:, :, None]/n
    ok = exp.min(axis=(1, 2)) > 0
    vb = np.sqrt(np.sum((sampled[ok]-exp[ok])**2/exp[ok], axis=(1, 2))/n/(min(m.shape)-1))
    diag["bootstrap_valid"] = len(vb)
    if len(vb) < .9*B:
        warnings.append("稀疏列联表重抽样有空边际，仅用有效重抽样，区间可能不稳定。")
    # For Fisher the observed conditional table probability is the ordering statistic.
    logprob = (sum(math.lgamma(int(z)+1) for z in itertools.chain(m.sum(0), m.sum(1)))
               - math.lgamma(n+1) - sum(math.lgamma(int(z)+1) for z in m.flat))
    test = dict(method=method, contrast=label, statistic=chi if method.startswith("Pearson") else math.exp(logprob),
                statistic_name="chi-square" if method.startswith("Pearson") else "conditional table probability",
                df=df if method.startswith("Pearson") else None, p=p, effect="Cramer's V",
                estimate=v, ci95=interval(vb), ci_method="bootstrap", family="primary",
                direction="无方向 / unsigned")
    if m.shape == (2, 2):
        if m.min() == 0:
            warnings.append("存在零格或完全分离，原始比值可能无界。OR/RR 仅给全格加 0.5 的敏感性估计。")
        correction = .5 if m.min() == 0 else 0.
        u, w, z, q = m.ravel()+correction
        test.update(reference=a[1], exposed=a[0], event=b[0], continuity_added=correction)
        for name, ratio, var in [
            ("OR", u*q/(w*z), 1/u+1/w+1/z+1/q),
            ("RR", u/(u+w)/(z/(z+q)), 1/u-1/(u+w)+1/z-1/(z+q))]:
            test[name] = dict(estimate=ratio, ci95=ratio*np.exp(np.array([-1, 1])*Z*math.sqrt(var)),
                              ci_method="log Wald")
    return diag, [test]


def _signed_rank(d):
    d = d[d != 0]
    r = ranks(abs(d))
    score = np.sign(d) @ r
    return r, score, score / r.sum() if len(r) else np.nan


def _u_score(x, y):
    y = np.sort(y)
    return (y.searchsorted(x).sum() + y.searchsorted(x, 'right').sum()) / 2


def _kruskal(arrays):
    n = np.array(list(map(len, arrays)))
    r = ranks(np.concatenate(arrays))
    N = len(r)
    ss = np.sum((r - r.mean())**2)
    if not ss:
        return np.nan
    sums = np.add.reduceat(r, np.r_[0, n.cumsum()[:-1]])
    # Between-group SS / total rank SS automatically accounts for ties.
    return (N - 1) * np.sum(n * (sums / n - r.mean())**2) / ss


def _sumsquares(arrays):
    n = np.array(list(map(len, arrays)))
    m = np.array([a.mean() for a in arrays])
    v = np.array([a.var(ddof=1) for a in arrays])
    return n, m, v, n @ ((m - np.average(m, weights=n))**2), (n - 1) @ v


def _anova_effect(arrays):
    n, m, v, between, within = _sumsquares(arrays)
    total = between + within
    if not total:
        return np.nan, np.nan
    mse = within / (n.sum() - len(n))
    return between / total, (between - (len(n) - 1) * mse) / (total + mse)


def _hedges(x, y):
    df = len(x) + len(y) - 2
    pooled = math.sqrt(((len(x)-1)*x.var(ddof=1) + (len(y)-1)*y.var(ddof=1)) / df)
    J = math.exp(math.lgamma(df / 2) - 0.5 * math.log(df / 2) - math.lgamma((df - 1) / 2))
    return J * (x.mean() - y.mean()) / pooled if pooled else np.nan


def group_tests(groups, paired, B, warnings):
    labels, data = list(groups), [np.asarray(x, dtype=float) for x in groups.values()]
    k, N = len(data), sum(map(len, data))
    diag = dict(sizes=dict(zip(labels, map(len, data))))
    tests = []
    if k < 2 or (paired and k != 2) or any(len(x) < 3 for x in data):
        warnings.append('需要至少两组，每组 n≥3，配对限两组 / insufficient groups or n < 3')
        return diag, tests
    if paired and len(data[0]) != len(data[1]):
        warnings.append('配对未对齐 / unequal paired lengths')
        return diag, tests
    if any(np.ptp(x) == 0 for x in data):
        warnings.append('组内零方差 / constant group')
        if not paired:
            return diag, tests
    if paired and np.ptp(data[0] - data[1]) == 0:
        warnings.append('差值零方差 / constant paired differences')
        return diag, tests
    samples = {'difference': data[0] - data[1]} if paired else dict(zip(labels, data))
    diag['normality'] = {a: normality(x) for a, x in samples.items()}
    ps = [(v or {}).get('p') for v in diag['normality'].values()]
    extreme = []
    for a, x in samples.items():
        q1, q3 = np.quantile(x, [.25, .75])
        if min(x) < q1 - 3*(q3-q1) or max(x) > q3 + 3*(q3-q1):
            extreme.append(a)
    diag['outside_3iqr'] = extreme
    ranks = bool(extreme) or any(p is not None and p < .05 for p in ps)
    if None in ps:
        warnings.append('正态性未知，勿据此断言正态 / normality unavailable')
    if not paired:
        _, _, _, b, w = _sumsquares([abs(x - np.median(x)) for x in data])
        F = (b / (k - 1)) / (w / (N - k)) if w else None
        p = f_p(F, k-1, N-k) if F is not None else None
        diag['levene'] = dict(center='median', statistic=F, df=[k-1, N-k], p=p)
        equal = p is not None and p >= .05 and None not in ps and st is not None
        if p is None:
            warnings.append('绝对离差组内无变异，Levene 不可估 / Levene undefined')

    def boot(arrays, fn):
        vals = [fn([rng.choice(x, len(x)) for x in arrays]) for _ in range(B)]
        valid = np.isfinite(vals).sum()
        if valid < .9*B:
            warnings.append(f'有效自举次数 {valid}/{B}，区间可能不稳定 / degenerate draws')
        return dict(ci95=interval(vals), ci_method='percentile bootstrap', bootstrap_valid=int(valid))

    def emit(method, stat, df, p, effect, value, ci, family='primary', pair=None, **kw):
        contrast = 'omnibus' if pair is None else f'{labels[pair[0]]} − {labels[pair[1]]}'
        direction = 'omnibus' if pair is None else ('positive' if value > 0 else 'negative' if value < 0 else 'zero')
        tests.append(dict(method=method, contrast=contrast, statistic=stat, df=df, p=p,
                          effect=effect, estimate=value, family=family, direction=direction, **ci, **kw))

    if paired:
        d = data[0] - data[1]
        n = len(d)
        if ranks or st is None:
            r, score, rb = _signed_rank(d)
            if len(r) < 3:
                warnings.append('非零差值不足三对 / fewer than 3 nonzero differences')
                return diag, tests
            if len(r) <= 40:
                # Conditional exact sign randomization, including tied absolute differences.
                counts = np.array([1], dtype=np.int64)
                for h in (2*r).astype(int):
                    counts = np.pad(counts, (0, h)) + np.pad(counts, (h, 0))
                p = counts[abs(np.arange(len(counts)) - r.sum()) >= abs(score)].sum() / 2**len(r)
                mode = 'exact signs'
            else:
                p = math.erfc(abs(score) / math.sqrt(2 * (r @ r)))
                mode = 'normal approximation, tied ranks'
            emit('Wilcoxon signed-rank', (r.sum() - abs(score))/2, None, p, 'rank-biserial', rb,
                 boot([d], lambda a: _signed_rank(a[0])[2]), pair=(0, 1), nonzero=len(r), p_method=mode)
        else:
            m, se, df = d.mean(), d.std(ddof=1) / math.sqrt(n), n-1
            def dz(a):
                sd = a[0].std(ddof=1)
                return a[0].mean()/sd if sd else np.nan
            emit('Paired t', m/se, df, t_p(m/se, df), 'Cohen dz', dz([d]), boot([d], dz),
                 pair=(0, 1), difference=m, difference_ci95=[m-t_crit(df)*se, m+t_crit(df)*se])
        return diag, tests

    def permutation(arrays, fn, observed):
        pooled = np.concatenate(arrays)
        cuts = np.cumsum(list(map(len, arrays)))[:-1]
        more = sum(fn(np.split(rng.permutation(pooled), cuts)) >= observed - 1e-12 for _ in range(B))
        return (more + 1) / (B + 1)

    if k > 2:
        if ranks:
            H = _kruskal(data)
            asymptotic = st is not None and min(map(len, data)) >= 5
            p = st.chi2.sf(H, k-1) if asymptotic else permutation(data, _kruskal, H)
            emit('Kruskal-Wallis', H, k-1, p, 'epsilon2', H/(N-1),
                 boot(data, lambda a: _kruskal(a)/(N-1)), eta2_H=(H-k+1)/(N-k),
                 p_method='chi-square approximation' if asymptotic else 'permutation')
        else:
            n, m, v, b, w = _sumsquares(data)
            mse = w / (N-k)
            if equal:
                F, df2 = b / (k-1) / mse, N-k
                qcrit = st.studentized_range.ppf(.95, k, df2)
            else:
                weights = n / v
                S = np.sum((1 - weights / weights.sum())**2 / (n - 1))
                F = (weights @ ((m - np.average(m, weights=weights))**2)
                     / (k-1) / (1 + 2*(k-2)*S/(k*k-1)))
                df2 = (k*k-1)/(3*S)
            eta, omega = _anova_effect(data)
            emit('One-way ANOVA' if equal else 'Welch ANOVA', F, [k-1, df2], f_p(F, k-1, df2),
                 'eta2', eta, boot(data, lambda a: _anova_effect(a)[0]), omega2=omega)
    for i, j in itertools.combinations(range(k), 2):
        x, y = data[i], data[j]
        n, m = len(x), len(y)
        family = 'posthoc' if k > 2 else 'primary'
        if ranks or (st is None and k == 2):
            U = _u_score(x, y)
            def delta(a):
                return 2*_u_score(*a)/(n*m)-1
            permute = st is None or (min(n,m) <= 8 and len(np.unique(np.r_[x,y])) < n+m)
            if not permute:
                p = st.mannwhitneyu(x, y, alternative='two-sided', method='auto').pvalue
            else:
                p = permutation([x, y], lambda a: abs(delta(a)), abs(delta([x, y])))
            emit('Mann-Whitney U', U, None, p, 'Cliff delta', delta([x, y]),
                 boot([x, y], delta), family if ranks else 'sensitivity', (i, j),
                 p_method='permutation' if permute else 'SciPy auto')
            if k > 2:
                continue
        d = x.mean() - y.mean()
        g = _hedges(x, y)
        ci = boot([x, y], lambda a: _hedges(*a))
        if equal and not ranks:
            df = N-k
            se = math.sqrt((mse if k > 2 else ((n-1)*x.var(ddof=1)+(m-1)*y.var(ddof=1))/df)*(1/n+1/m))
            t = d/se
            more = {}
            if k > 2:
                q = abs(t)*math.sqrt(2)
                h = qcrit*se/math.sqrt(2)
                more = dict(p_tukey=st.studentized_range.sf(q, k, df), simultaneous_ci95=[d-h, d+h])
            emit('Tukey HSD' if k > 2 else 'Student t', q if k > 2 else t, df, t_p(t, df),
                 'Hedges g', g, ci, family, (i, j), difference=d,
                 difference_ci95=[d-t_crit(df)*se, d+t_crit(df)*se], **more)
            if k > 2:
                continue
        a, b = x.var(ddof=1)/n, y.var(ddof=1)/m
        df = (a+b)**2 / (a*a/(n-1) + b*b/(m-1))
        se = math.sqrt(a+b)
        emit('Welch t', d/se, df, t_p(d/se, df), 'Hedges g', g, ci,
             'sensitivity' if ranks or equal else family, (i, j), difference=d,
             difference_ci95=[d-t_crit(df)*se, d+t_crit(df)*se])
    tests.sort(key=lambda t: t['family'] == 'sensitivity')
    return diag, tests


DEFAULTS = dict(table=None, sql=None, mode="auto", group=None, x=None, y=None, key=None,
                dedup="keep", missing=[], unit=None, x_unit=None, note="", bootstrap=999, plot=False)
CHARTS = {
    "compare": "组别为横轴，原单位为纵轴。箱线叠加抖动散点，检查离群和重叠 / box + points",
    "paired": "连接同一对象两次测量，并检查差值分布 / paired trajectories",
    "association": "散点加拟合线，核对残差对拟合值图的趋势、扇形与影响点 / scatter & residuals",
    "contingency": "计数热图标注分母，比较行内比例 / count heatmap and row proportions",
    "describe": "展示原始点、箱线或直方图；注明单位及有效例数 / raw observations"
}


def select(c, rows, src, warnings):
    meta = src["columns"]
    mode, g, x, y = (c[k] for k in ("mode", "group", "x", "y"))
    # Exclude explicit keys and apparent running indices from automatic measurement choices.
    numeric, cats, coded, indices = [], [], [], []
    for f, d in meta.items():
        if c["key"] == f:
            continue
        size = len(rows)-d["missing"]
        if not size:
            continue
        small = 2 <= d["unique"] <= min(12, size//2)
        if d["numeric"] >= .75*size:
            v = [number(row[f], c["missing"]) for row in rows]
            v = [t for t in v if t is not None]
            integer = all(z.is_integer() for z in v)
            if len(v) > 2 and integer and all(b-a == 1 for a, b in zip(v, v[1:])):
                indices.append(f)
            else:
                numeric.append(f)
                if small and integer and d["unique"] <= min(8, size//3):
                    coded.append(f)
        elif small and d["inferred"] == "text":
            cats.append(f)
    if indices:
        warnings.append(f"疑似连续编号，自动选列时后置 {indices}，请核对。")
    measures = [k for k in numeric if k not in coded] + coded + indices
    if mode == "auto":
        if x is not None:
            mode = "association"
        elif g is not None or (cats and measures) or (coded and len(measures) > 1 and not cats):
            mode = "compare"
        elif len(cats) >= 2:
            mode = "contingency"
        elif len(measures) >= 2:
            mode = "association"
        else:
            mode = "describe"
    def first(keys, *exclude):
        return next((k for k in keys if k not in exclude), None)
    if mode == "compare":
        g = g or first(cats+coded, y)
        y = y or first(measures, g)
        needed = [g, y]
    elif mode in ("paired", "association", "contingency"):
        choices = cats+coded if mode == "contingency" else measures
        x = x or (g if mode == "contingency" else None) or first(choices, y)
        y = y or first(choices, x)
        needed = [x, y]
        g = None
    else:
        needed = [y] if y else []
    guessed = [k for k in needed if k and k not in (c["group"], c["x"], c["y"])]
    if guessed:
        warnings.append(f"探索性自动选列 {guessed}，需以字典、独立性与研究问题确认。")
    invalid = any(k not in meta for k in needed) or len(set(needed)) != len(needed)
    if invalid:
        warnings.append(f"字段缺失、重复或无法识别 {needed}，仅给可用描述。")
        mode, g, x, y = "describe", None, None, None
    targets = ([] if mode == "contingency" else
               [x, y] if mode in ("association", "paired") else
               [y] if y else measures)
    if mode in ("describe", "compare") and not y:
        targets = targets or [k for k, d in meta.items() if d["numeric"]]
    design = dict(mode=mode, group=g, x=x, y=y, unit=c["unit"], x_unit=c["x_unit"],
                  targets=targets, exploratory=bool(guessed), note=c["note"])
    return design, invalid


def reconcile(rows, c, warnings):
    key, policy = c["key"], c["dedup"]
    seen, duplicates, conflicts, no_key = {}, [], set(), []
    if (key and key not in (rows[0] if rows else {})) or (policy == "key" and not key):
        warnings.append("主键字段不可用，未按键去重，停止推断。")
        return [], [], list(range(1, len(rows)+1))
    for i, row in enumerate(rows, 1):
        if key and is_missing(row[key], c["missing"]):
            no_key.append(i)
            continue
        if key:
            v = str(row[key]).strip()
            if v in seen and row != rows[seen[v]-1]:
                conflicts.add(v)
            seen.setdefault(v, i)
    if key:
        repeats = len(rows)-len(no_key)-len(seen)
        if repeats or no_key:
            warnings.append(f"键 {key!r} 重复多出 {repeats} 行，冲突键 {len(conflicts)} 个，缺键 {len(no_key)} 行。")
    seen, kept, blocked = set(), [], []
    for i, row in enumerate(rows, 1):
        if policy == "key" and (is_missing(row[key], c["missing"]) or str(row[key]).strip() in conflicts):
            blocked.append(i)
            continue
        signature = json.dumps(row, ensure_ascii=False, sort_keys=True)
        if policy != "keep" and signature in seen:
            duplicates.append(i)
        else:
            kept.append((i, row))
        seen.add(signature)
    return kept, duplicates, blocked


def summarize(field, group, values, unit, warnings):
    bad = [i for i, v, invalid in values if invalid]
    valid = [(i, v) for i, v, _ in values if v is not None]
    n = len(valid)
    out = dict(field=field, group=group, unit=unit, n=n, missing=len(values)-n, invalid=len(bad),
               mean=None, sd=None, median=None, q1=None, q3=None, iqr=None, min=None, max=None,
               skewness=None, kurtosis=None, mean_ci95=None, outlier_rows=[], fences=None)
    if not n:
        warnings.append(f"{field!r} / {group!r} 无有效数值。")
        return out
    a = np.array([v for i, v in valid])
    q1, med, q3 = np.quantile(a, [.25, .5, .75])
    out.update(mean=a.mean(), median=med, q1=q1, q3=q3, iqr=q3-q1, min=a.min(), max=a.max())
    if n > 1:
        sd = a.std(ddof=1)
        out["sd"] = sd
        if sd > 0 and n >= 3:
            z = (a-a.mean())/sd
            out["skewness"] = n*np.sum(z**3)/((n-1)*(n-2))
            if n >= 4:
                out["kurtosis"] = (n*(n+1)*np.sum(z**4)/(n-1)-3*(n-1)**2)/((n-2)*(n-3))
            delta = t_crit(n-1)*sd/math.sqrt(n)
            out["mean_ci95"] = [a.mean()-delta, a.mean()+delta]
    if n >= 4:
        lo, hi = q1-1.5*(q3-q1), q3+1.5*(q3-q1)
        out["fences"] = [lo, hi]
        out["outlier_rows"] = [i for i, v in valid if v < lo or v > hi]
        if out["outlier_rows"]:
            warnings.append(f"{field!r} / {group!r} 有 {len(out['outlier_rows'])} 个 IQR 标记，保留并核查。")
    return out


def analyze(config):
    global rng
    rng = np.random.default_rng(42)
    c = {**DEFAULTS, **config}
    c["input"] = str(Path(c["input"]).resolve())
    rows, src = load_source(c["input"], c["table"], c["sql"], c["missing"])
    warnings = list(src["warnings"])
    if not st:
        warnings.append("SciPy unavailable，正态检验缺失。使用 NumPy 特殊函数展开、秩置换或稳健路线。")
    d, invalid = select(c, rows, src, warnings)
    mode, g, x, y, targets = (d[k] for k in ("mode", "group", "x", "y", "targets"))
    if targets and not c["unit"]:
        warnings.append("单位未确认，仅按原始数值尺度探索，不能换算或判断实际阈值。")
    if c["dedup"] == "keep" and src["duplicates"]:
        warnings.append("重复保留，不能据行相同认定同一对象；独立性与有效样本量待核。")
    kept, removed, blocked = reconcile(rows, c, warnings)
    entries, invalids, absent = [], defaultdict(list), defaultdict(list)
    used, excluded, records = [], list(blocked), []
    cats = [g] if mode == "compare" else [x, y] if mode == "contingency" else []
    if mode == "describe" and g and g in src["columns"]:
        cats = [g]
        targets = [k for k in targets if k != g]
        d["targets"] = targets
    strata = defaultdict(list)
    for i, raw in kept:
        row, bad = {}, set()
        for k in cats+targets:
            v = raw.get(k)
            if is_missing(v, c["missing"]):
                row[k] = None
                absent[k].append(i)
            elif k in cats:
                row[k] = str(v).strip()
            else:
                row[k] = number(v, c["missing"])
                if row[k] is None:
                    bad.add(k)
                    invalids[k].append(i)
        entries.append((i, row, bad))
        if g and row.get(g) is not None:
            strata[row[g]].append(entries[-1])
        valid = (any(row.get(k) is not None for k in targets) if mode == "describe"
                 else all(v is not None for v in row.values()))
        if valid:
            records.append(row)
            used.append(i)
        else:
            excluded.append(i)
    for k, ids in invalids.items():
        warnings.append(f"{k!r} 非空但无法按纯数值解析 {len(ids)} 条，计入不可用；请核对单位及编码。")
    for k, ids in absent.items():
        warnings.append(f"{k!r} 缺失 {len(ids)} 条，按分析所需字段排除，不填零。")
    flow = dict(raw=len(rows), duplicates_removed=len(removed), excluded=len(excluded), used=len(used))
    cleaning = dict(policy=c["dedup"], key=c["key"], duplicate_rows=removed, key_exclusions=blocked,
                    invalid_rows=invalids, missing_rows=absent, excluded_rows=sorted(excluded),
                    used_rows=used, locator="1-based source data record / query order",
                    outlier_rule="retain outside 1.5 IQR, n>=4")
    desc, diag, tests = [], {}, []
    parts = [(None, entries)]
    if len(strata) <= 50:
        parts.extend(strata.items())
    else:
        warnings.append("分组水平超过 50，暂停分组描述，核对 ID 和分组列。")
        invalid = True
    B = int(c["bootstrap"])
    with pywarnings.catch_warnings(record=True) as caught, np.errstate(all="ignore"):
        pywarnings.simplefilter("once")
        try:
            for name, subset in parts:
                for k in targets:
                    unit = (c["x_unit"] or (c["unit"] if mode == "paired" else None)) if k == x else c["unit"]
                    desc.append(summarize(k, name, [(i, r[k], k in bad) for i, r, bad in subset],
                                          unit, warnings))
            if not records:
                warnings.append("无有效分析记录。")
            elif mode == "compare":
                if len(strata) > 12:
                    warnings.append("组数超过 12，请核对设计，预先指定对比以控制多重性与运行预算。")
                else:
                    groups = {k: np.array([r[y] for _, r, _ in subset if r[y] is not None])
                              for k, subset in strata.items()}
                    diag, tests = group_tests(groups, False, B, warnings)
            elif mode == "paired":
                if c["unit"] and c["x_unit"] and c["unit"] != c["x_unit"]:
                    warnings.append("配对单位不同，须有依据地统一后再分析。")
                elif c["key"] and len({str(rows[i-1][c["key"]]).strip() for i in used
                                      if not is_missing(rows[i-1][c["key"]], c["missing"])}) != len(used):
                    warnings.append("配对键缺失或重复，先按对象和时间对齐。")
                else:
                    pairs = {k: np.array([r[k] for r in records]) for k in (x, y)}
                    diag, tests = group_tests(pairs, True, B, warnings)
            elif mode in ("association", "contingency"):
                u, v = [r[x] for r in records], [r[y] for r in records]
                if mode == "association":
                    diag, tests = association(np.array(u), np.array(v), f"{y} ~ {x}", B, warnings)
                else:
                    diag, tests = contingency(u, v, f"{x} × {y}", B, warnings)
            adjust(tests)
            for t in tests:
                ci, p = t["ci95"], t["p"]
                if ci and p is not None and t["effect"] in ("Hedges g", "Cohen dz", "Cliff delta", "rank-biserial", "rho", "r"):
                    if (ci[0] > 0 or ci[1] < 0) != (p < .05):
                        warnings.append(f"{t['method']} {t['contrast']} 的效应区间与原始检验阈值判断不同，"
                                        "估计对象或构造方法有别，结合匹配区间和重抽样稳定性解释。")
        except (ArithmeticError, ValueError, TypeError, np.linalg.LinAlgError) as e:
            invalid = True
            warnings.append(f"推断失败，核对数值范围和假设 {type(e).__name__}: {e}")
        warnings.extend(str(w.message) for w in caught)
    incomplete = invalid or not records or (mode != "describe" and not tests) or any(
        t["ci95"] is None or t["p"] is None for t in tests)
    if mode == "association" and len(tests) < 3:
        incomplete = True
    versions = dict(python=platform.python_version(), numpy=np.__version__,
                    scipy=scipy.__version__ if st else "unavailable", sqlite=sqlite3.sqlite_version)
    return plain(dict(config=c, source=src, design=d, flow=flow, cleaning=cleaning, analysis_rows=records,
                      descriptive=desc, tests=tests, diagnostics=diag, chart=CHARTS[mode], seed=42,
                      versions=versions, status="partial" if incomplete else "success",
                      warnings=list(dict.fromkeys(warnings))))


def cleaned_csv(s):
    data = io.StringIO(newline="")
    writer = csv.writer(data, lineterminator="\n")
    keys = list(s["analysis_rows"][0]) if s["analysis_rows"] else []
    locator = "_record"
    while locator in keys:
        locator += "_"
    writer.writerow([locator]+keys)
    for i, row in zip(s["cleaning"]["used_rows"], s["analysis_rows"]):
        writer.writerow([i]+[row[k] for k in keys])
    return data.getvalue()



def cell(value):
    if value is None:
        return "—"
    s = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return escape(s, quote=False).replace("|", r"\|").replace("\n", " ")


def render(s):
    d, f, src = s["design"], s["flow"], s["source"]
    def details(data):
        return ["- "+k.replace("_", " ")+" = "+cell(v) for k, v in data.items() if v is not None]
    lines = ["# 统计核对报告 / Statistical report", "",
             f"**{s['status']}** · {cell(src['path'])} · SHA-256 {src['sha256']}",
             "", "查询 / Query " + cell(src["sql"]), "", "### 设计 / Design", "", *details(d),
             "", f"原始 {f['raw']} − 重复移除 {f['duplicates_removed']} − 其他排除 {f['excluded']} "
             f"= 分析记录 {f['used']} / included. 策略 {s['cleaning']['policy']}，"
             "不填补，1.5 IQR 仅标记。逐行定位见 stats_results.json 的 cleaning。",
             "", "## 描述 / Descriptive", "",
             "去重及键审核后逐列统计。missing 含 invalid。SD 用 n−1，线性分位数，校正偏度与超额峰度。"
             "均值区间为 t 近似，重尾小样本慎用。", ""]
    if s["descriptive"]:
        cols = "field group unit n missing invalid mean sd median q1 q3 iqr min max skewness kurtosis mean_ci95".split()
        lines.extend([" | ".join(cols), " | ".join(["---"]*len(cols))])
        for row in s["descriptive"]:
            lines.append(" | ".join(cell(row[k]) for k in cols))
    lines += ["", "## 假设与诊断 / Diagnostics", "", *details(s["diagnostics"]),
              "", "## 推断 / Inference", ""]
    sense = {"positive": "正向", "negative": "负向", "zero": "零", "omnibus": "整体差异，无方向"}
    for t in s["tests"]:
        p = t.get("p_tukey", t["p_holm"])
        key = "Tukey" if "p_tukey" in t else "Holm"
        verdict = ("无法检验 / unavailable" if p is None else
                   "达到统计阈值 / statistically significant" if p < .05 else
                   "证据不足以拒绝原假设 / insufficient evidence against the null")
        lines += [f"### {cell(t['method'])} · {cell(t['contrast'])} ({t['family']})", ""]
        if "difference" in t:
            lines += [f"均值差 / Mean difference = {t['difference']} {cell(d['unit'])}，"
                      f"95% t CI {cell(t['difference_ci95'])}。", ""]
        if t["method"] == "OLS HC3":
            lines += [f"X 每增加一个单位，Y 的线性拟合变化量 / Fitted change in Y per unit X "
                      f"({cell(d['unit'])}/{cell(d['x_unit'])})", ""]
        direction = t["direction"]
        if direction in sense:
            direction = sense[direction]+" / "+direction
        lines += [f"**{cell(t['effect'])} = {t['estimate']}** ({direction})，"
                  f"95% CI {cell(t['ci95'])} ({t['ci_method']})。", "",
                  f"statistic = {cell(t['statistic'])} · df = {cell(t['df'])} · p = {cell(t['p'])} · "
                  f"Holm = {cell(t['p_holm'])} · BH = {cell(t['p_bh'])}", "",
                  f"{key} p = {cell(p)}，α=0.05，{verdict}。", ""]
        lines += details({k: v for k, v in t.items() if k not in
                         ("effect", "estimate", "direction", "method", "contrast", "ci95", "ci_method",
                          "statistic", "df", "p", "p_holm", "p_bh", "p_tukey", "family",
                          "difference", "difference_ci95")}) + [""]
    if not s["tests"]:
        lines += ["仅报告描述或诊断，未作推断 / No inference.", ""]
    lines += ["同族内报告原始 p、Holm 和 BH。敏感性分析不替换主检验。总体差异不定位具体组对。"
              "置信区间描述参数估计的精度，不能当作个体范围。显著性不保证实际意义，"
              "未达阈值不代表等效。需核对独立性、测量单位、混杂与领域阈值，不能据此断言因果。",
              "", "CIs quantify parameter uncertainty, not individual spread. Check dependence, confounding "
              "and practical thresholds. No causal or equivalence claim.",
              "", "## 图表与待核事项 / Checks", "", s["chart"], ""]
    lines += ["- "+cell(w) for w in s["warnings"]]
    lines += ["", f"seed={s['seed']} · B={s['config']['bootstrap']} · {cell(s['versions'])}", ""]
    return "\n".join(lines)


def figure(s):
    """Deterministic standalone SVG without GUI, font caches or external libraries."""
    d, rows = s["design"], s["analysis_rows"]
    mode, g, x, y = (d[k] for k in ("mode", "group", "x", "y"))
    pic = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 940 490">',
           '<rect width="100%" height="100%" fill="#fafbf9"/>',
           '<g font-family="sans-serif" font-size="13" fill="#173451">']
    def line(x1, y1, x2, y2, col="#62778b"):
        pic.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{col}"/>')
    def label(a, b, v, anchor="middle"):
        pic.append(f'<text x="{a}" y="{b}" text-anchor="{anchor}">{escape(str(v))}</text>')
    def dot(a, b):
        pic.append(f'<circle cx="{a:.2f}" cy="{b:.2f}" r="3" fill="#00786f" opacity=".55"/>')
    def scale(data, start, end):
        lo, hi = min(data), max(data)
        return lambda v: start+(end-start)*((v-lo)/(hi-lo) if hi != lo else .5)
    def axis(vals, left, right):
        fn = scale(vals, 416, 66)
        line(left, 55, left, 428)
        line(left, 428, right, 428)
        for z in np.unique(np.linspace(min(vals), max(vals), 5)):
            label(left-8, fn(z)+4, f"{z:.4g}", "end")
        return fn
    unit = d["unit"] or "?"
    if mode == "association":
        u, v = [r[x] for r in rows], [r[y] for r in rows]
        dia = s["diagnostics"]
        fitted = [dia.get("intercept", 0)+dia.get("slope", 0)*a for a in u]
        for j, (xx, yy, title, name) in enumerate([
                (u, v, f"{y} ({unit})", f"{x} ({d['x_unit'] or '?'})"),
                (fitted, [b-a for a, b in zip(fitted, v)], "Residual", "Fitted")]):
            if j and "slope" not in dia:
                break
            left = 90+460*j
            label(left+173, 31, title)
            label(left+173, 478, name)
            X = scale(xx, left+6, left+340)
            Y = axis(yy+([0] if j else fitted if "slope" in dia else []), left, left+350)
            for z in np.unique(np.linspace(min(xx), max(xx), 4)):
                label(X(z), 448, f"{z:.4g}")
            for a, b in zip(xx, yy):
                dot(X(a), Y(b))
            if "slope" in dia:
                a, b = np.argmin(xx), np.argmax(xx)
                line(X(xx[a]), Y(0 if j else fitted[a]), X(xx[b]), Y(0 if j else fitted[b]), "#b24412")
    elif mode == "contingency":
        diag = s["diagnostics"]
        label(470, 26, f"{x} × {y} · counts")
        if "observed" in diag:
            m = diag["observed"]
            w, h = 740/len(m[0]), 360/len(m)
            for j, v in enumerate(diag["column_levels"]):
                label(155+w*(j+.5), 66, v)
            for i, group in enumerate(diag["row_levels"]):
                label(146, 85+h*(i+.5), group, "end")
                for j, n in enumerate(m[i]):
                    pic.append(f'<rect x="{155+j*w}" y="{80+i*h}" width="{w}" height="{h}" '
                               f'fill="#008878" opacity="{.6*n/max(map(max,m))}"/>')
                    label(155+w*(j+.5), 85+h*(i+.5), n)
        else:
            label(470, 245, "Insufficient categories or unsupported dimensions")
    else:
        if mode == "paired":
            series = {k: [r[k] for r in rows] for k in (x, y)}
            title = f"Paired ({unit})"
        elif mode == "compare":
            series = defaultdict(list)
            for r in rows:
                series[r[g]].append(r[y])
            title = f"{y} ({unit}) by {g}"
        else:
            field = next(k for k in d["targets"] if any(r[k] is not None for r in rows))
            series = {field: [r[field] for r in rows if r[field] is not None]}
            title = f"{field} ({unit})"
        label(470, 30, title)
        Y = axis(list(itertools.chain.from_iterable(series.values())), 100, 910)
        width = 800/len(series)
        if mode == "paired":
            for r in rows:
                line(300, Y(r[x]), 700, Y(r[y]), "#b4c8cc")
        for j, (name, vs) in enumerate(series.items()):
            a = 100+width*(j+.5)
            label(a, 452, name)
            label(a, 473, f"n={len(vs)}")
            for i, v in enumerate(vs):
                dot(a if mode == "paired" else a+min(64, width*.6)*((i*.618034)%1-.5), Y(v))
            if mode != "paired":
                q, med, p = np.quantile(vs, [.25, .5, .75])
                w = min(25, width/4)
                for z in (q, p, med):
                    line(a-w, Y(z), a+w, Y(z), "#b24412")
                for u in (a-w, a+w):
                    line(u, Y(q), u, Y(p), "#b24412")
                for z, extreme in [(q, min(v for v in vs if v >= q-1.5*(p-q))),
                                   (p, max(v for v in vs if v <= p+1.5*(p-q)))]:
                    line(a, Y(z), a, Y(extreme))
                    line(a-w/3, Y(extreme), a+w/3, Y(extreme))
    return "\n".join(pic+["</g></svg>", ""])


def main():
    ap = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--out", type=Path, default=Path("/app/output"))
    ap.add_argument("--mode", choices=["auto", *CHARTS])
    for name in ("input", "group", "x", "y", "unit", "x-unit", "key", "note", "table", "sql"):
        ap.add_argument("--"+name)
    ap.add_argument("--missing", action="append")
    ap.add_argument("--dedup", choices=["keep", "exact", "key"])
    ap.add_argument("--bootstrap", type=int)
    ap.add_argument("--plot", action="store_true")
    ap.add_argument("--merge", action="store_true", default=False, help="write result.json and audit")
    ap.add_argument("--case", type=Path, default=None)
    ap.add_argument("--extra", type=Path, default=None)
    opts = vars(ap.parse_args())
    plan = opts.pop("plan", None)
    config = json.loads(plan.read_text(encoding="utf-8-sig")) if plan else {}
    out, merge = opts.pop("out"), opts.pop("merge")
    case, extra = opts.pop("case"), opts.pop("extra")
    config.update(opts)
    if not config.get("input") or set(config)-set(DEFAULTS)-{"input"}:
        ap.error("require --input and known plan keys")
    if config.get("mode", "auto") not in ("auto", *CHARTS) or config.get("dedup", "keep") not in ("keep", "key", "exact"):
        ap.error("invalid mode or dedup")
    if int(config.get("bootstrap", 999)) < 99:
        ap.error("use at least 99 resamples")
    if Path("/input").resolve() in (out.resolve(), *out.resolve().parents):
        ap.error("read-only /input")
    names = ["stats_results.json", "stats_report.md", "cleaned.csv", "verification.svg", "result.json", "audit.json"]
    protected = [Path(p).resolve() for p in (plan, case, extra, config["input"]) if p]
    if any((out/k).resolve() in protected or (out/k).is_symlink()
           or ((out/k).exists() and (out/k).stat().st_nlink > 1) for k in names):
        ap.error("unsafe output path")
    out.mkdir(parents=True, exist_ok=True)
    s = analyze(config)
    for name, text in [(names[0], json.dumps(s, ensure_ascii=False, indent=2, allow_nan=False)+"\n"),
                       (names[1], render(s)), (names[2], cleaned_csv(s))]:
        (out/name).write_text(text, encoding="utf-8", newline="")
    if s["config"]["plot"] and s["analysis_rows"]:
        (out/names[3]).write_text(figure(s), encoding="utf-8", newline="")
    print(json.dumps(dict(status=s["status"], design=s["design"], flow=s["flow"],
                          methods=[t["method"] for t in s["tests"]], warnings=s["warnings"][:8]),
                     ensure_ascii=False))
    if merge:
        import audit_stats_output as audit
        return audit.main(["--out", str(out), "--merge"] + (["--case", str(case)] if case else [])
                          + (["--extra", str(extra)] if extra else []))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
