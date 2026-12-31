"""Read delivery and original sources. Diagnostics go to a separate work directory."""
import json
from pathlib import Path
import re

from inspect_term_case import (first, groups, inventory, key, norm, obj, paths, quote_check,
                               report, seq, warn)


TERM = "term_id zh en subfield definition usage_boundary aliases evidence_ids status status_reason"
TABLES = {
    "terms": TERM,
    "pending": TERM,
    "sources": "source_id work_id title language url read_scope excerpts",
    "evidence": "evidence_id term_id source_id excerpt_id quote locator support_type concept_note",
    "changes": "change_id request_id action term_id merged_into before after reason evidence_ids",
}
LOG = "model tools mode network_used started_at ended_at human_edits limitations"


def reject(value):
    raise ValueError(value)


def load(path, errors):
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"), parse_constant=reject)
        if isinstance(data, dict):
            return data
        warn(errors, "invalid_structure", path.name, "expected object")
    except FileNotFoundError:
        warn(errors, "missing_file", path.name)
    except (OSError, ValueError, RecursionError) as exc:
        warn(errors, "invalid_json", path.name, exc)
    return {}


def contract(schema, data, errors, warnings, at="result.json"):
    if isinstance(schema, list):
        schema = {"required": schema}
    schema = obj(schema)
    nested = first(schema, "result result.json result_json schema result_schema json_schema result_json_schema")
    if isinstance(nested, (list, dict)):
        contract(nested, data, errors, warnings, at)
    required = first(schema, "required required_fields required_keys required_top_level_keys "
                     "required_top_level_fields required_result_fields required_result_keys")
    for k in seq(required):
        if isinstance(k, str) and k not in obj(data):
            warn(errors, "missing_contract_field", at, k)
    for k, rule in obj(first(schema, "properties fields")).items():
        if k in obj(data):
            contract(rule, data[k], warnings, warnings, at + "." + k)
        elif obj(rule).get("required") is True:
            warn(errors, "missing_contract_field", at, k)
    if "items" in schema:
        for i, row in enumerate(seq(data)):
            contract(schema["items"], row, warnings, warnings, f"{at}[{i}]")


def fields(row, spec, at, issues):
    missing = [k for k in spec.split() if k not in row]
    if missing:
        warn(issues, "missing_field", at, missing)


def by_id(rows, field, warnings):
    found = {}
    for row in rows:
        name = key(row.get(field))
        if not name or name in found:
            warn(warnings, "duplicate_or_empty_id", field, name)
        found[name] = row
    return found


def check_sources(sources, corpus, warnings):
    snippets, originals = {}, {}
    for sid, s in sources.items():
        orig = corpus[0].get(sid, {})
        originals[sid] = orig or s
        scope = norm(orig.get("read_scope"))
        if norm(s.get("read_scope")) in ("全文", "full text", "full_text") and re.fullmatch(
                r"(?:仅|only )?(?:摘要|关键词|摘录|abstract|excerpt|keywords?)(?: only)?", scope):
            warn(warnings, "verify_read_scope", sid, scope)
        if not key(s.get("work_id")):
            warn(warnings, "missing_work_id", sid)
        if not isinstance(s.get("excerpts"), list):
            warn(warnings, "invalid_array", sid, "excerpts")
        for x in seq(s.get("excerpts")):
            x = obj(x)
            pair = sid, key(x.get("excerpt_id"))
            fields(x, "excerpt_id quote locator", pair, warnings)
            if not pair[1] or pair in snippets:
                warn(warnings, "duplicate_or_empty_id", sid, pair[1])
            snippets[pair] = x
            quote_check(corpus, dict(x, source_id=sid), "/".join(pair), warnings)
    works = groups(originals)
    claimed = {}
    for w, ids in works.items():
        labels = {key(sources[s].get("work_id")) for s in ids}
        if len(labels) > 1:
            warn(warnings, "duplicate_work", w, ids)
        for label in labels:
            if label and claimed.setdefault(label, w) != w:
                warn(warnings, "work_mismatch", label, ids)
    return snippets, len(works)


def links(row, target, evidence, label, issues):
    ids = seq(row.get("evidence_ids"))
    if not isinstance(row.get("evidence_ids"), list):
        warn(issues, "invalid_array", label, "evidence_ids")
    for eid in map(key, ids):
        if eid not in evidence:
            warn(issues, "dangling_evidence", label, eid)
        elif target and key(evidence[eid].get("term_id")) != target:
            warn(issues, "wrong_term", label, eid)


def check_links(terms, evidence, sources, snippets, corpus, warnings):
    verified = {}
    for eid, ev in evidence.items():
        tid, sid, xid = (key(ev.get(k)) for k in ("term_id", "source_id", "excerpt_id"))
        if ev.get("support_type") not in ("term_usage", "definition", "bilingual_mapping"):
            warn(warnings, "invalid_support_type", eid, ev.get("support_type"))
        if tid not in terms:
            warn(warnings, "dangling_term", eid, tid)
        elif eid not in map(key, seq(terms[tid].get("evidence_ids"))):
            warn(warnings, "unlinked_evidence", eid, tid)
        if sid not in sources:
            warn(warnings, "dangling_source", eid, sid)
        elif (sid, xid) not in snippets:
            warn(warnings, "dangling_excerpt", eid, (sid, xid))
        else:
            ex = snippets[sid, xid]
            q = ev.get("quote")
            if not isinstance(q, str) or not q.strip() or q not in str(ex.get("quote", "")):
                warn(warnings, "quote_mismatch", eid, (sid, xid))
            if ev.get("locator") != ex.get("locator"):
                warn(warnings, "locator_mismatch", eid, ex.get("locator"))
            if quote_check(corpus, ev, eid, warnings):
                verified[eid] = norm(q)
    for tid, t in terms.items():
        links(t, tid, evidence, tid, warnings)
        if t.get("status") != "collected":
            continue
        ids = seq(t.get("evidence_ids"))
        if not ids:
            warn(warnings, "missing_evidence", tid)
        zh, en = norm(t.get("zh")), norm(t.get("en"))
        text = "\n".join(verified.get(key(k), "") for k in ids)
        if not zh or not en or (not t.get("aliases") and text and
                                re.search(r"[a-z]" + re.escape(en), text) and
                                not re.search(r"(?<![a-z])" + re.escape(en), text)):
            warn(warnings, "missing_bilingual", tid, "check word boundaries")


def history(index, old, terms, evidence, changes, warnings):
    previous = by_id(old, "term_id", warnings)
    merged, logged, answered = set(), set(), set()
    for i, row in enumerate(changes):
        tid = key(row.get("term_id"))
        target = key(row.get("merged_into"))
        at = f"changes[{i}] {tid}"
        if (tid in previous and row.get("before") is None or
                (target or tid) in terms and row.get("after") is None):
            warn(warnings, "missing_before_after", at)
        if not key(row.get("reason")):
            warn(warnings, "missing_change_reason", at)
        else:
            answered.add(key(row.get("request_id")))
            answered.update(map(key, seq(row.get("request_ids"))))
        logged.add(tid)
        if target or norm(row.get("action")) in ("merge", "合并"):
            if tid in previous and tid not in terms and target in terms:
                merged.add(tid)
            else:
                warn(warnings, "invalid_merge", at, target)
        elif tid and tid not in terms:
            warn(warnings, "dangling_term", at, tid)
        target = target or tid
        links(row, target, evidence, at, warnings)
        for side, expected in (("before", previous.get(tid)), ("after", terms.get(target))):
            if expected and any(k in expected and expected[k] != v for k, v in obj(row.get(side)).items()):
                warn(warnings, "snapshot_mismatch", at, side)
    for tid in previous:
        if tid not in terms and tid not in merged:
            warn(warnings, "lost_term_id", tid)
    if index["mode"] in ("maintain", "audit", "update"):
        for tid in sorted(terms.keys() - logged):
            warn(warnings, "unlogged_change", tid)
    for rid in map(key, index["request_ids"]):
        if rid and rid not in answered:
            warn(warnings, "review_request", rid)


def sync(result, directory, counts, default, warnings):
    data = obj(result.get("counts"))
    if default and not all(k in data or k + "_count" in result for k in ("collected", "pending")):
        warn(warnings, "missing_result_counts", "result.json")
    for k, n in counts.items():
        refs = [(data, k), (data, k + "_count"), (result, k + "_count")]
        if k == "works":
            refs += [(result, "independent_work_count"), (result, "work_count")]
        for row, field in refs:
            if field in row and row[field] != n:
                extra = isinstance(row[field], int) and row[field] > n
                code = "duplicate_work" if k == "works" and extra else "count_mismatch"
                warn(warnings, code, "result.json", f"{field} expected {n}")
                break
    files = obj(result.get("files"))
    folder = first(result, "directory output_directory output_dir delivery")
    if default and not folder and not files:
        warn(warnings, "missing_result_path", "result.json")
    for name, value in [("", folder), *files.items()]:
        if isinstance(value, str) and (not name or name.endswith((".json", ".md"))):
            path = Path(value.replace("\\", "/"))
            expected = Path(directory) / name
            if Path("/app/output") / path != expected and not (name and folder and path == Path(name)):
                warn(warnings, "path_mismatch", name or "directory", expected.as_posix())


def verify(out, case, work):
    errors, warnings = [], []
    index, corpus, old = inventory(case.parent, case.name, (out, work), False)
    cfg, directory = index["config"], index["output_dir"]
    folder = out / Path(directory).relative_to("/app/output")
    result = load(out / "result.json", errors)
    if not key(result.get("case_id")) or index["case_id"] and result["case_id"] != index["case_id"]:
        warn(errors, "case_id_mismatch", "result.json", index["case_id"])
    schema = cfg.get("output_contract")
    contract(schema, result, errors, warnings)
    tables = {}
    for name, spec in TABLES.items():
        doc = load(folder / (name + ".json"), errors)
        field = "terms" if name == "pending" else name
        if name == "terms" and not key(doc.get("library_version")):
            warn(errors, "missing_field", name, "library_version")
        if not isinstance(doc.get(field), list):
            warn(errors, "missing_array", name, field)
        tables[name] = [obj(row) for row in seq(doc.get(field))]
        embedded = result.get(name)
        if isinstance(embedded, dict):
            embedded = embedded.get(field)
        if isinstance(embedded, list) and embedded != doc.get(field) and all(isinstance(r, dict) for r in embedded):
            warn(warnings, "embedded_mismatch", name)
        for i, row in enumerate(tables[name]):
            at = f"{name}[{i}]"
            fields(row, spec, at, warnings)
            if field == "terms":
                if row.get("status") != ("pending" if name == "pending" else "collected"):
                    warn(warnings, "status_mismatch", at)
                if not key(row.get("status_reason")):
                    warn(warnings, "empty_reason", at)
                if not isinstance(row.get("aliases"), list):
                    warn(warnings, "invalid_array", at, "aliases")
    log = load(folder / "run-log.json", errors)
    fields(log, LOG, "run-log.json", errors)
    if log.get("network_used") is True:
        warn(warnings, "offline_policy", "run-log.json")
    if index["mode"] and log.get("mode") != index["mode"]:
        warn(warnings, "mode_mismatch", "run-log.json")
    try:
        if not (folder / "summary.md").read_text(encoding="utf-8-sig").strip():
            warn(warnings, "empty_summary", "summary.md")
    except (OSError, UnicodeError) as e:
        warn(errors, "missing_summary", "summary.md", e)
    names = [n + ".json" for n in TABLES] + ["run-log.json", "summary.md"]
    missing = [n for n in names if not (folder / "raw" / n).is_file()]
    if missing:
        warn(warnings, "missing_raw", "raw", missing)
    main, pending = tables["terms"], tables["pending"]
    terms = by_id(main + pending, "term_id", warnings)
    evidence = by_id(tables["evidence"], "evidence_id", warnings)
    sources = by_id(tables["sources"], "source_id", warnings)
    snippets, works = check_sources(sources, corpus, warnings)
    check_links(terms, evidence, sources, snippets, corpus, warnings)
    history(index, old, terms, evidence, tables["changes"], warnings)
    counts = dict(collected=len(main), pending=len(pending), works=works)
    sync(result, directory, counts, not schema, warnings)
    goal = cfg.get("target_term_count")
    if isinstance(goal, int) and len(main) > goal:
        warn(warnings, "over_target", "terms.json", goal)
    return dict(case_id=index["case_id"], mode=index["mode"], directory=directory,
                **counts, evidence=len(evidence), sources=len(sources), errors=errors, warnings=warnings)


if __name__ == "__main__":
    out, case, work = paths("out", "case", "work")
    data = verify(out, case, work)
    report(work, "delivery_check.json", data, out, case.parent)
    print(f"{len(data['errors'])} errors, {len(data['warnings'])} warnings")
    raise SystemExit(int(bool(data["errors"])))
