"""Read the case, output and inventory. Only write a diagnostic into the work area."""
import argparse
from collections import defaultdict
import csv
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import sys
import unicodedata

from apply_library_plan import (LOG, TABLE, OK, RESERVED, atomic, check_link, digest, disjoint,
                                existing_index, file_info, read_journal, safe_path)


TYPES = {"array": list, "list": list, "object": dict, "dict": dict, "map": dict,
         "string": str, "str": str, "boolean": bool, "bool": bool, "integer": int,
         "int": int, "number": (int, float), "float": (int, float), "null": type(None)}
REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields",
            "required_result_fields", "required_json_fields", "required_result_keys",
            "required_top_level_keys", "result_json_fields", "result_json_required_fields")
WRAPPERS = ("result.json", "/app/output/result.json", "result_json", "result_schema",
            "result_json_schema", "json_schema", "schema")
PLACEHOLDER = re.compile(r"(?:\.{3}|…|TODO|TBD|FIXME|placeholder|待填(?:写|充)?|待补充|占位符?|"
                         r"<(?:fill[^>]*|placeholder|todo|待填)>|\{\{[^}]+\}\})", re.I)


def bad_constant(token):
    raise ValueError(f"invalid JSON number {token}")


def read_json(path):
    check_link(path)
    file_info(path)
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=bad_constant)


def direct_map(spec):
    """Recognize a plain field map even when a field is named 'type' or 'items'."""
    if not isinstance(spec, dict) or any(isinstance(spec.get(k), (list, dict))
            for k in REQUIRED + WRAPPERS + ("fields", "properties", "optional_fields",
                                            "types", "oneOf", "anyOf", "allOf")):
        return False
    entries = {k: v for k, v in spec.items() if k not in ("required_files", "required_artifacts")}
    if "case_id" in entries:
        return True
    return "type" not in entries and bool(entries) and all(
        (isinstance(v, dict) and ("type" in v or "required" in v)) or
        (isinstance(v, str) and v.lower() in TYPES) for v in entries.values())


def type_names(spec):
    if direct_map(spec):
        return []
    if isinstance(spec, list):
        return []  # a list of contract keys, not a type union
    value = spec.get("type") if isinstance(spec, dict) else spec
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return [s.casefold() for s in value]
    if isinstance(value, str):
        name = re.sub(r"^(list|array)\[.+\]$", r"\1", value.strip().casefold())
        return [x.strip() for x in name.split("|")]
    return []


def fields(spec):
    """Resolve explicit field lists, JSON Schema and plain field-to-type dictionaries."""
    required, props = set(), {}

    def add(items, default):
        if isinstance(items, dict):
            pairs = items.items()
        elif isinstance(items, list):
            pairs = [(x, {}) if isinstance(x, str) else
                     (x.get("name", x.get("field", x.get("key"))), x)
                     for x in items if isinstance(x, (dict, str))]
        else:
            return
        for key, rule in pairs:
            if not isinstance(key, str) or not key:
                continue
            if isinstance(rule, dict) and (rule.get("optional") or rule.get("required") is False):
                mandatory = False
            else:
                mandatory = default or (isinstance(rule, dict) and rule.get("required") is True)
            if mandatory:
                required.add(key)
            if rule or key not in props:
                props[key] = rule

    if isinstance(spec, list):
        add(spec, True)
    elif direct_map(spec):
        add({k: v for k, v in spec.items() if k not in ("required_files", "required_artifacts")}, True)
    elif isinstance(spec, dict):
        for key in REQUIRED:
            add(spec.get(key), True)
        add(spec.get("fields"), not any(isinstance(spec.get(k), (list, dict)) for k in REQUIRED))
        add(spec.get("types"), False)
        add(spec.get("properties"), False)
        add(spec.get("optional_fields"), False)
        for key in WRAPPERS:
            if isinstance(spec.get(key), (dict, list)):
                need, definitions = fields(spec[key])
                required.update(need)
                props.update(definitions)
        for name in required:
            if name in spec and not props.get(name):
                props[name] = spec[name]
    return required, props


def validate(value, spec, path, errors, mandatory=True):
    names = type_names(spec)
    if names and all(n in TYPES for n in names):
        if not any(isinstance(value, TYPES[n]) and (not isinstance(value, bool)
                   or TYPES[n] is bool) for n in names):
            errors.append(f"{path}: expected {'|'.join(names)}, found {type(value).__name__}")
            return
    if mandatory and isinstance(value, str) and (
            not value.strip() or PLACEHOLDER.fullmatch(value.strip())):
        errors.append(f"{path}: placeholder")
    if mandatory and isinstance(value, list) and any(isinstance(item, str) and
            PLACEHOLDER.fullmatch(item.strip()) for item in value):
        errors.append(f"{path}: placeholder list")
    if isinstance(value, dict):
        required, props = fields(spec)
        for name in sorted(required - value.keys()):
            errors.append(f"{path}.{name}: missing required field")
        for key, child in props.items():
            if key in value:
                validate(value[key], child, f"{path}.{key}", errors, key in required)
    elif isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for i, item in enumerate(value):
            validate(item, spec["items"], f"{path}[{i}]", errors)


def optional(path, warnings):
    try:
        obj = read_json(path)
        if isinstance(obj, dict):
            return obj
        warnings.append(f"{path.name}: expected object")
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"{path.name}: {exc}")
    return {}


def check_required_files(spec, out, warnings):
    if not isinstance(spec, dict):
        return
    for wrapper in WRAPPERS:
        check_required_files(spec.get(wrapper), out, warnings)
    for key in ("required_files", "required_artifacts"):
        entries = spec.get(key, [])
        if not isinstance(entries, (list, dict)):
            continue
        for item in entries:
            name = item.get("path", item.get("filename")) if isinstance(item, dict) else item
            if not isinstance(name, str):
                continue
            rel = name.removeprefix("/app/output/").removeprefix("./")
            try:
                path = safe_path(out, rel)
                file_info(path)
                if isinstance(item, dict) and item.get("sha256") and (
                        digest(path) != str(item["sha256"]).lower()):
                    warnings.append(f"{key}: {name} SHA-256 mismatch")
            except (ValueError, OSError) as exc:
                warnings.append(f"{key}: check {name} ({exc})")


def verify_contract(case, out, errors, warnings):
    spec = case.get("output_contract")
    check_required_files(spec, out, warnings)
    try:
        result = read_json(out / "result.json")
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"result.json: {exc}")
        return {}
    if not isinstance(result, dict):
        errors.append("result.json: expected JSON object with case_id")
        return {}
    ident = result.get("case_id")
    if ident is None or isinstance(ident, (dict, list, bool)):
        errors.append("case_id: missing or invalid type")
    else:
        validate(ident, {}, "case_id", errors)
        if ident != case.get("case_id"):
            warnings.append("case_id differs from case.json")
    validate(result, spec, "$", errors)
    if not any(fields(spec)):
        warnings.append("no explicit fields recognized, review output_contract manually")
    for key in ("status", "uncertainties"):
        if key not in result:
            warnings.append(f"review missing {key}")
    return result


def manifest(out, journal, warnings):
    history = journal.get("index_history") or []
    if history:
        last = history[-1] if isinstance(history, list) else None
        if not isinstance(last, dict) or last.get("status") != "verified":
            warnings.append("index rebuild not verified: review index_history and rollback")
        elif last.get("manifest_sha256") != journal.get("manifest_sha256"):
            warnings.append("index_history and journal disagree about manifest SHA-256")
    try:
        path = safe_path(out, TABLE)
        actual = digest(path)
        if journal.get("manifest_sha256") != actual:
            warnings.append("manifest.csv SHA-256 differs from journal")
        elif journal:
            try:
                audited = read_journal(safe_path(out, LOG))
                if existing_index(path, audited).get("restore_through_seq") != len(audited["operations"]):
                    warnings.append("manifest.csv does not cover the latest operations")
            except (OSError, ValueError, csv.Error, TypeError, RecursionError) as exc:
                warnings.append(f"manifest and log disagree: {exc}")
        csv.field_size_limit(2**31 - 1)
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f, strict=True))
    except (OSError, ValueError, csv.Error) as exc:
        warnings.append(f"{TABLE}: {exc}")
        return []


def walk(value, key="", loc="$"):
    """Keep nested work-order field names and JSON locations for actionable warnings."""
    yield key, loc, value
    if isinstance(value, list):
        for i, item in enumerate(value):
            yield from walk(item, key, f"{loc}[{i}]")
    elif isinstance(value, dict):
        for name, item in value.items():
            yield from walk(item, name.casefold(), f"{loc}.{name}")


UNSUPPORTED = re.compile(
    r"原始?\s*PDF|出版(?:社|商|方)?(?:正式|官方)?(?:修订|版本|定稿|版)|私(?:人|有)?\s*Zotero|"
    r"original[_ -]+PDF|publisher(?:'s)?[_ -]+(?:revision|version|revised)|private[_ -]+Zotero|"
    r"Zotero[_ -]+private|Zotero\s*(?:私人|私有)库|"
    r"(?:文件名|时间戳|mtime|filename).{0,25}(?:推断|判定|认定|确定|prove|infer).{0,20}"
    r"(?:最新版|版本|替代|version|revision|supersed)", re.I)
LIMIT = re.compile(
    r"未|无(?:法|(?:充分|直接|可靠)?证据|原|权|从)|不足|并非|不是|没有|不(?:代表|能|含|等于|确定|推断|涉及|可)|"
    r"待核|不详|未知|缺少|缺失|仅为|不可用|不明|\b(?:not|no|never|cannot|without|missing|"
    r"unknown|unavailable|unverified|uncertain|false|null|none)\b", re.I)


def review_claims(value, loc, warnings):
    # Flag assertions for human review. A keyword alone cannot settle provenance.
    for key, where, item in walk(value, loc=loc):
        if key in {"question", "query", "term", "prompt", "instructions"}:
            continue
        if item and not isinstance(item, (dict, list)) and UNSUPPORTED.search(key.replace("_", " ")):
            if not LIMIT.search(str(item)):
                warnings.append(f"{where}: verify original PDF / Zotero / publisher claim against evidence")
        if isinstance(item, str):
            for phrase in re.split(r"[。；;\n!！]|(?<=[?？])|(?<=\.)\s+", item):
                if (not phrase.endswith(("?", "？")) and UNSUPPORTED.search(phrase)
                        and not LIMIT.search(phrase)):
                    warnings.append(f"{where}: check unsupported claim: {phrase[:130]}")
        if not isinstance(item, dict):
            continue
        prior = item.get("supersedes") or item.get("replaces") or item.get("替代")
        kind = str(item.get("version_kind") or item.get("relation") or "")
        if not (prior or re.search(r"supersed|replace|revision|替代|修订|现行", kind, re.I)):
            continue
        src = item.get("source") or item.get("doc_id") or where
        evidence = item.get("evidence") or item.get("version_evidence") or item.get("依据")
        refs = evidence if isinstance(evidence, list) else [evidence]
        if not any(ref and not re.fullmatch(
                r"\s*(?:file[_ ]?name|mtime|文件名|时间戳|unknown|无)(?: only)?\s*", str(ref), re.I)
                for ref in refs):
            warnings.append(f"{src}: unsupported version relation, cite explicit evidence")
        if prior and not (item.get("differences") or item.get("difference") or item.get("差异")):
            warnings.append(f"{src}: document observed differences or limits of administrative designation")


TARGET_KEYS = ("target", "target_path", "target_file", "destination", "destination_path", "dest", "dst",
               "output_path", "output_file", "restored_path", "recovered_path", "archive_path",
               "dest_path", "restored_file", "recovered_file", "restored_to", "recovered_to",
               "archived_path", "artifact_path", "index_path", "目标路径", "恢复路径", "落库路径")
FILE_GROUP = re.compile(
    r"^(?:(?:restored|recovered|archived|copied|written|created|delivered|output|indexed)"
    r"(?:_files?|_paths?)?|artifacts?|deliverables?|outputs|recoveries|restorations|"
    r"已恢复文件|恢复文件|落库文件|交付物)$")
NOT_DONE = re.compile(
    r"fail|skip|conflict|missing|pending|unresolved|plan|would_|blocked|denied|unavailable|"
    r"not[_ -]|unrecover|跳过|失败|冲突|未恢复|缺失|待处理|无权", re.I)


def claimed_files(result):
    """Find file claims even with no helper journal, without treating input paths as outputs."""
    for key, loc, row in walk(result):
        if isinstance(row, str) and key not in TARGET_KEYS and FILE_GROUP.fullmatch(key):
            if "/" in row or Path(row).suffix:
                yield loc, {}, row
            continue
        if not isinstance(row, dict):
            continue
        state = str(row.get("status", "")) + " " + str(row.get("action", ""))
        if NOT_DONE.search(state) or row.get("success") is False or row.get("restored") is False:
            continue
        names = [row[k] for k in TARGET_KEYS if isinstance(row.get(k), str) and row[k]]
        if not names:
            path = row.get("path") or row.get("file_path") or row.get("filename")
            if isinstance(path, str) and (FILE_GROUP.fullmatch(key) or path.startswith("/app/output/")
                    or re.search(r"copied|reused|recover|restor|archived|written|已恢复|已落库", state, re.I)):
                names.append(path)
        for name in dict.fromkeys(names):
            yield loc, row, name


def relative(path, root, mount):
    for prefix in (mount, root.as_posix() + "/", str(root) + "/"):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path.removeprefix("./")


def check_versions(current, warnings):
    ids, links = {}, []
    for (src, dst), row in current.items():
        if str(row.get("status")) not in OK:
            continue
        review_claims(row, src, warnings)
        key = str(row.get("doc_id") or src)
        for label in (key, src, dst):
            ids.setdefault(label, key)
        prior = row.get("supersedes")
        if prior:
            links.extend((key, str(old)) for old in (prior if isinstance(prior, list) else [prior]))
    graph = TopologicalSorter()
    for new, old in links:
        if old not in ids:
            warnings.append(f"{new} supersedes {old}: unresolved predecessor")
        else:
            graph.add(new, ids[old])
    try:
        graph.prepare()
    except CycleError as exc:
        warnings.append(f"version cycle: {exc.args[1]}")


def check_groups(inventory, result, current, warnings):
    """An explanation of one group must not silence a different group's warning."""
    by_source = defaultdict(list)
    for (src, _), row in current.items():
        by_source[src].append(row)

    def explained(group, pattern):
        paths = group["paths"]
        for key, _, item in walk(result):
            if not isinstance(item, (str, dict)) or item is result:
                continue
            if isinstance(item, dict) and not (pattern.search(key) or any(
                    pattern.search(k) for k in item) or item.get("reason")):
                continue
            body = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            if pattern.search(key + " " + body) and (all(p in body for p in paths) or
                    (group.get("sha256") and group["sha256"] in body and
                     (isinstance(item, str) or pattern.search(key)))):
                return True
        return False

    for group in inventory.get("duplicate_groups", []):
        paths = group["paths"]
        primaries = {op["target"] for src in paths for op in by_source[src]
                     if op.get("action") != "duplicate" and op.get("status") in OK}
        linked = {src for src in paths for op in by_source[src] if op.get("status") in OK and
                  op.get("action") == "duplicate" and op.get("target") in primaries}
        if any(not by_source[p] for p in paths) or (len(linked) < len(paths) - 1 and
                not explained(group, re.compile(r"duplicat|dedup|重复|副本|同哈希|去重", re.I))):
            warnings.append(f"review identical copies: {paths}")
    collision = re.compile(r"collision|conflict|same.?name|同名|重名|冲突|分路径", re.I)
    for group in inventory.get("name_collisions", []):
        paths = group["paths"]
        rows = [r for p in paths for r in by_source[p]]
        explicit = any(collision.search(str(r.get("reason"))) or r.get("status") == "conflict"
                       for r in rows)
        if any(not by_source[p] for p in paths) or not (explicit or explained(group, collision)):
            warnings.append(f"unaccounted name collision: {paths}")
    for group in inventory.get("unresolved_names", []):
        if not explained(group, collision):
            warnings.append(f"same name, unknown SHA-256: {group['paths']}")


def inspect_artifacts(root, out, work, result, warnings):
    inventory = optional(work / "library_inventory.json", warnings)
    journal = optional(out / LOG, warnings)
    rows = manifest(out, journal, warnings)
    known = {r["path"]: r for r in inventory.get("files", []) if isinstance(r, dict) and "path" in r}
    files_seen, hashes, verified = set(), {}, set()
    destinations = defaultdict(set)

    def track(dst, src, sha):
        if dst and sha:
            name = unicodedata.normalize("NFC", dst).casefold()
            destinations[name].add((src, dst, str(sha).lower()))

    def actual(base, rel):
        key = (base, rel)
        if key not in hashes:
            try:
                hashes[key] = digest(safe_path(base, rel))
            except (OSError, ValueError) as exc:
                warnings.append(f"{rel}: cannot verify SHA-256 ({exc})")
                hashes[key] = None
        return hashes[key]

    def pair(row):
        return str(row.get("source", "")), str(row.get("target", ""))

    by_pair = {pair(row): row for row in rows}
    if len(rows) != len(by_pair):
        warnings.append("repeated source/target pairs in manifest.csv")
    current = {}
    ops = journal.get("operations", [])
    if not isinstance(ops, list):
        warnings.append("malformed operation history")
        ops = []
    for op in ops:
        if not isinstance(op, dict) or not isinstance(op.get("status"), str):
            warnings.append("malformed operation record")
            continue
        current[pair(op)] = op
        if op.get("status") == "pending":
            warnings.append(f"interrupted operation: {pair(op)}")
        if op["status"] in OK | {"conflict"}:
            track(pair(op)[1], pair(op)[0], op.get("sha256"))
    for key, op in current.items():
        if key not in by_pair:
            warnings.append(f"{key}: absent from manifest.csv")
        elif any(op.get(k, "") != by_pair[key].get(k, "") for k in (
                "status", "action", "sha256", "target_sha256")):
            warnings.append(f"{key}: manifest and log disagree, check hashes/status")
    for key in by_pair.keys() - current.keys():
        warnings.append(f"{key}: missing operation log entry")
    current.update({key: row for key, row in by_pair.items() if key not in current})
    check_versions(current, warnings)
    review_claims(result, "$", warnings)
    result_text = json.dumps(result, ensure_ascii=False)
    noted = set()
    for (src, dst), op in current.items():
        if src:
            files_seen.add(src)
        state = op.get("status")
        if op.get("reason") and op.get("reason") != "excluded by plan" and op.get("recovery"):
            noted.add(src)
        if state not in OK:
            if src not in noted or (
                    state in ("failed", "conflict", "pending") and src not in result_text):
                warnings.append(f"{src} -> {dst}: explain {state} and recovery")
            if state == "conflict":
                warnings.append(f"{src} -> {dst}: overwrite risk, preserve both and review resolution")
            continue
        if not src or not dst or dst.split("/")[0].casefold() in RESERVED:
            warnings.append(f"{src} -> {dst}: missing mapping")
            continue
        track(dst, src, op.get("sha256"))
        source, dest = actual(root, src), actual(out, dst)
        expected = known.get(src, {}).get("sha256")
        if not source or source != dest or source != op.get("sha256") or (
                dest != op.get("target_sha256")) or (expected and source != expected):
            warnings.append(f"{src} -> {dst}: SHA-256 mismatch or missing evidence")
        elif safe_path(root, src).samefile(safe_path(out, dst)):
            warnings.append(f"{src} -> {dst}: source and target are the same file")
        else:
            verified.add(dst)
        undo = op.get("undo")
        if state == "copied" and (not isinstance(undo, dict) or undo.get("if_sha256") != dest
                                  or undo.get("remove_if_unreferenced") != dst):
            warnings.append(f"{dst}: missing rollback record")
        if op.get("action") == "recover" and not (op.get("evidence") or op.get("reason")):
            warnings.append(f"{src} -> {dst}: explain recovery authority and backup provenance")
        meta, refs = op.get("metadata"), op.get("provenance")
        if isinstance(meta, dict):
            for key, val in meta.items():
                if val is not None and (not isinstance(refs, dict) or not refs.get(key)):
                    warnings.append(f"{src}: missing provenance for {key}")
    checked_claims = set()
    for loc, row, path in claimed_files(result):
        dst = relative(path, out, "/app/output/")
        src = row.get("source") or row.get("source_path") or row.get("backup_path") or ""
        src = relative(src, root, "/input/") if isinstance(src, str) else ""
        dest = actual(out, dst)
        declared = [str(row[k]).lower() for k in ("target_sha256", "output_sha256", "sha256",
                    "restored_sha256", "recovered_sha256", "destination_sha256", "sha_256", "SHA-256")
                    if row.get(k)]
        if not dest or any(h != dest for h in declared):
            warnings.append(f"{loc}: claimed file {dst} missing or SHA-256 mismatch")
        elif not declared and dst not in verified and dst not in RESERVED:
            warnings.append(f"{loc}: claimed file {dst} lacks SHA-256 evidence")
        else:
            checked_claims.add(dst)
        if src and not re.search(r"index|report|generate|transform|convert", str(row.get("action")), re.I):
            original = actual(root, src)
            if not original or original != dest or (row.get("source_sha256") and
                    str(row["source_sha256"]).lower() != original):
                warnings.append(f"{loc}: claimed copy {src} -> {dst} source SHA-256 mismatch")
            track(dst, src, original)
        for sha in declared:
            track(dst, src, sha)
    for dst, entries in destinations.items():
        if len({sha for _, _, sha in entries}) > 1 and len({(s, d) for s, d, _ in entries}) > 1:
            warnings.append(f"{dst}: overwrite risk, different SHA-256 values for one destination")
    for path, entry in known.items():
        if path in ("case.json", "task.md"):
            continue
        if path not in files_seen:
            warnings.append(f"{path}: missing from archive/accounting")
        if entry.get("issues") and path not in noted:
            warnings.append(f"{path}: review {entry['issues']} and recovery")
    for entry in inventory.get("directories", []):
        if entry.get("issues") and entry["path"] not in result_text:
            warnings.append(f"{entry['path']}: review directory {entry['issues']}")
    check_groups(inventory, result, current, warnings)
    try:
        report = safe_path(out, "library_report.md")
        if not file_info(report).st_size:
            warnings.append("empty library_report.md")
        else:
            review_claims(report.read_text(encoding="utf-8-sig"), "library_report.md", warnings)
    except (OSError, ValueError) as exc:
        warnings.append(f"library_report.md: {exc}")
    return {"inventory_files": len(known), "manifest_rows": len(rows),
            "verified_targets": len(verified), "checked_claims": len(checked_claims)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("case", "out", "work"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    errors, warnings = [], []
    try:
        for path in (args.case, args.out, args.work):
            check_link(path)
        root, out, work = args.case.parent.resolve(), args.out.resolve(), args.work.resolve()
        disjoint(out, work)
        disjoint(root, work)
        work.mkdir(parents=True, exist_ok=True)
        case = optional(args.case, warnings)
        result = verify_contract(case, out, errors, warnings)
        counts = {}
        try:
            counts = inspect_artifacts(root, out, work, result, warnings)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
            warnings.append(f"incomplete evidence check: {exc}")
        report = {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings)), **counts}
        data = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8", "backslashreplace")
        atomic(work / "delivery_check.json", data + b"\n")
        print(data.decode("utf-8"))
        return int(bool(errors))
    except (OSError, ValueError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
