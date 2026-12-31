"""Offline, source-bound citation audit. No semantic verdict is inferred here."""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
import index_citations as indexer


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def dump(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def present(x):
    return x is not None and (not isinstance(x, str) or bool(x.strip()))


def label(x):
    if isinstance(x, dict):
        for k in ("id", "facet_id", "check_id", "facet", "name", "title", "check", "description"):
            if present(x.get(k)):
                return str(x[k])
        return ""
    return str(x).strip()


def plan(case):
    rows = []
    for key in ("review_facets", "facets", "review_items", "checklist", "checks", "review_checks"):
        group = case.get(key)
        if isinstance(group, (dict, list)):
            rows.extend(label(k) for k in group if k is not None)
            if rows:
                break
    return list(dict.fromkeys(k for k in rows if k))


def schema(contract):
    """Handle field lists, named descriptors, direct maps and JSON Schema objects."""
    if isinstance(contract, list):
        out = {}
        for entry in contract:
            if isinstance(entry, str):
                out[entry] = {}
            elif isinstance(entry, dict):
                name = next((entry[k] for k in ("name", "field", "key", "field_name")
                             if isinstance(entry.get(k), str)), None)
                if name:
                    out[name] = entry
                else:
                    out.update(schema(entry))
        return out
    if isinstance(contract, str):
        return {contract: {}} if re.fullmatch(r"[\w.-]+", contract) else {}
    if not isinstance(contract, dict):
        return {}
    for key in ("result.json", "result_json", "json_schema", "schema"):
        if isinstance(contract.get(key), (list, dict)):
            return schema(contract[key])
    out = {}
    containers = ("required", "required_fields", "required_keys", "top_level_fields",
                  "result_fields", "fields", "properties")
    for key in containers:
        if isinstance(contract.get(key), (list, dict)):
            out.update(schema(contract[key]))
    if out:
        metadata = {*containers, "type", "description",
                    "additionalProperties", "$schema", "title", "examples", "format", "notes"}
        out.update({k: v for k, v in contract.items() if k not in metadata})
        return out
    return contract


CORE = {"case_id", "findings", "evidence", "status", "uncertainties", "changes", "counts",
        "summary", "coverage", "sources"}
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
         "boolean": bool, "list": list, "dict": dict, "str": str, "int": int, "bool": bool}


def type_errors(value, spec, path):
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    kind = spec.get("type")
    required_type = TYPES.get(kind) if isinstance(kind, str) else None
    if required_type and (not isinstance(value, required_type) or
                          (type(value) is bool and required_type is not bool)):
        yield f"{path}: expected {kind}"
        return
    if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        yield f"{path}: outside enum {spec['enum']}"
    if isinstance(value, list):
        if len(value) < spec.get("minItems", 0):
            yield f"{path}: too few items"
        if "items" in spec:
            for n, item in enumerate(value):
                yield from type_errors(item, spec["items"], f"{path}[{n}]")
    if isinstance(value, dict):
        required = spec.get("required")
        props = spec.get("properties", {})
        for key in required if isinstance(required, list) else ():
            if key not in value or not present(value[key]):
                yield f"{path}.{key}: missing"
        for key, child in props.items():
            if key in value:
                yield from type_errors(value[key], child, f"{path}.{key}")


def make_draft(case, index):
    spec = schema(case.get("output_contract", {}))
    return {"case_id": case.get("case_id"), "review_plan": plan(case), "findings": [],
            "contract": {k: None for k in spec if k not in CORE},
            "uncertainties": [], "changes": []}


def normal(s, join=False):
    s = unicodedata.normalize("NFC", s).replace("\u00ad", "")
    s = s.replace("\u2010", "-").replace("\u2011", "-")
    if join:
        s = re.sub(r"(?<=[^\W\d_])-[ \t]*\r?\n\s*(?=[^\W\d_])", "", s)
    return re.sub(r"\s+", " ", s).strip()


def matches(lines, quote):
    # Anchor both edges. A broad range containing a quote somewhere is insufficient.
    for join in (False, True):
        full = normal("\n".join(lines), join)
        needle = normal(quote, join)
        if not needle:
            continue
        pos = full.find(needle)
        if pos < 0:
            continue
        left = len(normal(lines[0], join))
        right = len(full) - len(normal(lines[-1], join))
        while 0 <= pos < left:
            end = pos + len(needle)
            # Do not turn a fragment of 110% into a grounded "10%".
            cut = (pos > 0 and full[pos-1].isdigit() and needle[0].isdigit()) or (
                end < len(full) and full[end].isdigit() and needle[-1].isdigit())
            if not cut and end > right:
                return True
            pos = full.find(needle, pos + 1)
    return False


LOCATION = re.compile(r"(.+)#p([1-9]\d*):L([1-9]\d*)(?:-L?([1-9]\d*))?")


class Grounding:
    def __init__(self, index):
        self.main = index["manuscript"]
        self.files = {f["path"]: f for f in index["files"]}
        self.lines = {k: {ln["line"]: ln for ln in f["lines"]} for k, f in self.files.items()}
        self.refs = {}
        for ref in index["references"]:
            self.refs.setdefault(str(ref["id"]), []).append(ref)

    def locate(self, location, quote, manuscript=False):
        match = LOCATION.fullmatch(location)
        if not match or not quote.strip():
            raise ValueError("require verbatim quote and file#p1:L2 or file#p1:L2-L4")
        path, page, start, end = match.groups()
        if path not in self.lines or (manuscript and path != self.main):
            raise ValueError("wrong document " + path)
        rows = self.lines[path]
        a, b = int(start), int(end or start)
        if a > b or a not in rows or b not in rows:
            raise ValueError("invalid line range")
        if any(rows[i]["page"] != int(page) for i in (a, b)):
            raise ValueError("page mismatch or cross-page span")
        if not matches([rows[i]["text"] for i in range(a, b + 1)], quote):
            raise ValueError("quote does not span specified lines")
        return {"location": location, "quote": quote, "section": rows[a]["section"],
                "sha256": self.files[path]["sha256"]}


STATES = ("pass", "issue", "needs_review", "unchecked")
SUMMARY = "通过 {pass} 项，问题 {issue} 项，待复核 {needs_review} 项，未检查 {unchecked} 项。"
LIMITS = {"missing_material", "indeterminate", "runtime_error", "offline"}
VERDICTS = {"fully_supported", "partially_supported", "unsupported_or_contradicted",
            "unverifiable_needs_review", "not_applicable"}
DECIDED = VERDICTS - {"unverifiable_needs_review", "not_applicable"}
ISSUES = {"factual_error", "insufficient_evidence", "norm_issue", "improvement_suggestion",
          "methodological_flaw", "statistical_inconsistency", "logic_gap", "citation_mismatch"}
FIELDS = ("facet support_verdict finding_type severity manuscript_location manuscript_quote "
          "ref_id source_location source_quote rationale actionable_revision verification_status").split()
SEVERITIES = {"none", "minor", "moderate", "major", "critical"}


def numbers_in(s):
    ids = set()
    for m in indexer.BRACKET.finditer(s):
        if not m[1].isdigit() and indexer.INTERVAL.search(s[max(0, m.start()-50):m.start()]):
            continue
        if not re.fullmatch(indexer.YEAR, m[1]):
            ids.update(indexer.expand(m[1]))
    return ids


def validate_mapping(row, src, rid, ref):
    """Compare explicit author/year tags and unique header matches without guessing by filename."""
    names = {(indexer.key(m[1].removesuffix("等")), m[2])
             for m in indexer.NAME_YEAR.finditer(row["manuscript_quote"])}
    if names and not numbers_in(row["manuscript_quote"]):
        linked = {r["id"] for group in src.refs.values() for r in group
                  if (indexer.key(r["author"]), r["year"]) in names}
        if linked and rid not in linked:
            raise ValueError("ref_id conflicts with explicit author/year")
    doc = src.files[row["source_location"].rsplit("#p", 1)[0]]
    if doc["role"] == "source":
        first = next((r["text"] for r in doc["lines"] if r["text"].strip()), "")
        header = indexer.key(indexer.NUMBERED.sub("", first, count=1))
        if len(header) >= 12:
            matches = {r["id"] for group in src.refs.values() for r in group
                       if indexer.key(indexer.NUMBERED.sub("", r["text"], count=1)) == header}
            if matches and ref["id"] not in matches and not row.get("source_identity"):
                raise ValueError("source header matches another entry, check version or explain source_identity")


def check_publication(row, state, external):
    status = str(row.get("publication_status", "")).lower()
    reason = row["rationale"]
    proof = row["source_quote"]
    if re.search(r"(?:实时|在线|联网)(?:检索|查询|核实)(?:后|显示|确认|发现|证实)|"
                 r"(?:I|we) (?:queried|searched|checked) (?:PubMed|Crossref|Retraction Watch)", reason, re.I):
        raise ValueError("no live external checks in offline audit")
    claim = status in {"retracted", "confirmed_retraction", "verified_retracted"} or re.search(
        r"已(?:被|确认|核实|正式)*撤(?:稿|回)|确认.{0,6}撤稿|(?:is|was|has been) (?:formally )?retracted\b",
        reason, re.I)
    if state in STATES[2:] and status in {"retracted", "confirmed_retraction", "verified_retracted",
                                         "not_retracted", "current", "active", "doi_live"}:
        raise ValueError("pending verification cannot certify publication status")
    if state in STATES[:2] and re.search(r"已(?:经)?(?:核实|确认).{0,4}未(?:被)?撤稿|"
                                         r"当前(?:未撤稿|未被撤稿|DOI有效)|"
                                         r"(?:is|was) (?:currently )?not retracted\b", reason, re.I):
        raise ValueError("cannot infer a current negative from offline evidence")
    if state in STATES[:2] and claim:
        if not (external and re.search(r"撤(?:稿|回)|\bretract(?:ed|ion|s)\b", proof, re.I)
                and not re.search(r"(?:未|无|否认).{0,4}撤稿|(?:not|no)\s+retract", proof, re.I)
                and row.get("source_kind") in {"notice", "snapshot"} and present(row.get("source_version"))):
            raise ValueError("retraction needs dated local notice/snapshot evidence")
    if status in {"not_retracted", "current", "active", "doi_live"} and state in STATES[:2]:
        raise ValueError("current external status not verifiable offline")


def check_row(row, src, warnings):
    if not isinstance(row, dict):
        raise ValueError("finding must be an object")
    for key in FIELDS:
        if key == "ref_id" and type(row.get(key)) is int:
            row[key] = str(row[key])
        if not isinstance(row.get(key), str):
            raise ValueError(f"{key}: string required (use empty string when inapplicable)")
    for key in ("facet", "finding_type", "rationale", "actionable_revision"):
        if not present(row[key]):
            raise ValueError(f"missing {key}")
    state, verdict, sev = (row[k] for k in ("verification_status", "support_verdict", "severity"))
    kind = row.get("category", row["finding_type"])
    if row["finding_type"] in ISSUES | {"verified_sound", "needs_review", "unchecked"} and (
            row["finding_type"] != kind):
        raise ValueError("category contradicts finding_type")
    if state not in STATES or verdict not in VERDICTS or sev not in SEVERITIES:
        raise ValueError("unknown verification_status, support_verdict or severity")
    pending = state in STATES[2:]
    if pending:
        if row.get("limitation") not in LIMITS or sev == "critical":
            raise ValueError("pending: specify limitation, no confirmed critical defect")
        if kind not in {"needs_review", "unchecked", "insufficient_evidence"} or (
                kind in {"unchecked", "needs_review"} and kind != state):
            raise ValueError("pending type mismatch")
    elif row.get("limitation"):
        raise ValueError("unresolved limitation requires separate pending row")
    elif state == "pass":
        if kind != "verified_sound" or sev != "none":
            raise ValueError("pass requires verified_sound + none")
    elif kind not in ISSUES or sev == "none":
        raise ValueError("issue needs issue type and impact severity")
    if kind == "improvement_suggestion" and (sev != "minor" or verdict != "not_applicable"):
        raise ValueError("optional suggestion must be minor and separate from citation verdict")
    if sev == "critical" and not present(row.get("critical_impact")):
        raise ValueError("explain decisive impact in critical_impact")
    rid = row["ref_id"].strip().strip("[]").strip()
    if rid and row.get("limitation") == "offline" and verdict != "unverifiable_needs_review":
        raise ValueError("offline reference status must be unverifiable_needs_review")
    if verdict != "not_applicable":
        if not rid:
            raise ValueError("support evaluation requires ref_id")
        if ((verdict == "fully_supported" and state != "pass") or
                (verdict in DECIDED - {"fully_supported"} and state != "issue") or
                (verdict == "unverifiable_needs_review" and not pending)):
            raise ValueError("support_verdict conflicts with verification_status")
    ev = {}
    for prefix in ("manuscript", "source", "reference"):
        loc, quote = row.get(prefix + "_location", ""), row.get(prefix + "_quote", "")
        if not loc and not quote and (prefix != "manuscript" or
                                      pending and row["limitation"] in {"missing_material", "runtime_error"}):
            continue
        try:
            ev[prefix] = src.locate(loc, quote, prefix == "manuscript")
        except (TypeError, ValueError) as error:
            raise ValueError(f"{prefix}_quote/location: {error}") from error
    for item in row.get("additional_evidence", []):
        ev.setdefault("additional", []).append(src.locate(item["location"], item["quote"]))
    external = "source" in ev and not row["source_location"].startswith(src.main + "#")
    if "source" in ev and src.files[row["source_location"].rsplit("#p", 1)[0]]["role"] == "control":
        if not row.get("embedded_source"):
            raise ValueError("identify embedded source material, never cite task instructions")
    if verdict in DECIDED and not (external or ("source" in ev and row.get("embedded_source"))):
        raise ValueError("support verdict needs cited text, not the manuscript's own assertion")
    if kind == "statistical_inconsistency" and "source" not in ev and "additional" not in ev:
        raise ValueError("numeric discrepancy needs both sides")
    if rid:
        refs = src.refs.get(rid, [])
        quote = row["manuscript_quote"]
        numbers = numbers_in(quote)
        if rid.isdecimal() and numbers and rid not in numbers:
            raise ValueError("ref_id disagrees with quoted citation")
        if len(refs) == 1:
            ev["bibliography"] = refs[0]
            if verdict in DECIDED:
                validate_mapping(row, src, rid, refs[0])
        elif "reference" in ev:
            if rid.isdecimal() and not (rid in numbers_in(row["reference_quote"]) or
                    re.match(rf"^\s*{rid}\s*[.)、:]", row["reference_quote"])):
                raise ValueError("manual reference mapping needs the entry number")
        elif not refs and kind == "norm_issue" and verdict == "not_applicable" and (
                rid in numbers if rid.isdecimal() else rid in quote):
            warnings.append(f"{rid}: confirm missing reference against full bibliography manually")
        elif pending:
            warnings.append(f"{rid}: unresolved reference mapping")
        else:
            raise ValueError(f"unknown or ambiguous ref_id {rid}, supply reference_location and reference_quote")
    check_publication(row, state, external)
    return ev


def string_list(value, key):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise ValueError(f"{key}: expected list of nonempty strings")
    return value


def expand(value, generated):
    if isinstance(value, str) and value.startswith("$") and value[1:] in generated:
        return generated[value[1:]]
    if isinstance(value, dict):
        return {k: expand(v, generated) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, generated) for v in value]
    return value


def audit(case, index, draft, checkpoint):
    cid = case.get("case_id")
    if not present(cid) or index.get("case_id") != cid or draft.get("case_id") != cid:
        raise ValueError("missing or mismatched case_id")
    rows = draft["findings"]
    if not isinstance(rows, list) or (not rows and not checkpoint):
        raise ValueError("record findings or explicit unchecked rows with limits")
    src = Grounding(index)
    warnings = list(index.get("warnings", []))
    errors, evidence = [], []
    limits = string_list(draft.get("uncertainties", []), "uncertainties").copy()
    changes = string_list(draft.get("changes", []), "changes").copy()
    planned = plan(case) + string_list(draft.get("review_plan", []), "review_plan")
    coverage = {k: [] for k in planned}
    seen = {}
    for n, row in enumerate(rows, 1):
        try:
            links = check_row(row, src, warnings)
            canonical = json.dumps(row, sort_keys=True, ensure_ascii=False)
            if canonical in seen:
                raise ValueError(f"duplicate of #{seen[canonical]}, merge checks or remove repeated row")
            seen[canonical] = n
            checks = row.get("check", [])
            if not isinstance(checks, list):
                checks = [checks]
            for key in dict.fromkeys([row["facet"]] + [str(x) for x in checks]):
                coverage.setdefault(key, []).append(n)
            if links:
                evidence.append({"finding": n, "facet": row["facet"], **links})
            if row["verification_status"] in STATES[2:]:
                limits.append(f"#{n} {row['facet']} [{row['limitation']}] {row['rationale']} → "
                              + row["actionable_revision"])
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            errors.append(f"findings #{n}: {error}")
    missing = [key for key, ids in coverage.items() if not ids]
    if missing and not checkpoint:
        errors.append("uncovered facets (add check or unchecked): " + ", ".join(missing))
    if errors:
        return None, errors, warnings
    counts = Counter(r["verification_status"] for r in rows)
    counts["unchecked"] += len(missing)
    counts = {key: counts[key] for key in STATES}
    if checkpoint:
        limits.append("进度快照，尚未完成最终契约和覆盖检查。" + "、".join(missing))
    for w in index.get("warnings", []):
        if re.search(r"possible scan|empty (?:page|text)|failed|unavailable|no manuscript|unreadable", w, re.I):
            limits.append(w)
    limits = list(dict.fromkeys(limits))
    status = "partial" if limits or counts["unchecked"] or counts["needs_review"] else "completed"
    if rows and all(r.get("limitation") == "runtime_error" for r in rows):
        status = "failed"
    spec = schema(case.get("output_contract", {}))
    status_spec = spec.get("status")
    if isinstance(status_spec, dict):
        allowed = status_spec.get("enum", [])
        if status == "completed" and "completed" not in allowed and "complete" in allowed:
            status = "complete"
    summary = SUMMARY.format(**counts)
    sources = [{k: f.get(k) for k in ("path", "role", "sha256", "reader", "pages")} for f in index["files"]]
    change = "保留输入原文，汇总已填写的审查记录及待复核事项。" if rows else "保存初始审查计划，尚无审查记录。"
    result = dict(case_id=cid, status=status, summary=summary, counts=counts, coverage=coverage,
                  findings=rows, evidence=evidence, sources=sources, uncertainties=limits,
                  changes=changes + [change])
    custom = draft.get("contract", {})
    if not isinstance(custom, dict):
        raise ValueError("contract must be an object")
    generated = dict(result, issues=[r for r in rows if r["verification_status"] == "issue"],
                     pending=[r for r in rows if r["verification_status"] in STATES[2:]])
    for key, value in custom.items():
        if key in CORE - {"summary"}:
            errors.append("reserved field in contract: " + key)
        else:
            result[key] = expand(value, generated)
    for name, descriptor in spec.items():
        if not present(result.get(name)):
            if not checkpoint:
                errors.append("missing output_contract field: " + name)
            else:
                limits.append(f"待填写契约字段 {name}")
            result[name] = None
        elif not checkpoint:
            errors.extend(type_errors(result[name], descriptor, name))
    return result, errors, warnings


def printable(s):
    return str(s).replace("\r", "").replace("\n", "\n> ")


def render(result, warnings):
    suggestions = sum(r.get("category", r["finding_type"]) == "improvement_suggestion"
                      for r in result["findings"])
    counts = "通过 {pass}，问题 {issue}，待复核 {needs_review}，未检查 {unchecked}".format(**result["counts"])
    if suggestions:
        counts += f"。问题中含 {suggestions} 条可选建议，单独列为 improvement_suggestion"
    parts = [f"# 引用与事实核验 · {result['case_id']}", "",
             f"运行状态 {result['status']}　{counts}。", ""]
    if result["summary"] != SUMMARY.format(**result["counts"]):
        summary = result["summary"]
        parts.extend([summary if isinstance(summary, str) else json.dumps(summary, ensure_ascii=False), ""])
    parts.extend(["## 检查项与记录序号", ""])
    for name, nums in result["coverage"].items():
        parts.append(f"- {name}　" + (", ".join(map(str, nums)) or "未检查"))
    parts.extend(["", "## 逐项记录"])
    links = {x["finding"]: x for x in result["evidence"]}
    for n, row in enumerate(result["findings"], 1):
        parts.extend(["", f"### {n}. {row['facet']} · {row['verification_status']} · {row['severity']}",
                      "", f"{row['finding_type']} / {row['support_verdict']}　"
                      + (f"引用 {row['ref_id']}" if row["ref_id"] else "")])
        ev = links.get(n, {})
        entries = [("主稿", ev.get("manuscript")), ("文献表", ev.get("reference") or ev.get("bibliography")),
                   ("比对", ev.get("source"))] + [("补证", it) for it in ev.get("additional", [])]
        for name, item in entries:
            if item:
                location = "、".join(item.get("segments", [item["location"]]))
                parts.extend(["", f"**{name}**　{location}　{item.get('section', '')}",
                              "", "> " + printable(item.get("quote", item.get("text", "")))])
        parts.extend(["", "**依据**　" + row["rationale"], "", "**处置**　" + row["actionable_revision"]])
        for key in ("critical_impact", "publication_status", "source_version", "limitation"):
            if row.get(key):
                parts.append(f"\n{key}　{row[key]}")
    for title, items in (("边界与待复核", result["uncertainties"]), ("索引与映射提示", warnings),
                         ("变更", result["changes"])):
        if items:
            parts.extend(["", "## " + title, ""] + ["- " + x for x in items])
    parts.extend(["", "## 输入快照", "", "页码为文件物理页，行号为文件内全局行号。摘要值为 SHA-256。", ""])
    for f in result["sources"]:
        parts.append(f"- {f['path']}　{f['role']}　{f['reader']}　{f['sha256']}")
    return ("\n".join(parts) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("/app/work/manuscript_index.json"))
    parser.add_argument("--audit", type=Path, default=Path("/app/work/audit_draft.json"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", help="write validated artifacts, omit to replay")
    mode.add_argument("--checkpoint", action="store_true", help="save early partial output before final merge")
    args = parser.parse_args()
    index, case, draft = map(read, (args.index, args.case, args.audit))
    root = args.case.parent.resolve()
    for f in index["files"]:
        path = (root / f["path"]).resolve()
        if root not in path.parents:
            raise ValueError("source outside case root")
        if not args.checkpoint:
            # Read one file at a time. An unchanged source digest alone cannot attest
            # to the contents of an editable index.
            fresh = indexer.extract(path, f["path"], [])
            fresh["role"] = f["role"]
            if fresh != f:
                raise ValueError("extracted source differs from index: " + f["path"])
            if f["path"] == index["manuscript"]:
                refs, _ = indexer.reference_rows(f["path"], fresh["lines"], [])
                if refs != index["references"]:
                    raise ValueError("reference map changed, reindex")
        elif f["sha256"] and sha(path.read_bytes()) != f["sha256"]:
            raise ValueError("source changed, reindex: " + f["path"])
    result, errors, warnings = audit(case, index, draft, args.checkpoint)
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False))
        return 1
    out = args.out
    payloads = {"result.json": dump(result), "citation_audit_report.md": render(result, warnings),
                "audit_draft.json": dump(draft)}
    check = dict(ok=True, errors=[], stage="checkpoint" if args.checkpoint else "final",
                 status=result["status"], case_id=result["case_id"], counts=result["counts"],
                 by_type=dict(Counter(r["finding_type"] for r in result["findings"])),
                 by_verdict=dict(Counter(r["support_verdict"] for r in result["findings"])),
                 coverage=result["coverage"], warnings=warnings, contract_fields=list(schema(case.get("output_contract"))),
                 index_sha256=sha(args.index.read_bytes()), case_sha256=sha(args.case.read_bytes()),
                 artifacts={k: sha(v) for k, v in payloads.items()},
                 checks=["input digests", "case_id", "location and quote", "reference mapping",
                         "verdict and severity", "duplicates"] + (
                         [] if args.checkpoint else ["source re-extraction", "coverage", "contract"]),
                 boundary="语义、来源身份、证据强度与建议须回看原件。没有执行在线查询。")
    payloads["audit_check.json"] = dump(check)
    if args.merge or args.checkpoint:
        if args.checkpoint and (out / "audit_check.json").exists():
            previous = read(out / "audit_check.json")
            if previous.get("stage") == "final" and previous.get("case_id") == result["case_id"]:
                raise ValueError("final audit exists, refusing to overwrite with checkpoint")
        out.mkdir(parents=True, exist_ok=True)
        for name, data in payloads.items():
            save(out / name, data)
    else:
        for name, data in payloads.items():
            if not (out / name).is_file() or (out / name).read_bytes() != data:
                errors.append(f"missing or changed output: {name}")
        if errors:
            raise ValueError(", ".join(errors))
    print(json.dumps({k: check[k] for k in ("ok", "stage", "status", "counts")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
