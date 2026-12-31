#!/usr/bin/env python3
"""Read-only non-destructive delivery checker for P3. Never mutates /app/output/result.json."""
import getopt
import json
import math
import re
import sys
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
PLACEHOLDER = re.compile(r"^(?:tbd|todo|n/?a|待填(?:写)?|待补|\.\.\.|…|-+)$", re.I)
QUOTE_KEY = re.compile(
    r"(?:quotes?|quotations?|quotedtext|verbatim(?:text)?|excerpts?|manuscriptquote|sourcequote|"
    r"original(?:text|sentence|passage)|sourcetext|原文(?:片段|证据)?|原句|引文|短引|摘录)$"
)
DISTORTION = {"factual_distortion", "numerical_mismatch", "claim_overstatement", "polarity_reversal"}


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


def extract_contract(contract):
    """Read common field lists, direct mappings and JSON Schema object fields."""
    if isinstance(contract, dict):
        contract = contract.get("result.json", contract)
    specs, required = {}, set()

    def fields(block, mandatory):
        if isinstance(block, list):
            for item in block:
                if isinstance(item, str):
                    fields({item: {}}, mandatory)
                elif isinstance(item, dict):
                    name = next((item[k] for k in ("name", "field", "key", "field_name")
                                 if isinstance(item.get(k), str)), None)
                    if name:
                        fields({name: item}, mandatory)
        elif isinstance(block, dict):
            for k, v in block.items():
                spec = v if isinstance(v, dict) else {"type": v}
                specs.setdefault(k, {}).update(spec)
                if mandatory or spec.get("required") is True:
                    required.add(k)

    req = ("required", "required_fields", "required_keys", "top_level_fields")
    props = ("properties", "fields", "output_fields")
    if isinstance(contract, list):
        fields(contract, True)
    elif isinstance(contract, dict):
        blocks = {k: contract[k] for k in req + props if isinstance(contract.get(k), (dict, list))}
        if not blocks:
            skip = {"type", "description", "additionalProperties", "$schema", "title"}
            fields({k: v for k, v in contract.items() if k not in skip}, True)
        for k, block in blocks.items():
            fields(block, k in req or (isinstance(block, list) and not set(req).intersection(blocks)))
    return {k: (s, k in required and s.get("required") is not False and s.get("optional") is not True)
            for k, s in specs.items()}


def check_type(value, declared):
    choices = declared if isinstance(declared, list) else [declared]
    for c in choices:
        k = c.strip().lower() if isinstance(c, str) else ""
        if k not in TYPES or type(value) in TYPES[k]:
            return True
        if k in ("int", "integer") and type(value) is float and value.is_integer():
            return True
    return False


def placeholder(v):
    return v is None or isinstance(v, str) and (not v.strip() or PLACEHOLDER.fullmatch(v.strip()))


def check_fields(obj, contract, errors, path="$"):
    for k, (spec, required) in extract_contract(contract).items():
        where, val = f"{path}.{k}", obj.get(k)
        if k not in obj:
            if required:
                errors.append(f"{where} 缺必填字段")
            continue
        check_value(val, spec, errors, where, required)


def check_value(val, spec, errors, path, required=True):
    declared = spec.get("type")
    if not check_type(val, declared):
        errors.append(f"{path} 类型应为 {declared}")
    elif required and placeholder(val) and not (val is None and declared):
        errors.append(f"{path} 为空或占位")
    elif isinstance(val, dict) and any(k in spec for k in ("required", "properties", "fields", "required_fields")):
        check_fields(val, spec, errors, path)
    elif isinstance(val, list):
        sub = spec.get("items")
        for i, item in enumerate(val):
            check_value(item, sub if isinstance(sub, dict) else {}, errors, f"{path}[{i}]")


def norm(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])", "", text)
    text = re.sub(r"[\s\u00ad\u200b\ufeff]+", "", text)
    return re.sub(r"[‐‑‒–—―−﹣]", "-", text)


def unsupported_claim(row, missing):
    tags = {str(row.get(k, "")).casefold() for k in
            ("finding_type", "category", "verdict", "source_status", "limitation", "support_verdict")}
    reason = " ".join(str(row.get(k, "")) for k in ("rationale", "reason", "verdict", "判定"))
    absent = (row.get("source_available") is False or
              tags & {"missing", "unavailable", "missing_material", "source_unavailable_unverified"} or
              re.search(r"未(?:提供|附)(?:该篇)?原件|原件(?:未提供|缺失)", reason) or
              (str(row.get("ref_id")) in missing and not row.get("source_location")))
    if not absent or "internal_inconsistency" in tags:
        return False
    if tags & DISTORTION:
        return True
    return any(re.search(r"与原文(?:不符|不一致|矛盾|相反)|原文明确否定|contradicts the original", part, re.I)
               and not re.search(r"无法|不能|不可|是否|不应|可能|疑似|待核|不宜|尚难|未发现|无证据|不代表|"
                                 r"未能|勿判|不足以|并非|cannot|whether|no evidence", part, re.I)
               for part in re.split(r"[。；\n]", reason))


def inspect_index(result, work, warnings):
    def read(name):
        try:
            return load_json(work / name)
        except (OSError, ValueError):
            return {}

    idx = read("manuscript_index.json")
    main = idx.get("manuscript")
    docs = {f["path"]: norm("\n".join(r["text"] for r in f["lines"]))
            for f in idx.get("files", []) if f["role"] != "control"}
    pairs = {p["id"]: p for p in read("citation_signals.json").get("source_pairs", [])}
    missing = {k for k, p in pairs.items() if p["status"] == "missing"}
    counts = dict(checked_quotes=0, matched_quotes=0, skipped_quotes=0)

    def walk(node, path, target=None):
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{path}[{i}]", target)
        elif isinstance(node, dict):
            if unsupported_claim(node, missing):
                warnings.append(f"source_unavailable: {path} 缺原件却断言失真，请复核")
            for k, v in node.items():
                kn = re.sub(r"[\s_-]", "", k.casefold())
                where = f"{path}.{k}"
                if QUOTE_KEY.search(kn) or (target is not None and kn in {"text", "value", "内容"}):
                    field = re.sub(r"quotes?$", "location", k, flags=re.I)
                    loc = node.get(field) if field != k else None
                    loc = loc or node.get("location") or node.get("source", "")
                    file = str(loc).removeprefix("/input/").split("#")[0]
                    if kn.startswith("manuscript"):
                        scope = [main]
                    elif file in docs:
                        scope = [file]
                    elif kn.startswith("source"):
                        paired = pairs.get(str(node.get("ref_id")), {}).get("path")
                        scope = [paired] if paired else [p for p in docs if p != main]
                    else:
                        scope = list(docs) if target is None else target
                    walk(v, where, scope)
                else:
                    walk(v, where)
        elif target is not None and isinstance(node, str):
            q = norm(node.strip().strip('“”"‘’「」'))
            if not q or placeholder(node):
                return
            if not any(docs.get(p) for p in target):
                counts["skipped_quotes"] += 1
                return
            counts["checked_quotes"] += 1
            if any(q in docs.get(p, "") for p in target):
                counts["matched_quotes"] += 1
            else:
                warnings.append(f"quote_not_found: {path} 短引未在对应材料中命中 {node[:90]}")

    walk(result, "$")
    return counts


def check_report(out, result, warnings):
    rows = result.get("findings")
    if not isinstance(rows, list):
        return
    try:
        text = (out / "citation_audit_report.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return
    headings = re.findall(r"^### \[[^\]\n]+\]", text, re.M)
    count = re.search(r"<!--\s*findings\s*:\s*(\d+)\s*-->", text, re.I)
    n = len(headings) if headings else int(count[1]) if count else None
    if n is not None and n != len(rows):
        warnings.append(f"count_mismatch: MD {n} 条，JSON findings {len(rows)} 条")


def main():
    try:
        flags, extra = getopt.getopt(sys.argv[1:], "h", ["help", "out=", "case=", "work="])
    except getopt.GetoptError as exc:
        print(exc, file=sys.stderr)
        return 2
    args = dict(flags)
    help_requested = "-h" in args or "--help" in args
    if help_requested or extra or {"--out", "--case", "--work"} - args.keys():
        print("--out OUTPUT --case CASE.JSON --work WORK")
        return 0 if help_requested else 2
    out, work = Path(args["--out"]).resolve(), Path(args["--work"]).resolve()
    errors, warnings, counts = [], [], {}
    try:
        case = load_json(Path(args["--case"]))
        result = load_json(out / "result.json")
    except (OSError, ValueError) as exc:
        errors.append(f"JSON 缺失或非法 | {exc}")
    else:
        cid = result.get("case_id")
        if placeholder(cid) or isinstance(cid, (dict, list)):
            errors.append("result.json 缺少有效 case_id")
        elif "case_id" in case and type(cid) is not type(case["case_id"]):
            errors.append("case_id 类型不符")
        check_fields(result, case.get("output_contract"), errors)
        counts = inspect_index(result, work, warnings)
        check_report(out, result, warnings)
    report = dict(status="FAIL" if errors else "PASS", ok=not errors, errors=errors, warnings=warnings, **counts)
    if work != out and out not in work.parents:
        try:
            work.mkdir(parents=True, exist_ok=True)
            tmp = work / ".delivery_check.json.tmp"
            with tmp.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
            tmp.replace(work / "delivery_check.json")
        except OSError as exc:
            print(f"diagnostic not saved: {exc}", file=sys.stderr)
    print(json.dumps(dict(report, errors=errors[:8], warnings=warnings[:8]), ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
