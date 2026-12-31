"""Read back all D01 artifacts. Exit 0 for consistent evidence or 1 with diagnostics."""
import csv
import json
import platform
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from statistics import median, quantiles

import clean_pipeline as engine
from profile_raw import read_table, normalize_key


def csv_rows(path, header):
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f, strict=True)
        actual = next(reader, None)
        if actual != header:
            raise ValueError(f"{path.name}: header mismatch {actual!r} != {header!r}")
        rows = []
        for i, values in enumerate(reader, 1):
            if len(values) != len(header):
                raise ValueError(f"{path.name} record {i}: wrong width")
            rows.append(dict(zip(header, values)))
        return rows


def unique(rows, columns):
    index = {}
    for row in rows:
        key = tuple(row[k] for k in columns)
        if key in index:
            raise ValueError("duplicate ledger reference " + repr(key))
        index[key] = row
    return index


def check_type(where, value, schema, errors):
    """Check common JSON Schema descriptors. Free-text contract semantics need review."""
    if not isinstance(schema, dict):
        return
    types = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int,
             "number": (int, float), "null": type(None)}
    kind = schema.get("type")
    if isinstance(kind, str) and kind in types:
        if not isinstance(value, types[kind]) or (type(value) is bool and kind in ("integer", "number")):
            errors.append(where + " expected type " + kind)
    if "enum" in schema and value not in schema["enum"]:
        errors.append(where + " outside enum")
    if isinstance(value, dict):
        for k in schema.get("required", []) if isinstance(schema.get("required"), list) else []:
            if k not in value:
                errors.append(where + " missing " + k)
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                check_type(where + "." + k, value[k], sub, errors)
    if isinstance(value, list) and "items" in schema:
        for v in value:
            check_type(where + "[]", v, schema["items"], errors)


class Audit:
    def __init__(self):
        self.errors = []
        self.checked = 0
        self.counts = {}

    def eq(self, key, actual, expected):
        self.checked += 1
        if type(actual) != type(expected) or actual != expected:
            if len(self.errors) < 100:
                self.errors.append(f"{key}: found {str(actual)[:160]!r}, expected {str(expected)[:160]!r}")

    def check_numeric(self, where, entry, spec, rules, actual):
        """Independently invert a unit conversion as an exact rational."""
        if not spec or spec.get("type") != "number" or entry["state"] in engine.MISSING:
            return
        text = engine.normalized(entry["original"], spec, rules, []).replace("−", "-")
        if spec.get("inline_unit"):
            text = re.match(engine.NUMBER, text)[0]
        initial = Fraction(text.replace(",", ""))
        self.eq(where + ".true_zero", entry["state"] == "TRUE_ZERO", initial == 0)
        restored = Fraction(actual)
        if entry["unit"]:
            source, target = engine.unit(entry["source_unit"]), entry["unit"]
            a, b, c, d = map(Fraction, engine.factors(source, target, spec))
            exact = Fraction(entry["ratio"])
            self.eq(where + ".reverse", (exact * c + d - b) / a, initial)
            if "ROUND_50SIG" in entry["flags"]:
                self.eq(where + ".rounding", abs(restored - exact) <= abs(exact) / 10**49, True)
            else:
                self.eq(where + ".precision", restored, exact)
        else:
            self.eq(where + ".precision", restored, initial)

    def audit(self, args):
        out = args.out
        rules = engine.read_json(args.rules, rules=True)
        report = engine.read_json(out / "quality_report.json")
        result = engine.read_json(out / "result.json")
        manifest = engine.read_json(out / "run_manifest.json")
        raw_header, raw, meta = read_table(args.input, rules.get("encoding", "auto"),
                                           rules.get("delimiter", "auto"))
        engine.validate(rules, raw_header, args.case is not None or Path("/input").resolve() in args.input.resolve().parents)
        names = ["__row", "__issues"] + raw_header
        names += [h + "__" + a for h in raw_header for a in ("state", "unit", "flags")]
        clean = csv_rows(out / "cleaned_data.csv", names)
        if "export" in rules:
            view = rules["export"]
            projected = csv_rows(out / view["file"], list(view["columns"]))
            self.eq("export length", len(projected), len(clean))
            for i, (dest, src) in enumerate(zip(projected, clean), 1):
                for k, original in view["columns"].items():
                    self.eq(f"export[{i}].{k}", dest[k], src[original])
        log = csv_rows(out / "change_log.csv", engine.LOG)
        review = csv_rows(out / "quarantine_or_conflicts.csv", engine.REVIEW)
        traces = unique(log, ["row", "field"])
        retained = {int(r["__row"]): r for r in clean}
        reviewed = {int(r["row"]): r for r in review}
        self.eq("cleaned_data.unique", len(retained), len(clean))
        self.eq("review.unique", len(reviewed), len(review))
        self.eq("report.source", report.get("source"), meta)
        self.eq("report.basis", report.get("basis"), rules.get("basis", "verbatim"))
        self.eq("report.rules_file", report.get("rules_file"), "rules.json")
        self.eq("report.unconfigured", report.get("unconfigured"),
                [h for h in raw_header if h not in rules.get("fields", {})])
        keys = rules.get("primary_key", [])
        self.eq("report.primary_key", report.get("primary_key"), keys)

        # Reconstruct membership from the original sequence, never from report totals.
        whole, duplicates, malformed = {}, {}, set()
        expected_rows, expected_trace = [], []
        repeated = defaultdict(list)
        for i, row in enumerate(raw, 1):
            if len(row) != len(raw_header) or not raw_header:
                malformed.add(i)
                continue
            expected_trace.extend((str(i), h) for h in raw_header)
            original = tuple(row)
            if rules.get("drop_exact") and original in whole:
                duplicates[i] = whole[original]
            else:
                whole[original] = i
                repeated[original].append(i)
                expected_rows.append(i)
        self.eq("cleaned_data.__row", [r["__row"] for r in clean], list(map(str, expected_rows)))
        self.eq("change_log coverage/order", list(traces), expected_trace)
        self.eq("row conservation", len(raw), len(clean) + len(duplicates) + len(malformed))
        self.eq("quarantined ids", {i for i, r in reviewed.items() if r["disposition"] == "QUARANTINED"}, malformed)
        self.counts = dict(raw_rows=len(raw), cleaned_rows=len(clean), exact_dup_removed=len(duplicates),
                           quarantined_rows=len(malformed), review_kept=len(review)-len(malformed))
        for name, total in self.counts.items():
            self.eq("quality_report." + name, report.get(name), total)
            self.eq("result.summary." + name, result.get("summary", {}).get(name), total)

        # Cell replay shares the declarative field parser. Counts, grouping, arithmetic,
        # distribution flags and disk joins are independent of the cleaning pass.
        problems, groups, buckets = defaultdict(list), defaultdict(list), {}
        replay = {}
        for seq in repeated.values():
            if len(seq) > 1:
                for i in seq:
                    problems[i].append("EXACT_DUPLICATE")
        for i, raw_row in enumerate(raw, 1):
            if i in malformed:
                problems[i].append("WRONG_WIDTH")
                continue
            data = dict(zip(raw_header, raw_row))
            cells = replay[i] = {}
            for h in raw_header:
                f, label = engine.field_rule(h, data, rules)
                c = cells[h] = engine.cell(i, h, data, f, rules)
                c["disposition"] = "EXACT_DUP_REMOVED" if i in duplicates else "KEPT"
                if i in duplicates:
                    c["flags"].append("DUP_OF_" + str(duplicates[i]))
                    continue
                if i not in retained:
                    continue
                dest = retained[i]
                where = f"row {i}.{h}"
                self.eq(where + ".value", dest[h], c["value"])
                self.eq(where + ".state", dest[h + "__state"], c["state"])
                self.eq(where + ".unit", dest[h + "__unit"], c["unit"])
                if c["state"] in engine.MISSING and "AUTHORIZED_IMPUTATION" not in c["flags"]:
                    self.eq(where + ".missing_must_stay_blank", dest[h], "")
                if dest[h]:
                    self.check_numeric(where, c, f, rules, dest[h])
                if f and f.get("distribution"):
                    group = buckets.setdefault((h, label), {})
                    if c["state"] not in engine.MISSING:
                        group[i] = Fraction(c["value"])
            if keys and i not in duplicates:
                norm = tuple(normalize_key(cells[k]["value"]) for k in keys)
                if all(norm) and all(cells[k]["state"] not in engine.MISSING for k in keys):
                    groups[norm].append(i)
                else:
                    problems[i].append("MISSING_KEY")
        group_report = []
        for key, ids in groups.items():
            if len(ids) <= 1:
                continue
            signatures = set()
            for i in ids:
                seq = []
                for h, c in replay[i].items():
                    if h not in keys:
                        seq.append((c["state"], c["unit"], c["original"] if c["state"] in engine.MISSING else c["value"]))
                signatures.add(tuple(seq))
            issue = "NEAR_DUPLICATE" if len(signatures) == 1 else "KEY_CONFLICT"
            group_report.append(dict(key=list(key), rows=ids, action=issue))
            for i in ids:
                problems[i].append(issue)
        self.eq("report.duplicate_groups", report.get("duplicate_groups"), group_report)
        diagnostic = []
        for (h, metric), nums in buckets.items():
            rec = dict(field=h, metric=metric, n=len(nums))
            if len(nums) < 5:
                rec["skipped"] = "n<5"
            else:
                q1, mid, q3 = quantiles(nums.values(), method="inclusive")
                mad = median(abs(x-mid) for x in nums.values())
                rec.update(q1=str(q1), q3=str(q3), median=str(mid), mad=str(mad), mad_applicable=bool(mad))
                for i, x in nums.items():
                    marks = replay[i][h]["flags"]
                    if 2*x < 5*q1 - 3*q3 or 2*x > 5*q3 - 3*q1:
                        marks.append("IQR")
                    if mad and 6745 * abs(x-mid) > 35000 * mad:
                        marks.append("MAD")
            diagnostic.append(rec)
        self.eq("report.distribution", report.get("distribution"), diagnostic)
        for i, cells in replay.items():
            for h, c in cells.items():
                if c["state"] == "INVALID_SOURCE":
                    problems[i].append(h + ":INVALID_SOURCE")
                elif set(c["flags"]) & engine.ANOMALY:
                    problems[i].append(h + ":OUTLIER")
                c["flags"] = "|".join(c["flags"])
                reference = traces.get((str(i), h), {})
                for key, expected in c.items():
                    self.eq(f"change_log[{i},{h}].{key}", reference.get(key), expected)
                if i in retained:
                    self.eq(f"row {i}.{h}.flags", retained[i][h + "__flags"], c["flags"])
                    self.eq(f"row {i}.{h}.log_join", retained[i][h], reference.get("value"))
            if i in retained:
                self.eq(f"row {i}.__issues", retained[i]["__issues"], "|".join(problems[i]))
        wanted = sorted(i for i, causes in problems.items() if causes and i not in duplicates)
        self.eq("review coverage", [r["row"] for r in review], list(map(str, wanted)))
        for i, item in reviewed.items():
            self.eq(f"review[{i}].disposition", item["disposition"], "QUARANTINED" if i in malformed else "KEPT")
            self.eq(f"review[{i}].raw_json", json.loads(item["raw_json"]), raw[i-1])
            self.eq(f"review[{i}].issues", item["issues"], "|".join(problems[i]))

        self.eq("report field names", list(report["fields"]), raw_header)
        for index, h in enumerate(raw_header):
            states = Counter(r[h + "__state"] for r in clean)
            marks = [set(filter(None, r[h + "__flags"].split("|"))) for r in clean]
            missing = sum(states[k] for k in engine.MISSING)
            actual = dict(states=dict(states), flags=dict(Counter(k for row in marks for k in row)),
                          missing=missing, blank=sum(r[h] == "" for r in clean),
                          missing_rate=f"{missing}/{len(clean)}" if clean else None,
                          changed=sum(raw[i-1][index] != r[h] for i, r in retained.items()),
                          conversions=sum("UNIT_CONVERSION" in m for m in marks),
                          anomalies=sum(bool(m & engine.ANOMALY) for m in marks),
                          imputations=sum("AUTHORIZED_IMPUTATION" in m for m in marks))
            for k, val in actual.items():
                self.eq(f"quality_report.fields.{h}.{k}", report["fields"].get(h, {}).get(k), val)
        self.eq("quality_report.md", (out / "quality_report.md").read_bytes(), engine.markdown(report).encode("utf-8"))
        self.check_delivery(args, rules, manifest, result, report)

    def check_delivery(self, args, rules, manifest, result, report):
        out = args.out
        inputs = engine.inventory(args)
        outputs = {name: engine.fingerprint(out / name) for name in engine.artifacts(rules)}
        self.eq("registered inventory", engine.read_json(out / "input_inventory.json"), inputs)
        self.eq("manifest.inputs", manifest.get("inputs"), inputs)
        self.eq("manifest.rules", manifest.get("rules"), rules)
        self.eq("manifest.input", manifest.get("input"), str(args.input.resolve()))
        self.eq("manifest.case", manifest.get("case"), str(args.case.resolve()) if args.case else None)
        self.eq("manifest.input_root", manifest.get("input_root"),
                str(args.input_root.resolve()) if args.input_root else None)
        self.eq("manifest.version", manifest.get("version"), engine.VERSION)
        self.eq("manifest.python", manifest.get("python"), platform.python_version())
        self.eq("manifest.timestamp timezone", datetime.fromisoformat(manifest["timestamp"]).tzinfo is not None, True)
        self.eq("rules snapshot", outputs["rules.json"], engine.fingerprint(args.rules))
        for name in engine.SCRIPTS:
            self.eq("replay/" + name, outputs["replay/" + name], engine.fingerprint(Path(__file__).with_name(name)))
        for name, actual in {**outputs, "result.json": engine.fingerprint(out / "result.json")}.items():
            self.eq("manifest.outputs." + name, manifest["outputs"].get(name), actual)
        ident, spec = engine.case_info(args, rules)
        self.eq("result.case_id", result.get("case_id"), ident)
        self.eq("result.status valid", result.get("status") in ("success", "partial"), True)
        self.eq("result.evidence", isinstance(result.get("evidence"), list) and bool(result["evidence"]), True)
        self.eq("result.uncertainties", type(result.get("uncertainties")) is list, True)
        for key, desc in spec.items():
            value = result.get(key)
            if value is None or value == "":
                self.errors.append("result.output_contract missing/empty: " + key)
            check_type("result." + key, value, desc, self.errors)
        expected = engine.make_result(args, rules, report, inputs, outputs)
        for k, value in expected.items():
            self.eq("result." + k, result.get(k), value)
        self.eq("result keys", set(result), set(expected))


def main():
    audit = Audit()
    args = None
    try:
        args = engine.arguments(__doc__)
        audit.audit(args)
    except Exception as exc:
        audit.errors.append(f"{type(exc).__name__}: {exc}")
    payload = dict(passed=not audit.errors, errors=audit.errors, comparisons=audit.checked,
                   counts=audit.counts, scope="Disk joins, replay, arithmetic, counts, hashes and contract structure. "
                   "Source interpretation and free-text contract meaning require review.")
    if args is not None:
        try:
            if (args.out / "run_manifest.json").is_file():
                payload["manifest"] = engine.fingerprint(args.out / "run_manifest.json")
            engine.write(args.out / "consistency_audit.json", engine.dumps(payload))
        except OSError as exc:
            print(f"cannot save audit: {exc}", file=sys.stderr)
            return 1
    print(engine.dumps(payload).strip())
    return int(not payload["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
