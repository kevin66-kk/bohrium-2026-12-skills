#!/usr/bin/env python3
"""Deterministic screening of observed tables, instrument traces and paired results."""
import argparse
from collections import Counter, defaultdict
from itertools import combinations, groupby
import json
import math
from pathlib import Path
import re
from statistics import fmean, median, stdev
import sys

sys.dont_write_bytecode = True
from scan_experiment import family, number, sha256, sources, tables, write_work_json

try:
    import numpy as np
except ImportError:
    np = None

RULES = {
    "screen": "n>=4; |0.67448975*(v-median)/MAD|>3.5 or outside Q1,Q3 +/- 1.5 IQR (3 IQR outer); linear quantiles. Zero scales skipped.",
    "flat": ">=3 consecutive points spanning <=1% of observed range. An exact repeated maximum is only a clipping candidate.",
    "turn": "sign reversal beyond 0.1% of range per step; ties skipped. Not a mechanistic inflection.",
    "break": "ordered x, n>=8; two independent OLS windows >=max(3,ceil(0.15n)) each; SSE reduction>=50%; exploratory.",
    "initial": "OLS on first max(3,ceil(0.1n)) contiguous points, capped at n. No intercept constraint.",
    "area": "signed trapezoids over adjacent valid points only, acquisition order. No baseline correction.",
    "sd": "sample SD, denominator n-1. Rows, points and folds are not independent replicates.",
}
ROLES = {
    "sample": "sample|sampleid|sampleno|specimen|specimenid|subject|id|样本|样本号|样品|试件|编号|试样",
    "batch": "batch|lot|批次|批号|批",
    "group": "group|condition|treatment|arm|组别|分组|组|条件|处理组",
    "channel": "channel|sensor|ch|通道|传感器",
    "well": "well|position|孔位|孔号",
    "replicate": "replicate|rep|repeat|重复|平行|重复序号",
    "split": "split|fold|partition|划分|折|折数",
    "endpoint": "metric|indicator|endpoint|指标|指标名",
    "estimator": "estimator|model|algorithm|模型|估计器|算法",
    "seed": "seed|randomstate|种子",
}
X = re.compile(r"^(?:x$|time|step|cycle|index$|distance|deflection|displacement|strain|extension|position|dose|concentration|wavelength|duration|day|hour|时间|位移|挠度|应变|浓度|周期|波长|剂量|温度)", re.I)
SIGNAL = re.compile(r"force|load|stress|response|signal|voltage|intensity|力|载荷|荷载|响应|强度|电压", re.I)
CONTROL = re.compile(r"^(?:control|ctrl|baseline|blank|reference|placebo|对照|空白|基准)(?:组|\b|$)", re.I)
CENSOR = re.compile(r"^\s*(?:[<>≤≥]|over(?:load|flow|.?range)?\b|sat(?:urat\w*)?\b|ol\b|ovr?\b|超限|超量程|饱和)", re.I)


def role(name):
    key = re.sub(r"[\s_.#-]", "", name).lower()
    return next((k for k, pat in ROLES.items() if re.fullmatch("(?:" + pat + ")(?:id|no|number|号|编号)?", key)), None)


def stats(values):
    """Sample summary and auditable screening cutoffs, including degenerate scales."""
    v = sorted(values)
    n = len(v)
    if not n:
        return {"n": 0}
    def quantile(p):
        i, w = divmod((n - 1) * p, 1)
        i = int(i)
        return v[i] * (1 - w) + v[min(i+1, n-1)] * w
    med = median(v)
    mad = median(abs(y - med) for y in v)
    q1, q3 = quantile(.25), quantile(.75)
    iqr = q3 - q1
    return dict(n=n, mean=fmean(v), sd=stdev(v) if n >= 2 else None, min=v[0],
                max=v[-1], span=v[-1] - v[0], median=med, mad=mad, q1=q1, q3=q3,
                inner=[q1 - 1.5*iqr, q3 + 1.5*iqr], outer=[q1 - 3*iqr, q3 + 3*iqr])


def screen(values, summary):
    if len(values) < 4:
        return
    s = summary
    eps = 1e-12 * max(abs(s["min"]), abs(s["max"]))
    for i, y in enumerate(values):
        diff = y - s["median"]
        z = .67448975 * diff / s["mad"] if s["mad"] > eps else None
        flags = ["MAD"] if z is not None and abs(z) > 3.5 else []
        if s["q3"] - s["q1"] > eps:
            for key in ("outer", "inner"):
                if y < s[key][0] or y > s[key][1]:
                    flags.append(key)
                    break
        # Do not turn a collapsed distribution into an infinite score.
        if not flags and z is None and s["q3"] - s["q1"] <= eps and abs(diff) > eps:
            flags.append("zero_scale_review")
        if flags:
            yield i, dict(value=y, deviation=diff, z=z, flags=flags, reference=s, threshold=RULES["screen"])


def fit(x, y):
    if len(x) < 2:
        return None
    mx, my = fmean(x), fmean(y)
    dx = [u - mx for u in x]
    ssx = math.fsum(u*u for u in dx)
    if not ssx:
        return None
    b = math.fsum(u*(v-my) for u, v in zip(dx, y))/ssx
    return b


def bend(x, y, rows):
    """Linear time two-line SSE scan, translation invariant, no break through missing values."""
    n = len(y)
    if n < 8:
        return None
    mx, my = fmean(x), fmean(y)
    a, b = [t-mx for t in x], [v-my for v in y]
    if np is not None and n > 256:
        u, v = np.asarray(a), np.asarray(b)
        sums = np.cumsum([u, v, u*u, u*v, v*v], axis=1).T.tolist()
    else:
        sums = []
        acc = [0.] * 5
        for u, v in zip(a, b):
            acc = [p+q for p, q in zip(acc, (u, v, u*u, u*v, v*v))]
            sums.append(acc)
    def segment(s, k):
        sx, sy, xx, xy, yy = s
        var = xx - sx*sx/k
        if var <= 0:
            return math.inf, None
        cov = xy - sx*sy/k
        return max(0, yy-sy*sy/k-cov*cov/var), cov/var
    total = sums[-1]
    base = segment(total, n)[0]
    if not math.isfinite(base) or base <= 1e-10*total[-1]:
        return None
    low = max(3, math.ceil(.15*n))
    best = .5*base
    result = None
    for i in range(low, n-low+1):
        left = sums[i-1]
        a1, b1 = segment(left, i)
        a2, b2 = segment([v-u for u, v in zip(left, total)], n-i)
        if a1+a2 <= best:
            best = a1+a2
            result = dict(rows=rows[i-1:i+1], x=x[i-1:i+1], slopes=[b1, b2],
                          sse_reduction=1-best/base)
    return result


def runs(indices):
    for _, g in groupby(enumerate(indices), lambda pair: pair[1]-pair[0]):
        yield [pair[1] for pair in g]


def shape(x, y, rows, gaps):
    n = len(y)
    span = max(y)-min(y)
    dx = [b-a for a, b in zip(x, x[1:])]
    ordered = n >= 2 and (all(d > 0 for d in dx) or all(d < 0 for d in dx))
    sign, flips, turns, flats = 0, 0, [], []
    start, lo, hi = 0, y[0], y[0]
    up = down = 0
    for i in range(1, n+1):
        if i == n or i in gaps or max(hi, y[i])-min(lo, y[i]) > .01*span:
            if i-start >= 3:
                flats.append(dict(rows=[rows[start], rows[i-1]], x=[x[start], x[i-1]], n=i-start, range=[lo, hi]))
            if i == n:
                break
            start, lo, hi = i, y[i], y[i]
        lo, hi = min(lo, y[i]), max(hi, y[i])
        if i in gaps:
            sign = 0
            continue
        diff = y[i]-y[i-1]
        d = 1 if diff > .001*span else -1 if diff < -.001*span else 0
        up += int(d > 0)
        down += int(d < 0)
        if d and sign and d != sign:
            flips += 1
            if len(turns) < 12:
                turns.append(dict(row=rows[i-1], x=x[i-1], value=y[i-1], type="max" if sign > 0 else "min"))
        sign = d or sign
    return dict(x_range=[min(x), max(x)], first=y[0], terminal=y[-1], delta=y[-1]-y[0],
                ordered_x=ordered, steps_up=up, steps_down=down,
                monotonicity=(up-down)/(up+down) if up+down else None,
                slope=fit(x, y) if ordered else None, turns=turns, turn_count=flips,
                plateau=flats[:8], plateau_count=len(flats),
                breakpoint=bend(x, y, rows) if ordered and not gaps else None)


def names(args, columns):
    return [s.strip() for a in args or [] for s in ([a] if a in columns else a.split(",")) if s.strip()]


def window_fit(x, y, rows, limits):
    points = [(a, b, r) for a, b, r in zip(x, y, rows) if limits[0] <= a <= limits[1]]
    out = dict(interval=limits, n=len(points), method="OLS with intercept, inclusive x interval")
    if points:
        u, v, pos = zip(*points)
        out["rows"] = list(pos)
        slope = fit(u, v)
        if slope is not None:
            intercept = fmean(v)-slope*fmean(u)
            sse = math.fsum((a*slope+intercept-b)**2 for a,b in zip(u,v))
            mean = fmean(v)
            sst = math.fsum((b-mean)**2 for b in v)
            out.update(slope=slope, intercept=intercept, r2=1-sse/sst if sst else None, sse=sse)
    return out


def metadata(lines):
    kv = {}
    for line in lines:
        for key, val in re.findall(r"([\w -]+?)\s*[:=：|]\s*([^,;|\t]+)", str(line)):
            if role(key):
                kv[role(key)] = val.strip()
    return kv


def identify(table, args, suffix, count):
    cols, rows = table["columns"], table["rows"]
    known = {c: role(c) for c in cols if role(c)}
    numeric = [c for j, c in enumerate(cols) if c not in known and any(number(v[j]) is not None for _, v in rows)]
    groups = names(args.group, cols) or [c for c in cols if known.get(c) in ("batch", "group", "estimator", "channel", "endpoint")]
    xs = [c for c in numeric if X.search(c)]
    trace = args.mode == "traces" or (
        args.mode == "auto" and suffix in (".csv", ".txt", ".tsv", ".asc", ".dat")
        and not set(known.values()).intersection({"estimator", "split", "well", "endpoint"})
        and ((count >= 2 and len(numeric) >= 2 and (xs or not known))
             or (xs and any(SIGNAL.search(c) for c in numeric) and len(rows) >= 8))
        and not any(len({str(v[cols.index(c)]) for _, v in rows}) > 1
                    for c in known if known[c] in ("sample", "replicate", "group", "batch", "channel")))
    axis = args.x or (xs[0] if xs else (numeric[0] if trace and len(numeric)>1 else None))
    metrics = names(args.y, cols) or [c for c in numeric if c != axis and c not in groups]
    return known, groups, axis, metrics, trace


def address(index, row):
    letters = ""
    while index:
        index, n = divmod(index-1, 26)
        letters = chr(65+n) + letters
    return letters + str(row)


def auto_mean_mappings(tabs):
    """Only infer unambiguous, two-column pairs within a single workbook."""
    readings, reports = defaultdict(list), defaultdict(list)
    for name, tab in tabs.items():
        cols = tab["columns"]
        if len(cols) != 2 or not tab["header_row"] or tab.get("repeated_headers"):
            continue
        keys = [i for i, c in enumerate(cols) if role(c) in {"group", "sample", "batch", "well", "channel"}]
        if len(keys) != 1:
            continue
        ki = keys[0]
        key, field = cols[ki], cols[1-ki]
        counts = Counter((type(v[ki]), str(v[ki])) for _, v in tab["rows"])
        labels = {k for typ, k in counts if typ in (int, float, str) and k.strip()}
        if not counts or len(labels) != len(counts):
            continue
        # Identical keys and metadata, including any separate unit rows. Never
        # infer across differently labelled units or a missing subgroup.
        signature = (key, frozenset(counts), tuple(tab["meta"]), tuple(tab["units"]))
        if re.fullmatch(r"mean|average|avg|均值|平均数?|平均值", field, re.I):
            if max(counts.values()) == 1:
                reports[signature].append((name, field))
        elif (min(counts.values()) > 1 and not role(field) and not X.search(field)
              and not re.search(r"mean|average|avg|均值|平均|std|标准差|[()%（）\[\]/]", field, re.I)):
            readings[signature].append((name, field))
    for signature, targets in reports.items():
        matches = readings[signature]
        if len(matches) == len(targets) == 1:
            (raw, reading), (summary, reported) = matches[0], targets[0]
            yield raw, summary, signature[0], reading, reported


class Diagnosis:
    def __init__(self, args, root, inv):
        self.args = args
        self.evidence = {}
        self.issues = dict.fromkeys(inv.get("ambiguities", []))
        self.data = dict(version="1.0", root=str(root), sources={}, rules=RULES,
                         command=sys.argv[1:], datasets=[], families=[], evidence=self.evidence)
        self.data["runtime"] = dict(python=sys.version.split()[0], numpy=np.__version__ if np is not None else None,
                                    script_sha256=sha256(__file__))
        for f in inv.get("files", []):
            if f.get("error"):
                self.issues[f["path"]+" 盘点失败 "+f["error"]] = None
            if f.get("empty_pages"):
                self.issues[f["path"]+" 无可提取文本页 "+str(f["empty_pages"])] = None
        self.pool = defaultdict(list)
        self.cross = defaultdict(list)
        self.folds = defaultdict(list)
        self.groups = defaultdict(list)
        self.unit_keys = defaultdict(set)
        self.mean_tables = defaultdict(dict)

    def add(self, kind, loc, **info):
        key = kind[0].upper() + str(len(self.evidence)+1)
        self.evidence[key] = {**loc, "kind": kind, **info}
        return key

    def warn(self, base, code, why, **details):
        return self.add("quality", base, code=code, finding=why, **details)

    def process(self, path, rel, t, count):
        args = self.args
        sheet, cols, rows = t["sheet"], t["columns"], t["rows"]
        root = dict(file=rel, sheet=sheet, metric="*")
        wb = path.suffix.lower() in (".xlsx", ".xlsm")
        roles, groups, axis, metrics, trace = identify(t, args, path.suffix.lower(), count)
        mode = "traces" if trace else "workbook" if wb else "table"
        fam = family(rel) if trace else rel
        label = fam + (f" [{sheet}]" if sheet is not None else "")
        rec = dict(file=rel, sheet=sheet, mode=mode, state=t["state"], columns=cols, header_row=t["header_row"],
                   x=axis, metrics=metrics, groups=groups, roles=roles, n_rows=len(rows),
                   warnings=t["warnings"], dimensions=t["dimensions"])
        self.data["datasets"].append(rec)
        if not rows:
            self.warn(root, "empty", "无观测行，无法计算")
            self.issues[label+" 无观测行。"] = None
            return
        invalid = [c for c in groups + metrics + ([axis] if axis else []) if c not in cols]
        if invalid:
            self.warn(root, "columns", "指定列不存在", missing=invalid)
            self.issues[label+" 缺指定列 "+str(invalid)] = None
            return
        ix = {c: j for j, c in enumerate(cols)}
        if wb:
            if args.check_mean and sheet in args.check_mean[:2]:
                self.mean_tables[rel][sheet] = t
            elif not args.check_mean and not args.sheet and len(cols) == 2 and metrics:
                self.mean_tables[rel][sheet] = t
        for j, c in enumerate(cols):
            if c not in metrics and c not in roles and c != axis and any(CENSOR.search(str(v[j])) for _, v in rows):
                self.warn({**root, "metric": c}, "censored_column", "列含删失符号，未自动定量",
                          observations=[(r, v[j]) for r, v in rows if CENSOR.search(str(v[j]))])
        if not metrics:
            self.warn(root, "no_numeric", "无可判读数值指标，检查表头、说明或删失标记")
            self.issues[label+" 无数值指标，需查原文。"] = None
            return
        meta = metadata(t.get("meta", []))
        units_meta = tuple(str(v) for v in t["meta"] if re.search(r"单位|\bunits?\b",str(v),re.I))
        unit_list = t.get("units", [])
        def unit(c):
            j = ix.get(c, -1)
            return str(unit_list[j] or "") if 0 <= j < len(unit_list) else ""
        blocks = defaultdict(list)
        for row, values in rows:
            group = tuple((c, str(values[ix[c]]) if values[ix[c]] is not None else "") for c in groups)
            blocks[group].append((row, values))
        has_control = any(self.control(v) for g in blocks for k, v in g if roles.get(k) not in ("channel", "estimator", "batch"))
        if not has_control and "estimator" not in roles.values():
            self.warn(root, "no_control", "未自动匹配明确对照，勿据此推断效应")
            self.issues[label+" 未识别明确对照，需据原方案核实。"] = None
        for g, values in blocks.items():
            common = dict(meta)
            for c, k in roles.items():
                observed = {str(v[ix[c]]) for _, v in values}
                if len(observed) == 1 and values[0][1][ix[c]] not in ("", None):
                    common[k] = values[0][1][ix[c]]
                else:
                    common.pop(k, None)
            qualifiers = {**common, "stratum": dict(g)}
            if units_meta:
                qualifiers["units_meta"] = units_meta
            for c in metrics:
                base = {**root, **qualifiers, "metric": c, "unit": unit(c), "x_col": axis, "x_unit": unit(axis)}
                if wb:
                    base["column_number"] = ix[c]+1
                self.unit_keys[(label, c)].add((unit(c), unit(axis), units_meta))
                self.series(values, base, ix, roles, g, trace, wb, fam)

    def control(self, v):
        return v == self.args.control if self.args.control is not None else bool(CONTROL.match(v))

    def series(self, entries, base, ix, roles, g, trace, wb, fam):
        axis, c, file, sheet = base["x_col"], base["metric"], base["file"], base["sheet"]
        bad, points = [], []
        split = "split" in roles.values()
        for pos, (row, raw) in enumerate(entries):
            xraw = raw[ix[axis]] if axis else row
            yraw = raw[ix[c]]
            xv, yv = number(xraw), number(yraw)
            loc = {**base, "row": row}
            if wb:
                loc["cell"] = address(ix[c]+1, row)
            loc.update({k: raw[ix[col]] for col, k in roles.items() if raw[ix[col]] not in ("", None)})
            if axis:
                loc["x"] = xraw
            if xv is None or yv is None:
                bad.append(dict(row=row, x=xraw, raw=yraw))
                if CENSOR.search(str(yraw)):
                    self.add("anomaly", loc, code="censored", value=yraw, threshold="源含删失/超量程标记，界限见原值")
                continue
            if self.args.upper is not None and yv >= self.args.upper or self.args.lower is not None and yv <= self.args.lower:
                self.add("anomaly", loc, code="out_of_range", value=yv, raw=yraw,
                         threshold={"upper_inclusive": self.args.upper, "lower_inclusive": self.args.lower, "source":"CLI"})
            points.append((pos, loc, xv, yv, yraw))
            if "estimator" in loc and "split" in loc:
                block = tuple((k, str(loc[k])) for k in ("group", "batch", "channel", "sample", "seed", "replicate", "endpoint") if k in loc)
                block += tuple((key, level) for key, level in g if key not in roles)
                self.folds[file, sheet, c, block, str(loc["split"])].append((loc, yv))
            if wb and any(k in loc for k in ("sample", "well", "split")):
                match = tuple((k, str(loc[k])) for k in (*ROLES, "x") if k in loc)
                self.cross[file, c, base["unit"], match].append((loc, yv))
        if bad:
            self.warn({**base, "row": bad[0]["row"]}, "missing", "缺测、非数值或删失，保留原值，未补零",
                      count=len(bad), observations=bad)
        n = len(points)
        if n < 4:
            self.warn(base, "too_few", "有效数值不足4个，不作分布离群判定", n=n, n_total=len(entries))
        if not points:
            return
        _, loc, x, y, raw = map(list, zip(*points))
        rows = [v["row"] for v in loc]
        gaps = {i for i in range(1, n) if points[i][0] != points[i-1][0]+1 or
                ((trace or not g) and rows[i] != rows[i-1]+1)}
        s = stats(y)
        imax, imin = y.index(s["max"]), y.index(s["min"])
        info = dict(**s, n_total=len(entries), rows=[rows[0], rows[-1]], min_row=rows[imin], max_row=rows[imax],
                    missing=len(bad), skipped_intervals=len(gaps))
        ordered = (axis is not None or trace) and not split
        if ordered:
            info.update(shape(x, y, rows, gaps))
            if self.args.fit_window:
                info["window_fit"] = window_fit(x, y, rows, self.args.fit_window)
                if "slope" not in info["window_fit"] or info["window_fit"]["n"] < 3:
                    self.warn(base, "weak_fit", "指定窗口有效点不足3个或横轴无变异，不外推")
            if n >= 3 and s["span"] == 0:
                self.warn(base, "constant", "读数恒定，须核查分辨率、量程与真实平台", rows=info["rows"], value=y[0])
            if not info["ordered_x"] and n > 1:
                self.warn(base, "unordered", "横轴重复或回扫，保留采集顺序，禁作单调轴拟合")
            if s["span"] > 0:
                start = None
                for i in range(n+1):
                    if start is not None and (i == n or i in gaps or y[i] != s["max"]):
                        if i-start >= 3:
                            self.add("anomaly", loc[start], code="possible_clipping", value=y[start],
                                     end_row=rows[i-1], count=i-start, threshold="连续≥3点等于非恒定序列最大值。平台与截顶待辨")
                        start = None
                    if start is None and i < n and y[i] == s["max"]:
                        start = i
        if trace:
            k = min(n, max(3, math.ceil(.1*n)), min(gaps, default=n))
            area = [(x[i]-x[i-1])*(y[i]+y[i-1])/2 for i in range(1,n) if i not in gaps]
            info.update(peak=s["max"], peak_row=rows[imax], peak_x=x[imax],
                        initial_slope=fit(x[:k],y[:k]) if k>=3 and info.get("ordered_x") else None,
                        initial_rows=[rows[0], rows[k-1]], area=math.fsum(area) if area else None,
                        integrated_intervals=len(area), trace_id=Path(file).stem, family=fam)
            eid = self.add("trace", base, **info)
            key = (fam, axis, base["x_unit"], c, base["unit"], str(base.get("channel","")), base.get("units_meta", ()))
            self.pool[key].append((eid, base, info))
            if not axis:
                self.issues[fam+" 横轴为原行号，面积和斜率仅按行计。"] = None
        else:
            if not ordered:
                info["order"] = "unordered"
            eid = self.add("trend", base, **info)
            if g:
                self.groups[file, sheet, c, tuple(k for k, _ in g)].append((g, base, info, eid))
            for i, flagged in screen(y,s):
                self.add("anomaly", loc[i], code="robust", raw=raw[i], reference_id=eid, **flagged)

    def mean_mappings(self):
        if self.args.check_mean and not self.mean_tables:
            self.issues["未找到指定均值核对表，请检查 sheet 选择。"] = None
        for file, tabs in self.mean_tables.items():
            if self.args.check_mean:
                yield file, tabs, self.args.check_mean
            else:
                for mapping in auto_mean_mappings(tabs):
                    yield file, tabs, mapping

    def verify_means(self):
        auto = not self.args.check_mean
        for file, tabs, (raw, summary, key, reading, reported) in self.mean_mappings():
            groups = defaultdict(list)
            base = dict(file=file, sheet=next(iter(tabs)), metric=reported)
            if not all(tab in tabs and {key, col} <= set(tabs[tab]["columns"])
                       for tab, col in [(raw, reading),(summary, reported)]):
                self.warn(base, "mean_mapping", "缺表或列，未作均值核对", mapping=self.args.check_mean)
                continue
            for tab, col in [(raw, reading), (summary, reported)]:
                columns = tabs[tab]["columns"]
                ki, vi = columns.index(key), columns.index(col)
                for r, vals in tabs[tab]["rows"]:
                    obs = dict(file=file, sheet=tab, metric=col, row=r, cell=address(vi+1, r),
                               key_column=key, key_value=vals[ki], raw=vals[vi])
                    if vals[ki] in (None, ""):
                        self.warn(obs, "missing_key", "均值映射缺键，不前向填充")
                    else:
                        groups[str(vals[ki])].append(obs)
            for records in groups.values():
                src = [r for r in records if r["sheet"] == raw]
                dst = [r for r in records if r["sheet"] == summary]
                if not src or len(dst) != 1 or any(number(r["raw"]) is None for r in records):
                    self.warn(records[0], "incomplete_mean", "缺测或汇总键不唯一，停止此键复算", related=records[1:])
                    continue
                mean = fmean(number(r["raw"]) for r in src)
                val = number(dst[0]["raw"])
                diff = val-mean
                same = math.isclose(val, mean, rel_tol=1e-12, abs_tol=0)
                self.add("comparison" if same else "anomaly", dst[0], code="mean_check", value=val, auto=auto,
                         recomputed=mean, delta=diff, related=src, n=len(src),
                         threshold=("自动匹配，探索性" if auto else "指定键") +
                                   "等权均值，相对容差1e-12仅防浮点噪声。另核口径、单位和舍入")

    def comparisons(self):
        self.verify_means()
        totals = Counter()
        for key, observations in self.cross.items():
            if len({loc["sheet"] for loc, _ in observations}) < 2:
                continue
            if len(observations) != len({loc["sheet"] for loc, _ in observations}):
                self.warn(observations[0][0], "nonunique", "跨表键不唯一，不做行级联结")
                totals["ambiguous"] += 1
                continue
            ref, baseline = observations[0]
            for loc, val in observations[1:]:
                if val != baseline:
                    totals["different"] += 1
                    self.add("anomaly", loc, code="cross_sheet", value=val, delta=val-baseline,
                             threshold="同键同列数值不等，方法与舍入未核实，不判哪张表正确",
                             related=[dict(ref, value=baseline)])
                else:
                    totals["equal"] += 1
        self.data["cross_sheet_counts"] = dict(totals)

        pairs = defaultdict(list)
        for (file, sheet, c, block, _), observations in self.folds.items():
            by_model = defaultdict(list)
            for loc, val in observations:
                by_model[str(loc["estimator"])].append((loc, val))
            if len(by_model) < 2 or any(len(v) != 1 for v in by_model.values()):
                self.warn(observations[0][0], "unpaired", "划分内缺估计器或键重复，不强行配对")
                continue
            for a, b in combinations(sorted(by_model), 2):
                (loc, val), (ref, other) = by_model[a][0], by_model[b][0]
                delta = val-other
                eid = self.add("comparison", loc, code="paired", value=val, delta=delta, other=b,
                               related=[dict(ref, value=other)])
                pairs[file, sheet, c, block, a, b].append((loc, delta, eid))
        for (file, sheet, c, block, a, b), records in pairs.items():
            d = [delta for loc, delta, eid in records]
            s = stats(d)
            summary = self.add("summary", dict(file=file, sheet=sheet, metric=c), code="paired_deltas",
                               contrast=f"{a} - {b}", stratum=dict(block), **s,
                               positive=sum(v>0 for v in d), negative=sum(v<0 for v in d),
                               largest_abs_id=records[max(range(len(d)), key=lambda i: abs(d[i]))][2],
                               members=[r[2] for r in records])
            for i, flagged in screen(d, s):
                loc, _, eid = records[i]
                self.add("anomaly", loc, code="paired_gap", reference_id=summary,
                         comparison_id=eid, related=self.evidence[eid]["related"], other=b, **flagged)

        for (_, _, c, keys), groups in self.groups.items():
            # Only vary one factor at a time. Unmatched strata remain descriptive.
            for factor in keys:
                if role(factor) in ("estimator", "channel", "endpoint"):
                    continue
                strata = defaultdict(list)
                for g, base, info, eid in groups:
                    strata[tuple(pair for pair in g if pair[0] != factor)].append((dict(g)[factor], base, info, eid))
                for cohort in strata.values():
                    if len(cohort) < 2:
                        continue
                    self.contrast(cohort, factor, c)

    def contrast(self, cohort, factor, c):
        means = [info["mean"] for _, _, info, _ in cohort]
        summary = stats(means)
        matched = [i for i, item in enumerate(cohort) if self.control(item[0])]
        for i, (name, base, info, eid) in enumerate(cohort):
            if len(matched) == 1 and i == matched[0]:
                continue
            if len(matched) == 1:
                _, ref, ref_info, ref_id = cohort[matched[0]]
                reference = ref_info["mean"]
                method = "matched_control_mean"
                related = [dict(ref, rows=ref_info["rows"], value=reference, id=ref_id)]
            else:
                reference = summary["median"]
                method = "median_of_group_means_including_self"
                related = []
            self.add("comparison", base, code="group_shift", factor=factor, level=name, rows=info["rows"],
                     metric=c, value=means[i], delta=means[i]-reference, baseline=reference,
                     method=method, related=related, source_id=eid)
        for i, flagged in screen(means, summary):
            _, base, info, eid = cohort[i]
            self.add("anomaly", base, code="group_mean", factor=factor, metric=c, source_id=eid,
                     rows=info["rows"], **flagged)

    def trace_families(self):
        for (fam, x, xu, c, unit, channel, hints), traces in self.pool.items():
            overview = dict(family=fam, x=x, x_unit=xu, metric=c, unit=unit, channel=channel,
                            units_meta=hints, members=[r[0] for r in traces], features={})
            self.data["families"].append(overview)
            for key in ("n", "peak", "peak_x", "initial_slope", "area", "terminal", "plateau_count"):
                feature = [(eid, base, info) for eid, base, info in traces if info.get(key) is not None]
                values = [r[2][key] for r in feature]
                s = stats(values)
                overview["features"][key] = s
                for i, flagged in screen(values, s):
                    eid, base, info = feature[i]
                    row = info["peak_row"] if key in ("peak", "peak_x") else info["rows"][-1] if key=="terminal" else info["rows"][0]
                    feature_unit = {"peak": unit, "terminal": unit, "peak_x": xu,
                                    "initial_slope": f"({unit})/({xu})" if unit and xu else "",
                                    "area": f"({unit})*({xu})" if unit and xu else ""}.get(key,"")
                    self.add("anomaly", base, code="robust", family=fam, metric=key, signal=c, row=row,
                             signal_unit=unit, unit=feature_unit,
                             rows=info["rows"], trace_id=info["trace_id"], source_id=eid, **flagged)
                if key not in ("peak", "area", "initial_slope"):
                    continue
                for factor in ("batch", "group"):
                    strata = defaultdict(list)
                    for eid, base, info in feature:
                        if factor in base:
                            other = "group" if factor == "batch" else "batch"
                            strata[str(base.get(other, ""))].append((eid, base, info))
                    for subset in strata.values():
                        levels = defaultdict(list)
                        for row in subset:
                            levels[str(row[1][factor])].append(row)
                        if len(levels) < 2:
                            continue
                        cohort = []
                        for name, members in levels.items():
                            first = members[0]
                            base = {k:first[1][k] for k in ("file","sheet","batch","channel","group") if k in first[1]}
                            base.update(metric=key, family=fam, signal=c)
                            info = stats([r[2][key] for r in members])
                            info["rows"] = first[2]["rows"]
                            eid = self.add("summary", base, code="batch_feature", members=[r[0] for r in members], **info)
                            cohort.append((name, base, info, eid))
                        self.contrast(cohort, factor, key)

    def finish(self):
        self.comparisons()
        self.trace_families()
        for (label, c), units in self.unit_keys.items():
            if len(units) > 1:
                self.issues[f"{label} {c} 单位行不同 {sorted(units)}，不可直接合并。"] = None
        if self.data["datasets"]:
            self.issues["单位按原表头、单位行及方法原文核对。空单位字段不表示无量纲，脚本未统一换算。"] = None
            self.issues["拟合窗口与异常阈值为探索性筛查设置，原方法及验收阈值需以原始记录核实。"] = None
        else:
            self.issues["无匹配的数据表，请检查格式、工作表名及权限。"] = None
        idx = defaultdict(list)
        for k, v in self.evidence.items():
            idx[v.get("code", v["kind"])].append(k)
        self.data["ambiguities"] = list(self.issues)
        self.data["index"] = {k: dict(count=len(v), ids=v[:10]) for k, v in idx.items()}
        return self.data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mode", choices=["auto", "traces", "table", "workbook"], default="auto")
    p.add_argument("--sheet", action="append", help="Exact sheet name, repeatable")
    p.add_argument("--group", action="append", help="Stratification column(s), repeat or comma-separate")
    p.add_argument("--control", help="Exact control label")
    p.add_argument("--x", help="Numeric x column")
    p.add_argument("--y", action="append", help="Response column(s), repeat or comma-separate")
    p.add_argument("--lower", type=float)
    p.add_argument("--upper", type=float)
    p.add_argument("--fit-window", nargs=2, type=float, metavar=("X_MIN","X_MAX"))
    p.add_argument("--check-mean", nargs=5, metavar=("RAW","SUMMARY","KEY","VALUE","MEAN"),
                   help="Recompute unweighted grouped means from original workbook rows")
    args = p.parse_args()
    if not args.input.exists():
        p.error("input does not exist")
    if any(v is not None and not math.isfinite(v) for v in [args.lower, args.upper]+(args.fit_window or [])):
        p.error("bounds must be finite")
    if args.fit_window and (not args.x or args.fit_window[0] >= args.fit_window[1]):
        p.error("--fit-window requires --x and increasing endpoints")
    if args.check_mean and args.check_mean[0] == args.check_mean[1]:
        p.error("specify two distinct sheets for --check-mean")
    if args.upper is not None and args.lower is not None and args.upper <= args.lower:
        p.error("upper must exceed lower")
    src = args.input.resolve()
    root = src if src.is_dir() else src.parent
    inventory = args.out / "experiment_inventory.json"
    inv = {}
    if inventory.exists():
        possible = json.loads(inventory.read_text(encoding="utf-8-sig"))
        if "root" in possible and src.is_relative_to(Path(possible["root"]).resolve()):
            root = Path(possible["root"]).resolve()
            inv = possible
    job = Diagnosis(args, root, inv)
    if inv:
        job.data["inventory_sha256"] = sha256(inventory)
    files = []
    for path, _ in sources(src):
        ext = path.suffix.lower()
        if ext not in {".csv", ".txt", ".tsv", ".dat", ".asc", ".json", ".xlsx", ".xlsm"}:
            continue
        output = args.out.resolve()
        if path.name.lower() == "case.json" or (output != src and output.is_relative_to(src) and path.is_relative_to(output)):
            continue
        if path.parent == output and path.name in ("experiment_inventory.json", "diagnostics.json"):
            continue
        if args.mode == "workbook" and ext not in (".xlsx", ".xlsm"):
            continue
        if args.mode == "traces" and ext in (".xlsx", ".xlsm", ".json"):
            continue
        files.append((path, path.relative_to(root).as_posix()))
    counts = Counter(family(rel) for _, rel in files)
    for path, rel in files:
        try:
            job.data["sources"][rel] = sha256(path)
            for tab in tables(path):
                if args.sheet and tab["sheet"] not in args.sheet:
                    continue
                job.process(path, rel, tab, counts[family(rel)])
        except Exception as exc:
            issue = f"{rel} {type(exc).__name__} {exc}"
            job.issues[issue] = None
            job.warn(dict(file=rel, sheet=None, metric="*"), "read_error", issue)
    data = job.finish()
    dest = write_work_json(args.out, "diagnostics.json", data)
    print(json.dumps(dict(diagnostics=str(dest), tables=len(data["datasets"]), families=len(data["families"]),
                          index=data["index"], ambiguities=len(data["ambiguities"])), ensure_ascii=False))


if __name__ == "__main__":
    main()
