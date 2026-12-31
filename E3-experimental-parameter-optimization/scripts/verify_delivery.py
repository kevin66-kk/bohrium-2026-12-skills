"""Read-only checks of an E3 delivery. Only explicit structural faults block."""
import argparse
import json
import re
import sys
from decimal import Decimal
from pathlib import Path


def read_json(path):
    def invalid(token):
        raise ValueError(f"invalid JSON number {token}")
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_float=Decimal,
                      parse_constant=invalid)


def entries(group):
    if isinstance(group, dict):
        yield from group.items()
    elif isinstance(group, list):
        for field in group:
            if isinstance(field, str):
                yield field, {}
            elif isinstance(field, dict):
                for key in ("name", "key", "field", "field_name"):
                    if isinstance(field.get(key), str):
                        yield field[key], field
                        break
                else:
                    if len(field) == 1:
                        yield from field.items()


def field_specs(contract, root=False):
    """Return name -> (declaration, required). Schema properties default optional."""
    if isinstance(contract, list):
        contract = {"fields": contract}
    if not isinstance(contract, dict):
        return {}
    explicit = ("required", "required_fields", "required_keys", "required_output_fields",
                "required_result_fields", "required_top_level_fields", "required_json_fields")
    groups = ("properties", "fields", "output_fields", "result_json_fields", "field_types", "types",
              "optional", "optional_fields") + explicit
    present = [k for k in groups if isinstance(contract.get(k), (list, dict))]
    if not present:
        if not root:
            return {}
        for wrapper in ("result.json", "result_json", "result_schema", "result_json_schema",
                        "json_schema", "schema"):
            if isinstance(contract.get(wrapper), (dict, list)):
                return field_specs(contract[wrapper], root=True)
        if contract.get("type") == "object":
            return {}
        metadata = {"format", "schema_version", "$schema", "$id", "$ref", "$defs",
                    "description", "instructions", "type", "additionalProperties",
                    "oneOf", "anyOf", "allOf", "file", "filename", "path", "artifacts",
                    "required_artifacts", "required_files", "output_files", "files", "language"}
        contract = {"fields": {k: v for k, v in contract.items() if k not in metadata}}
        present = ["fields"]
    fields = {}
    for group in present:
        default = group in explicit or (group in ("fields", "output_fields", "result_json_fields")
                                        and not any(k in present for k in explicit))
        for name, spec in entries(contract[group]):
            if not name.strip():
                continue
            if isinstance(spec, str):
                spec = {"type": spec}
            if not isinstance(spec, dict):
                spec = {}
            required = spec.get("required", default)
            if not isinstance(required, bool):
                required = default  # a nested list names the object's children
            if spec.get("optional") is True:
                required = False
            old_spec, old_required = fields.get(name, ({}, False))
            if group in ("field_types", "types"):
                required = old_required
            fields[name] = ({**old_spec, **spec}, required or group in explicit)
    return fields


def contract_fields(contract):
    """Top-level names for the input index, including declared optional fields."""
    return list(field_specs(contract, root=True))


MARKER = re.compile(
    r"(?i)(?:todo|tbd|tbc|placeholder|待填(?:写)?|待补充|占位(?:符)?|未填写|"
    r"\.{3,}|…+|_+|<[^<>]+>|\{\{[^{}]+\}\}|\$\{[^{}]+\})"
)
ALIASES = {"dict": "object", "list": "array", "str": "string", "int": "integer",
           "float": "number", "bool": "boolean"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
         "number": (int, Decimal), "integer": int, "null": type(None)}


def check_value(value, spec, path, required, errors, warnings, root=False):
    kind = spec.get("type") if isinstance(spec, dict) else spec
    schema = spec if isinstance(spec, dict) else {}
    items = schema.get("items")
    if isinstance(kind, str):
        match = re.fullmatch(r"(?:array|list)\s*[\[<](\w+)[\]>]", kind.strip(), re.I)
        if match:
            kind, items = "array", match[1]
    kinds = kind if isinstance(kind, list) else [kind]
    kinds = [s.strip().lower() for s in kinds if isinstance(s, str)]
    kinds = [ALIASES.get(s, s) for s in kinds]
    if value is None and ("null" in kinds or schema.get("nullable") is True):
        return
    if required and (value is None or isinstance(value, str) and (
            not value.strip() or MARKER.fullmatch(value.strip()))):
        errors.append(f"placeholder: {path}")
        return
    # Unknown prose declarations and unions involving unknown types are advisory.
    if kinds and all(k in TYPES for k in kinds):
        def matches(k):
            if k in ("number", "integer") and isinstance(value, bool):
                return False
            if k == "integer" and isinstance(value, Decimal):
                return value == value.to_integral_value()
            return isinstance(value, TYPES[k])
        if not any(matches(k) for k in kinds):
            errors.append(f"type_conflict: {path} expected {'|'.join(kinds)}, got {type(value).__name__}")
            return
    if isinstance(value, dict):
        fields = field_specs(spec, root=root)
        if root and not fields:
            warnings.append("contract: no field list recognized, compare case.json manually")
        for name, (child, needed) in fields.items():
            if name in value:
                check_value(value[name], child, f"{path}.{name}", needed, errors, warnings)
            elif needed:
                errors.append(f"missing_required: {path}.{name}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            check_value(child, items or {}, f"{path}[{i}]", required and child is not None,
                        errors, warnings)
    if required and isinstance(value, (dict, list)) and not value:
        minimum = schema.get("minItems" if isinstance(value, list) else "minProperties")
        if isinstance(minimum, int) and minimum > 0:
            errors.append(f"placeholder: {path} explicitly requires nonempty content")
        else:
            warnings.append(f"empty: {path} confirm that zero entries are justified")


def leaves(value, key="", page=""):
    if isinstance(value, dict):
        page = value.get("page", value.get("pages", value.get("page_number", "")))
        for name, child in value.items():
            yield from leaves(child, name, page)
    elif isinstance(value, list):
        for child in value:
            yield from leaves(child, key, page)
    elif isinstance(value, str) or value is True:
        yield key, str(value), page


FILE = re.compile(r"([\w.+-]{1,240}\.(?:pdf|csv|tsv|txt|md|xlsx|json|ya?ml))(?![a-z0-9])", re.I)
PAGE = re.compile(r"^[\s#:：,，(（\[]*(?:pp?\.?|pages?|第)\s*[:=.]?\s*(\d+)(?:\s*[-–至]\s*(\d+))?", re.I)
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)


def source_checks(values, case_path, work, case, warnings):
    """Check locators against the inventory, never open a path supplied by a result."""
    try:
        records = read_json(work / "opt_inputs.json")["files"]
        if not isinstance(records, list):
            raise ValueError("expected a file list")
    except (OSError, ValueError, KeyError, TypeError):
        warnings.append("source: index unavailable, page and identifier checks limited")
        records = [{"path": p.name} for p in case_path.parent.glob("*") if p.is_file()]
    records = [f for f in records if isinstance(f, dict) and isinstance(f.get("path"), str)]
    corpus = "\n".join([json.dumps(case, ensure_ascii=False, default=str)] +
                       [f["path"] + "\n" + str(f.get("text", "")) for f in records]).lower()
    pages = {}
    for f in records:
        name = Path(f["path"]).name.lower()
        numbers = pages.setdefault(name, set())
        for entry in f.get("pages") or []:
            if isinstance(entry, dict) and "page" in entry:
                numbers.add(str(entry["page"]))
    compact = None
    for key, value, page in values:
        if key.lower() in ("quote", "exact_quote", "verbatim", "原文短引", "引文"):
            if compact is None:
                compact = "".join(corpus.split())
            phrase = "".join(value.lower().split()).strip('"“”‘’')
            if phrase and phrase not in compact:
                warnings.append(f"source: literal quote absent from indexed text {value[:100]}")
        if key.lower() in ("source_id", "source_ids", "document_id", "doc_id"):
            if value.lower() not in corpus:
                warnings.append(f"source: unknown input identifier {value}")
        for doi in DOI.findall(value):
            if doi.rstrip(".;)").lower() not in corpus:
                warnings.append(f"source: DOI absent from indexed text {doi}")
        for match in FILE.finditer(value):
            name = match[1].lower()
            if name in ("result.json", "parameter_optimization_plan.md", "opt_inputs.json"):
                continue
            if name not in pages:
                # Allow spaces and punctuation inside actual input filenames.
                prefix = value[:match.end()].lower()
                actual = next((p for p in pages if prefix.endswith(p) and p.endswith(name)), None)
                if not actual:
                    warnings.append(f"source: unknown input file {match[1]}")
                    continue
                name = actual
            if pages[name]:
                inline = PAGE.match(value[match.end():])
                refs = inline.groups() if inline else re.findall(r"\d+", str(page))
                for number in refs:
                    if number and number not in pages[name]:
                        warnings.append(f"source: {name} page {number} absent from index")


CLAIM = re.compile(
    r"已(?:经)?(?:获|取得|通过|完成|落实|实际|真实)?[^。，；\n]{0,10}"
    r"(?:审批|批准|获批|许可|审批通过|报价|预[约订]|实测|执行|完成实验|完成试验)|"
    r"(?:实验|试验|测量|现场操作)(?:工作)?已(?:经)?(?:执行|完成|开展|实施)|"
    r"(?:审批|伦理|安全|预约|设备|机时)[^。，；\n]{0,8}已(?:经)?(?:确认|通过|批准|获批|落实)|"
    r"(?:未来响应|未来结果|本次实验|本次试验)[^。，；\n]{0,8}(?:实测|已完成)|"
    r"(?:实际|正式|真实)(?:供应商)?报价(?:为|是|已)|"
    r"\b(?:approved|approval (?:granted|obtained)|(?:real|actual|formal) (?:vendor |supplier )?quote|"
    r"(?:measured|observed) future (?:responses?|results?|outcomes?)|"
    r"(?:experiments?|trials?|lab work|laboratory work|runs?) (?:\w+ ){0,3}(?:completed|executed|performed|conducted)|"
    r"(?:performed|executed|conducted|completed) (?:the |our )?(?:experiments?|trials?|runs?)|"
    r"(?:safety approved|ethics approved|real quote|future response measured|experiment executed) true)\b", re.I
)
NEGATED = re.compile(
    r"未(?!来)|不|无(?:真实|实际|正式|未来|任何|实测|审批|报价|执行)|尚无|没有|严禁|不得|并非|非真实|非正式|待确认|若获|假设|历史|文献|"
    r"\b(?:no|not|never|without|pending|unapproved|historical|if|hypothetical)\b", re.I
)


def review(result, out, case_path, work, case, warnings):
    try:
        plan = (out / "parameter_optimization_plan.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        plan = ""
    if not plan.strip():
        warnings.append("plan: missing or unreadable parameter_optimization_plan.md")
    values = list(leaves(result)) + [("", line, "") for line in plan.splitlines()]
    source_checks(values, case_path, work, case, warnings)
    for key, value, _ in values:
        statement = key.replace("_", " ") + " " + value
        for part in re.split(r"[。，；;\n]|\.\s+|但(?:是)?|\bbut\b", statement, flags=re.I):
            claim = CLAIM.search(part)
            if claim and not NEGATED.search(part[:claim.end()]):
                warnings.append(f"overclaim: check prospective boundary for '{claim[0]}'")
    text = (json.dumps(result, ensure_ascii=False, default=str) + "\n" + plan).lower()
    if not all(re.search(rf"(?:v(?:ersion)?[ _-]*{i}(?!\d)|第?{i}版)", text) for i in (1, 2, 3)):
        warnings.append("versions: check v1, v2, v3 and comparable plans")
    for label, pattern in (
        ("versions: progression", r"changes?|revis|evolution|调整|演进|变更|改动|取舍"),
        ("stop", r"stop|terminat|convergence|停止|终止|停机|收敛|停搜"),
        ("confirmation: safety", r"safety|安全"),
        ("confirmation: ethics", r"ethic|伦理"),
        ("confirmation: equipment", r"equipment|availability|booking|instrument|设备|预约|仪器"),
        ("confirmation: expert", r"expert|specialist|专家"),
        ("source: evidence", r"sources?|evidence|references?|证据|来源|依据"),
        ("uncertainty", r"uncertain|不确定|区间|误差"),
    ):
        if not re.search(pattern, text):
            warnings.append(f"{label} not found")
    if "status" not in result:
        warnings.append("status: check delivery status")


def verify(out, case_path, work):
    errors, warnings = [], []
    try:
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise ValueError("expected a case object")
    except (OSError, ValueError) as exc:
        case = {}
        warnings.append(f"contract: cannot inspect case.json ({exc})")
    try:
        result = read_json(out / "result.json")
    except (OSError, ValueError) as exc:
        errors.append(f"invalid_json: result.json ({exc})")
    else:
        if not isinstance(result, dict):
            errors.append("type_conflict: result.json must be an object containing case_id")
        else:
            if "case_id" not in result:
                errors.append("missing_case_id: $.case_id")
            else:
                check_value(result["case_id"], {}, "$.case_id", True, errors, warnings)
                if "case_id" in case and case["case_id"] != result["case_id"]:
                    warnings.append("case_id_mismatch: compare to original case.json")
            check_value(result, case.get("output_contract"), "$", False, errors, warnings, root=True)
            review(result, out, case_path, work, case, warnings)
    return {"ok": not errors, "errors": list(dict.fromkeys(errors)),
            "warnings": list(dict.fromkeys(warnings))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    report = verify(args.out, args.case, args.work)
    dest = args.work / "delivery_check.json"
    try:
        if args.out.resolve() in dest.resolve().parents or args.case.resolve() == dest.resolve():
            raise OSError("work report would write inside the delivery or overwrite the case")
        args.work.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() or (dest.exists() and dest.stat().st_nlink != 1):
            raise OSError("linked report path")
        if dest.resolve() in ((args.out / f).resolve() for f in ("result.json", "parameter_optimization_plan.md")):
            raise OSError("report path aliases a delivery")
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Could not write report: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
