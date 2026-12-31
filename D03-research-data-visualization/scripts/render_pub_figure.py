"""Scientific figures from real tables. Use --input FILE --auto or --spec FILE."""
import argparse
import datetime as dt
import functools
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import shutil
import sys
import tempfile
import unicodedata
import warnings
from collections import Counter, defaultdict

sys.dont_write_bytecode = True
import numpy as np
import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm, ticker, dates as mdates
from matplotlib.lines import Line2D
from matplotlib.text import Text
import PIL
from PIL import Image
from profile_for_viz import load, profile, missing, number, date_value

HERE = Path(__file__).resolve().parent
PALETTE = ["#0072B2", "#E69F00", "#000000", "#009E73"]
INK, MUTED, GRID = "#192E40", "#41596B", "#DBE3E8"
MARKS, LINES = ["o", "s", "^", "D"], ["-", "--", "-.", ":"]
TITLES = dict(group="Group comparison", distribution="Distribution", scatter="Association",
              trend="Trend", heatmap="Correlation matrix", bar="Category summary", pca="Principal components")
ERROR = {"ci": "95% CI (Student t)", "sd": "SD", "sem": "SEM", "none": "none"}


def digest(path):
    with open(path, "rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    Path(path).write_text(value.rstrip() + "\n", encoding="utf-8")


def fmt(v):
    return "NA" if v is None else f"{v:.4g}"


def tcdf_tail(t, df):
    """Two-sided Student-t probability I_x(df/2, 1/2) via continued fraction."""
    x = df / (df + t*t)
    if x <= 0 or x >= 1:
        return x
    a, b = df / 2, .5
    swap = x > (a+1)/(a+b+2)
    if swap:
        x, a, b = 1-x, b, a
    pre = math.exp(math.lgamma(a+b) - math.lgamma(a) - math.lgamma(b)
                   + a*math.log(x) + b*math.log1p(-x))
    def safe(z):
        return z if abs(z) > 1e-300 else 1e-300
    c = 1.
    d = h = 1 / safe(1 - (a+b)*x/(a+1))
    for m in range(1, 501):
        j = a + 2*m
        for u in (m*(b-m)*x/((j-1)*j), -(a+m)*(a+b+m)*x/(j*(j+1))):
            d, c = 1/safe(1+u*d), safe(1+u/c)
            step = d*c
            h *= step
        if abs(step-1) < 2e-14:
            val = pre*h/a
            return 1-val if swap else val
    raise ArithmeticError("t probability did not converge")


@functools.lru_cache(None)
def t95(df):
    lo, hi = 0., 13.
    for _ in range(49):
        mid = (lo + hi)/2
        if tcdf_tail(mid, df) > .05:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


def describe(values, err):
    n, mean = len(values), float(np.mean(values))
    sd = float(np.std(values, ddof=1)) if n > 1 else None
    half = None
    if n > 1 and err != "none":
        half = sd if err == "sd" else sd/math.sqrt(n)
        if err == "ci":
            half *= t95(n-1)
    return dict(n=n, mean=mean, sd=sd, lo=None if half is None else mean-half,
                hi=None if half is None else mean+half)


def ranks(x):
    _, inv, counts = np.unique(x, return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts-1)/2)[inv]


def regression(x, y, fit, rng):
    """OLS with pointwise mean-response band, or median-slope pairs bootstrap."""
    n = len(x)
    if fit == "none" or n < 3 or not np.ptp(x) or not np.ptp(y):
        return dict(fit="none", note="Fit disabled" if fit == "none" else "Need n>=3 and varying x and y")
    r = float(np.clip(np.corrcoef(x, y)[0, 1], -1, 1))
    rho = float(np.clip(np.corrcoef(ranks(x), ranks(y))[0, 1], -1, 1))
    p = 0. if abs(r) == 1 else tcdf_tail(r*math.sqrt((n-2)/(1-r*r)), n-2)
    z = np.linspace(x.min(), x.max(), 81)
    result = dict(fit=fit, r=r, rho=rho, p=p, grid=z.tolist())
    if fit == "ols":
        dx = x-x.mean()
        ss = dx @ dx
        slope = (dx @ (y-y.mean()))/ss
        intercept = y.mean()-slope*x.mean()
        residual = y-(intercept+slope*x)
        se = np.sqrt((residual @ residual)/(n-2) * (1/n+(z-x.mean())**2/ss))
        line = intercept+slope*z
        low, high = line-t95(n-2)*se, line+t95(n-2)*se
        result["r2"] = r*r
    elif fit == "theil-sen":
        if n > 400:
            raise ValueError("Exact Theil-Sen bootstrap limited to 400 observations per group")
        i, j = np.triu_indices(n, k=1)
        def estimate(a, b):
            dx = a[i]-a[j]
            if not dx.any():
                return None
            beta = np.median((b[i]-b[j])[dx != 0]/dx[dx != 0])
            return beta, np.median(b-beta*a)
        slope, intercept = estimate(x, y)
        line = intercept+slope*z
        boots = []
        for _ in range(500):
            ix = rng.integers(n, size=n)
            pair = estimate(x[ix], y[ix])
            if pair is not None:
                boots.append(pair[0]*z+pair[1])
        result["valid_bootstraps"] = len(boots)
        low, high = np.percentile(boots, [2.5, 97.5], axis=0)
    else:
        raise ValueError("fit must be ols, theil-sen or none")
    result.update(slope=float(slope), intercept=float(intercept), line=line.tolist(),
                  low=low.tolist(), high=high.tolist())
    return result


def field(row, key):
    if key not in row:
        raise ValueError(f"Unknown field {key!r}. Check the original headers.")
    return row[key]


def label(x):
    return " ".join(str(x).split())


def clean(rows, spec):
    seen, kept = set(), []
    log = defaultdict(list)
    where = spec.get("where", {})
    policy = spec.get("duplicates", "keep")
    if policy not in ("keep", "drop_exact"):
        raise ValueError("duplicates must be keep or drop_exact")
    for i, row in enumerate(rows, 1):
        if any(field(row, k) not in (v if isinstance(v, list) else [v]) for k, v in where.items()):
            log["filter"].append(i)
            continue
        if policy == "drop_exact":
            key = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
            if key in seen:
                log["duplicate"].append(i)
                continue
            seen.add(key)
        kept.append((i, {k: None if v in spec.get("missing_values", []) else v for k, v in row.items()}))
    if not kept:
        raise ValueError("No rows after filtering")
    return kept, log


def panel_data(cfg, rows, spec, log, index):
    kind = cfg["kind"]
    if kind not in TITLES:
        raise ValueError(f"Unknown plot kind {kind}")
    x, y, group = (cfg.get(k) for k in ("x", "y", "group"))
    mode = cfg.get("mode", "correlation")
    matrix = kind == "heatmap" and mode == "matrix"
    if kind in ("bar", "group", "heatmap") and group:
        raise ValueError("Use facet for a second categorical variable")
    if kind not in ("heatmap", "pca") and not x:
        raise ValueError("Specify x using the original header")
    if kind in ("group", "trend", "scatter") and not y:
        raise ValueError("Specify y using the original header")
    if kind == "bar" and any(float(cfg.get(k, 0)) != 0 for k in ("baseline", "ymin", "xmin", "bottom")):
        raise ValueError("Bar baseline must be zero")
    if any(k in cfg for k in ("xlim", "ylim", "xscale", "yscale", "log", "logx", "logy")):
        raise ValueError("Automatic linear limits only. Bar baseline must be zero. Do not imply log transforms")
    cols = cfg.get("columns", [])
    if kind in ("pca", "heatmap"):
        if len(cols) < (1 if matrix else 2) or len(set(cols)) != len(cols):
            raise ValueError("Supply distinct numeric columns for matrix / PCA")
        if kind == "heatmap" and len(cols) > (9 if spec["width_mm"] < 130 else 16):
            raise ValueError("Matrix too dense; select fewer columns or multiple panels")
        numeric = cols
    elif kind in ("group", "bar"):
        numeric = [] if kind == "bar" and not y else [y]
    else:
        numeric = [x] if kind == "distribution" else [y] if kind == "trend" else [x, y]
    cat = x if kind in ("group", "bar") else group
    err = str(cfg.get("error", "ci")).lower()
    if err not in ERROR:
        raise ValueError("error must be ci, sd, sem or none")
    title = cfg.get("title") or ("Matrix" if matrix else TITLES[kind])
    rng = np.random.default_rng(spec["seed"]+index)
    data = defaultdict(list)
    excluded = {k: list(v) for k, v in log.items()}
    dates = False
    if kind == "trend":
        vals = [field(row, x) for _, row in rows if not missing(field(row, x))]
        dates = any(number(v) is None and date_value(v) is not None for v in vals)
    for i, row in rows:
        g = field(row, cat) if cat else "All"
        v = [number(field(row, k)) for k in numeric]
        if kind == "trend":
            raw = field(row, x)
            when = date_value(raw) if dates else number(raw)
            v.insert(0, when.isoformat() if dates and when is not None else when)
        if matrix and x:
            v.insert(0, field(row, x))
        if missing(g) or any(a is None or (isinstance(a, str) and missing(a)) for a in v):
            excluded.setdefault("missing_or_invalid", []).append(i)
        else:
            data[str(g)].append((i, v))
    if not data:
        raise ValueError(f"No valid observations for {title}. Check units, types and missing values")
    maxk = (6 if kind == "group" else 10 if kind == "bar" else 4)
    k = int(cfg.get("top_k", maxk))
    if not 1 <= k <= maxk:
        raise ValueError(f"Use top_k between 1 and {maxk}, or facet")
    names = sorted(data)
    omitted = []
    if len(names) > k:
        by_size = sorted(names, key=lambda a: -len(data[a]))
        names, omitted = sorted(by_size[:k]), by_size[k:]
        excluded["outside_top_k_by_frequency"] = [i for a in omitted for i, _ in data[a]]
    n = sum(len(data[a]) for a in names)
    groups = []
    def axis(key, default):
        unit = spec.get("units", {}).get(default or "")
        return str(cfg.get(key, str(default or "") + (f" ({unit})" if unit else "")))
    serialized = dict(kind=kind, title=title, n=n, excluded=excluded, omitted=omitted,
                      groups=groups, error="none", redundancy=True, colors=[],
                      xlabel=axis("xlabel", x), ylabel=axis("ylabel", y), series_by=cat,
                      panel=f"({chr(97+index)})")
    p = serialized
    if kind in ("group", "trend") or (kind == "bar" and y):
        p["error"] = ERROR[err]
    if kind == "group":
        p["colors"] = PALETTE[:2]
    if kind == "bar":
        p["colors"] = PALETTE[:1]
    if kind in ("scatter", "trend", "pca", "distribution"):
        p["colors"] = spec["palette"][:len(names)]
    if kind == "distribution":
        allx = [v[0] for a in names for _, v in data[a]]
        bins = int(cfg.get("bins", min(40, max(3, math.ceil(math.sqrt(n))))))
        if not 1 <= bins <= 150:
            raise ValueError("bins outside 1..150")
        edges = np.histogram_bin_edges(allx, bins)
        p["ylabel"] = cfg.get("ylabel", "Count per bin")
    for name in names:
        ids, values = zip(*data[name])
        g = dict(label=name, n=len(ids), rows=list(ids))
        groups.append(g)
        if kind in ("bar", "group"):
            if not y:
                g.update(count=len(ids), lo=None, hi=None)
                p["ylabel"] = cfg.get("ylabel", "Count")
            else:
                v = [a[0] for a in values]
                g.update(values=v, **describe(v, err))
                if kind == "group":
                    g["quartiles"] = np.percentile(v, [25, 50, 75]).tolist()
                    g["jitter"] = rng.uniform(-.18, .18, size=len(v)).tolist()
        elif kind == "trend":
            bucket = defaultdict(list)
            for time, v in values:
                bucket[time].append(v)
            g["points"] = [dict(x=t, **describe(bucket[t], err)) for t in sorted(bucket)]
            p["dates"] = dates
        elif kind == "distribution":
            v = np.array(values, float).ravel()
            g.update(counts=np.histogram(v, edges)[0].tolist(), edges=edges.tolist())
            if cfg.get("kde") and np.ptp(v) and len(v) > 1:
                bw = v.std(ddof=1)*len(v)**(-.2)
                z = np.linspace(edges[0], edges[-1], 151)
                scale = (edges[1]-edges[0])/(bw*math.sqrt(2*math.pi))
                g.update(bandwidth=float(bw), grid=z.tolist(),
                         kde=[float(scale*np.exp(-.5*((v-u)/bw)**2).sum()) for u in z])
        elif kind == "scatter":
            a, b = np.asarray(values, float).T
            g.update(x=a.tolist(), y=b.tolist(), **regression(a, b, cfg.get("fit", "ols"), rng))
            if g["fit"] != "none":
                p["error"] = "95% CI (OLS mean response)" if g["fit"] == "ols" else "95% CI (pairs bootstrap, 500 draws)"
        elif kind == "heatmap":
            cmap = cfg.get("cmap", "cividis")
            if cmap not in ("viridis", "cividis") or mode not in ("matrix", "correlation"):
                raise ValueError("Use viridis or cividis; mode matrix or correlation")
            if matrix:
                arr = np.array([v[1:] if x else v for v in values], float)
                if len(arr) > 18:
                    raise ValueError("Too many matrix rows for numeric labels; facet first")
                row_labels = [str(v[0]) for v in values] if x else list(map(str, ids))
                low, high = float(arr.min()), float(arr.max())
                if low == high:
                    low, high = low-.5, high+.5
            else:
                arr = np.array(values, float)
                if len(arr) < 2 or np.any(np.ptp(arr, axis=0) == 0):
                    raise ValueError("Correlation requires varying columns and >=2 complete rows")
                arr, row_labels, low, high = np.corrcoef(arr.T), cols, -1., 1.
            unit = cfg.get("unit", "Value" if matrix else "Pearson r")
            p.update(matrix=arr.tolist(), columns=cols, row_labels=row_labels, cmap=cmap,
                     limits=[low, high], unit=unit, mode=mode,
                     xlabel=cfg.get("xlabel", ""), ylabel=cfg.get("ylabel", ""))
        elif kind == "pca":
            g["input"] = values
    if kind == "pca":
        a = np.array([v for g in groups for v in g.pop("input")], float)
        if len(a) < 3 or np.any(np.ptp(a, axis=0) == 0):
            raise ValueError("PCA needs >=3 complete rows and varying columns")
        center, scale = a.mean(axis=0), a.std(axis=0, ddof=1)
        z = (a-center)/scale
        _, s, vt = np.linalg.svd(z, full_matrices=False)
        axes = vt[:2].copy()
        for vec in axes:
            if vec[np.argmax(abs(vec))] < 0:
                vec *= -1
        score = z @ axes.T
        ratio = (s[:2]**2 / (s@s)).tolist()
        p.update(columns=cols, explained=ratio, center=center.tolist(), scale=scale.tolist(),
                 loadings=axes.tolist(), xlabel=f"PC1 ({ratio[0]:.1%})", ylabel=f"PC2 ({ratio[1]:.1%})")
        offset = 0
        for g in groups:
            chunk = score[offset:offset+g["n"]]
            g.update(x=chunk[:, 0].tolist(), y=chunk[:, 1].tolist())
            offset += g["n"]
    if kind == "bar":
        groups.sort(key=lambda g: -g.get("mean", g.get("count")))
        p["horizontal"] = len(groups) > 4 or max(len(g["label"]) for g in groups) > 12
        if p["horizontal"]:
            p["xlabel"], p["ylabel"] = p["ylabel"], p["xlabel"]
    return p


def compute(spec, source_path):
    rows, _ = load(source_path, spec.get("table"))
    rows, log = clean(rows, spec)
    panels = []
    for cfg in spec["panels"]:
        facet = cfg.get("facet")
        if not facet:
            panels.append(panel_data(cfg, rows, spec, log, len(panels)))
            continue
        buckets = defaultdict(list)
        for i, row in rows:
            key = field(row, facet)
            if not missing(key):
                buckets[str(key)].append((i, row))
        if not 1 <= len(buckets) <= 8:
            raise ValueError("facet needs 1..8 levels; prefilter with where")
        for key in sorted(buckets):
            sub = dict(cfg, title=f"{cfg.get('title') or facet} · {key}")
            ids = {i for i, _ in buckets[key]}
            skip = dict(log, outside_facet=[i for i, _ in rows if i not in ids])
            panels.append(panel_data(sub, buckets[key], spec, skip, len(panels)))
    if not 1 <= len(panels) <= 12:
        raise ValueError("Use 1..12 panels per figure")
    return panels


def ptext(v):
    return "p<0.0001" if v < .0001 else f"p={fmt(v)}"


def caption(panels, spec):
    """Deterministic stand-alone legend; no analysis invented from headers."""
    out = ["# " + spec.get("caption_title", "Figure 1. " + " / ".join(p["title"] for p in panels))]
    if spec.get("context"):
        out.append(spec["context"])
    for p in panels:
        kind, groups = p["kind"], p["groups"]
        header = f"**{p['panel']} {p['title']}** — n={p['n']} rows, groups={len(groups)}"
        if p["series_by"]:
            header += f" by {p['series_by']}"
        words = [header + "."]
        if kind != "heatmap":
            words.append(f"The x-axis shows {p['xlabel']} and the y-axis shows {p['ylabel']}.")
        if kind == "group":
            words.append("Blue jittered observations, box (Q1 to Q3), median line and whiskers to the most extreme values within 1.5 IQR. Orange diamonds mark means.")
        elif kind == "bar":
            words.append("Zero-based bars show " + ("means." if "mean" in groups[0] else "row counts."))
        elif kind == "trend":
            words.append("Lines join observed time-point means in order. Unobserved times are not estimated.")
        elif kind == "distribution":
            words.append("Shared bins, left-closed with the last right endpoint included.")
        elif kind == "scatter" and any("r" in g for g in groups):
            words.append("Lines show fitted values. r = Pearson correlation, ρ = Spearman rank correlation with midranks. Two-sided p tests Pearson r=0 (t, df=n−2), unadjusted. No significance stars.")
        elif kind == "pca":
            words.append("SVD of centered, sample-SD standardized columns " + ", ".join(p["columns"]) +
                         ". Axes give variance explained. Loadings and scores are in the summary.")
        elif kind == "heatmap":
            words.append(f"{p['unit']} on {p['cmap']} [{fmt(p['limits'][0])}, {fmt(p['limits'][1])}], " +
                         "columns " + ", ".join(p["columns"]) + ".")
            if p["mode"] == "correlation":
                a = np.array(p["matrix"])
                ix = np.triu_indices(len(a), 1)
                j = int(np.argmax(np.abs(a[ix])))
                words.append(f"The largest off-diagonal |r| occurs for {p['columns'][ix[0][j]]} vs {p['columns'][ix[1][j]]}, r={fmt(a[ix][j])}.")
        if p["error"] != "none":
            geom = "Shading" if kind in ("scatter", "trend") else "Error bars"
            words.append(f"{geom} show{'s' if kind in ('scatter','trend') else ''} {p['error']}" + (" (pointwise)." if kind == "scatter" else " where n≥2."))
        else:
            words.append("No uncertainty intervals drawn.")
        out.append(" ".join(words))
        details = []
        for i, g in enumerate(groups):
            s = f"{g['label']} (n={g['n']})"
            if p["colors"] and kind not in ("group", "bar"):
                s += f", {p['colors'][i]} " + (["solid", "dashed", "dash-dot", "dotted"][i]
                     if kind == "distribution" else ["circle", "square", "triangle", "diamond"][i])
            if "mean" in g:
                s += ", mean=" + fmt(g["mean"])
                if g["lo"] is not None:
                    s += f" [{fmt(g['lo'])}, {fmt(g['hi'])}]"
                if "quartiles" in g:
                    s += ", median=" + fmt(g["quartiles"][1])
            elif kind == "trend":
                def endpoint(d):
                    time = str(d["x"]).removesuffix("T00:00:00")
                    return f"{time} mean={fmt(d['mean'])} (n={d['n']})"
                points = g["points"]
                s += ", " + " → ".join(endpoint(d) for d in (points if len(points) == 1 else [points[0], points[-1]]))
            elif kind == "distribution":
                j = int(np.argmax(g["counts"]))
                s += f", {len(g['counts'])} bins, first modal bin {fmt(g['edges'][j])} to {fmt(g['edges'][j+1])} ({g['counts'][j]} rows)"
                if "kde" in g:
                    s += f", count-scaled Gaussian KDE (Scott bandwidth {fmt(g['bandwidth'])})"
            elif kind == "scatter":
                if "r" in g:
                    s += f", {g['fit'].upper()} slope={fmt(g['slope'])}, r={fmt(g['r'])}, ρ={fmt(g['rho'])}, {ptext(g['p'])}"
                    if "r2" in g:
                        s += ", R²=" + fmt(g["r2"])
                    else:
                        s += f", {g['valid_bootstraps']} valid resamples"
                elif g["note"] != "Fit disabled":
                    s += ", " + g["note"]
            details.append(s)
        out.append(" · ".join(details) + ".")
        if p["excluded"]:
            out.append("Exclusions by reason — " + ", ".join(f"{k.replace('_',' ')}={len(v)}" for k, v in p["excluded"].items()) + ".")
        if p["omitted"]:
            out.append("Only the most frequent levels are shown. Omitted levels are listed in plot_data_summary.json.")
    src = spec.get("source_label", spec["source"])
    if spec.get("table"):
        src += ", table " + str(spec["table"])
    out.append(f"Data from {src}. Complete observations per panel. Exact duplicates were " +
               ("kept" if spec["duplicates"] == "keep" else "removed after the first occurrence") +
               ". n counts records. Inference assumes independent observations. Check the study design and model assumptions. Display values are rounded. See plot_data_summary.json for full precision and 1-based source record indices.")
    return "\n\n".join(out)


def wrap(s, cells):
    def size(text):
        return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
    lines, acc, used = [], "", 0
    for c in str(s):
        cost = size(c)
        if c == "\n" or used+cost > cells:
            head, sep, tail = acc.rpartition(" ")
            if c not in ("\n", " ") and sep and size(head) >= cells*.45 and size(tail)+cost <= cells:
                lines.append(head.rstrip())
                acc, used = tail, size(tail)
            else:
                lines.append(acc.rstrip())
                acc, used = "", 0
        if c != "\n" and (acc or c != " "):
            acc += c
            used += cost
    return "\n".join(lines + [acc.rstrip()])


def theme(panels):
    """Use embeddable TrueType glyphs. Never silently accept .notdef."""
    families = ["DejaVu Sans"]
    base = fm.findfont(families[0])
    coverage = set(fm.get_font(base).get_charmap())
    strings = set()
    for p in panels:
        strings.update([p["title"], p["xlabel"], p["ylabel"], p.get("unit", "")])
        strings.update(p.get("columns", []))
        strings.update(p.get("row_labels", []))
        strings.update(g["label"] for g in p["groups"])
    needed = {ord(ch) for t in strings for ch in str(t) if not ch.isspace()} - coverage
    if needed:
        candidates = []
        try:
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            data = fitz.Font("cjk").buffer
            # FreeType retains file handles on Windows. Reuse the per-user Matplotlib cache.
            path = Path(mpl.get_cachedir())/("cjk-"+hashlib.sha256(data).hexdigest()[:16]+".ttf")
            if not path.is_file() or path.read_bytes() != data:
                path.write_bytes(data)
            fm.fontManager.addfont(str(path))
            candidates.append(str(path))
        except (ImportError, AttributeError, RuntimeError, OSError):
            pass
        candidates.extend(sorted({e.fname for e in fm.fontManager.ttflist
                                  if str(e.fname).lower().endswith((".ttf", ".ttc"))}))
        for path in candidates:
            try:
                font = fm.get_font(path)
                supported = needed.intersection(font.get_charmap())
                if supported and font.family_name not in families:
                    families.append(font.family_name)
                    needed -= supported
                if not needed:
                    break
            except (RuntimeError, OSError):
                continue
        if needed:
            raise ValueError("No glyph coverage for " + "".join(map(chr, sorted(needed)[:12])) +
                             ". Install PyMuPDF or use verified translated labels.")
    mpl.rcParams.update({"font.family": families, "font.size": 8, "text.color": INK,
        "axes.edgecolor": MUTED, "axes.labelcolor": INK, "axes.labelsize": 8, "axes.labelpad": 4,
        "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": .65,
        "axes.formatter.useoffset": False, "axes.unicode_minus": True,
        "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelsize": 7, "ytick.labelsize": 7,
        "xtick.major.size": 2.6, "ytick.major.size": 2.6, "legend.fontsize": 7, "text.parse_math": False,
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "path", "svg.hashsalt": "rv1",
        "savefig.facecolor": "white", "figure.facecolor": "white", "lines.linewidth": 1.15})
    return families


def draw_ax(fig, ax, p, width):
    kind, groups = p["kind"], p["groups"]
    ax.set_axisbelow(True)
    if kind != "heatmap":
        ax.grid(axis="y", color=GRID, linewidth=.45)
        ax.xaxis.set_major_locator(ticker.MaxNLocator(4))
        ax.yaxis.set_major_locator(ticker.MaxNLocator(5))
    ax.set_xlabel(wrap(p["xlabel"], int(width/5.5)))
    ax.set_ylabel(wrap(p["ylabel"], 32))
    extra = None
    if p.get("horizontal"):
        ax.grid(False)
        ax.grid(axis="x", color=GRID, linewidth=.45)
        labels = [wrap(g["label"], 17) + (f"\nn={g['n']}" if "mean" in g else "") for g in groups]
        ax.set_yticks(range(len(groups)), labels)
        ax.set_ylim(len(groups)-.4, -.6)
        for i, g in enumerate(groups):
            avg = g["mean"] if "mean" in g else g["count"]
            ax.barh(i, avg, height=.62, color=PALETTE[0])
            if g["lo"] is not None:
                ax.errorbar(avg, i, xerr=max(0., avg-g["lo"]), fmt="none", color=INK,
                            elinewidth=1.05, capsize=3.5, capthick=1)
        ax.axvline(0, lw=.75, color=INK)
        if "count" in groups[0]:
            ax.xaxis.set_major_locator(ticker.MaxNLocator(4, integer=True))
        if all((g["lo"] if g["lo"] is not None else g.get("mean", g.get("count"))) >= 0 for g in groups):
            ax.set_xlim(left=0)
    elif kind in ("group", "bar"):
        labels = [wrap(g["label"], max(6, int((width-48)/len(groups)/4.8))) + f"\nn={g['n']}" for g in groups]
        if kind == "bar" and "count" in groups[0]:
            labels = [s.split("\nn=")[0] for s in labels]
        ax.set_xticks(range(len(groups)), labels, rotation=32 if max(map(len, labels)) > 17 else 0)
        ax.set_xlim(-.6, len(groups)-.4)
        for i, g in enumerate(groups):
            avg = g["mean"] if "mean" in g else g["count"]
            if kind == "group":
                ax.boxplot([g["values"]], positions=[i], widths=.58, manage_ticks=False, showfliers=False,
                           patch_artist=True, boxprops=dict(facecolor="#E3F1F7", edgecolor=PALETTE[0], lw=.85),
                           medianprops=dict(color=INK, linewidth=1.2),
                           whiskerprops=dict(color=MUTED, linewidth=.8), capprops=dict(color=MUTED))
                ax.scatter(i+np.array(g["jitter"]), g["values"], s=10, alpha=.53, lw=0, color=PALETTE[0], zorder=3)
                ax.scatter([i], [avg], s=19, color=PALETTE[1], marker="D", edgecolors=INK, lw=.55, zorder=6)
            else:
                ax.bar(i, avg, width=.65, color=PALETTE[0], linewidth=.6)
            if g["lo"] is not None:
                ax.errorbar(i, avg, yerr=max(0., avg-g["lo"]), fmt="none", color=INK, elinewidth=1.05,
                            capsize=3.5, capthick=1, zorder=5)
        if kind == "bar":
            ax.axhline(0, lw=.75, color=INK)
            if all(g["lo"] is None and g.get("count", g.get("mean")) >= 0 or
                   g["lo"] is not None and g["lo"] >= 0 for g in groups):
                ax.set_ylim(bottom=0)
    elif kind == "heatmap":
        a = np.array(p["matrix"])
        rows, cols = a.shape
        low, high = p["limits"]
        poly = ax.pcolormesh(a, cmap=p["cmap"], vmin=low, vmax=high, edgecolors="white", linewidth=.3)
        ax.invert_yaxis()
        ax.set_xticks(np.arange(cols)+.5, [wrap(k, 18) for k in p["columns"]], rotation=40, ha="right")
        ax.set_yticks(np.arange(rows)+.5, [wrap(k, 18) for k in p["row_labels"]])
        ax.tick_params(length=0)
        ax.spines[["left", "bottom"]].set_visible(False)
        extra = fig.add_axes([.8, .2, .03, .6])
        cb = fig.colorbar(poly, cax=extra, ticks=np.linspace(low, high, 5))
        cb.set_label(p["unit"], fontsize=7)
        cb.outline.set_visible(False)
        cb.solids.set_rasterized(False)
        for (r, c), val in np.ndenumerate(a):
            rgb = np.array(poly.cmap(poly.norm(val))[:3])
            lum = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4) @ [.2126,.7152,.0722]
            ax.text(c+.5, r+.5, f"{val:.2f}" if p["mode"] == "correlation" else f"{val:.3g}",
                    ha="center", va="center", fontsize=7, color="white" if lum < .18 else "black")
    else:
        for i, g in enumerate(groups):
            color, marker, ls = p["colors"][i], MARKS[i], LINES[i]
            if kind in ("pca", "scatter"):
                ax.scatter(g["x"], g["y"], marker=marker, color=color, edgecolors="white", lw=.25,
                           alpha=.78, s=13 if p["n"] < 800 else 7, zorder=3)
                if "line" in g:
                    ax.fill_between(g["grid"], g["low"], g["high"], color=color, alpha=.16, lw=0)
                    ax.plot(g["grid"], g["line"], color=color, linestyle=ls, zorder=4)
            elif kind == "distribution":
                ax.stairs(g["counts"], g["edges"], color=color, linestyle=ls)
                ax.stairs(g["counts"], g["edges"], fill=True, color=color, alpha=.14)
                if "kde" in g:
                    ax.plot(g["grid"], g["kde"], color=color, linestyle=ls, lw=.9)
                ax.set_ylim(bottom=0)
                ax.yaxis.set_major_locator(ticker.MaxNLocator(5, integer=True))
            else:
                vals = g["points"]
                times = [d["x"] for d in vals]
                if p["dates"]:
                    times = [dt.datetime.fromisoformat(t) for t in times]
                    loc = mdates.AutoDateLocator(minticks=3, maxticks=5, interval_multiples=False)
                    ax.xaxis.set_major_locator(loc)
                    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
                ax.plot(times, [d["mean"] for d in vals], color=color, linestyle=ls, marker=marker,
                        markersize=3.9, markeredgewidth=.35, markeredgecolor="white", markevery=max(1, len(vals)//24))
                if any(d["lo"] is not None for d in vals):
                    lo, hi = (np.array([d[k] for d in vals], float) for k in ("lo", "hi"))
                    ax.fill_between(times, lo, hi, color=color, alpha=.18, lw=0)
                    isolated = np.isfinite(lo) & ~np.r_[False, np.isfinite(lo[:-1])] & ~np.r_[np.isfinite(lo[1:]), False]
                    for j in np.flatnonzero(isolated):
                        ax.vlines(times[j], lo[j], hi[j], color=color)
    return extra


def header(p, cell):
    kind, groups = p["kind"], p["groups"]
    subtitle = f"n={p['n']}"
    if kind == "group":
        subtitle += "   ◆ Mean"
    elif kind == "bar":
        subtitle += "   Mean" if "mean" in groups[0] else "   Frequency"
    elif kind == "heatmap":
        subtitle += "   " + p["unit"] + "   [" + ", ".join(map(fmt, p["limits"])) + "]"
    elif kind == "trend":
        subtitle += "   Time-point means"
    elif kind == "distribution":
        subtitle += f"   {len(groups[0]['counts'])} bins"
        if any("kde" in g for g in groups):
            subtitle += "   + KDE"
    elif kind == "pca":
        subtitle += "   Standardized variables"
    elif kind == "scatter" and any("r" in g for g in groups):
        subtitle += "   " + next(g["fit"].upper() for g in groups if "r" in g)
    if p["error"] != "none":
        if any(g.get("lo") is not None for g in groups) or kind == "scatter" or any(
                d["lo"] is not None for g in groups for d in g.get("points", [])):
            subtitle += "   |   " + p["error"]
    lines = []
    if p["omitted"]:
        subtitle += f"   |   Top {len(groups)} by n"
    if p["colors"] and kind not in ("group", "bar") and (p["series_by"] or kind == "scatter"):
        for i, g in enumerate(groups):
            legend = f"{label(g['label'])}  n={g['n']}" if p["series_by"] else ""
            if kind == "scatter":
                if "r" in g:
                    legend += f"    r={g['r']:.2f}   ρ={g['rho']:.2f}"
                    if "r2" in g:
                        legend += f"   R²={g['r2']:.2f}"
                    legend += "   " + ptext(g["p"])
                elif g["note"] != "Fit disabled":
                    legend += "    " + g["note"]
            if legend.strip():
                lines.append(wrap(legend.strip(), int((cell-36)/4.25)))
    title = wrap(p["panel"]+"  "+p["title"], int((cell-19)/6.5))
    subtitle = wrap(subtitle, int((cell-18)/4.25))
    total = 13*(1+title.count("\n")) + 10*(1+subtitle.count("\n")) + sum(11*(1+s.count("\n")) for s in lines)
    return title, subtitle, lines, total


def draw(panels, spec, out):
    dpi, w = spec["dpi"], spec["width_mm"]*72/25.4
    cols = int(spec.get("ncols", 2 if w > 400 and len(panels) > 1 else 1))
    if cols < 1 or cols > len(panels) or w/cols < 222:
        raise ValueError("Allow >=79 mm per panel. Reduce ncols or increase width_mm")
    cell = w/cols
    heads = [header(p, cell) for p in panels]
    row_heights = []
    for i in range(0, len(panels), cols):
        sizes = []
        for j in range(i, min(i+cols, len(panels))):
            p = panels[j]
            if p["kind"] == "heatmap":
                target = max(216, min(360, .76*cell+48), 90+17*len(p["row_labels"]))
            elif p.get("horizontal"):
                lines = max(wrap(g["label"], 17).count("\n")+1+int("mean" in g) for g in p["groups"])
                target = max(174, 45+len(p["groups"])*(10*lines+6))
            else:
                target = min(285, max(174, cell*.69))
            sizes.append(heads[j][3]+target+12)
        row_heights.append(max(sizes))
    if "height_mm" in spec:
        h = spec["height_mm"]*72/25.4
    else:
        spec["height_mm"] = round(sum(row_heights)*25.4/72, 4)
        h = spec["height_mm"]*72/25.4
    row_heights = [s*h/sum(row_heights) for s in row_heights]
    if dpi*dpi*w*h/72**2 > 85e6:
        raise ValueError("Figure too large. Split panels or lower dpi to 300")
    with mpl.rc_context(), warnings.catch_warnings():
        warnings.filterwarnings("error", message=".*Glyph .*missing.*")
        families = theme(panels)
        fig = plt.figure(figsize=(w/72, h/72), dpi=144)
        rects = []
        def font(x, y, text, size, color, weight="normal"):
            fig.text(x/w, 1-y/h, text, ha="left", va="top", fontsize=size,
                     color=color, fontweight=weight, linespacing=1.2)
        for j, p in enumerate(panels):
            r, c = divmod(j, cols)
            top = sum(row_heights[:r])
            x0, x1 = c*cell+9, (c+1)*cell-9
            title, subtitle, legends, heading = heads[j]
            y = top+8
            font(x0, y, title, 9.5, INK, "bold" if title.isascii() else "normal")
            y += 13*(1+title.count("\n"))
            font(x0, y, subtitle, 7, MUTED)
            y += 10*(1+subtitle.count("\n"))
            for i, s in enumerate(legends):
                style = LINES[i] if p["kind"] in ("distribution", "trend") or "line" in p["groups"][i] else "none"
                marker = "none" if p["kind"] == "distribution" else MARKS[i]
                fig.add_artist(Line2D([x0/w, (x0+12)/w], [1-(y+4)/h]*2, marker=marker, markevery=[1],
                                      markersize=3.5, color=p["colors"][i], transform=fig.transFigure, ls=style))
                font(x0+19, y, s, 7, INK)
                y += 11*(1+s.count("\n"))
            row_header = max(head[3] for head in heads[r*cols:(r+1)*cols])
            bounds = np.array([x0, h-top-row_heights[r]+8, x1, h-top-8-row_header-5])
            ax = fig.add_axes([.2, .2, .5, .5])
            extra = draw_ax(fig, ax, p, cell)
            rects.append((ax, extra, bounds))
        # Measure labels in points at the final column width, leave axes in their own cells.
        margins = [np.array([30., 28., 58. if cb else 6., 6.]) for ax, cb, b in rects]
        for step in range(5):
            for (ax, cb, box), (left, bottom, right, top) in zip(rects, margins):
                a, b, x, y = box + [left, bottom, -right, -top]
                if x-a < 65 or y-b < 49:
                    raise ValueError("Insufficient label space. Use shorter labels, wider panels or increased height_mm")
                ax.set_position([a/w, b/h, (x-a)/w, (y-b)/h])
                if cb is not None:
                    cb.set_position([(x+7)/w, b/h, 6/w, (y-b)/h])
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            for j, (ax, cb, box) in enumerate(rects):
                data = ax.get_window_extent(renderer).extents / 2
                tight = ax.get_tightbbox(renderer).extents / 2
                if cb is not None:
                    tight[2] = cb.get_tightbbox(renderer).x1 / 2
                delta = (tight-data)*[-1,-1,1,1] + 2
                margins[j] = delta if step < 2 else np.maximum(margins[j], delta)
            for k in range(0, len(rects), cols):
                row = margins[k:k+cols]
                for margin in row:
                    margin[[1, 3]] = np.max(row, axis=0)[[1, 3]]
        for obj in fig.findobj(Text):
            if obj.get_visible() and obj.get_text() and obj.get_transform() == fig.transFigure:
                box = obj.get_window_extent(renderer)
                if box.x1 > w*2-3 or box.x0 < 2 or box.y1 > h*2 or box.y0 < 0:
                    raise ValueError("Header exceeds canvas. Shorten title or group label")
        for name, meta in [("pdf", {"CreationDate": None, "ModDate": None}), ("svg", {"Date": None})]:
            fig.savefig(out/("figure."+name), dpi=dpi, metadata=meta)
        png = out/"figure.png"
        fig.savefig(png, dpi=dpi, facecolor="white", transparent=False)
        plt.close(fig)
        with Image.open(png) as f:
            rgb = f.convert("RGB")
        # PNG stores integer pixels per metre. Round upward to meet the nominal minimum.
        actual_dpi = math.ceil(dpi / .0254) * .0254
        rgb.save(png, dpi=(actual_dpi, actual_dpi))
    return families


def example(target):
    doc = (HERE.parent/"examples/minimal_example/README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"~~~\w+ ([\w./-]+)\n(.*?)\n~~~", doc, re.S)
    if not blocks:
        raise ValueError("No example blocks found")
    for name, body in blocks:
        dest = target/name
        dest.resolve().relative_to(target.resolve())
        if dest.exists():
            raise ValueError(f"Refusing to replace {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        write(dest, body)
        print(dest)


def render(args):
    default = HERE/"chart_spec.json"
    replay = Path(__file__).name == "reproduce_plot.py"
    path = args.spec or (default if replay and not args.input else None)
    spec = read(path) if path else {}
    out = (args.out or (HERE if replay else Path("/app/output") if Path("/app").is_dir() else Path("output"))).resolve()
    if not args.input and "source" not in spec:
        raise ValueError("Use --input FILE --auto or --spec FILE with source")
    source = (args.input or path.parent/spec["source"]).resolve()
    if not source.is_file():
        raise ValueError(f"Source file not found: {source}")
    if Path(str(source)+"-wal").exists() and Path(str(source)+"-wal").stat().st_size:
        raise ValueError("Active SQLite WAL. Make a consistent sqlite3 backup first")
    before = digest(source)
    rows, meta = load(source, args.table or spec.get("table"))
    quality = profile(rows, meta)
    if args.auto or not spec.get("panels"):
        spec["panels"] = [quality["auto"]]
    spec["table"] = meta.get("table")
    spec.setdefault("source_label", source.name)
    spec.setdefault("duplicates", "keep")
    spec.setdefault("palette", PALETTE)
    spec.setdefault("seed", 2718)
    spec["width_mm"] = float(args.width_mm or spec.get("width_mm", 175 if len(spec["panels"]) > 1 else 85))
    spec["dpi"] = int(args.dpi or spec.get("dpi", 300))
    if not (80 <= spec["width_mm"] <= 220 and 300 <= spec["dpi"] <= 1200):
        raise ValueError("Use width_mm 80..220 and dpi 300..1200")
    if not isinstance(spec["palette"], list) or len(spec["palette"]) < 4 or any(
            not re.fullmatch("#[0-9a-fA-F]{6}", c) for c in spec["palette"]):
        raise ValueError("palette requires four or more six-digit hex colors")
    spec["source"] = "source_snapshot" + source.suffix
    case_path = args.case
    if not case_path and not replay and Path("/input/case.json").is_file():
        case_path = Path("/input/case.json")
    case = read(case_path) if case_path else {}
    out.mkdir(parents=True, exist_ok=True)
    if source.parent == out and source.name != spec["source"]:
        raise ValueError("Keep raw input outside the destination directory")
    with tempfile.TemporaryDirectory(dir=out) as directory:
        dest = Path(directory)
        snapshot = dest/spec["source"]
        shutil.copyfile(source, snapshot)
        if before != digest(snapshot) or before != digest(source):
            raise ValueError("Source changed during export")
        panels = compute(spec, snapshot)
        fonts = draw(panels, spec, dest)
        write(dest/"figure_caption.md", caption(panels, spec))
        write(dest/"chart_spec.json", spec)
        write(dest/"profile.json", quality)
        shutil.copyfile(__file__, dest/"reproduce_plot.py")
        shutil.copyfile(HERE/"profile_for_viz.py", dest/"profile_for_viz.py")
        files = {p.name: digest(p) for p in sorted(dest.iterdir()) if p != snapshot}
        src = dict(file=spec["source"], sha256=before, table=spec.get("table"), original=spec["source_label"],
                   rows=quality["rows"], query=meta.get("query"))
        summary = dict(panels=panels, source=src, files=files, fonts=fonts,
                       versions=dict(python=platform.python_version(), numpy=np.__version__,
                                     matplotlib=mpl.__version__, pillow=PIL.__version__),
                       **{k: spec[k] for k in ("width_mm", "height_mm", "dpi")})
        write(dest/"plot_data_summary.json", summary)
        result = dict(case_id=case.get("case_id", "local-"+before[:12]), status="partial" if case_path else "rendered",
                      sources=[src], uncertainty=quality["warnings"]+["Verify measurement units, independence and task-specific assumptions."],
                      changes=dict(duplicates=spec["duplicates"], where=spec.get("where", {}),
                                   excluded=[{k: len(v) for k,v in p["excluded"].items()} for p in panels]),
                      artifacts=sorted([*files, "plot_data_summary.json", spec["source"]]),
                      findings=[{k: p[k] for k in ("panel", "kind", "n", "error")} for p in panels])
        if case_path:
            from profile_for_viz import contract_fields
            for key in contract_fields(case):
                result.setdefault(key, None)
        # Preserve case-specific answers for in-place replay. Never overwrite a manual result silently.
        existing = out/"result.json"
        if existing.exists():
            if read(existing) != result:
                write(dest/"result.draft.json", result)
                print("Existing result.json retained. Reconcile result.draft.json and re-audit.", file=sys.stderr)
        else:
            write(dest/"result.json", result)
        if (out/"audit.json").is_file():
            (out/"audit.json").unlink()
        for file in list(dest.iterdir()):
            if file == snapshot and out/file.name == source:
                continue
            file.replace(out/file.name)
    print(json.dumps(dict(output=str(out), panels=result["findings"], warnings=quality["warnings"][:4],
                          fill=[k for k, v in result.items() if v is None]), ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, help="JSON spec. Source paths relative to spec")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--table")
    parser.add_argument("--width-mm", type=float)
    parser.add_argument("--dpi", type=int)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--example", type=Path, help="Unpack synthetic CSV, SQL and templates to a fresh directory")
    args = parser.parse_args()
    try:
        if args.example:
            example(args.example)
        else:
            render(args)
    except Exception as exc:
        parser.error(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
