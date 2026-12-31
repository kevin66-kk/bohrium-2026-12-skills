"""核对结论、原始材料和运行契约。只在验证通过后合并 result.json。"""
import argparse
import hashlib
import json
import math
import re
import shutil
from pathlib import Path


CONTEXT = dict(hypothesis="假设与变量", control="对照", resources="设备与材料", time_cost="时间与成本",
               parameters="参数范围", risk="风险和异常")
PARTS = {
    "trends": ("结果趋势", dict(finding="判断", basis="区间与方法")),
    "anomalies": ("异常点定位", dict(finding="对象与偏离", threshold="判据", comparison="参照")),
    "causes": ("可能原因排序", dict(hypothesis="候选解释", support="支持", against="反证或排除条件",
                               causal_risk="因果风险")),
    "checks": ("复核步骤", dict(action="操作", criterion="判读")),
    "next_steps": ("后续实验建议", dict(change="设计改动", criterion="预期与判读")),
}
AUTO = {"case_id", "status", "context", *PARTS, "evidence", "uncertainties", "change_log"}
LOCATORS = set(("file sheet row rows metric value sample batch channel group split estimator endpoint "
                "replicate replicates replicate_count well cell kind code").split())
ALIASES = dict(source_file="file", filename="file", source_sheet="sheet", source_row="row",
               sample_id="sample", batch_id="batch", channel_id="channel", replicate_id="replicate",
               n_replicates="replicate_count")
TYPES = {"string": (str,), "str": (str,), "list": (list,), "array": (list,), "object": (dict,),
         "dict": (dict,), "integer": (int,), "int": (int,), "number": (int, float), "float": (int, float),
         "boolean": (bool,), "bool": (bool,)}


def load(path):
    def finite(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError(f"{path.name} 存在非有限数 {s}")
        return v

    def unique(kvs):
        obj = dict(kvs)
        if len(obj) != len(kvs):
            raise ValueError(f"{path.name} 存在重复键")
        return obj

    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                     parse_float=finite, parse_constant=finite)
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name} 顶层应为对象")
    return obj


def save(path, data):
    if not isinstance(data, str):
        data = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temp = path.with_name("." + path.name + ".tmp")
    temp.write_text(data, encoding="utf-8")
    temp.replace(path)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def attach(src, out, expected, merge, errors):
    dst = out / src.name
    if merge and src.resolve() != dst.resolve():
        temp = dst.with_name("." + dst.name + ".tmp")
        shutil.copyfile(src, temp)
        if digest(temp) != expected:
            errors.append(f"{src.name} 复制时发生变化")
            return
        temp.replace(dst)
    if not dst.is_file() or digest(dst) != expected:
        errors.append(f"{src.name} 交付台账缺失或版本不符")


def filled(value):
    if isinstance(value, str):
        return value.strip().lower() not in {"", "-", "...", "…", "todo", "tbd", "待填", "待补", "待填写", "null"}
    if isinstance(value, (dict, list)):
        return any(filled(v) for v in (value.values() if isinstance(value, dict) else value))
    return value is not None


def fields(contract):
    """兼容字段列表、描述符、键映射及常用 JSON Schema 对象。"""
    if isinstance(contract, list):
        out = {}
        for v in contract:
            if isinstance(v, str):
                out[v] = {}
            elif isinstance(v, dict):
                key = v.get("name") or v.get("field") or v.get("key")
                if isinstance(key, str):
                    out[key] = v
                else:
                    out.update(v)
            else:
                raise ValueError("output_contract 字段描述不明")
        return out
    if not isinstance(contract, dict):
        raise ValueError("output_contract 应为对象或字段列表，需对照原文手核")
    keys = ("properties", "fields", "required_fields", "required", "required_keys", "output_fields")
    wrapped = [contract[k] for k in keys if isinstance(contract.get(k), (dict, list))]
    if wrapped:
        out = {}
        for entries in reversed(wrapped):
            out.update(entries if isinstance(entries, dict) else fields(entries))
        return out
    return contract


def check_value(name, val, spec, errors):
    if not filled(val) and not (name == "uncertainties" and val == []):
        errors.append(f"{name} 缺少原契约字段或字段为空")
        return
    if not isinstance(spec, dict):
        spec = {"type": spec}
    typ = str(spec.get("type", "")).lower()
    if typ in TYPES and type(val) not in TYPES[typ]:
        errors.append(f"{name} 原契约要求 {typ}")
    if isinstance(spec.get("enum"), list) and val not in spec["enum"]:
        errors.append(f"{name} 不属于契约允许值")
    if isinstance(val, dict) and any(k in spec for k in ("properties", "required", "fields")):
        for key, sub in fields(spec).items():
            check_value(f"{name}.{key}", val.get(key), sub, errors)
    if isinstance(val, list) and isinstance(spec.get("items"), dict):
        for i, item in enumerate(val):
            check_value(f"{name}[{i}]", item, spec["items"], errors)


def template(case_id, specs):
    p = dict(case_id=case_id, status="partial", context=dict.fromkeys(CONTEXT, ""), uncertainties=[],
             contract=dict.fromkeys(k for k in specs if k not in AUTO))
    for name, (_, labels) in PARTS.items():
        p[name] = [dict(refs=[], **dict.fromkeys(labels, ""))]
    p["causes"][0]["rank"] = 1
    return p


class Provenance:
    """按相对路径逐一核对源指纹，不用同名文件代替，也不把行数当作重复数。"""
    def __init__(self, inventory, diag, base, errors):
        self.files = {rec["path"]: rec for rec in inventory["files"]}
        self.root = Path(inventory.get("root") or base).resolve()
        self.droot = Path(diag.get("root") or self.root).resolve()
        self.errors, self.diag = errors, diag
        self.seen, self.checked, self.used = {}, {}, {}

    def fingerprint(self, rel, label, manual=False):
        if not isinstance(rel, str) or not rel:
            self.errors.append(f"{label}.file 缺少来源")
            return None, None
        base = self.root if rel in self.files or manual else self.droot
        path = (base / rel).resolve()
        if not path.is_relative_to(self.root):
            self.errors.append(f"{label}.file 超出盘点目录")
            return None, None
        canonical = path.relative_to(self.root).as_posix()
        f = self.files.get(canonical)
        if not f or not path.is_relative_to(base) or rel != path.relative_to(base).as_posix():
            self.errors.append(f"{label}.file {rel} 未盘点")
            return None, None
        if canonical not in self.seen:
            self.seen[canonical] = digest(path)
        sha = self.seen[canonical]
        if f.get("sha256") != sha or (not manual and self.diag["sources"].get(rel) != sha):
            self.errors.append(f"{label}.file {rel} 源文件 SHA-256 与盘点或诊断不一致")
        return f, sha

    def versions(self, case_path, inventory_sha256):
        if self.diag.get("inventory_sha256", inventory_sha256) != inventory_sha256:
            self.errors.append("diagnostics 与 experiment_inventory.json 版本不一致")
        for rel in self.diag["sources"]:
            self.fingerprint(rel, "diagnostics.sources")
        for rel, rec in self.files.items():
            if rec.get("sha256") and rel not in self.seen:
                self.fingerprint(rel, "inventory.files", manual=True)
        case_path = case_path.resolve()
        if case_path.is_relative_to(self.root):
            rel = case_path.relative_to(self.root).as_posix()
            if rel in self.files:
                self.fingerprint(rel, "case", manual=True)

    def source(self, loc, label, manual=False):
        rel = loc.get("file")
        f, sha = self.fingerprint(rel, label, manual)
        if not f:
            return
        if loc.get("sha256", sha) != sha:
            self.errors.append(f"{label}.sha256 {rel} 引用的版本不符")
        loc["sha256"] = sha
        tables = f.get("tables", [])
        tab = next((t for t in tables if t.get("sheet") == loc.get("sheet")), None)
        if tab is None and (tables or loc.get("sheet") is not None) and loc.get("code") != "read_error":
            self.errors.append(f"{label}.sheet {rel} 未登记此工作表")
        limit = (tab or {}).get("dimensions", [None])[0] if tab else f.get("lines")
        positions = {"row": limit, "rows": limit, "page": f.get("pages")}
        if manual and not any(k in loc for k in positions):
            self.errors.append(f"{label} 请附 row、rows 或 page")
        for key, stop in positions.items():
            if key not in loc or (not manual and loc[key] is None):
                continue
            places = loc[key] if key == "rows" else [loc[key]]
            if (not isinstance(places, list) or not places or (key == "page" and not stop)
                    or any(type(r) is not int or r < 1 or (stop is not None and r > stop) for r in places)):
                self.errors.append(f"{label}.{key} 行号或页码不在材料范围内")

    def inspect(self, key, label):
        """核对依赖链，整批成员保留在原始诊断台账，主结果只展开直接引用。"""
        if not isinstance(key, str) or key not in self.diag["evidence"]:
            self.errors.append(f"{label}.refs 证据 ID {key} 不在诊断中")
            return None
        if key not in self.checked:
            rec = dict(self.diag["evidence"][key])
            self.checked[key] = rec
            self.source(rec, key)
            for other in rec.get("related", []):
                self.source(other, key + ".related")
                if "id" in other:
                    self.inspect(other["id"], key + ".related")
            for field in ("source_id", "reference_id", "comparison_id", "largest_abs_id"):
                if field in rec:
                    self.inspect(rec[field], key + "." + field)
            for member in rec.get("members", []):
                self.inspect(member, key + ".members")
        return self.checked[key]

    def reference(self, ref, label):
        key = ref.get("id") if isinstance(ref, dict) else ref
        rec = self.inspect(key, label)
        if not rec:
            return None
        self.used[key] = rec
        if isinstance(ref, dict):
            verify_location({k: v for k, v in ref.items() if k != "id"}, [rec], label + ".refs", self.errors)
        return rec


def verify_location(claim, records, label, errors):
    if claim and not any(all(k in rec and rec[k] == v for k, v in claim.items()) for rec in records):
        errors.append(f"{label} 定位或数值 {','.join(claim)} 与同一条引用不符")


def require_text(row, keys, label, errors):
    for key in keys:
        if not isinstance(row.get(key), str) or not filled(row[key]):
            errors.append(f"{label}.{key} 需填写具体内容")


def interpretation(p, prov):
    errors = prov.errors
    require_text(p, ["status"], "interpretation", errors)
    require_text(p.get("context") or {}, CONTEXT, "context", errors)
    for name, (_, labels) in PARTS.items():
        items = p.get(name)
        if not isinstance(items, list) or not items:
            errors.append(f"{name} 应为非空数组")
            continue
        for i, item in enumerate(items):
            label = f"{name}[{i}]"
            if not isinstance(item, dict):
                errors.append(f"{label} 应为对象")
                continue
            require_text(item, labels, label, errors)
            refs = item.get("refs")
            if not isinstance(refs, list) or not refs:
                errors.append(f"{label}.refs 不能为空")
                continue
            records = [r for r in (prov.reference(ref, label) for ref in refs) if r]
            for loc in item.get("sources", []):
                prov.source(loc, label + ".sources", manual=True)
            if name == "trends" and item.get("negative") is not True and not any(
                    r.get("kind") in {"trend", "trace", "comparison", "summary"} for r in records):
                errors.append(f"{label}.refs 需有可估计趋势或比较，无法判读时标 negative=true 并写明限制")
            if name == "anomalies" and item.get("negative") is not True:
                records = [r for r in records if r.get("kind") in ("anomaly", "quality")]
                if not records:
                    errors.append(f"{label}.refs 必须引用异常或质量告警，否则标 negative=true 并解释未判定原因")
            claim = {ALIASES.get(k, k): v for k, v in item.items() if k in LOCATORS or k in ALIASES}
            for key in ("location", "locator"):
                if key in item:
                    claim.update(item[key])
            verify_location(claim, records, label, errors)
            if name == "causes" and (type(item.get("rank")) is not int or item["rank"] != i + 1):
                errors.append(f"{label}.rank 请按 1 起的证据顺序排列")
            if name in ("checks", "next_steps"):
                key = "action" if name == "checks" else "change"
                action = re.sub(r"[\s。，,.！!]+", "", str(item.get(key, "")).lower())
                if len(action) < 5 or re.fullmatch(
                        r"(请|需要|建议|进一步|重新|仔细|认真)*(检查|核查|复核|验证|确认|分析|复查|提高|增加|补做|重复)"
                        r"(一下|原始)?(数据|质量|数据质量|实验|实验结果|结果|重复|重复数|异常|设备|对照|样本量)"
                        r"|check(data)?quality|verifydata|repeat(the)?experiment", action):
                    errors.append(f"{label}.{key} 操作空泛，写清具体字段、日志或设计改动")


def combined(*groups):
    result = []
    for group in groups:
        if not isinstance(group, list) or not all(isinstance(s, str) and filled(s) for s in group):
            raise ValueError("uncertainties 和 ambiguities 应为文本数组")
        result.extend(group)
    return list(dict.fromkeys(result))


def assemble(case_id, specs, p, old, prov, inventory, merge, warnings):
    errors = prov.errors
    supplied = p.get("contract", {})
    if not isinstance(supplied, dict):
        raise ValueError("interpretation.contract 应按原字段填写为对象")
    for obj in (p, old, supplied):
        if obj.get("case_id", case_id) != case_id:
            errors.append("case_id 与 case.json 不符")
    if supplied.get("status", p.get("status")) != p.get("status"):
        errors.append("contract.status 与 status 不一致")
    uncertainty = combined(p.get("uncertainties"), inventory.get("ambiguities", []),
                           prov.diag.get("ambiguities", []), supplied.get("uncertainties", []))
    boundaries = {"empty", "no_control", "too_few", "out_of_range", "censored",
                  "possible_clipping", "read_error", "unpaired", "incomplete_mean"}
    codes = {r.get("code") for r in prov.diag["evidence"].values()} & boundaries
    if codes:
        warnings.append("核对局限及处置 " + ", ".join(sorted(codes)))
    if (codes or p.get("status") in ("partial", "failed")) and not (
            p.get("uncertainties") or supplied.get("uncertainties")):
        errors.append("uncertainties 需说明证据缺口、异常边界或部分完成的具体影响")
    evidence = prov.used
    spec = specs.get("evidence")
    if (spec.get("type") if isinstance(spec, dict) else spec) in ("array", "list"):
        evidence = [dict(r, id=k) for k, r in evidence.items()]
    standard = {key: p.get(key) for key in ("status", "context", *PARTS)}
    standard.update(case_id=case_id, evidence=evidence)
    if "change_log" in p:
        standard["change_log"] = p["change_log"]
    extra = {}
    expected = dict(supplied)
    for k, val in standard.items():
        if k in supplied and val != supplied[k]:
            extra[k] = val
        else:
            expected[k] = val
    if extra:
        warnings.append("同名原契约优先，标准字段另存 audit_details 中的 " + ", ".join(extra))
        expected["audit_details"] = extra
    expected.pop("uncertainties", None)
    out = dict(old)
    if merge:
        out.update(expected)
        out["uncertainties"] = combined(uncertainty, old.get("uncertainties", []))
        out.setdefault("change_log", p.get("change_log", ["合并五段解释、引用定位和原始歧义，未修改输入文件"]))
    else:
        for k, v in expected.items():
            if k not in old or old[k] != v:
                errors.append(f"result.{k} 缺失或与解释、诊断不符")
        existing = combined(old.get("uncertainties"))
        for s in uncertainty:
            if s not in existing:
                errors.append(f"result.uncertainties 未保留原文 {s}")
    if not filled(out.get("change_log")):
        errors.append("result.change_log 缺少变更记录")
    for k, spec in specs.items():
        check_value(k, out.get(k), spec, errors)
    return out


def report(p, result, prov):
    lines = ["# 实验结果解释与异常分析", "", f"案例 `{result['case_id']}`　状态 `{result['status']}`", "",
             "## 各条共用的判读条件", ""]
    for k, label in CONTEXT.items():
        lines.append(f"- **{label}**　{p['context'][k]}")
    for name, (title, labels) in PARTS.items():
        lines.extend(["", "## " + title])
        for i, item in enumerate(p[name], 1):
            ids = [r["id"] if isinstance(r, dict) else r for r in item["refs"]]
            lines.extend(["", f"### {i}　" + "、".join(f"`{key}`" for key in ids), ""])
            for k, label in labels.items():
                lines.append(f"- **{label}**　{item[k]}")
            for loc in item.get("sources", []):
                lines.append("- 补充材料　`" + json.dumps(loc, ensure_ascii=False) + "`")
    lines.extend(["", "## 不确定性与待确认项", ""])
    lines.extend("- " + s for s in result["uncertainties"])
    lines.extend(["", "## 引用索引", "", "结果明细见 result.json。关联 ID 可在 diagnostics.json 的 evidence 中追溯，"
                  "文件指纹和工作表清单见 experiment_inventory.json。", ""])
    for key, rec in prov.used.items():
        pos = "　".join(f"{k}={rec[k]}" for k in rec if k in LOCATORS and rec[k] is not None)
        lines.append(f"- `{key}`　{pos}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("diag", "interp", "case", "out"):
        ap.add_argument("--" + arg, type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", help="通过后原子写入 result.json")
    mode.add_argument("--init", action="store_true", help="仅建立待填写解释骨架，不覆盖现有解释")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    errors, warnings = [], []
    audit = dict(errors=errors, warnings=warnings, script_sha256=digest(Path(__file__)))
    result_path = a.out / "result.json"
    try:
        case = load(a.case)
        if not filled(case.get("case_id")):
            raise ValueError("case.json 缺少 case_id")
        specs = fields(case.get("output_contract", {}))
        audit["contract_fields"] = list(specs)
        if not specs:
            warnings.append("未提取到 output_contract 字段，请根据任务原文手核")
        if a.init:
            if not a.interp.exists():
                a.interp.parent.mkdir(parents=True, exist_ok=True)
                skeleton = template(case["case_id"], specs)
                skeleton["diagnostics_sha256"] = digest(a.diag)
                save(a.interp, skeleton)
            elif load(a.interp).get("diagnostics_sha256", digest(a.diag)) != digest(a.diag):
                raise ValueError("已有解释对应另一版诊断，请另存旧稿后重新初始化并逐条映射 ID")
            print(a.interp, "output_contract", list(specs))
            return 0
        inv_path = a.diag.with_name("experiment_inventory.json")
        inventory = load(inv_path)
        diag, p = load(a.diag), load(a.interp)
        old = load(result_path) if not a.merge or result_path.exists() else {}
        prov = Provenance(inventory, diag, a.case.parent, errors)
        audit.update(case_sha256=digest(a.case), inventory_sha256=digest(inv_path),
                     diagnostics_sha256=digest(a.diag), interpretation_sha256=digest(a.interp))
        if p.get("diagnostics_sha256", audit["diagnostics_sha256"]) != audit["diagnostics_sha256"]:
            errors.append("diagnostics_sha256 不一致，请逐条核对新版引用 ID 后更新解释")
        prov.versions(a.case, audit["inventory_sha256"])
        interpretation(p, prov)
        result = assemble(case["case_id"], specs, p, old, prov, inventory, a.merge, warnings)
        audit.update(case_id=case["case_id"], sources=prov.seen, references=list(prov.used),
                     checked_references=len(prov.checked),
                     counts={k: len(p.get(k) or []) for k in PARTS})
        if not errors:
            attach(inv_path, a.out, audit["inventory_sha256"], a.merge, errors)
            attach(a.diag, a.out, audit["diagnostics_sha256"], a.merge, errors)
        if not errors:
            document = report(p, result, prov)
            if a.merge:
                save(result_path, result)
            save(a.out / "interpretation_report.md", document)
            audit["result_sha256"] = digest(result_path)
    except (KeyError, OSError, ValueError, TypeError, AttributeError, IndexError, RecursionError) as exc:
        errors.append(f"{type(exc).__name__} {exc}")
    audit["status"] = "FAIL" if errors else "PASS"
    save(a.out / "audit.json", audit)
    print(audit["status"], *errors[:10], *warnings, sep="\n")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
