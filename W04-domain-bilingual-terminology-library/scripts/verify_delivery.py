"""Read-only checks of W04 deliverables. Writes only work/delivery_check.json."""
import argparse
import json
from pathlib import Path

from inspect_term_case import (as_dict, check_quote, check_terms, first, inside, inventory,
                               key, norm, records, seq, warn, write_report)


TERM = "term_id zh en subfield definition usage_boundary aliases evidence_ids status status_reason"
EVIDENCE = "evidence_id term_id source_id excerpt_id quote locator support_type concept_note"
SCOPE = "read_scope|reading_scope|access_scope|actual_reading_scope|actual_read_scope|scope_read|read_range"
SOURCE = ("source_id work_id title|citation|bibliography|reference|bibliographic_info|bibliographic|document_title "
          f"language|lang url|link|doi|links|source_url {SCOPE} excerpts")
LOG = ("model|model_name|actual_model|model_id tools|tools_used|actual_tools mode|task_mode "
       "network_used|network|network_usage|network_access|used_network "
       "started_at|start_time|start|start_utc|started_at_utc ended_at|end_time|end|end_utc|ended_at_utc|finished_at "
       "human_edits|human_revision|human_revisions|human_changes|manual_edits|human_modifications "
       "limitations|known_limitations|limits")
TABLES = {
    "terms.json": ("terms", TERM),
    "pending.json": ("terms", TERM),
    "sources.json": ("sources", SOURCE),
    "evidence.json": ("evidence", EVIDENCE),
    "changes.json": ("changes", ""),
}


def invalid_number(value):
    raise ValueError(f"non-JSON number {value}")


def load(path, errors):
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)
        if isinstance(obj, dict):
            return obj
        warn(errors, "invalid_structure", path, "expected JSON object")
    except FileNotFoundError:
        warn(errors, "missing_file", path, path.name)
    except (ValueError, OSError, RecursionError) as exc:
        warn(errors, "invalid_json", path, exc)
    return {}


def fields(obj, spec, at, errors):
    for group in spec.split():
        if not any(k in obj for k in group.split("|")):
            warn(errors, "missing_field", at, group)


def array(obj, name, at, errors, spec=None):
    if not isinstance(obj.get(name), list):
        warn(errors, "missing_array", at, name)
        return []
    if spec is None:
        return obj[name]
    valid = []
    for i, row in enumerate(obj[name]):
        label = f"{at}.{name}[{i}]"
        if not isinstance(row, dict):
            warn(errors, "invalid_structure", label, "expected object")
            continue
        fields(row, spec, label, errors)
        valid.append(row)
    return valid


def result_fields(contract, result, errors, at="result.json"):
    """Use explicit required declarations only, including nested JSON Schema."""
    if isinstance(contract, list):
        contract = {"required": contract}
    schema = as_dict(contract)
    for k in ("result", "result.json", "result_json", "result_schema", "schema", "json_schema",
              "result_json_schema", "output_schema"):
        if isinstance(schema.get(k), (dict, list)):
            result_fields(schema[k], result, errors, at)
    required = []
    for k in ("required", "required_keys", "required_fields", "required_top_level_fields",
              "required_result_fields", "required_top_level_keys", "required_result_keys",
              "required_top_level", "result_required_fields"):
        spec = schema.get(k)
        if isinstance(spec, dict):
            spec = spec.get("result.json", spec.get("result", list(spec)))
        for entry in seq(spec):
            if isinstance(entry, str):
                required.append(entry)
            elif isinstance(entry, dict) and entry.get("required", True):
                required.append(first(entry, "name", "key", "field", "path"))
    props = schema.get("properties", schema.get("fields", {}))
    if isinstance(props, list):
        props = {key(first(f, "name", "key", "field")): f for f in records(props)}
    for name, child in as_dict(props).items():
        if as_dict(child).get("required") is True:
            required.append(name)
        if name in result:
            result_fields(child, as_dict(result[name]), errors, f"{at}.{name}")
        if isinstance(result.get(name), list) and "items" in as_dict(child):
            for i, item in enumerate(result[name]):
                result_fields(child["items"], as_dict(item), errors, f"{at}.{name}[{i}]")
    for name in dict.fromkeys(n for n in required if isinstance(n, str) and n):
        if name in result:
            continue
        node = result
        for part in name.removeprefix("$.").split("."):
            if part not in as_dict(node):
                warn(errors, "missing_contract_field", at, name)
                break
            node = node[part]


def delivery_dir(out, cfg, warnings):
    folder = first(as_dict(cfg.get("output_contract")), "output_directory", "output_dir")
    folder = key(folder or cfg.get("output_directory") or ".").replace("\\", "/")
    if folder == "/app/output" or folder.startswith("/app/output/"):
        folder = folder[len("/app/output"):].lstrip("/")
    try:
        path = (out / folder).resolve()
        if inside(path, out):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    warn(warnings, "check_output_path", folder, "outside delivery root, checking --out only")
    return out


def keyed(rows, field, warnings, at):
    found = {}
    for row in rows:
        identifier = key(row.get(field))
        if not identifier or identifier in found:
            warn(warnings, "duplicate_or_empty_id", at, f"{field}={identifier}")
        found[identifier] = row
    return found


def check_sources(rows, corpus, errors, warnings):
    sources = keyed(rows, "source_id", warnings, "sources")
    passages, works = {}, {}
    for i, row in enumerate(rows):
        sid = key(row.get("source_id"))
        original = corpus[0].get(sid)
        work = key(row.get("work_id"))
        if not work:
            warn(warnings, "missing_work_id", sid, "check work grouping")
        if not original and corpus[0]:
            warn(warnings, "unknown_source", sid, "check source ID against originals")
        if original and original.get("work_id") and key(original["work_id"]) != work:
            warn(warnings, "work_mismatch", sid, original["work_id"])
        scope_fields = SCOPE.split("|")
        scope = norm(first(row, *scope_fields))
        available = norm(first(original or {}, *scope_fields))
        if not scope:
            warn(warnings, "empty_scope", sid, "state actual reading scope")
        if scope in ("全文", "full text", "full_text", "fulltext") and any(
                word in available for word in ("摘要", "关键词", "摘录", "abstract", "keyword", "excerpt")):
            warn(warnings, "verify_read_scope", sid, available)
        doi = norm(row.get("doi") or row.get("url")).removeprefix("https://doi.org/")
        if doi and doi in works and works[doi] != work:
            warn(warnings, "duplicate_work", sid, works[doi])
        if doi:
            works[doi] = work
        excerpts = array(row, "excerpts", f"sources[{i}]", errors, "excerpt_id quote locator")
        keyed(excerpts, "excerpt_id", warnings, sid)
        for ex in excerpts:
            xid = key(ex.get("excerpt_id"))
            passages[(sid, xid)] = ex
            check_quote(corpus, {**ex, "source_id": sid}, f"{sid}/{xid}", warnings)
    return sources, passages


def check_links(terms, rows, sources, passages, corpus, warnings):
    term_map = keyed(terms, "term_id", warnings, "terms+pending")
    evidence = keyed(rows, "evidence_id", warnings, "evidence")
    check_terms(terms, rows, corpus, warnings)
    for ev in rows:
        eid, tid, sid, xid = (key(ev.get(k)) for k in ("evidence_id", "term_id", "source_id", "excerpt_id"))
        if tid not in term_map:
            warn(warnings, "dangling_term", eid, tid)
        elif eid not in [key(v) for v in seq(term_map[tid].get("evidence_ids"))]:
            warn(warnings, "unlinked_evidence", eid, tid)
        if sid not in sources:
            warn(warnings, "dangling_source", eid, sid)
        elif (sid, xid) not in passages:
            warn(warnings, "dangling_excerpt", eid, f"{sid}/{xid}")
        else:
            ex = passages[(sid, xid)]
            q = ev.get("quote")
            if not isinstance(q, str) or not q.strip() or q not in str(ex.get("quote", "")):
                warn(warnings, "quote_mismatch", eid, f"{sid}/{xid}")
            if ev.get("locator") != ex.get("locator"):
                warn(warnings, "locator_mismatch", eid, f"{sid}/{xid}")
        if not key(ev.get("concept_note")) or not key(ev.get("locator")):
            warn(warnings, "thin_evidence", eid, "empty concept note or locator")
        if ev.get("support_type") != "term_usage" and any(
                s in norm(ev.get("locator")) for s in ("关键词", "keywords")):
            warn(warnings, "keyword_only", eid, "verify stronger support")
    return term_map, evidence


def check_history(index, old, final, evidence, changes, warnings):
    previous = keyed(old, "term_id", warnings, "old terms")
    merges, logged, requests = {}, set(), set()
    for i, change in enumerate(changes):
        before, after = change.get("before"), change.get("after")
        prior = key(as_dict(before).get("term_id") or first(change, "old_term_id", "from_term_id", "term_id"))
        target = first(change, "merged_into", "merged_into_term_id", "target_term_id", "to_term_id", "new_term_id")
        target = key(as_dict(target).get("term_id") or target or
                     first(as_dict(after), "merged_into", "term_id") or change.get("term_id"))
        label = f"changes[{i}] {prior or target}"
        action = norm(first(change, "action", "change_type", "type", "operation"))
        adding = action in ("add", "added", "create", "new", "新增") and prior not in previous
        if "before" not in change or (not adding and not before) or not after:
            warn(warnings, "missing_before_after", label, "include both snapshots, use null before an addition")
        if not isinstance(change.get("evidence_ids"), list):
            warn(warnings, "review_change_evidence", label, "check evidence links for this decision")
        if not key(first(change, "reason", "rationale", "status_reason", "reason_for_change")):
            warn(warnings, "missing_change_reason", label, action)
        requests.add(key(change.get("request_id")))
        requests.update(map(key, seq(change.get("request_ids"))))
        if prior:
            logged.add(prior)
        if adding:
            logged.add(target)
        if "merge" in action or "合并" in action or change.get("merged_into"):
            origins = seq(first(change, "merged_from", "merged_from_ids", "old_term_ids", "from_term_ids"))
            for source in [key(s) for s in origins] or [prior]:
                logged.add(source)
                if source in previous and target in final and source != target:
                    merges[source] = target
                else:
                    warn(warnings, "invalid_merge", label, f"{source} -> {target}")
        elif (prior or target) and (prior or target) not in final:
            warn(warnings, "dangling_term", label, prior or target)
        for ref in seq(change.get("evidence_ids")):
            if key(ref) not in evidence:
                warn(warnings, "dangling_evidence", label, ref)
            elif target and key(evidence[key(ref)].get("term_id")) != target:
                warn(warnings, "wrong_term", label, ref)
        for field, snapshot, expected in (("before", before, previous.get(prior)), ("after", after, final.get(target))):
            if expected:
                diff = [k for k, v in as_dict(snapshot).items() if k in expected and v != expected[k]]
                if diff:
                    warn(warnings, "snapshot_mismatch", label, f"{field}: {diff}")
    if index["mode"] in ("maintain", "update", "audit") or old:
        for tid, entry in previous.items():
            if tid not in final and tid not in merges:
                warn(warnings, "lost_term_id", tid, "no surviving row or explicit merge destination")
            elif tid in final and tid in merges:
                warn(warnings, "merge_still_present", tid, merges[tid])
            elif tid in final and tid not in logged and any(
                    entry.get(k) != final[tid].get(k) for k in TERM.split() if k in entry):
                warn(warnings, "unlogged_change", tid, "old row changed")
        for tid in final.keys() - previous.keys() - logged:
            warn(warnings, "unlogged_change", tid, "new row")
        for rid in index["request_ids"]:
            if rid and key(rid) not in requests:
                warn(warnings, "review_request", rid, "check disposition in changes or summary")


def verify(out, case, work):
    errors, warnings = [], []
    index, corpus, old = inventory(case.parent, case.name, (out, work))
    cfg = index["config"]
    for issue in index["warnings"]:
        if issue["code"] in ("ambiguous_case", "unread", "access_failed", "missing", "missing_originals", "missing_library"):
            warnings.append(issue)
    folder = delivery_dir(out, cfg, warnings)
    result = load(out / "result.json", errors)
    if not key(result.get("case_id")):
        warn(errors, "missing_case_id", "result.json", "case_id")
    elif index["case_id"] and result["case_id"] != index["case_id"]:
        warn(warnings, "case_id_mismatch", "result.json", index["case_id"])
    result_fields(cfg.get("output_contract"), result, errors)
    tables = {}
    for name, (field, spec) in TABLES.items():
        data = load(folder / name, errors)
        if name == "terms.json":
            fields(data, "library_version", name, errors)
        tables[name] = array(data, field, name, errors, spec)
    log = load(folder / "run-log.json", errors)
    fields(log, LOG, "run-log.json", errors)
    if first(log, "network_used", "network", "network_usage", "network_access", "used_network") is True:
        warn(warnings, "offline_policy", "run-log.json", cfg.get("network_policy"))
    if index["mode"] and first(log, "mode", "task_mode") != index["mode"]:
        warn(warnings, "mode_mismatch", "run-log.json", index["mode"])
    try:
        if not (folder / "summary.md").read_text(encoding="utf-8-sig").strip():
            warn(errors, "empty_summary", folder, "summary.md")
    except (OSError, UnicodeError) as exc:
        warn(errors, "missing_summary", folder, exc)
    for name, status in (("terms.json", "collected"), ("pending.json", "pending")):
        for i, term in enumerate(tables[name]):
            for field in ("aliases", "evidence_ids"):
                array(term, field, f"{name}[{i}]", errors)
            if term.get("status") != status:
                warn(warnings, "status_mismatch", term.get("term_id"), name)
            if not key(term.get("status_reason")):
                warn(warnings, "empty_reason", term.get("term_id"), status)
    main, pending = tables["terms.json"], tables["pending.json"]
    for k, n in (("collected", len(main)), ("pending", len(pending))):
        for obj, name in ((as_dict(result.get("counts")), k), (result, k + "_count")):
            if name in obj and obj[name] != n:
                warn(warnings, "count_mismatch", "result.json", f"{name} should be {n}")
    target = key(cfg.get("target_term_count"))
    if target.isdecimal() and len(main) > int(target):
        warn(warnings, "over_target", "terms.json", f"{len(main)} > {target}, review scope, do not pad")
    sources, passages = check_sources(tables["sources.json"], corpus, errors, warnings)
    terms, evidence = check_links(main + pending, tables["evidence.json"], sources, passages, corpus, warnings)
    check_history(index, old, terms, evidence, tables["changes.json"], warnings)
    return dict(case_id=index["case_id"], mode=index["mode"], directory=str(folder),
                collected=len(main), pending=len(pending), evidence=len(evidence), sources=len(sources),
                errors=errors, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    out, case, work = args.out.resolve(), args.case.resolve(), args.work.resolve()
    report = verify(out, case, work)
    write_report(work, "delivery_check.json", report, (out, case.parent))
    print(f"{len(report['errors'])} structural errors, {len(report['warnings'])} review flags")
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
