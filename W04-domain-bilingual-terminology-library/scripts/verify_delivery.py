"""Read-only checks of W04 deliverables. Writes only work/delivery_check.json."""
import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from inspect_term_case import (as_dict, check_quote, check_terms, delivery_dir, first,
                               group_works, inside, inventory, key, norm, records, seq, warn, write_report)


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
FILES = (*TABLES, "run-log.json", "summary.md")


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
    """Apply explicit contract constraints only. Never infer required keys from examples."""
    if isinstance(contract, list):
        contract = {"required": contract}
    schema = as_dict(contract)
    kinds = {"object": dict, "array": list, "string": str, "integer": int,
             "number": (int, float), "boolean": bool, "null": type(None)}
    kind = schema.get("type")
    if isinstance(kind, str) and kind in kinds and (
            not isinstance(result, kinds[kind]) or (kind in ("integer", "number") and type(result) is bool)):
        warn(errors, "invalid_structure", at, f"contract requires {kind}")
        return
    if isinstance(result, list) and "items" in schema:
        for i, item in enumerate(result):
            result_fields(schema["items"], item, errors, f"{at}[{i}]")
    result = as_dict(result)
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
    if schema.get("additionalProperties") is False and "patternProperties" not in schema:
        for extra in sorted(result.keys() - as_dict(props).keys()):
            warn(errors, "unexpected_contract_field", at, extra)
    for name, child in as_dict(props).items():
        if as_dict(child).get("required") is True:
            required.append(name)
        if name in result:
            result_fields(child, result[name], errors, f"{at}.{name}")
    for name in dict.fromkeys(n for n in required if isinstance(n, str) and n):
        if name in result:
            continue
        node = result
        for part in name.removeprefix("$.").split("."):
            if part not in as_dict(node):
                warn(errors, "missing_contract_field", at, name)
                break
            node = node[part]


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
    passages = {}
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
        excerpts = array(row, "excerpts", f"sources[{i}]", errors, "excerpt_id quote locator")
        keyed(excerpts, "excerpt_id", warnings, sid)
        for ex in excerpts:
            xid = key(ex.get("excerpt_id"))
            passages[(sid, xid)] = ex
            check_quote(corpus, {**ex, "source_id": sid}, f"{sid}/{xid}", warnings)
    # A second legitimate entry is not a second work. Restore supplied identifiers
    # for counting even if the delivery has split a work across new IDs.
    original_rows = [{**r, **corpus[0].get(key(r.get("source_id")), {})} for r in rows]
    works = group_works(original_rows)
    flagged = set()
    for group in (works, group_works(rows)):
        for work, ids in group.items():
            assigned = {key(sources[s].get("work_id")) for s in ids}
            if len(assigned) > 1 and tuple(ids) not in flagged:
                flagged.add(tuple(ids))
                warn(warnings, "duplicate_work", work, f"check {ids} counted as {sorted(assigned)}")
    return sources, passages, works


def check_links(terms, rows, sources, passages, corpus, warnings):
    term_map = keyed(terms, "term_id", warnings, "terms+pending")
    evidence = keyed(rows, "evidence_id", warnings, "evidence")
    check_terms(terms, rows, corpus, warnings)
    for tid, term in term_map.items():
        ids = list(map(key, seq(term.get("evidence_ids"))))
        if len(ids) != len(set(ids)):
            warn(warnings, "duplicate_link", tid, "repeated evidence ID")
        if term.get("status") == "collected" and ids and all(
                evidence.get(eid, {}).get("support_type") == "term_usage" for eid in ids):
            warn(warnings, "usage_only", tid, "check whether meaning and correspondence have support")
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


def summary_response(summary, rid, prompt):
    """Match a complete ID and a response, not a prefix, bare ID or copied checklist."""
    mark = re.compile(r"(?<![\w-])" + re.escape(rid) + r"(?![\w-])", re.ASCII)
    for line in summary.splitlines():
        hit = mark.search(line)
        if hit:
            body = mark.sub("", line).replace(prompt, "") if prompt else mark.sub("", line)
            body = re.sub(r"^(?:请求|编号|任务|清单|待办|request[s]?)\s*", "", body.strip("- #*|"), flags=re.I)
            if (re.search(r"[\u3400-\u9fff]{2}|[A-Za-z]{3,}|→|->", body)
                    and not body.rstrip().endswith(("?", "？"))):
                return True
    return False


def check_history(index, old, final, evidence, changes, summary, warnings):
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
        reason = key(first(change, "reason", "rationale", "status_reason", "reason_for_change"))
        if not reason:
            warn(warnings, "missing_change_reason", label, action)
        if reason or key(first(change, "outcome", "response", "decision")):
            requests.add(key(change.get("request_id")))
            requests.update(map(key, seq(change.get("request_ids"))))
        if prior:
            logged.add(prior)
        if adding:
            logged.add(target)
        if "merge" in action or "合并" in action or change.get("merged_into"):
            if not first(change, "merged_into", "merged_into_term_id", "target_term_id", "to_term_id"):
                warn(warnings, "missing_merge_target", label, "record merged_into explicitly")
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
        for rid, row in zip(index["request_ids"], index["requests"]):
            prompt = key(first(row, "request", "description", "text", "instruction"))
            if rid and key(rid) not in requests and not summary_response(summary, key(rid), prompt):
                warn(warnings, "review_request", rid, "check disposition in changes or summary")


def check_raw(folder, log, changes, warnings):
    """Compare bytes to the first edition. Never manufacture or refresh a snapshot."""
    missing, changed, invalid = [], [], []
    for name in FILES:
        raw = folder / "raw" / name
        try:
            if raw.is_symlink() or raw.parent.is_symlink():
                raise ValueError("raw requires an independent copy")
            data = raw.read_bytes()
            if name.endswith(".json"):
                payload = json.loads(data.decode("utf-8"), parse_constant=invalid_number)
                if not isinstance(payload, dict) or (
                        name in TABLES and not isinstance(payload.get(TABLES[name][0]), list)):
                    raise ValueError("check raw file structure")
            elif not data.decode("utf-8").strip():
                raise ValueError("empty raw summary")
            final = folder / name
            if final.is_file():
                if raw.samefile(final):
                    raise ValueError("raw and final share a file")
                if data != final.read_bytes():
                    changed.append(name)
        except FileNotFoundError:
            missing.append(name)
        except (ValueError, RecursionError, OSError) as exc:
            invalid.append(name)
            warn(warnings, "invalid_raw", name, exc)
    if missing:
        warn(warnings, "missing_raw", "raw/", ", ".join(missing))
    human = first(log, *LOG.split()[-2].split("|"))
    revisions = first(log, "revisions", "review_edits", "agent_edits", "corrections")
    log_updated = "run-log.json" in changed and (human or revisions)
    change_updated = "changes.json" in changed and any(
        r.get("actor") and first(r, "reason", "rationale") for r in changes)
    if changed and not (log_updated or change_updated):
        warn(warnings, "raw_diff_unlogged", "raw/", f"record revisions for {changed}")
    if any(r.get("actor") == "human" for r in changes) and not human:
        warn(warnings, "human_edit_unlogged", "run-log.json", "check human edits")
    return dict(missing=missing, invalid=invalid, changed=changed)


def check_result(result, cfg, out, folder, docs, tables, works, warnings):
    contract = cfg.get("output_contract")
    sizes = {"collected": len(tables["terms.json"]), "pending": len(tables["pending.json"])}
    counts = as_dict(result.get("counts"))
    for name, n in sizes.items():
        aliases = ("terms", "collected") if name == "collected" else ("pending",)
        reported = [(field, counts[field]) for field in aliases if field in counts]
        reported += [(field, result[field]) for field in (
            ("collected_count", "terms_count", "term_count") if name == "collected"
            else ("pending_count", "pending_term_count")) if field in result]
        if not reported and (not contract or "counts" in result):
            warn(warnings, "missing_result_counts", "result.json", name)
        for field, value in reported:
            if type(value) is not int or value != n:
                warn(warnings, "count_mismatch", "result.json", f"{field} should be {n}")
    for obj in (result, counts, docs["run-log.json"]):
        for field in ("independent_work_count", "unique_work_count", "work_count", "independent_works", "works"):
            if field in obj and isinstance(obj[field], (str, int, float)) and obj[field] != len(works):
                warn(warnings, "duplicate_work", field, f"{obj[field]} reported, check {len(works)} works")
    for field, expected in (("mode", cfg.get("mode")), ("library_version", docs["terms.json"].get("library_version"))):
        if field in result and result[field] != expected:
            warn(warnings, "result_mismatch", field, expected)

    def path_ok(value, expected):
        if not isinstance(value, str) or not value.strip():
            return False
        path = value.replace("\\", "/")
        if path == "/app/output" or path.startswith("/app/output/"):
            path = path[len("/app/output"):].lstrip("/")
        if ".." in path.split("/"):
            return False
        try:
            return (out / path).resolve() == expected or (
                expected.parent == folder and path in (expected.name, "./" + expected.name))
        except (ValueError, OSError, RuntimeError):
            return False

    directories = ("directory", "output_directory", "output_dir", "delivery_dir", "delivery_directory")
    paths = {k: result[k] for k in directories if k in result}
    if isinstance(result.get("delivery"), str):
        paths["delivery"] = result["delivery"]
    for field, value in paths.items():
        if not path_ok(value, folder):
            warn(warnings, "path_mismatch", field, f"expected {folder.relative_to(out).as_posix()}")
    file_map = {Path(f).stem.replace("-", "_"): f for f in FILES}
    file_map.update({f: f for f in FILES})
    checked = set()

    def check_path(field, value):
        label = key(field).removesuffix("_path").removesuffix("_file")
        name = file_map.get(label) or Path(key(value).replace("\\", "/")).name
        if name in FILES:
            checked.add(name)
            if not path_ok(value, folder / name):
                warn(warnings, "path_mismatch", field, f"expected {(folder / name).relative_to(out).as_posix()}")

    for group in ("files", "file_paths", "paths", "artifacts", "output_files"):
        mapping = result.get(group)
        for field, item in as_dict(mapping).items():
            check_path(field, item.get("path") if isinstance(item, dict) else item)
        for item in seq(mapping):
            if isinstance(item, dict):
                check_path(first(item, "name", "filename", "file"), item.get("path"))
            elif isinstance(item, str):
                check_path(group, item)
    for field, item in result.items():
        if field.endswith(("_file", "_path")) or (field in file_map and isinstance(item, str)
                                                    and item.endswith((".json", ".md"))):
            check_path(field, item)
        elif field in file_map and isinstance(item, (dict, list)):
            name = file_map[field]
            expected = docs[name]
            if isinstance(item, list) and name in TABLES:
                expected = expected.get(TABLES[name][0])
            if item != expected:
                warn(warnings, "embedded_mismatch", field, name)
    if (not contract and not paths) or ((not contract or "files" in result) and set(FILES) - checked):
        warn(warnings, "missing_result_path", "result.json", f"directory and files: {sorted(set(FILES) - checked)}")


def check_templates(templates, docs, warnings):
    """Instance templates may contain optional local fields. Flag differences for review."""
    def compare(template, value, path):
        if isinstance(template, dict) and isinstance(value, dict):
            for k, child in template.items():
                if k not in value:
                    warn(warnings, "template_field", path, k)
                else:
                    compare(child, value[k], f"{path}.{k}")
        elif isinstance(template, list) and template and isinstance(value, list):
            for i, row in enumerate(value):
                compare(template[0], row, f"{path}[{i}]")
    for name, template in templates.items():
        if name in docs and isinstance(template, dict):
            if "$schema" in template or ("properties" in template and template.get("type") == "object"):
                result_fields(template, docs[name], warnings, name)
            else:
                compare(template, docs[name], name)


def check_log(log, cfg, warnings):
    if first(log, *LOG.split()[3].split("|")) is True:
        warn(warnings, "offline_policy", "run-log.json", cfg.get("network_policy"))
    if cfg.get("mode") and first(log, "mode", "task_mode") != cfg["mode"]:
        warn(warnings, "mode_mismatch", "run-log.json", cfg["mode"])
    try:
        start, end = [datetime.fromisoformat(key(first(log, *names.split("|"))).replace("Z", "+00:00"))
                      for names in LOG.split()[4:6]]
        if not start.tzinfo or not end.tzinfo or end < start:
            raise ValueError("check timezone and chronology")
        limit = as_dict(cfg.get("run_profile")).get("max_wall_minutes")
        if isinstance(limit, (float, int)) and (end - start).total_seconds() > limit * 60:
            warn(warnings, "review_budget", "run-log.json", f"review limit {limit} min and unfinished work")
    except (ValueError, OverflowError) as exc:
        warn(warnings, "review_times", "run-log.json", exc)


def verify(out, case, work):
    errors, warnings = [], []
    # A self-contained replay may put input.json and result.json side by side.
    excluded = (work,) if out == case.parent else (out, work)
    index, corpus, old = inventory(case.parent, case.name, excluded)
    cfg = index["config"]
    for issue in index["warnings"]:
        if issue["code"] in ("ambiguous_case", "unread", "access_failed", "missing",
                             "missing_originals", "missing_library", "missing_requests", "review_work_identity"):
            warnings.append(issue)
    folder = delivery_dir(out, cfg, warnings)
    result = load(out / "result.json", errors)
    if not key(result.get("case_id")):
        warn(errors, "missing_case_id", "result.json", "case_id")
    elif index["case_id"] and result["case_id"] != index["case_id"]:
        warn(warnings, "case_id_mismatch", "result.json", index["case_id"])
    result_fields(cfg.get("output_contract"), result, errors)
    docs, tables = {"result.json": result}, {}
    for name, (field, spec) in TABLES.items():
        docs[name] = data = load(folder / name, errors)
        if name == "terms.json":
            fields(data, "library_version", name, errors)
        tables[name] = array(data, field, name, errors, spec)
    docs["run-log.json"] = log = load(folder / "run-log.json", errors)
    fields(log, LOG, "run-log.json", errors)
    check_log(log, cfg, warnings)
    summary = ""
    try:
        summary = (folder / "summary.md").read_text(encoding="utf-8-sig")
        if not summary.strip():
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
            if status == "collected":
                for field in ("zh", "en", "subfield", "definition", "usage_boundary"):
                    if not key(term.get(field)):
                        warn(warnings, "thin_term", term.get("term_id"), field)
    main, pending = tables["terms.json"], tables["pending.json"]
    target = key(cfg.get("target_term_count"))
    if target.isdecimal() and len(main) > int(target):
        warn(warnings, "over_target", "terms.json", f"{len(main)} > {target}, review scope, do not pad")
    sources, passages, works = check_sources(tables["sources.json"], corpus, errors, warnings)
    terms, evidence = check_links(main + pending, tables["evidence.json"], sources, passages, corpus, warnings)
    changes = tables["changes.json"]
    check_history(index, old, terms, evidence, changes, summary, warnings)
    raw = check_raw(folder, log, changes, warnings)
    docs["summary.md"] = summary
    check_templates(index["templates"], docs, warnings)
    check_result(result, cfg, out, folder, docs, tables, works, warnings)
    return dict(case_id=index["case_id"], mode=index["mode"], directory=str(folder),
                collected=len(main), pending=len(pending), evidence=len(evidence), sources=len(sources),
                independent_work_count=len(works), work_sources=works, raw=raw,
                errors=errors, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    out, case, work = args.out.resolve(), args.case.resolve(), args.work.resolve()
    protected = (out, case.parent, Path("/app/output").resolve())
    if any(inside(work, p) for p in protected):
        parser.error("--work must be outside the input and delivery directories")
    report = verify(out, case, work)
    write_report(work, "delivery_check.json", report, protected)
    print(f"{len(report['errors'])} structural errors, {len(report['warnings'])} review flags")
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
