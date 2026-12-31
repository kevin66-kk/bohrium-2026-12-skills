"""Merge a case contract, replay calculations, and reconcile data, report and JSON."""
import argparse
import hashlib
import itertools
import json
import math
import statistics
import sys
from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True


def read(path):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError(f"{path.name}: duplicate JSON key")
        return dict(pairs)
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    json.dumps(obj, allow_nan=False)
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name}: expected JSON object")
    return obj


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def fields(node):
    """Accept name lists, named descriptors, plain maps and JSON Schema objects."""
    if isinstance(node, str):
        if node.strip().startswith(("[", "{")):
            return fields(json.loads(node))
        return {s.strip(): {} for s in node.split(",") if s.strip()}
    if isinstance(node, list):
        result = {}
        for item in node:
            name = None
            if isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key", "field_name")
                             if isinstance(item.get(k), str)), None)
            result.update({name: item} if name else fields(item))
        return result
    if not isinstance(node, dict):
        raise ValueError("output_contract format not recognized")
    result, wrapped = {}, False
    for tag in ("required", "required_keys", "required_fields", "fields", "properties"):
        block = node.get(tag)
        if isinstance(block, dict) and isinstance(block.get("type"), str) and tag != "properties":
            continue
        if isinstance(block, (dict, list)):
            wrapped = True
            result.update(block if isinstance(block, dict) else fields(block))
    return result if wrapped or node.get("type") == "object" else node


def types(spec):
    if isinstance(spec, list):
        return ["array"]
    kind = spec.get("type") if isinstance(spec, dict) else spec
    return [str(k).lower() for k in (kind if isinstance(kind, list) else [kind])]


def validate(value, spec, loc, errors):
    allowed = types(spec)
    if value is None:
        if "null" not in allowed:
            errors.append(f"{loc}: missing value, supply --extra or document partial")
        return
    checks = {"string": str, "text": str, "number": (int, float), "float": (int, float),
              "integer": int, "int": int, "array": list, "list": list, "object": dict,
              "dict": dict, "boolean": bool, "bool": bool}
    want = [checks[k] for k in allowed if k in checks]
    if want and not any(isinstance(value, t) and (t is bool or type(value) is not bool) for t in want):
        errors.append(f"{loc}: expected {allowed}, got {type(value).__name__}")
        return
    if not isinstance(spec, dict):
        return
    if "enum" in spec and value not in spec["enum"]:
        errors.append(f"{loc}: outside contract enum")
    if isinstance(value, dict) and any(k in spec for k in ("properties", "fields", "required")):
        for key, sub in fields(spec).items():
            if key not in value:
                errors.append(f"{loc}/{key}: missing field")
            else:
                validate(value[key], sub, loc + "/" + key, errors)
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            validate(item, spec["items"], f"{loc}/{i}", errors)


def resolve(x, stats):
    """Expand {"$stats":"/tests/0/p"} using JSON Pointer, without evaluating code."""
    if isinstance(x, dict) and set(x) == {"$stats"}:
        ptr = x["$stats"]
        if ptr and not ptr.startswith("/"):
            raise ValueError(f"invalid $stats pointer {ptr}")
        for key in ptr.split("/")[1:]:
            key = key.replace("~1", "/").replace("~0", "~")
            if isinstance(stats, list) and key.isdigit():
                key = int(key)
            stats = stats[key]
        return stats
    if isinstance(x, list):
        return [resolve(v, stats) for v in x]
    if isinstance(x, dict):
        return {k: resolve(v, stats) for k, v in x.items()}
    return x


def downgrade(result, errors):
    result["status"] = "partial"
    if isinstance(result["uncertainties"], list):
        result["uncertainties"].extend(errors)
    else:
        result["uncertainties"] = str(result["uncertainties"]) + " " + " | ".join(errors)


def assemble(stats, case, old, extra, errors):
    src = stats["source"]
    spec = fields(case.get("output_contract", {}))
    cid = case.get("case_id")
    if cid is None:
        errors.append("case.json: missing case_id")
    primary = {k: stats[k] for k in ("flow", "design", "descriptive", "diagnostics", "tests",
                                     "chart", "seed", "versions")}
    evidence = dict(path=src["path"], sha256=src.get("sha256"), table=src.get("table"),
                    sql=src.get("sql"), statistics="stats_results.json", report="stats_report.md", cleaned="cleaned.csv")
    if stats["config"].get("plot") and stats["analysis_rows"]:
        evidence["figure"] = "verification.svg"
    result = dict(primary, case_id=cid, status=stats["status"], uncertainties=list(stats["warnings"]),
                  evidence=evidence if {"object", "dict"}.intersection(types(spec.get("evidence"))) else [evidence])
    aliases = dict(stats, results=primary, statistics=primary, analysis_results=primary,
                   summary=stats["descriptive"], report="stats_report.md", report_path="stats_report.md")
    for k in spec:
        if k not in result:
            result[k] = aliases.get(k)
    # Keep manual fields across re-merges. Derived fields are always rebuilt from this run.
    if old.get("case_id", cid) != cid:
        old = {}
    protected = set(primary) | {"case_id", "_stats_refs"}
    baseline = protected | {"status", "evidence", "uncertainties"}
    custom = {k: v for k, v in old.items() if k not in baseline and k not in aliases and v is not None}
    custom.update(old.get("_stats_refs", {}))
    custom.update(extra)
    for k, value in custom.items():
        if k in protected:
            if k in extra and result.get(k) != value:
                errors.append(f"{k}: protected field cannot be overridden")
            continue
        try:
            value = resolve(value, stats)
            if k == "status":
                if value == "partial":
                    result[k] = value
                elif value != result[k]:
                    errors.append("status: cannot upgrade an incomplete analysis")
            elif k in ("evidence", "uncertainties") and isinstance(result[k], list):
                result[k].extend(value if isinstance(value, list) else [value])
            elif k == "evidence":
                result[k] = {**value, **evidence}
            else:
                result[k] = value
        except (KeyError, ValueError, IndexError, TypeError, AttributeError) as exc:
            if k not in baseline:
                result[k] = None
            errors.append(f"{k}: unresolved $stats pointer ({exc})")
    if custom.keys() - protected:
        result["_stats_refs"] = {k: v for k, v in custom.items() if k not in protected}
    for k in ("evidence", "uncertainties"):
        column = spec.get(k, {})
        if "string" in types(column):
            result[k] = json.dumps(result[k], ensure_ascii=False)
        elif isinstance(column, dict) and "string" in types(column.get("items")) and isinstance(result[k], list):
            result[k] = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in result[k]]
    for k, desc in spec.items():
        validate(result[k], desc, "result.json/" + k, errors)
    if errors:
        downgrade(result, errors)
    return result


def compare(a, b, path, errors):
    if len(errors) >= 25:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(a.keys() | b.keys()):
            if k not in a or k not in b:
                errors.append(f"{path}/{k}: missing or unexpected")
            else:
                compare(a[k], b[k], path + "/" + k, errors)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            errors.append(f"{path}: expected {len(a)} items, got {len(b)}")
        for i, (u, v) in enumerate(zip(a, b)):
            compare(u, v, f"{path}/{i}", errors)
    elif type(a) is not type(b) or a != b:
        errors.append(f"{path}: expected {str(a)[:72]!r}, got {str(b)[:72]!r}")


def check_tests(s, errors):
    """Independent arithmetic on retained rows. Never invert a bootstrap CI as a p test."""
    tests, rows, design = s["tests"], s["analysis_rows"], s["design"]
    if not tests:
        return

    def close(actual, expected, label):
        if actual is None or not math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-10):
            errors.append(f"{label}: independent calculation gives {expected}")

    def ranks(xs):
        xs_sorted = sorted(xs)
        return [(bisect_left(xs_sorted, v) + bisect_right(xs_sorted, v) + 1)/2 for v in xs]

    # Family-wise and FDR adjustments use the same unadjusted family, never adjusted p inputs.
    for family in sorted({t["family"] for t in tests}):
        pool = sorted((t["p"], i) for i, t in enumerate(tests) if t["family"] == family and t["p"] is not None)
        m, holm, bh = len(pool), 0., 1.
        for j, (p, i) in enumerate(pool):
            holm = max(holm, min(1., (m-j)*p))
            close(tests[i].get("p_holm"), holm, f"tests/{i}/p_holm")
            q, k = pool[-1-j]
            bh = min(bh, m*q/(m-j))
            close(tests[k].get("p_bh"), bh, f"tests/{k}/p_bh")
    mode = design["mode"]
    y = [row[design["y"]] for row in rows]
    if mode == "compare":
        groups = {k: [] for k in s["diagnostics"]["sizes"]}
        for row in rows:
            groups.setdefault(str(row[design["group"]]), []).append(row[design["y"]])
        if len(groups) > 2:
            all_y = list(itertools.chain.from_iterable(groups.values()))
            if tests[0]["method"] == "Kruskal-Wallis":
                all_y = ranks(all_y)
            ss = statistics.variance(all_y)*(len(all_y)-1)
            within = offset = 0
            for group in groups.values():
                within += (len(group)-1)*statistics.variance(all_y[offset:offset+len(group)])
                offset += len(group)
            close(tests[0]["estimate"], 1-within/ss, "tests/0/estimate")
        pairs = {f"{a} − {b}": (groups[a], groups[b]) for a, b in itertools.combinations(groups, 2)}
        for i, test in enumerate(tests):
            if test["contrast"] not in pairs:
                continue
            a, b = pairs[test["contrast"]]
            n, m = len(a), len(b)
            if test["effect"] == "Cliff delta":
                b = sorted(b)
                value = sum(bisect_left(b,x) + bisect_right(b,x) - m for x in a)/(n*m)
            elif test["effect"] == "Hedges g":
                d, df = statistics.mean(a) - statistics.mean(b), n+m-2
                close(test["difference"], d, f"tests/{i}/difference")
                var = ((n-1)*statistics.variance(a)+(m-1)*statistics.variance(b))/df
                value = d/math.sqrt(var*df/2)*math.exp(math.lgamma(df/2) - math.lgamma((df-1)/2))
            else:
                continue
            close(test["estimate"], value, f"tests/{i}/estimate")
        return
    x = [row[design["x"]] for row in rows]
    if mode == "paired":
        d = [a-b for a,b in zip(x,y)]
        if tests[0]["method"] == "Paired t":
            close(tests[0]["difference"], statistics.mean(d), "tests/0/difference")
            value = statistics.mean(d) / statistics.stdev(d)
        else:
            d = [v for v in d if v]
            weights = ranks([abs(v) for v in d])
            value = sum(math.copysign(w,v) for w,v in zip(weights,d)) / sum(weights)
        close(tests[0]["estimate"], value, "tests/0/estimate")
    elif mode == "association":
        for i, t in enumerate(tests):
            a, b = (ranks(x), ranks(y)) if t["method"] == "Spearman" else (x, y)
            ma, mb = statistics.mean(a), statistics.mean(b)
            cov = math.fsum((u-ma)*(v-mb) for u,v in zip(a,b))/(len(a)-1)
            if t["method"] == "OLS HC3":
                value = cov / statistics.variance(a)
                close(s["diagnostics"]["intercept"], mb-value*ma, "diagnostics/intercept")
            else:
                value = cov / (statistics.stdev(a)*statistics.stdev(b))
            close(t["estimate"], value, f"tests/{i}/estimate")
    elif mode == "contingency":
        rx, cy, cells = Counter(x), Counter(y), Counter(zip(x,y))
        chi2 = sum((cells[a,b]-r*c/len(rows))**2/(r*c/len(rows))
                   for a,r in rx.items() for b,c in cy.items())
        v = math.sqrt(chi2/len(rows)/(min(len(rx),len(cy))-1))
        close(tests[0]["estimate"], v, "tests/0/estimate")
        if len(rx) == len(cy) == 2:
            counts = [cells[a,b] for a in rx for b in cy]
            a,b,c,d = [n + (.5 if min(counts) == 0 else 0) for n in counts]
            close(tests[0]["OR"]["estimate"], a*d/(b*c), "tests/0/OR")
            close(tests[0]["RR"]["estimate"], a*(c+d)/(c*(a+b)), "tests/0/RR")


def check_stats(s, errors):
    src, flow = s["source"], s["flow"]
    if not Path(src["path"]).is_file():
        raise FileNotFoundError(f"source file unavailable, cannot verify SHA-256: {src['path']}")
    digest = hashlib.sha256()
    with Path(src["path"]).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            digest.update(block)
    if digest.hexdigest() != src["sha256"]:
        errors.append("source.sha256 changed")
    if s["seed"] != 42 or not all(s["versions"].get(k) for k in ("python", "numpy", "scipy", "sqlite")):
        errors.append("seed or versions incomplete")
    if (src["n_rows"] != flow["raw"] or flow["raw"] != flow["used"] + flow["excluded"] + flow["duplicates_removed"]
            or min(flow[k] for k in ("raw", "used", "excluded", "duplicates_removed")) < 0
            or flow["used"] != len(s["analysis_rows"])):
        errors.append("sample flow inconsistent")
    ledger = []
    for kind, count in (("used_rows","used"), ("excluded_rows","excluded"), ("duplicate_rows","duplicates_removed")):
        ids = s["cleaning"][kind]
        if len(ids) != flow[count]:
            errors.append(f"cleaning/{kind}: count differs from flow/{count}")
        ledger.extend(ids)
    if len(ledger) != flow["raw"] or any(i != v for i,v in enumerate(sorted(ledger),1)):
        errors.append("cleaning: retained, excluded and duplicate row IDs must partition source records")
    # Recompute from the analysis sample only where it covers the full descriptive denominator.
    for i, d in enumerate(s["descriptive"]):
        n = d["n"]
        if n < 0 or d["missing"] < 0 or n + d["missing"] > flow["raw"] - flow["duplicates_removed"]:
            errors.append(f"descriptive/{i}: sample size inconsistent")
        vals = [r.get(d["field"]) for r in s["analysis_rows"]
                if d["group"] is None or str(r.get(s["design"].get("group"))) == d["group"]]
        vals = [x for x in vals if type(x) in (int, float)]
        if n and len(vals) == n:
            metrics = dict(mean=statistics.mean(vals), median=statistics.median(vals), min=min(vals), max=max(vals))
            if n > 1:
                metrics["sd"] = statistics.stdev(vals)
            for k, v in metrics.items():
                if d[k] is None or not math.isclose(d[k], v, rel_tol=1e-10, abs_tol=1e-10):
                    errors.append(f"descriptive/{i}/{k}: independent calculation differs")
    for i, test in enumerate(s["tests"]):
        loc, p = f"tests/{i}", test["p"]
        for key in ("p", "p_holm", "p_bh", "p_tukey"):
            v = test.get(key)
            if v is not None and (not 0 <= v <= 1 or (key in ("p_holm", "p_bh") and p is not None and v < p - 1e-12)):
                errors.append(f"{loc}/{key}: invalid probability")
        for key, v in test.items():
            if key.endswith("ci95") and v is not None and (len(v) != 2 or v[0] > v[1]):
                errors.append(f"{loc}/{key}: invalid interval")
        effect, value = test["effect"].lower(), test["estimate"]
        if value is not None and any(x in effect for x in ("cliff", "biserial", "pearson", "spearman", "cram")) and abs(value) > 1 + 1e-10:
            errors.append(f"{loc}/estimate: outside effect range")
        if test["method"] in ("Paired t", "Student t", "Welch t", "Tukey HSD"):
            for key, pv in (("difference_ci95", p), ("simultaneous_ci95",test.get("p_tukey"))):
                ci = test.get(key)
                if ci and pv is not None and abs(pv - .05) > 1e-9:
                    if (ci[0] > 0 or ci[1] < 0) != (pv < .05):
                        errors.append(f"{loc}/{key}: two-sided p disagrees with matched mean-difference CI")
        if test["method"] == "OLS HC3" and test["ci95"] and p is not None and abs(p-.05)>1e-9:
            lo, hi = test["ci95"]
            if (lo > 0 or hi < 0) != (p < .05):
                errors.append(f"{loc}/ci95: HC3 slope p disagrees with CI")
    check_tests(s, errors)


def check_text(path, ideal, errors):
    actual = path.read_text(encoding="utf-8")
    ideal = ideal.replace("\r\n","\n").replace("\r","\n")
    if actual == ideal:
        return
    for i, (a, b) in enumerate(itertools.zip_longest(ideal.splitlines(True), actual.splitlines(True)), 1):
        if a != b:
            j = next((j for j, pair in enumerate(itertools.zip_longest(a or "", b or "")) if pair[0] != pair[1]), 0)
            errors.append(f"{path.name}:{i}:{j+1} expected {(a or '')[j:j+40]!r}, got {(b or '')[j:j+40]!r}")
            return


def check_report(path, ideal, errors):
    """Verify the auto-rendered report block is intact while permitting appended interpretation."""
    actual = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    ideal = ideal.replace("\r\n", "\n").replace("\r", "\n")
    if actual == ideal:
        return
    ideal_core = ideal.rstrip("\n")
    if actual.startswith(ideal_core) and (len(actual) == len(ideal_core) or actual[len(ideal_core)] == "\n"):
        return
    if ideal_core and ideal_core in actual:
        return
    ideal_lines = ideal.splitlines(True)
    actual_lines = actual.splitlines(True)[:len(ideal_lines)]
    for i, (a, b) in enumerate(itertools.zip_longest(ideal_lines, actual_lines), 1):
        if a != b:
            j = next((j for j, pair in enumerate(itertools.zip_longest(a or "", b or "")) if pair[0] != pair[1]), 0)
            errors.append(f"{path.name}:{i}:{j+1} expected {(a or '')[j:j+40]!r}, got {(b or '')[j:j+40]!r}")
            return


def audit(args, errors):
    out = args.out
    stats = read(out / "stats_results.json")
    if Path(stats["source"]["path"]).resolve() in ((out / "result.json").resolve(), (out / "audit.json").resolve()):
        raise PermissionError("output would overwrite input")
    case_file = args.case or Path("/input/case.json")
    case = read(case_file) if args.case or case_file.exists() else {"case_id": Path(stats["source"]["path"]).stem}
    extra = read(args.extra) if args.extra else {}
    target = out / "result.json"
    old = read(target) if target.exists() else {}
    expected = assemble(stats, case, old, extra, errors)
    prior = len(errors)
    if args.merge:
        write(target, expected)
    if target.is_file():
        compare(expected, read(target), "result.json", errors)
    else:
        errors.append("result.json missing, run --merge")
    try:
        check_stats(stats, errors)
        import run_stats as rs
        check_report(out / "stats_report.md", rs.render(stats), errors)
        check_text(out / "cleaned.csv", rs.cleaned_csv(stats), errors)
        if stats["config"].get("plot") and stats["analysis_rows"]:
            check_text(out / "verification.svg", rs.figure(stats), errors)
        compare(rs.analyze(stats["config"]), stats, "stats_results.json", errors)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    if args.merge and len(errors) > prior:
        downgrade(expected, errors[prior:])
        write(target, expected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path)
    parser.add_argument("--extra", type=Path, help="JSON extension fields, optionally bound with $stats pointers")
    parser.add_argument("--merge", action="store_true", help="build result.json before checking")
    args = parser.parse_args(argv)
    errors = []
    try:
        out = args.out.resolve()
        if Path("/input").resolve() in (out, *out.parents):
            raise PermissionError("read-only /input")
        protected = [p.resolve() for p in (args.case, args.extra) if p]
        for path in (out / "audit.json", out / "result.json"):
            if path.is_symlink() or path.resolve() in protected or (path.exists() and path.stat().st_nlink > 1):
                raise PermissionError("unsafe output path")
        audit(args, errors)
    except PermissionError as exc:
        print(json.dumps(dict(status="FAIL", errors=[str(exc)]), ensure_ascii=False))
        return 1
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    record = dict(status="FAIL" if errors else "PASS", errors=errors)
    print(json.dumps(record, ensure_ascii=False))
    args.out.mkdir(parents=True, exist_ok=True)
    write(args.out / "audit.json", record)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
