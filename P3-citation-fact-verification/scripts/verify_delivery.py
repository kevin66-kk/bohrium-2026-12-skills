#!/usr/bin/env python3
"""Check result.json without modifying any delivery. Only diagnostics go to work."""
import argparse
import json
import math
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

TYPES = {
    "string": (str,), "str": (str,),
    "number": (int, float), "float": (int, float),
    "integer": (int,), "int": (int,),
    "boolean": (bool,), "bool": (bool,),
    "array": (list,), "list": (list,),
    "object": (dict,), "dict": (dict,),
    "null": (type(None),),
}
PLACEHOLDER = re.compile(r"tbd|todo|placeholder|待填(?:写)?|待补(?:充)?|占位(?:符)?|\.{3}|…|-+", re.I)
REQ_KEYS = ("required", "required_fields", "required_keys", "top_level_fields")
PROP_KEYS = ("properties", "fields", "output_fields")


def load_json(path):
    def finite(s):
        v = float(s)
        if not math.isfinite(v):
            raise ValueError(f"非有限数 {s}")
        return v
    obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_float=finite, parse_constant=finite)
    if not isinstance(obj, dict):
        raise ValueError("顶层须为 JSON 对象")
    return obj


def field_specs(block):
    if isinstance(block, dict):
        for name, sub in block.items():
            yield name, sub if isinstance(sub, dict) else {"type": sub}
    elif isinstance(block, list):
        for item in block:
            if isinstance(item, str) and item.strip():
                yield item.strip(), {}
            elif isinstance(item, dict):
                for k in ("name", "field", "key", "field_name"):
                    if isinstance(item.get(k), str) and item[k].strip():
                        yield item[k].strip(), item
                        break


def extract_contract(contract, root=False):
    """Required keys come from the case. Plain top-level maps and lists are shorthand."""
    specs, required = {}, set()
    if isinstance(contract, list):
        specs.update(field_specs(contract))
        required.update(specs)
    elif isinstance(contract, dict):
        has_req = any(isinstance(contract.get(k), (dict, list)) for k in REQ_KEYS)
        for k in PROP_KEYS + REQ_KEYS:
            block = contract.get(k)
            for name, sub in field_specs(block):
                specs.setdefault(name, {}).update(sub)
                if k in REQ_KEYS or (isinstance(block, list) and not has_req):
                    required.add(name)
        if root and not has_req and not any(k in contract for k in PROP_KEYS):
            if contract.get("type") != "object" and "$schema" not in contract:
                for name, sub in field_specs(contract):
                    if name not in {"type", "description", "additionalProperties", "title", "optional_fields"}:
                        specs[name] = sub
                        required.add(name)
        if root and has_req:
            for name in required:
                if name in contract and name not in REQ_KEYS + PROP_KEYS and not specs[name]:
                    sub = contract[name]
                    specs[name] = sub if isinstance(sub, dict) else {"type": sub}
    for name, sub in specs.items():
        if sub.get("required") is True:
            required.add(name)
        elif sub.get("required") is False or sub.get("optional") is True:
            required.discard(name)
    return specs, required


def placeholder(value):
    if isinstance(value, str):
        return not value.strip() or bool(PLACEHOLDER.fullmatch(value.strip()))
    # [] is a valid way to report no findings or no outstanding uncertainty.
    return isinstance(value, list) and bool(value) and all(placeholder(v) for v in value)


def check_type(value, declared):
    choices = declared if isinstance(declared, list) else [declared]
    for c in choices:
        if not isinstance(c, str) or c.strip().lower() not in TYPES:
            return True  # Ignore descriptive strings and unsupported type expressions.
        k = c.strip().lower()
        if type(value) in TYPES[k] or (k in ("integer", "int") and type(value) is float and value.is_integer()):
            return True
    return not choices


def check_contract(result, case, errors, warnings):
    cid = result.get("case_id")
    if cid is None or cid in ([], {}) or placeholder(cid):
        errors.append("result.json 缺少有效 case_id")
    elif "case_id" in case and (type(cid) is not type(case["case_id"]) or cid != case["case_id"]):
        warnings.append("case_id_mismatch: case_id 与 case.json 不一致，请核对任务")
    contract = case.get("output_contract")
    if isinstance(contract, dict) and isinstance(contract.get("result.json"), (dict, list)):
        contract = contract["result.json"]

    def check(value, spec, path, mandatory=False):
        if isinstance(spec, str):
            spec = {"type": spec}
        if not isinstance(spec, dict):
            spec = {}
        enum = spec.get("enum")
        declared = spec.get("type")
        choices = declared if isinstance(declared, list) else [declared]
        if value is None and (spec.get("nullable") is True or "null" in choices):
            return
        if not check_type(value, declared):
            errors.append(f"{path} 类型与契约不符，应为 {declared}")
            return
        if not (isinstance(enum, list) and value in enum):
            if mandatory and (value is None or placeholder(value)):
                errors.append(f"必填字段 {path} 为空或含占位内容")
            elif isinstance(enum, list):
                warnings.append(f"enum_mismatch: {path} 值不在声明枚举内，请核对")
        if isinstance(value, dict):
            fields, required = extract_contract(contract if path == "$" else spec, root=path == "$")
            for name, child in fields.items():
                if name in value:
                    check(value[name], child, f"{path}.{name}", name in required)
                elif name in required:
                    errors.append(f"缺少必填字段 {path}.{name}")
        elif isinstance(value, list) and isinstance(spec.get("items"), (dict, str)):
            for i, item in enumerate(value):
                check(item, spec["items"], f"{path}[{i}]")

    check(result, contract if isinstance(contract, dict) else {}, "$")


# A suggested manual check or a dated local snapshot is not a claim of live access.
DATABASE = re.compile(r"PubMed|Cross[- ]?ref|Retraction\s*Watch|(?<![a-z])DOI(?![a-z])", re.I)
PENDING = re.compile(
    r"无法|未能|不能|不可|不曾|尚未|未(?:实际|在线|联网)?(?:查(?!询?到)|检索(?!到)|核验|访问|核实|确认)"
    r"|建议|应当|请|不得|严禁|待(?:外|人工|联网|查询|核|查|复核)|(?:需|须|应)(?:按|由|再|人工|联网|核|查|检索|在|通过|以|到|对)"
    r"|快照|所附|附件|离线副本|\b(?:cannot|can't|could not|not (?:yet )?(?:checked|searched|verified)"
    r"|should|must|pending|please|snapshot|attached|supplied|unable|no access|needs? (?:to|review))\b", re.I)
COMPLETED = re.compile(
    r"已(?:经)?(?:在线|联网|通过|在|于|用|从)?\s*(?:查|检索|查询|核对|核验|核实|验证|访问|确认|检查)"
    r"|(?:经|已在|已通过)(?:在|查询?|检索|核对|访问)?\s*(?:PubMed|Cross[- ]?ref|Retraction|DOI)"
    r"|(?:查阅|查询|检索|查证|核实|核验|访问)(?:了|结果)|查(?:无|到)|未(?:发现|见|检出|查到|检索到)"
    r"|无撤稿|未(?:被)?撤(?:稿|回)|已撤稿|已正式发表|确认(?:了|无|未|已|有效)|核实无"
    r"|\b(?:verified|searched|checked|queried|accessed|confirms?|confirmed|found|no retractions?|not retracted)\b", re.I)


def offline_claim(text):
    for sentence in re.split(r"[。！？!?\n；;]|\.(?=\s|$)", text):
        if PENDING.search(sentence):
            continue
        if re.search(r"(?:作者|该文|研究者|综述|原文|研究团队).{0,18}(?:检索|查询)|"
                     r"\b(?:the authors|researchers) (?:searched|queried)\b", sentence, re.I):
            continue
        if DATABASE.search(sentence) and COMPLETED.search(sentence):
            return True
        if re.search(r"(?:已|经在线|经联网)(?:经)?(?:联网|在线)?(?:核实|确认|查证|核验).{0,12}(?:撤稿|正式发表|DOI.{0,4}有效)", sentence, re.I):
            return True
    return False


def norm(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[\s\u00ad\u200b\ufeff]+", "", text)
    text = re.sub(r"[‐‑‒–—―−﹣]", "-", text).replace("‘", "'").replace("’", "'")
    return re.sub(r"(?<=[a-z])-(?=[a-z])", "", text)


QUOTE_KEY = re.compile(
    r"(?:quotes?|quotations?|quotedtext|verbatim(?:text)?|excerpts?|original(?:text|sentence|passage)|"
    r"(?:source|manuscript|cited)text|原文(?:片段|证据)?|原句|引文|短引|摘录)$")
PASS_TAGS = {"fully_supported", "verified_sound", "pass", "passed", "支持", "完整支持", "合规", "通过", "无问题"}
REVIEW_TAGS = {"improvement_suggestion", "unverifiable_needs_review", "needs_review", "unchecked", "待复核", "建议"}
SEVERE_TAGS = {"critical", "major", "high", "致命", "严重", "重大", "高"}


def quote_role(name, fallback):
    if name.startswith(("manuscript", "paper", "claim", "referencequote", "主稿", "正文", "稿件")):
        return "manuscript"
    if name.startswith(("source", "cited", "被引", "来源", "文献原")):
        return "source"
    return fallback


def walk(node, path, quotes, warnings, role="", locator="", ref="", in_quote=False):
    if isinstance(node, list):
        for i, item in enumerate(node):
            walk(item, f"{path}[{i}]", quotes, warnings, role, locator, ref, in_quote)
    elif isinstance(node, dict):
        fields = {re.sub(r"[\s_-]", "", k.casefold()): v for k, v in node.items()}
        tags = {re.sub(r"[\s-]", "_", v.strip().casefold()) for k, v in fields.items()
                if isinstance(v, str) and k in {"supportverdict", "findingtype", "verdict", "category",
                    "support", "verificationstatus", "type", "status", "判定", "支持度"}}
        sev = str(fields.get("severity", fields.get("严重度", ""))).strip().casefold()
        if ((tags & PASS_TAGS and sev in SEVERE_TAGS | {"minor", "moderate", "轻微", "中等"}) or
                (tags & REVIEW_TAGS and sev in SEVERE_TAGS)):
            warnings.append(f"severity_conflict: {path} 的判定与严重度({sev})可能矛盾，请复核")
        ref = str(fields.get("refid", fields.get("referenceid", ref)))
        for k, v in node.items():
            kn = re.sub(r"[\s_-]", "", k.casefold())
            side = quote_role(kn, role)
            literal = (bool(QUOTE_KEY.search(kn)) or
                       (in_quote and kn in {"text", "value", "内容", "manuscript", "source", "主稿", "被引"}) or
                       (role and kn == "text" and ("location" in fields or "locator" in fields)))
            keys = (side+"location", side+"path", side+"file", "location", "locator", "path", "file", "定位")
            if side != "manuscript":
                keys += ("source",)
            loc = next((fields[n] for n in keys if isinstance(fields.get(n), str)), locator)
            walk(v, f"{path}.{k}", quotes, warnings, side, loc, ref, literal)
    elif isinstance(node, str) and node.strip():
        if in_quote:
            quotes.setdefault((node.strip(), role, locator, ref), path)
        elif offline_claim(node):
            warnings.append(f"offline_boundary: {path} 疑似声称已在线核验，外查项请标 unverifiable_needs_review")


def check_quotes(quotes, idx, signals, warnings):
    docs = {f["path"]: f for f in idx.get("files", []) if f.get("role") != "control"}
    corpus = {p: norm("\n".join(r["text"] for r in f["lines"])) for p, f in docs.items()}
    pairs = {}
    for row in signals.get("source_pairs", []):
        if row.get("status") == "matched" and row.get("path") in docs:
            pairs.setdefault(str(row["id"]), set()).add(row["path"])
    checked = 0
    for (quote, role, loc, ref), path in quotes.items():
        cleaned = norm(quote.strip('“”"‘’「」'))
        if len(cleaned) < 3:
            continue
        checked += 1
        name = re.sub(r"^(?:/input/|\./)", "", loc.strip().replace("\\", "/"))
        named = next((p for p in docs if name == p or name.startswith((p+"#", p+" ", p+":"))), "")
        if not named and re.search(r"#p\d+", name, re.I):
            warnings.append(f"quote_location_mismatch: {path} 定位文件未入索引，请核对 {loc}")
        expected = pairs.get(ref, set()) if role == "source" else set()
        if named and expected and named not in expected:
            warnings.append(f"source_pair_mismatch: {path} 文件与编号 {ref} 的配对候选不符，请核对身份及版本")
        if named and role == "manuscript" and docs[named]["role"] != role:
            warnings.append(f"quote_location_mismatch: {path} 所引 {named} 非当前主稿，请检查材料角色")
        # An explicit location can denote an internal comparison (e.g. abstract vs table).
        candidates = [named] if named else expected or [p for p in docs if not role or docs[p]["role"] == role]
        if not any(cleaned in corpus[p] for p in candidates):
            warnings.append(f"quote_not_found: {path} 短引未命中指定文件或材料角色 ({named or role}): {quote[:100]}")
            continue
        anchor = re.search(r"#p(\d+)(?::L(\d+)(?:-L?(\d+))?)?", name, re.I)
        if named and anchor:
            page = int(anchor[1])
            lo = int(anchor[2] or 1)
            hi = int(anchor[3] or anchor[2] or sys.maxsize)
            local = "\n".join(r["text"] for r in docs[named]["lines"]
                              if r["page"] == page and lo <= r["line"] <= hi)
            if cleaned not in norm(local):
                warnings.append(f"quote_location_mismatch: {path} 短引在文件内，但未命中 {loc}")
    return checked


DUPLICATE = re.compile(r"重复|同一(?:文献|条目|来源)|同(?:一)?\s*DOI|重号|去重|合并|duplicat|same (?:doi|ref|id)", re.I)
REFERENCE = re.compile(r"孤立|文献|引文|引用|缺项|缺失|编号|条目|重号|orphan|missing|refs?|citation", re.I)


def responses(node, context=""):
    """Keep each response separate so two unrelated findings cannot cover a duplicate pair."""
    if isinstance(node, list):
        for item in node:
            yield from responses(item, context)
    elif isinstance(node, dict):
        parts = [context]
        for key, value in node.items():
            kn = re.sub(r"[\s_-]", "", key.casefold())
            if kn in {"caseid", "severity", "findingid"} or QUOTE_KEY.search(kn):
                continue
            if kn == "id" and not (REFERENCE.search(context) or DUPLICATE.search(context)):
                continue
            if isinstance(value, dict) or (isinstance(value, list) and any(isinstance(x, dict) for x in value)):
                yield from responses(value, key)
            else:
                parts.append(f"{key} {value}")
        yield unicodedata.normalize("NFKC", " ".join(parts)).casefold()


def check_signals(result, sig, warnings):
    orphans = [o for o in sig.get("orphans", []) if o.get("confidence", "high") == "high" and o.get("id")]
    groups = [g for g in sig.get("duplicates", []) if g.get("ids") and g.get("confidence", "high") == "high"
              and (g.get("confidence") == "high" or g.get("reason") in {"same id", "same text", "same doi"})]
    if not (orphans or groups):
        return
    records = list(responses(result))
    refs = [s for s in records if REFERENCE.search(s) or re.search(r"[\[【#]\s*\d+", s)]
    duplicates = [s for s in records if DUPLICATE.search(s)]

    def mentioned(rid, s):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(str(rid).casefold()) + r"(?![a-z0-9])", s))

    missing = []
    for item in orphans:
        rid = str(item["id"])
        if rid not in missing and not any(mentioned(rid, s) or
                (item.get("text") and item["text"].casefold() in s) for s in refs):
            missing.append(rid)
    if missing:
        warnings.append(f"orphan_citations: {len(missing)} 个孤立引文可能未回应，请核对 {missing[:12]}")
    doi = {str(r["id"]): r["doi"].casefold() for r in sig.get("references", []) if r.get("doi")}
    pending = []
    for group in groups:
        ids = group["ids"]
        label = doi.get(str(ids[0])) if group.get("reason") == "same doi" else None
        if not any((label and label in s) or all(mentioned(rid, s) for rid in ids) for s in duplicates):
            pending.append(ids)
    if pending:
        warnings.append(f"duplicate_references: {len(pending)} 组重复文献或重号可能未回应，请核对 {pending[:12]}")


def inspect_index(result, work, warnings):
    quotes, signals = {}, {}
    walk(result, "$", quotes, warnings)
    if (work / "citation_signals.json").is_file():
        try:
            signals = load_json(work / "citation_signals.json")
            check_signals(result, signals, warnings)
        except Exception as exc:
            warnings.append(f"signals_unavailable: {exc}")
    if not quotes:
        return 0
    try:
        return check_quotes(quotes, load_json(work / "manuscript_index.json"), signals, warnings)
    except Exception as exc:
        warnings.append(f"index_unavailable: {exc}")
        return 0


def save_report(report, work, out):
    if work == out or out in work.parents or any(
            d.name == "output" and d.parent.name == "app" for d in (work, *work.parents)):
        raise ValueError("work 目录不可位于交付目录内")
    work.mkdir(parents=True, exist_ok=True)
    target = work / "delivery_check.json"
    if target.is_symlink() or (target.exists() and target.stat().st_nlink > 1):
        raise ValueError("诊断目标为链接，请指定独立 work 目录")
    # Never open an existing temporary path for writing: it could alias a deliverable.
    tmp = tempfile.NamedTemporaryFile(dir=work, mode="w", encoding="utf-8", delete=False)
    temp = Path(tmp.name)
    try:
        with tmp:
            json.dump(report, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="read-only delivery directory")
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    args = ap.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    errors, warnings = [], []
    result = None
    try:
        result = load_json(out / "result.json")
    except Exception as exc:
        errors.append(f"result.json 缺失或非法 | {exc}")
    try:
        case = load_json(args.case)
    except Exception as exc:
        warnings.append(f"case_unavailable: {exc}")
        case = {}
    q_count = 0
    if result is not None:
        try:
            check_contract(result, case, errors, warnings)
        except Exception as exc:
            warnings.append(f"contract_unavailable: {exc}")
        try:
            q_count = inspect_index(result, work, warnings)
        except Exception as exc:
            warnings.append(f"diagnostics_unavailable: {exc}")
    report = dict(status="FAIL" if errors else "PASS", ok=not errors, errors=errors,
                  warnings=warnings, checked_quotes=q_count)
    try:
        save_report(report, work, out)
    except Exception as exc:
        warnings.append(f"diagnostic_not_saved: {exc}")
    print(json.dumps(dict(report, errors=errors[:8], warnings=warnings[:8]), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
