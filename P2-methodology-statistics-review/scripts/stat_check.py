#!/usr/bin/env python3
"""离线复算统计摘要。各子命令与同名函数返回同一组数据，仅供核对原文。"""
import argparse
import json
import math
import re
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from statistics import NormalDist


def _count(x, minimum=0):
    if isinstance(x, str) and re.fullmatch(r"[+]?[0-9]+", x.strip()):
        x = int(x)
    if type(x) is not int or x < minimum:
        raise ValueError(f"需要不小于 {minimum} 的整数人数或计数")
    return x


def _decimal(x):
    try:
        num = Decimal(str(x).strip())
    except InvalidOperation:
        raise ValueError(f"请提供数字，收到 {x!r}") from None
    if not num.is_finite() or abs(num.as_tuple().exponent) > 1000:
        raise ValueError("请提供有限且可计算的数值")
    return num


def _number(x):
    value = _decimal(x)
    num = float(value)
    if not math.isfinite(num) or (not num and value):
        raise ValueError("数值超出浮点范围")
    return num


def _half_unit(x):
    return Decimal("0.5").scaleb(x.as_tuple().exponent)


def _result(**values):
    if any(type(v) is float and not math.isfinite(v) for v in values.values()):
        raise ValueError("结果超出浮点范围，请先换算单位")
    underflow = [k for k in ("p", "fisher_p", "z_p") if values.get(k) == 0]
    if underflow:
        values["warning"] = f"{', '.join(underflow)} 低于数值精度，切勿按概率等于 0 报告。"
    return values


def percent(k, n, reported=None):
    """以精确分数比较显示值。传字符串保留末尾的零。"""
    k, n = _count(k), _count(n, 1)
    if k > n:
        raise ValueError("个体比例须满足 0 ≤ k ≤ n")
    pct = Fraction(100*k, n)
    matches = None
    if reported is not None:
        value = _decimal(str(reported).strip().rstrip("%％"))
        matches = abs(pct - Fraction(value)) <= Fraction(_half_unit(value))
    return dict(formula=f"100 × {k}/{n}", percent=float(pct), exact=str(pct), matches=matches,
                scope="未加权个体比例，按报告末位半单位容差核对，边界须确认舍入规则。")


def flow(total, arms=(), lost=0, excluded=0, analyzed=None):
    """以同一分析集的起始总数核分组与流失。"""
    total, lost, excluded = map(_count, (total, lost, excluded))
    counts = list(map(_count, arms))
    expected = total - lost - excluded
    return dict(formula=f"{total} − {lost} − {excluded}", total=total,
                arm_sum=sum(counts) if counts else None,
                arms_match=sum(counts) == total if counts else None,
                expected_analyzed=expected,
                flow_match=expected == _count(analyzed) if analyzed is not None else None,
                scope="分组互斥穷尽，失访与其他排除不重叠且均未进入分析。插补或意向治疗另查。")


def _beta_fraction(a, b, x):
    """Continued fraction for I_x(a,b) after factoring out x^a(1-x)^b / (a B)."""
    def safe(v):
        return v if abs(v) > 1e-280 else math.copysign(1e-280, v)

    c = 1.0
    d = 1 / safe(1 - (a+b)*x/(a+1))
    h = d
    for m in range(1, 501):
        u = a + 2*m
        for coeff in (m*(b-m)*x/((u-1)*u), -(a+m)*(a+b+m)*x/(u*(u+1))):
            d = 1 / safe(1 + coeff*d)
            c = safe(1 + coeff/c)
            h *= c*d
        if abs(c*d - 1) < 2e-14:
            return h
    raise ValueError("t 尾概率迭代未收敛，请用原统计软件复算")


def _t_p(t, df):
    # P(|T| >= |t|) = I_x(df/2, 1/2). Evaluate the smaller argument near t=0.
    if not t:
        return 1.0
    # Large df makes 1-x too small for accurate continued fractions. Integrate
    # the t density expansion around the standard normal through order df^-2.
    if df >= 1e6:
        u = abs(t)
        if u > 40:
            return 0.0
        correction = ((u**3+u)/4 + (3*u**7-7*u**5-5*u**3-3*u)/(96*df))/df
        return math.erfc(u/math.sqrt(2)) + math.sqrt(2/math.pi)*math.exp(-u*u/2)*correction
    a, b = df/2, 0.5
    r = t*t/df
    if not r:
        return 1.0
    x, y = 1/(1+r), 1.0 if math.isinf(r) else r/(1+r)
    log_scale = 2*math.log(abs(t))-math.log(df) if math.isinf(r) else math.log1p(r)
    # Large close log-gamma terms lose precision. Use their asymptotic difference.
    lg = (math.lgamma(a+b) - math.lgamma(a) if a < 500
          else 0.5*math.log(a) - 0.125/a + (1/a)**3/192)
    front = math.exp(lg - math.lgamma(b) - a*log_scale + b*math.log(y))
    if x < (a+1)/(a+b+2):
        return front * _beta_fraction(a, b, x) / a
    return 1 - front * _beta_fraction(b, a, y) / b


def ttest(n1, mean1, sd1, n2, mean2, sd2, pooled=False):
    """以各组人数、均值及样本标准差复算独立双样本 t 检验。"""
    n1, n2 = _count(n1, 2), _count(n2, 2)
    m1, m2, s1, s2 = map(_number, (mean1, mean2, sd1, sd2))
    if min(s1, s2) < 0 or max(s1, s2) == 0:
        raise ValueError("样本 SD 须非负且不能同时为零")
    if pooled:
        df = n1 + n2 - 2
        sp = math.hypot(s1*math.sqrt((n1-1)/df), s2*math.sqrt((n2-1)/df))
        se = sp*math.sqrt(1/n1 + 1/n2)
        formula = "SE = pooled SD × √(1/n1 + 1/n2), df = n1+n2−2"
    else:
        u, v = s1/math.sqrt(n1), s2/math.sqrt(n2)
        se = math.hypot(u, v)
        df = 1 / ((u/se)**4/(n1-1) + (v/se)**4/(n2-1))
        formula = "vi = SDi²/ni, SE = √(v1+v2), df = SE⁴ / Σ[vi²/(ni−1)]"
    t = (m1-m2)/se
    return _result(method="pooled" if pooled else "Welch", formula="t = (mean1−mean2)/SE, " + formula,
                   difference=m1-m2, se=se, t=t, df=df, p=_t_p(t, df),
                   scope="独立两组双侧，输入样本 SD，非 SEM。pooled 需等方差。摘要舍入会影响复算。")


def _large_fisher(a, r, u, v):
    # Normalize the hypergeometric weights at the mode to avoid giant factorials.
    # Beyond 1e-350 the omitted mass even over 2**53 cells is below float range.
    mode = (r+1)*(u+1)//(u+v+2)
    if a == mode:
        return 1.0
    cutoff = Decimal("1e-350")

    def weights(step):
        x, w = mode, Decimal(1)
        while 0 <= x+step <= r:
            if abs(x-mode) >= 1000000:
                raise ValueError("Fisher 递推范围过大，请使用专用统计软件核验")
            if step == 1:
                w = w*((u-x)*(r-x))/((x+1)*(v-r+x+1))
            else:
                w = w*(x*(v-r+x))/((u-x+1)*(r-x+1))
            if w < cutoff:
                return
            x += step
            yield x, w

    with localcontext() as ctx:
        ctx.prec = 40
        obs = next((w for x, w in weights(1 if a > mode else -1) if x == a), 0)
        if not obs:
            return 0.0
        # Allow only round-off at a tie (at most 10^6 steps with 40 digits).
        limit = obs*(1+Decimal("1e-30"))
        if limit >= 1:
            return 1.0
        total, tail = Decimal(1), Decimal(0)
        for step in (-1, 1):
            for _, w in weights(step):
                total += w
                if w <= limit:
                    tail += w
        return float(tail/total)


def _fisher(a, b, c, d):
    # Arrange the smallest margin as row 1 to minimize work. For x=0..r the
    # integer weights are C(a+c,x) C(b+d,r-x). Exact comparisons retain ties.
    if a+b > c+d:
        a, b, c, d = c, d, a, b
    if a+c > b+d:
        a, b, c, d = b, a, d, c
    if a+b > a+c:
        b, c = c, b
    r, u, v = a+b, a+c, b+d
    if r > 5000:
        return _large_fisher(a, r, u, v)
    obs = math.comb(u, a)*math.comb(v, b)
    weight = math.comb(v, r)
    total = tail = 0
    for x in range(r+1):
        total += weight
        if weight <= obs:
            tail += weight
        weight = weight*(u-x)*(r-x) // ((x+1)*(v-r+x+1))
    return tail / total


def table(a, b, c, d):
    """2×2 行优先计数，Pearson 不校正，Fisher 按概率排序取双侧尾和。"""
    a, b, c, d = map(_count, (a, b, c, d))
    n = a+b+c+d
    if n > 2**53:
        raise ValueError("表格人数超出可靠计数范围")
    rows, cols = (a+b, c+d), (a+c, b+d)
    if not min(*rows, *cols):
        raise ValueError("2×2 的每行和每列至少有一个观测")
    chi2 = n*(a*d-b*c)**2 / (math.prod(rows)*math.prod(cols))
    return _result(formula="χ² = N(ad−bc)² / [(a+b)(c+d)(a+c)(b+d)]", chi2=chi2, df=1,
                   p=math.erfc(math.sqrt(chi2/2)), min_expected=min(rows)*min(cols)/n,
                   fisher_p=_fisher(a, b, c, d),
                   scope="独立计数。p 为未作连续性校正的 Pearson 近似，稀疏时慎用。Fisher 双侧固定边际，累加概率不大于观察表的各表。")


def _reported_p(p):
    if p is None:
        return None
    match = re.fullmatch(r"(<=|>=|[<>=≤≥])?\s*(.+)", str(p).strip())
    if not match:
        raise ValueError("请输入 p 或带不等号的 p 上界或下界")
    op, value = match[1] or "=", _decimal(match[2])
    if not 0 <= value <= 1 or (op == "<" and value == 0) or (op == ">" and value == 1):
        raise ValueError("p 应在 [0,1] 内")
    return op, value


def _conflict(reported, alpha, contains, boundary):
    if boundary or not reported:
        return None
    op, value = reported
    if op == "=" and abs(value-alpha) <= _half_unit(value):
        return None
    if (op in ("=", "<", "<=", "≤") and value < alpha) or (op == "<" and value == alpha):
        return contains
    if (op in ("=", ">", ">=", "≥") and value > alpha) or (op == ">" and value == alpha):
        return not contains
    return None


def _z_check(z, reported):
    if z is None:
        return {}
    value = abs(_decimal(z))
    error = _half_unit(value)

    def two_sided(x):
        return math.erfc(_number(x)/math.sqrt(2))

    compatible = None
    if reported:
        op, given = reported
        lo, hi = two_sided(value+error), two_sided(max(0, value-error))
        if op == "=":
            compatible = lo <= given+_half_unit(given) and hi >= given-_half_unit(given)
        elif op in ("<", "<=", "≤"):
            compatible = lo < given if op == "<" else lo <= given
        else:
            compatible = hi > given if op == ">" else hi >= given
    return dict(z_p=two_sided(value), z_p_match=compatible)


def ci(estimate, low, high, ratio=False, p=None, level=0.95, z=None):
    """同口径 Wald 区间反算双侧 z 检验，非 Wald 仅供线索。"""
    point, lo, hi, level = map(_decimal, (estimate, low, high, level))
    if not 0 < level < 1 or lo >= hi or (ratio and min(point, lo) <= 0):
        raise ValueError("需 0 < level < 1、下限 < 上限，比值及其区间须为正")
    null = 1 if ratio else 0
    transform = math.log if ratio else float
    x, l, h = (transform(_number(v)) for v in (point, lo, hi))
    alpha = 1 - level
    if not 0 < float(alpha)/2 < 0.5 or h <= l:
        raise ValueError("置信水平或区间宽度超过浮点精度")
    se = (h-l) / (-2*NormalDist().inv_cdf(float(alpha)/2))
    if not se:
        raise ValueError("区间太窄，请换算单位后重试")
    z_est = x/se
    # A common midpoint may exist after rounding if the two ranges overlap.
    dx, dl, dh = map(_half_unit, (point, lo, hi))
    if ratio:
        symmetric = (max(0, point-dx)**2 <= (lo+dl)*(hi+dh)
                     and (point+dx)**2 >= max(0, lo-dl)*max(0, hi-dh))
    else:
        symmetric = abs(2*point-lo-hi) <= 2*dx+dl+dh
    contains = lo <= null <= hi
    reported = _reported_p(p)
    return _result(method="log-Wald" if ratio else "Wald", level=float(level), null=null,
                   formula="SE = (U−L)/(2 z[1−α/2]), z = estimate/SE。比值先取自然对数。",
                   contains_null=contains, inside=lo <= point <= hi, symmetric=symmetric, se=se,
                   z=z_est, p=math.erfc(abs(z_est)/math.sqrt(2)), **_z_check(z, reported),
                   conflict=_conflict(reported, alpha, contains, null in (lo, hi)),
                   scope="仅同模型、同对比、同校正的双侧反演可核阈值冲突。对称性及报告 z 与 p 的兼容性容许末位舍入。若不对称或非 Wald，勿据反算 p 判错。")


def power(effect, n=None, alpha=0.05, target=0.8):
    """独立等大两组的标准化均差，正态近似估计计划人数及双侧把握度。"""
    d, alpha, target = map(_number, (effect, alpha, target))
    if not d or not 0 < alpha < target < 1:
        raise ValueError("标准化均差不可为零，需 0 < alpha < target < 1")
    normal = NormalDist()
    critical = -normal.inv_cdf(alpha/2)
    required = max(1, math.ceil(2*((critical + normal.inv_cdf(target))/d)**2))
    size = required if n is None else _count(n, 1)
    shift = abs(d)*math.sqrt(size/2)
    achieved = normal.cdf(shift-critical) + normal.cdf(-shift-critical)
    return dict(formula="n = ceil(2 × [(z[1−α/2]+z[target])/d]²)", effect=d,
                alpha=alpha, target=target, n_per_group=required, evaluated_n_per_group=size,
                power=achieved, scope="两组等大、独立、双侧 z 近似。d 为计划均差/共同 SD。未计失访与聚类，勿据观察效应反推效能。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(func, args):
        child = commands.add_parser(func.__name__, help=func.__doc__, description=func.__doc__)
        for name in args.split():
            child.add_argument(name)
        child.set_defaults(func=func)
        return child

    command(percent, "k n").add_argument("reported", nargs="?", help="报告百分数，如 32.0")
    f = command(flow, "total")
    f.add_argument("arms", nargs="*", help="各组人数")
    f.add_argument("--lost", default=0)
    f.add_argument("--excluded", default=0)
    f.add_argument("--analyzed")
    command(ttest, "n1 mean1 sd1 n2 mean2 sd2").add_argument("--pooled", action="store_true")
    command(table, "a b c d")
    c = command(ci, "estimate low high")
    c.add_argument("--ratio", action="store_true", help="比值以 1 为零效应，按 log 尺度反算")
    c.add_argument("--p", help="原文 p 或带引号的不等式，如 '<0.05'")
    c.add_argument("--z", help="原文 z，独立核对其双侧 p")
    c.add_argument("--level", default=0.95, help="置信水平，默认 0.95")
    z = command(power, "effect")
    z.add_argument("--n", help="评估把握度的每组人数，默认使用估算人数")
    z.add_argument("--alpha", default=0.05)
    z.add_argument("--target", default=0.8)
    args = vars(parser.parse_args())
    func = args.pop("func")
    args.pop("command")
    try:
        result = func(**args)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (ArithmeticError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
