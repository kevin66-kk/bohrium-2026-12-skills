#!/usr/bin/env python3
"""Recompute three prospective designs from their source index. No network or eval."""
import argparse
import csv
import hashlib
import json
import math
import re
import sys
from decimal import Decimal as D, InvalidOperation, ROUND_CEILING, getcontext
from pathlib import Path

getcontext().prec = 40
CONTROLS = ("blank", "negative", "positive", "gradient")
BOUNDARY = ("仅作前瞻规划。科学材料中的既往记录与本次预测分开。资源、价格和预约均为规划条件，"
            "不代表实际实验室执行、供应商报价、已锁定机时、安全或伦理批准，也不代表未来实测响应。")
AUTO = set(("case_id status evidence uncertainties plans versions candidate_plans selected_plan "
            "comparison change_log hypothesis variables controls steps parameters resources risks "
            "confirmations design limits experiment_plan validation recommendation assumptions "
            "boundary relaxations selection issues").split())


def template(case_id, output_contract):
    from inspect_plan_inputs import contract_fields
    refs = ["source"]
    v1 = dict(id="v1", change="", tradeoff="", refs=refs, samples=None,
              arms=[dict(id=k, kind=k, levels=1, reps=None, condition="", excludes="", refs=refs)
                    for k in ("test", *CONTROLS)],
              params={"P": dict(value=None, unit="")},
              steps=[dict(id="S", action="", h=None, after=[], devices=["E"],
                          materials=["M"], params=["P"], refs=refs)],
              usage={"M": dict(per_sample=None, fixed=0, reserve=0, unit="")}, fixed_costs=[])
    return dict(case_id=case_id, evidence={"source": dict(file="", loc="", quote="")},
                limits=dict(currency="", budget=None, deadline_h=None, min_samples=None,
                            max_samples=None, required_controls=list(CONTROLS), refs=refs),
                equipment={"E": dict(model="", unit="h", rate=None, cap_h=None, windows=[],
                                     available=None, substitute="", refs=refs)},
                materials={"M": dict(spec="", unit="", price=None, stock=None,
                                     available=None, substitute="", refs=refs)},
                domains={"P": dict(unit="", values=[], range=[], device="E", basis="",
                                   on_exit="", refs=refs)},
                design=dict(question="", hypothesis="", decision="", refs=refs,
                            variables=[dict(role=k, name="", definition="", method="", unit="",
                                            range="", refs=refs)
                                       for k in ("independent", "dependent", "confounder")]),
                risks=[dict(mode="", trigger="", stop="", alternative="", refs=refs)],
                confirmations=dict(safety="", ethics="", equipment="", expert=""),
                uncertainties=[], versions=[v1, dict(id="v2", extends="v1", change="", tradeoff=""),
                                           dict(id="v3", extends="v2", change="", tradeoff="")],
                selection="", relaxations=[], blockers=[], deliverables={k: None for k in contract_fields(output_contract)
                                                            if k not in AUTO})


def clean(obj):
    if isinstance(obj, D):
        if obj == obj.to_integral_value():
            return int(obj)
        f = float(obj)
        if not math.isfinite(f) or D(str(f)) != obj:
            return str(obj)
        return f
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    return obj


def encode(obj, pretty=False):
    return json.dumps(clean(obj), ensure_ascii=False, sort_keys=True, allow_nan=False,
                      indent=2 if pretty else None)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read(path):
    def unique(pairs):
        result = {}
        for key, val in pairs:
            if key in result:
                raise ValueError("duplicate JSON key " + key)
            result[key] = val
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_float=D, parse_constant=invalid)


def invalid(value):
    raise ValueError("non-finite JSON number " + value)


def filled(x):
    if isinstance(x, str):
        return x.strip().lower() not in ("", "?", "null", "todo", "tbd", "...", "待填")
    return x is not None and (not isinstance(x, (list, dict)) or bool(x))


def positive_num(x, label, *, integer=False, zero=True, signed=False):
    if isinstance(x, bool) or not isinstance(x, (int, D, str)):
        raise ValueError(f"{label} 缺失或非数值")
    try:
        v = D(x)
    except InvalidOperation:
        raise ValueError(f"{label} 非数值") from None
    if (not v.is_finite() or (not signed and v < 0) or (not zero and v == 0)
            or (integer and v != v.to_integral_value()) or abs(v.adjusted()) > 100):
        raise ValueError(f"{label} 非法数值 {x}")
    return v


def count(x, label):
    return int(positive_num(x, label, integer=True, zero=False))


def optional_num(row, key, label):
    return positive_num(row[key], label + "." + key) if filled(row.get(key)) else None


def unique_rows(rows, label):
    if not isinstance(rows, list) or not rows:
        raise ValueError(label + " 应为非空数组")
    by_id = {}
    for r in rows:
        k = r["id"]
        if not isinstance(k, str) or not filled(k) or k in by_id:
            raise ValueError(label + " id 缺失或重复 " + str(k))
        by_id[k] = r
    return by_id


def seq(x, label):
    if not isinstance(x, list) or any(not isinstance(k, str) or not k.strip() for k in x):
        raise ValueError(label + " 应为字符串数组")
    if len(set(x)) != len(x):
        raise ValueError(label + " 有重复项")
    return x


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (dict, list)):
        for val in obj.values() if isinstance(obj, dict) else obj:
            yield from strings(val)


# Check author assertions only. Verbatim evidence may describe a published experiment.
ASSERTION = re.compile(
    r"(?:已(?:经)?|正式|确已|获得|取得|通过|获)[^，。；\n]{0,12}(?:安全|伦理|审查|审批|批件|批准|许可|实测|测得|完成实验|实际执行|锁定机时|真实报价)"
    r"|(?:安全|伦理|审批|审查|实验|机时|预约)(?:审查|审批|委员会)?(?:已(?:经)?|正式)?(?:批准|通过|获批|完成|锁定|确认成功)"
    r"|(?:实测(?:结果|值|响应|数据)?|实验证明|实验结果|实际测量)(?:显示|表明|为|是|得|达到|[=:：]|\s*[\d.])"
    r"|(?:本次|我们|本实验).{0,10}(?:测得|实测|已执行|已完成|获得报价)"
    r"|(?:真实|实际|正式)(?:供应商|厂商)?报价(?:为|已|[：:])"
    r"|(?:已|取得|获得|收到).{0,12}(?:正式报价|供应商报价|实际报价|机时预订|实验证实|获批)"
    r"|(?:本次|本轮|实验室).{0,10}(?:完成了实验|实际执行|已运行|采购完成)"
    r"|(?:实测|实际测得)(?:的)?(?:数据|结果|值|响应)?\s*(?:为|是|显示|表明|达到|[:：=]|\d)"
    r"|\b(?:we (?:measured|observed|obtained|performed)|(?:ethics?|ethical|safety|irb) (?:approval (?:has been |was )?(?:granted|obtained|secured)|approved)"
    r"|(?:has been |was |is )approved|approved by|measured (?:results?|response|values?) (?:are|were|is|was|show)|booking confirmed)\b", re.I)


def boundary_errors(obj):
    found = []
    for line in strings(obj):
        for m in ASSERTION.finditer(line):
            before = line[max(0, m.start() - 12):m.start()]
            if re.search(r"(?:未|并未|未经|尚无|不代表|不表示|不能声称|不得声称|无|待|需|须|若|如|仅当|假设|not |no )\s*$", before, re.I):
                continue
            found.append("前瞻边界待复核 " + m.group())
    return found


NUM = re.compile(r"(?<![\d.])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?")
PROBLEM = (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError)


def numbers(x):
    if isinstance(x, list):
        for v in x:
            yield from numbers(v)
    elif x is not None and not isinstance(x, bool):
        try:
            yield D(x)
        except InvalidOperation:
            return


def source_record(file, loc, text, quote, parts):
    """If the citation is a complete structured record, also verify field identity."""
    ext = Path(file).suffix.lower()
    if ext == ".json":
        try:
            obj = json.loads(quote, parse_float=D)
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            return {}
    if ext in (".csv", ".tsv") and loc != "row:1" and "row:1" in parts:
        delimiter = "," if ext == ".csv" else "\t"
        def fields(line):
            return next(csv.reader([line], delimiter=delimiter), [])
        return dict(zip(fields(parts["row:1"]), fields(text)))
    return {}


def equal_field(actual, expected):
    if isinstance(expected, bool):
        return str(actual).lower() == str(expected).lower()
    if isinstance(expected, (int, D)):
        try:
            return not isinstance(actual, bool) and D(actual) == expected
        except (TypeError, InvalidOperation):
            return False
    return actual == expected


def in_source(row, keys, quotes, records, label, issues):
    # Check numeric coverage per referenced record, not against all numbers in the case.
    raw = "\n".join(quotes).replace("−", "-")
    seen = {D(v) for v in NUM.findall(raw)}
    if not keys:
        return
    for field in keys.split() + ["unit", "currency", "available", "required_controls", "supported"]:
        matches = [r[field] for r in records if field in r]
        if matches and (field in row or field in ("min_samples", "max_samples", "billing_h", "pack")):
            if not any(equal_field(actual, row.get(field)) for actual in matches):
                issues.append(f"{label}.{field} 与结构化原文同名字段不符")
    for field in keys.split():
        for value in numbers(row.get(field)):
            if value not in seen:
                issues.append(f"{label}.{field}={value} 在该项引文中找不到，核对原始单位/折算")


class Review:
    def __init__(self, bundle, sources, issues):
        self.b = bundle
        self.issues = issues
        self.evidence = {}
        self.records = {}
        self.referenced = set()
        parts = {f: {p["loc"]: p["text"] for p in src["parts"]} for f, src in sources.items()}
        for eid, e in bundle.get("evidence", {}).items():
            f, loc, q = e.get("file"), e.get("loc"), e.get("quote")
            if not filled(q) or not isinstance(q, str) or q not in parts.get(f, {}).get(loc, ""):
                issues.append(f"evidence.{eid} 引文或定位不匹配 {f} {loc}")
                continue
            self.evidence[eid] = dict(e, sha256=sources[f]["sha256"])
            self.records[eid] = source_record(f, loc, parts[f][loc], q, parts[f])
        if not self.evidence:
            issues.append("缺少逐字证据")

    def required(self, row, keys, label):
        for k in keys.split():
            if not filled(row.get(k)):
                self.issues.append(f"{label}.{k} 缺失")

    def check(self, row, keys, label, numeric=""):
        self.required(row, keys + " refs", label)
        refs = seq(row.get("refs", []), label + ".refs")
        quotes = []
        for eid in refs:
            if eid not in self.evidence:
                self.issues.append(f"{label} 无有效依据 {eid}")
            else:
                self.referenced.add(eid)
                quotes.append(self.evidence[eid]["quote"])
        in_source(row, numeric, quotes, [self.records.get(k, {}) for k in refs], label, self.issues)

    def common(self):
        b = self.b
        self.required(b, "case_id evidence limits design equipment materials domains versions risks "
                         "confirmations selection uncertainties", "bundle")
        self.issues.extend(boundary_errors({k: v for k, v in b.items() if k != "evidence"}))
        self.required(b["confirmations"], "safety ethics equipment expert", "confirmations")
        for k in ("uncertainties", "relaxations", "blockers"):
            seq(b.get(k, []), k)
        d = b["design"]
        self.check(d, "question hypothesis decision variables", "design")
        roles = set()
        for i, row in enumerate(d["variables"]):
            self.check(row, "role name definition method unit range", f"variables[{i}]")
            roles.add(row["role"])
        for role in sorted({"independent", "dependent", "confounder"} - roles):
            self.issues.append("缺失变量 " + role)
        for i, risk in enumerate(b["risks"]):
            self.check(risk, "mode trigger stop alternative", f"risks[{i}]")
        lim = b["limits"]
        self.check(lim, "currency budget deadline_h required_controls", "limits",
                   "budget deadline_h min_samples max_samples")
        self.budget = positive_num(lim["budget"], "budget") if filled(lim.get("budget")) else None
        self.deadline = positive_num(lim["deadline_h"], "deadline_h", zero=False) if filled(lim.get("deadline_h")) else None
        self.controls = set(seq(lim["required_controls"], "required_controls"))
        self.controls.update(k for k in CONTROLS if not filled(lim.get("control_exceptions", {}).get(k)))
        self.equipment, self.materials, self.domains = {}, {}, {}
        for k, e in b["equipment"].items():
            self.check(e, "model unit rate cap_h available substitute", "equipment." + k,
                       "rate cap_h windows billing_h")
            if e["unit"] != "h" or not isinstance(e["available"], bool):
                self.issues.append(k + " 机时单位须为 h，available 须为布尔值")
            win = []
            for a, z in e["windows"]:
                a, z = positive_num(a, k), positive_num(z, k)
                if a >= z:
                    raise ValueError(k + " 预约窗起止倒置")
                win.append((a, z))
            self.equipment[k] = dict(rate=optional_num(e, "rate", k), cap=optional_num(e, "cap_h", k),
                                     windows=sorted(win), available=e["available"],
                                     quantum=positive_num(e.get("billing_h", 0), k))
        for k, m in b["materials"].items():
            self.check(m, "spec unit price stock available substitute", "materials." + k,
                       "price stock pack")
            if not isinstance(m["available"], bool):
                self.issues.append(k + " available 须为布尔值")
            self.materials[k] = dict(stock=optional_num(m, "stock", k), price=optional_num(m, "price", k),
                                     pack=positive_num(m["pack"], k, zero=False) if "pack" in m else None,
                                     available=m["available"], unit=m["unit"])
        for k, p in b.get("domains", {}).items():
            self.check(p, "unit device basis on_exit", "domains." + k,
                       "values range min max step")
            if p["device"] not in self.equipment:
                self.issues.append(k + " 未绑定已知设备")
            if p.get("supported"):
                if not p.get("values"):
                    self.issues.append(k + " 缺少类别有限域")
                    continue
                permitted = seq(p["values"], k)
                supported = seq(p["supported"], k)
                cites = [self.evidence[r]["quote"] for r in p["refs"] if r in self.evidence]
                for val in set(permitted + supported):
                    if not any(val in q for q in cites):
                        self.issues.append(k + " 缺少档位引文 " + val)
                self.domains[k] = (None, None, set(permitted), set(supported))
                continue
            if not isinstance(p.get("range"), list) or len(p["range"]) != 2:
                self.issues.append(k + " 缺少设备量程")
                continue
            a, z = p["range"]
            lo, hi = positive_num(a, k, signed=True), positive_num(z, k, signed=True)
            if lo > hi:
                raise ValueError(k + " 量程倒置")
            values = p.get("values", [])
            if values:
                if not isinstance(values, list):
                    raise ValueError(k + " values 应为有限数组")
                values = {positive_num(x, k, signed=True) for x in values}
                grid = None
            elif all(f in p for f in ("min", "max", "step")):
                grid = (positive_num(p["min"], k, signed=True), positive_num(p["max"], k, signed=True),
                        positive_num(p["step"], k, zero=False))
                if grid[0] > grid[1]:
                    raise ValueError(k + " 参数域倒置")
            else:
                self.issues.append(k + " 缺少有限参数域 values 或 min/max/step")
                continue
            self.domains[k] = (lo, hi, values, grid)


    def candidate(self, v):
        vid = v["id"]
        self.check(v, "change tradeoff arms steps samples params usage", vid)
        failures = []

        def fail(msg):
            failures.append(vid + " " + msg)

        arms = unique_rows(v["arms"], vid + ".arms")
        counts, kinds = {}, set()
        for k, row in arms.items():
            self.check(row, "kind levels reps condition excludes", vid + ".arms." + k)
            kinds.add(row["kind"])
            levels = count(row["levels"], k + ".levels")
            counts[k] = levels * count(row["reps"], k + ".reps")
            if row["kind"] == "gradient" and levels < 2:
                if sum(a["kind"] == "gradient" for a in arms.values()) < 2:
                    fail("gradient 需要至少两个水平")
        for missing in sorted((self.controls | {"test"}) - kinds):
            fail("缺组 " + missing)
        n = sum(counts.values())
        if count(v["samples"], "samples") != n:
            self.issues.append(f"{vid} 样本不守恒 申报 {v['samples']}，分组合计 {n}")
        lim = self.b["limits"]
        for key, low in (("min_samples", True), ("max_samples", False)):
            if lim.get(key) is not None:
                bound = positive_num(lim[key], key, integer=True)
                if (n < bound if low else n > bound):
                    fail(f"{key}={bound}，实际规划 {n}")
        steps = unique_rows(v["steps"], vid + ".steps")
        used = {key: set() for key in ("devices", "params", "materials")}
        durations = {}
        for k, row in steps.items():
            self.check(row, "action h", vid + ".steps." + k)
            for key in used:
                used[key].update(seq(row[key], k + "." + key))
            seq(row["after"], k + ".after")
            durations[k] = positive_num(row["h"], k + ".h", zero=False)
            if "per_sample_h" in row:
                calc = positive_num(row["per_sample_h"], k) * n + positive_num(row.get("setup_h", 0), k)
                if calc != durations[k]:
                    self.issues.append(f"{vid} {k} 时长与通量不符，应为 {calc} h")
                    durations[k] = calc
        for key, table in (("devices", "equipment"), ("materials", "materials"), ("params", "domains")):
            known = self.b.get(table, {})
            unknown = used[key] - known.keys()
            if unknown and key == "params":
                self.issues.append(f"{vid} 参数缺少契约 {sorted(unknown)}")
                continue
            if unknown:
                raise ValueError(f"{vid} {key} 无契约 {sorted(unknown)}")
            for missing in sorted(known.keys() - used[key]):
                if known[missing].get("optional") is not True:
                    fail("步骤未绑定 " + key + "." + missing)
        for key, prop in (("params", "params"), ("materials", "usage")):
            if used[key] != set(v[prop]):
                self.issues.append(f"{vid} 步骤与 {prop} 不一致 {sorted(used[key] ^ set(v[prop]))}")

        checks = {}
        for k, p in v["params"].items():
            if k not in self.domains:
                self.issues.append(vid + " 无法核验参数 " + k)
                continue
            spec = self.b["domains"][k]
            lo, hi, values, grid = self.domains[k]
            if p["unit"] != spec["unit"]:
                fail(f"{k} 单位 {p['unit']} ≠ {spec['unit']}")
            for sid, s in steps.items():
                if k in s["params"] and spec["device"] not in s["devices"]:
                    fail(f"{sid} 未绑定 {k} 的设备 {spec['device']}")
            chosen = p["value"] if isinstance(p["value"], list) else [p["value"]]
            if not chosen:
                fail(k + " 参数值为空")
            checks[k] = []
            for val in chosen:
                if lo is None:
                    x, inside, in_range = val, val in values, val in grid
                else:
                    x = positive_num(val, k, signed=True)
                    inside = x in values if values else grid[0] <= x <= grid[1] and (x - grid[0]) % grid[2] == 0
                    in_range = lo <= x <= hi
                checks[k].append(dict(value=x, unit=spec["unit"], in_domain=inside, in_range=in_range))
                if not inside:
                    fail(f"{k}={x} 不在有限域")
                if not in_range:
                    fail(f"{k}={x} 超出设备量程或支持档位")
        schedule, path = self.schedule(steps, durations, fail)
        end = max(s["end_h"] for s in schedule.values())
        serial = sum(durations.values())
        if self.deadline is not None and end > self.deadline:
            fail(f"工期超出 {end-self.deadline} h")
        costs, booking, stock, margins = [], {}, {}, {}
        for k in sorted(used["devices"]):
            dev = self.equipment[k]
            sessions = [durations[sid] for sid, s in steps.items() if k in s["devices"]]
            booking[k] = hours = sum(sessions)
            margins[k] = dev["cap"] - hours if dev["cap"] is not None else None
            if dev["cap"] is not None and hours > dev["cap"]:
                fail(f"{k} 预约总时长超出 {hours-dev['cap']} h")
            if not dev["available"]:
                fail(k + " 设备不可用")
            billed = sum(round_up(t, dev["quantum"]) for t in sessions)
            costs.append(dict(kind="equipment", item=k, qty=billed, unit="h", price=dev["rate"],
                              subtotal=billed * dev["rate"] if dev["rate"] is not None else None))
        for k, row in v["usage"].items():
            m = self.materials[k]
            if row["unit"] != m["unit"]:
                fail(f"{k} 用量单位 {row['unit']} ≠ {m['unit']}")
            per = positive_num(row["per_sample"], k)
            extra = row.get("per_arm", {})
            arm_add = sum(counts[a] * positive_num(x, a) for a, x in extra.items())
            need = per * n + arm_add + positive_num(row["fixed"], k) + positive_num(row["reserve"], k)
            if need <= 0:
                fail(k + " 用量为零")
            if m["stock"] is not None and need > m["stock"]:
                fail(f"{k} 缺口 {need-m['stock']} {m['unit']}")
            if not m["available"]:
                fail(k + " 缺货")
            stock[k] = dict(need=need, stock=m["stock"], margin=m["stock"]-need if m["stock"] is not None else None,
                            unit=m["unit"], per_arm_add=arm_add, reserve=row["reserve"])
            qty = (need / m["pack"]).to_integral_value(rounding=ROUND_CEILING) if m["pack"] else need
            costs.append(dict(kind="material", item=k, qty=qty, unit="pack" if m["pack"] else m["unit"],
                              price=m["price"], subtotal=qty * m["price"] if m["price"] is not None else None))
        for i, row in enumerate(v.get("fixed_costs", [])):
            self.check(row, "item qty price", f"{vid}.fixed_costs[{i}]", "price")
            qty, price = positive_num(row["qty"], row["item"], zero=False), optional_num(row, "price", row["item"])
            costs.append(dict(kind="other", item=row["item"], qty=qty, unit=row.get("unit", "项"),
                              price=price, subtotal=qty * price if price is not None else None))
        cost = None if any(line["subtotal"] is None for line in costs) else sum(line["subtotal"] for line in costs)
        if self.budget is not None and cost is not None and cost > self.budget:
            fail(f"预算超出 {cost-self.budget} {lim['currency']}")
        metrics = dict(id=vid, samples=n, arm_counts=counts, parameters=checks, schedule=schedule,
                       duration_h=end, serial_h=serial, saved_h=serial-end, critical_path=path,
                       deadline_margin_h=self.deadline-end if self.deadline is not None else None,
                       booking_h=booking, booking_margin_h=margins,
                       inventory=stock, costs=costs, cost=cost,
                       budget_margin=self.budget-cost if self.budget is not None and cost is not None else None,
                       feasible=not failures, violations=failures)
        metrics["critical_paths"], metrics["more_paths"] = driving_paths(schedule, end)
        if path not in metrics["critical_paths"]:
            metrics["critical_path"] = metrics["critical_paths"][0]
        metrics["rule_checks"] = []
        for rule in lim.get("rules", []):
            label = "limits.rules." + rule["name"]
            self.check(rule, "name path unit", label, "min max values")
            node = metrics
            for key in rule["path"]:
                node = node[key]
            value = positive_num(node, label, signed=True)
            if not any(key in rule for key in ("min", "max", "values")):
                raise ValueError(label + " 缺少界限")
            ok = (("min" not in rule or value >= positive_num(rule["min"], label, signed=True))
                  and ("max" not in rule or value <= positive_num(rule["max"], label, signed=True))
                  and ("values" not in rule or value in [positive_num(x, label, signed=True) for x in rule["values"]]))
            metrics["rule_checks"].append(dict(rule=rule, actual=value, passed=ok))
            if not ok:
                fail(f"{rule['name']} 未通过，计算值 {value} {rule['unit']}")
        metrics["feasible"] = not failures
        for key, value in v.get("claims", {}).items():
            if key not in metrics or encode(metrics[key]) != encode(value):
                self.issues.append(f"{vid}.claims.{key} 与重算结果不符")
        for key in ("cost", "duration_h", "feasible", "budget_margin", "booking_h", "critical_path", "saved_h"):
            if key in v and encode(metrics[key]) != encode(v[key]):
                self.issues.append(f"{vid}.{key} 与重算结果不符")
        if v.get("status") == "feasible" and failures:
            self.issues.append(vid + " 错报 feasible")
        return metrics

    def schedule(self, steps, durations, fail):
        # Stable list scheduling, with gap insertion. A resource is an exclusive lane.
        done = {}
        occupied = {k: [] for k in self.equipment}
        while len(done) < len(steps):
            ready = [i for i, s in steps.items() if i not in done and set(s["after"]) <= done.keys()]
            if not ready:
                raise ValueError("步骤循环依赖或未知前置 " + str(sorted(steps.keys() - done.keys())))
            sid = ready[0]
            row, h = steps[sid], durations[sid]
            prev = max(row["after"], key=lambda p: done[p]["end_h"], default=None)
            earliest = done[prev]["end_h"] if prev else D(0)
            t = max(earliest, positive_num(row.get("release_h", 0), sid))
            fixed = row.get("start_h")
            if fixed is not None:
                t = max(t, positive_num(fixed, sid))
            pred, reason = prev, "after" if t == earliest else "release"
            booked = True
            while True:
                current = t
                for k in row["devices"]:
                    dev = self.equipment[k]
                    slots = [max(a, t) for a, b in dev["windows"] if max(a, t)+h <= b]
                    if not slots or not dev["available"]:
                        fail(f"{sid} {k} 无可用连续预约窗，最早 {t} h，需 {h} h")
                        booked = False
                        break
                    if min(slots) > t:
                        t, reason = min(slots), "window " + k
                    for a, b, other in sorted(occupied[k]):
                        if a < t+h and b > t:
                            t, pred, reason = b, other, "resource " + k
                if not booked or t == current:
                    break
            if fixed is not None and t != D(fixed):
                fail(f"{sid} 指定起点 {fixed} h 冲突，最早 {t} h")
            for k in row["devices"]:
                occupied[k].append((t, t+h, sid))
            tied = [p for p, item in done.items() if item["end_h"] == t
                    and (p in row["after"] or set(item["devices"]).intersection(row["devices"]))]
            done[sid] = dict(start_h=t, end_h=t+h, h=h, wait_h=t-earliest, driver=pred, tied=tied,
                             cause=reason, window_ok=booked, devices=row["devices"])
        cur = max(done, key=lambda k: done[k]["end_h"])
        path = []
        while cur:
            path.append(cur)
            cur = done[cur]["driver"]
        return done, path[::-1]


def driving_paths(schedule, end, limit=32):
    # Preserve the full predecessor graph even if a wide DAG has exponentially many ties.
    todo = [[key] for key, row in schedule.items() if row["end_h"] == end]
    paths = []
    while todo and len(paths) < limit:
        path = todo.pop()
        step = schedule[path[-1]]
        parents = step["tied"]
        if parents:
            todo.extend(path + [key] for key in parents)
        else:
            paths.append(path[::-1])
    return paths, bool(todo)


def round_up(t, quantum):
    return (t / quantum).to_integral_value(rounding=ROUND_CEILING) * quantum if quantum else t


def expand(rows):
    if [row["id"] for row in rows] != ["v1", "v2", "v3"]:
        raise ValueError("须依次提交 v1、v2、v3")
    out = []
    for row in rows:
        base = {}
        if "extends" in row:
            if not out or row["extends"] != out[-1]["id"]:
                raise ValueError("extends 只能继承紧邻前版")
            base = {k: v for k, v in out[-1].items()
                    if k not in ("change", "tradeoff", "claims", "status", "extends")}
        out.append({**base, **row})
    return out


def compare(plans, audits, issues):
    diffs = []
    for i in (1, 2):
        x, y = audits[i-1:i+1]
        a, b = plans[i-1:i+1]
        diff = {k: y[k]-x[k] if x[k] is not None and y[k] is not None else None
                for k in ("samples", "cost", "duration_h", "saved_h", "budget_margin")}
        for k in ("booking_h", "arm_counts"):
            diff[k] = {j: y[k].get(j, 0)-x[k].get(j, 0) for j in sorted(set(x[k]) | set(y[k]))}
        changed = [k for k in ("arms", "steps", "params", "usage", "fixed_costs") if a.get(k) != b.get(k)]
        if not changed or a["change"] == b["change"] or all(
                x[k] == y[k] for k in ("parameters", "arm_counts", "schedule", "inventory", "costs")):
            issues.append(b["id"] + " 须有实质调整和独立修订理由")
        diff.update(previous=a["id"], current=b["id"], change=b["change"], tradeoff=b["tradeoff"],
                    fields=changed, resolved=[e for e in x["violations"] if e[3:] not in
                                              [f[3:] for f in y["violations"]]])
        diffs.append(diff)
    return diffs


END = "<!-- E1-END -->"


def render(result, audit):
    r = result
    out = [f"# 实验方案 · {r['case_id']}", "", f"**{r['status']}**　{BOUNDARY}", ""]
    def fmt(v):
        if isinstance(v, list):
            return "、".join(map(fmt, v))
        if isinstance(v, dict):
            return encode(v)
        return str(clean(v)) if v is not None else "缺失"

    def table(header, rows):
        out.extend(["", "| " + " | ".join(header.split()) + " |", "|" + "---|" * len(header.split())])
        for row in rows:
            out.append("| " + " | ".join(fmt(x).replace("|", r"\|").replace("\n", "<br>") for x in row) + " |")
        out.append("")

    if r["issues"]:
        out.append("## 待解决")
        out.extend("- " + v for v in r["issues"])
    d = r["design"]
    out += ["", "## 研究问题与预设判据", "", d.get("question", ""), "",
            "假设　" + d.get("hypothesis", ""), "", "判读　" + d.get("decision", ""),
            "", "依据　" + fmt(d.get("refs", []))]
    table("角色 变量 操作定义 方法 单位 取值 依据",
          ([v.get(k) for k in "role name definition method unit range refs".split()]
           for v in d.get("variables", [])))
    lim = r["limits"]
    out += ["## 版本决策", "", f"预算上限 {fmt(lim.get('budget'))} {lim.get('currency','')}，"
            f"期限 {fmt(lim.get('deadline_h'))} h，依据 {fmt(lim.get('refs'))}。",
            "", "选择理由（待审）　" + str(r["selection"] or "缺失")]
    table("版本 样本 费用 余款 工期h 串行h 净节省h 机时h 硬约束冲突",
          ([a[k] for k in "id samples cost budget_margin duration_h serial_h saved_h booking_h".split()]
           + [a["violations"] or "无已知冲突"] for a in audit["versions"] if "cost" in a))
    table("修订 Δ样本 Δ费用 Δ工期h Δ机时h 变更 取舍",
          ([a["previous"] + " → " + a["current"], a["samples"], a["cost"], a["duration_h"],
            a["booking_h"], a["change"], a["tradeoff"]] for a in audit["deltas"]))
    out += ["## 共用资源与参数界限", ""]
    res = r["resources"]
    table("设备 型号 费率/h 机时上限h 预约窗h 可用 替代性 依据",
          ([k] + [s.get(f) for f in "model rate cap_h windows available substitute refs".split()]
           for k, s in res["equipment"].items()))
    table("材料 规格 单位 单价 包装量 库存 可用 替代性 依据",
          ([k] + [s.get(f, "按单位" if f == "pack" else None)
                  for f in "spec unit price pack stock available substitute refs".split()]
           for k, s in res["materials"].items()))
    table("参数 单位 有限域 设备 量程 来源级别 越界处置 依据",
          ([k, s.get("unit"), s.get("values") or [s.get(f) for f in ("min", "max", "step")]]
           + [s.get(f, s.get("supported") if f == "range" else None) for f in "device range basis on_exit refs".split()]
           for k, s in r["experiment_plan"]["domains"].items()))
    for p in r["plans"]:
        a = p["audit"]
        out += ["## " + p["id"], "", f"{p.get('change','')}　{p.get('tradeoff','')}　依据 {fmt(p.get('refs'))}"]
        if "cost" not in a:
            out += ["", fmt(a["violations"])]
            continue
        labels = [" → ".join(path) for path in a["critical_paths"]]
        if a["more_paths"]:
            labels.append("其余并列分支见 schedule.tied")
        out += ["", "关键路径　" + " / ".join(labels) + "。窗口不满足时，时间仅为试排。",
                "", "参数设定　" + fmt(p["params"])]
        table("臂 类型 条件 水平 重复 合计 排除的混杂 依据",
              ([s["id"], s["kind"], s["condition"], s["levels"], s["reps"], a["arm_counts"][s["id"]],
                s["excludes"], s["refs"]] for s in p["arms"]))
        table("步骤 操作 前置 起止h 时长h 设备 材料 参数 依据",
              ([s["id"], s["action"], s["after"], fmt(a["schedule"][s["id"]]["start_h"]) + "–"
                + fmt(a["schedule"][s["id"]]["end_h"]), a["schedule"][s["id"]]["h"], s["devices"],
                s["materials"], s["params"], s["refs"]] for s in p["steps"]))
        table("费用项 数量 单位 单价 小计", ([line[k] for k in "item qty unit price subtotal".split()]
                                           for line in a["costs"]))
        table("用量 每样本 额外分臂 固定量 预留 需求 库存余量 单位",
              ([k, p["usage"][k]["per_sample"], m["per_arm_add"], p["usage"][k]["fixed"], m["reserve"],
                m["need"], m["margin"], m["unit"]] for k, m in a["inventory"].items()))
        if a["rule_checks"]:
            table("额外硬条件 计算值 单位 通过 依据",
                  ([x["rule"]["name"], x["actual"], x["rule"]["unit"], x["passed"], x["rule"]["refs"]]
                   for x in a["rule_checks"]))
    extra = [k for k in r if k not in AUTO]
    if extra:
        out += ["## 案例补充字段", ""]
        for key in extra:
            value = fmt(r[key])
            out += [f"### {key}", "", value if len(value) <= 1600 else f"详见 result.json 的 {key} 字段。", ""]
    out.append("## 风险与止损")
    table("失败模式 触发判据 止损 替代路径 依据",
          ([s.get(f) for f in "mode trigger stop alternative refs".split()] for s in r["risks"]))
    out.append("## 启动前确认")
    for k, label in zip(("safety", "ethics", "equipment", "expert"), ("安全", "伦理", "设备", "专家")):
        out.append(f"- {label}　{r['confirmations'].get(k,'缺失')}")
    out += ["", "## 不确定性与可申请的调整"]
    out.extend("- " + x for x in r["uncertainties"] + r["relaxations"])
    out += ["", "## 逐字依据"]
    table("编号 文件 位置 引文", ([k, s["file"], s["loc"], s["quote"]] for k, s in r["evidence"].items()))
    return "\n".join(out) + "\n" + END + "\n"


def fields_for(contract, result, issues):
    from inspect_plan_inputs import contract_fields
    keys = contract_fields(contract)
    if not keys:
        issues.append("output_contract 缺失或无法识别")
    for k in keys:
        if k == "selected_plan" and result["status"] != "feasible" and k in result:
            continue
        if not filled(result.get(k)):
            issues.append(f"output_contract 缺字段或空值 {k}")
            result.setdefault(k, None)
    if isinstance(contract, dict):
        for k in ("result.json", "result_json", "schema", "result_schema", "json_schema"):
            if isinstance(contract.get(k), dict):
                contract = contract[k]
        if "properties" in contract:
            check_schema(result, contract, "result", issues)
    return keys


def check_schema(value, schema, path, issues):
    if not isinstance(schema, dict):
        return
    types = dict(object=dict, array=list, string=str, number=(int, D), integer=int, boolean=bool)
    t = schema.get("type")
    if isinstance(t, str) and t in types and (not isinstance(value, types[t]) or
                                               t in ("integer", "number") and isinstance(value, bool)):
        issues.append(f"{path} 类型不符，要求 {t}")
    if "enum" in schema and value not in schema["enum"]:
        issues.append(path + " 不在契约枚举内")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if not filled(value.get(k)):
                issues.append(path + "." + k + " 契约必填")
        for k, spec in schema.get("properties", {}).items():
            if k in value:
                check_schema(value[k], spec, path + "." + k, issues)
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            issues.append(path + " 项数不符")
        for i, item in enumerate(value):
            check_schema(item, schema.get("items", {}), f"{path}[{i}]", issues)


def outputs(case, bundle, index, sources, suffix, extras):
    issues = list(index.get("warnings", []))
    cid, contract = case.get("case_id"), case.get("output_contract")
    if not filled(cid) or cid != bundle.get("case_id") or cid != index.get("case_id"):
        issues.append("case_id 缺失或不一致")
    if contract != index.get("output_contract"):
        issues.append("output_contract 与原件不一致")
    if sources != index["sources"]:
        issues.append("材料或提取索引已改变，请重新提取并核对证据")
    for name in ("case.json", "task.md"):
        if name not in sources:
            issues.append("缺少 " + name)
    for name, source in sources.items():
        issues.extend(f"{name}: {warning}" for warning in source["warnings"])
    issues.extend(boundary_errors([suffix, extras]))
    review = Review(bundle, sources, issues)
    plans, audits, deltas = [], [], []
    try:
        plans = expand(bundle["versions"])
        review.common()
        for v in plans:
            try:
                a = review.candidate(v)
            except PROBLEM as err:
                msg = f"{v['id']} 数据缺失或格式错误 {err}"
                issues.append(msg)
                a = dict(id=v["id"], feasible=False, violations=[msg])
            audits.append(a)
        if all("cost" in a for a in audits):
            deltas = compare(plans, audits, issues)
    except PROBLEM as err:
        issues.append("输入不全或无法计算 " + str(err))
    if not any(review.evidence[k]["file"] not in ("case.json", "task.md") for k in review.referenced):
        issues.append("缺少实际材料依据，请核对来源")
    issues.extend(bundle.get("blockers", []))
    final = plans[-1] if plans else {}
    reports = [dict(v, audit=a) for v, a in zip(plans, audits)]
    viable = [a["id"] for a in audits if a["feasible"]]
    conflicts = audits[-1]["violations"] if audits else []
    if conflicts and not bundle.get("relaxations"):
        issues.append("需提供放宽建议")
    if conflicts and viable:
        issues.append("v3 冲突，优先复核已有候选 " + ", ".join(viable))
    d = bundle.get("design", {})
    resource = dict(equipment=bundle.get("equipment", {}), materials=bundle.get("materials", {}))
    summary = dict(design=d, limits=bundle.get("limits", {}), domains=bundle.get("domains", {}),
                   resources=resource, candidate=final)
    values = dict(case_id=cid, status="feasible", boundary=BOUNDARY, design=d,
                  plans=reports, selected_plan="v3" if not conflicts and audits else None,
                  comparison=deltas, experiment_plan=summary, limits=summary["limits"],
                  risks=bundle.get("risks", []), resources=resource, confirmations=bundle.get("confirmations", {}),
                  uncertainties=list(bundle.get("uncertainties", [])), evidence=review.evidence,
                  selection=bundle.get("selection"), relaxations=bundle.get("relaxations", []))
    from inspect_plan_inputs import contract_fields
    fields = contract_fields(contract)
    aliases = dict(versions=reports, candidate_plans=reports, change_log=deltas, hypothesis=d.get("hypothesis"),
                   variables=d.get("variables"), controls=[a for a in final.get("arms", []) if a["kind"] != "test"],
                   steps=final.get("steps"), parameters=final.get("params"), validation=audits,
                   recommendation=values["selection"], assumptions=bundle.get("assumptions", values["uncertainties"]))
    for k in fields:
        if k in aliases:
            values[k] = aliases[k]
    custom = {**extras, **{k: v for k, v in bundle.get("deliverables", {}).items()
                           if v is not None or k not in extras}}
    for k, v in custom.items():
        if k in values or k == "issues":
            if v != values.get(k):
                issues.append("不可覆盖计算字段 " + k)
        elif isinstance(v, str) and v.startswith("$") and v[1:] in AUTO:
            values[k] = values.get(v[1:], aliases.get(v[1:]))
        else:
            values[k] = v
    values["status"] = "partial" if issues else "infeasible_under_constraints" if conflicts else "feasible"
    if bundle.get("status") == "feasible" and values["status"] != "feasible":
        issues.append("终版错报 feasible")
    fields_for(contract, values, issues)
    if issues:
        values.update(status="partial", selected_plan=None)
        for row in audits:
            if row["feasible"]:
                row["feasible"] = None
    values["issues"] = list(dict.fromkeys(issues + conflicts))
    values["uncertainties"] = list(dict.fromkeys(values["uncertainties"] + values["issues"]))
    audit = dict(case_id=cid, status=values["status"], versions=audits, deltas=deltas,
                 issues=values["issues"], required_fields=fields,
                 sources={k: s["sha256"] for k, s in sources.items()},
                 bundle_sha256=digest(encode(bundle)), scope="仅评估所提交的三个排程，不证明全域无解或全局最优")
    try:
        core = render(values, audit)
    except PROBLEM as err:
        if not issues:
            raise
        core = f"# {cid} · partial\n{BOUNDARY}\n\n" + "\n".join(values["issues"]) + "\n" + END + "\n"
    audit.update(result_sha256=digest(encode(values)), core_sha256=digest(core))
    return values, audit, core


def save(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    tmp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=Path("/app/work/plan_inputs.json"))
    parser.add_argument("--bundle", type=Path, default=Path("/app/work/plan_bundle.json"))
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", help="publish, preserving verified appended Markdown")
    mode.add_argument("--check", action="store_true", help="verify an existing publication without writing")
    args = parser.parse_args()
    from inspect_plan_inputs import read_sources
    bundle, case, index = map(read, (args.bundle, args.case, args.inputs))
    root = args.case.resolve().parent
    if args.out.resolve() == root or root in args.out.resolve().parents:
        raise ValueError("输出目录须在原始输入之外")
    sources = read_sources(root)
    result_path, audit_path, md_path = (args.out / name for name in
                                        ("result.json", "plan_audit.json", "experiment_plan.md"))
    suffix, old, extras = "", None, {}
    publishing = args.merge or args.check
    if publishing and (audit_path.exists() or args.check or md_path.exists()):
        old = read(audit_path)
        result = read(result_path)
        if old.get("case_id") != case.get("case_id") or result.get("case_id") != case.get("case_id"):
            raise ValueError("不可沿用其他案例的输出或尾注")
        text = md_path.read_text(encoding="utf-8")
        core, sep, suffix = text.partition("\n" + END + "\n")
        if not sep or digest(core + sep) != old["core_sha256"]:
            raise ValueError("experiment_plan.md 核心被修改。保留尾注，移开旧的三份输出再重建")
        if digest(encode(result)) != old["result_sha256"]:
            raise ValueError("result.json 被修改或遗漏字段。修改 bundle 后在新目录重建")
        if digest(encode({k: v for k, v in old.items() if k != "audit_sha256"})) != old["audit_sha256"]:
            raise ValueError("plan_audit.json 被修改，请从原始输入在新目录重建")
        extras = old.get("merged", {})
    elif args.merge and result_path.exists():
        candidate = read(result_path)
        if candidate.get("case_id") != case.get("case_id"):
            raise ValueError("不可合并其他案例")
        extras = {k: v for k, v in candidate.items() if k not in AUTO}
    result, audit, core = outputs(case, bundle, index, sources, suffix, extras)
    audit["merged"] = extras
    audit["audit_sha256"] = digest(encode(audit))
    if args.check and encode(old) != encode(audit):
        raise ValueError("重算与交付不符，检查输入、引文、尾注与版本后重新 --merge")
    if args.merge:
        args.out.mkdir(parents=True, exist_ok=True)
        save(md_path, core + suffix)
        save(result_path, encode(result, True) + "\n")
        save(audit_path, encode(audit, True) + "\n")
    print(encode(dict(status=result["status"], issues=result["issues"], deltas=audit["deltas"],
                      versions=[{k: a[k] for k in ("id", "cost", "duration_h", "samples", "violations")
                                 if k in a} for a in audit["versions"]])))
    return 0 if result["status"] == "feasible" else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PROBLEM + (OSError,) as exc:
        print("validate_plan: " + str(exc), file=sys.stderr)
        sys.exit(2)

