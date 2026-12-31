"""Read the case, output and inventory. Only write a diagnostic into the work area."""
import argparse
import csv
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import sys

from apply_library_plan import (LOG, TABLE, OK, atomic, check_link, digest, disjoint,
                                file_info, safe_path)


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


def type_names(spec):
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
        markers = REQUIRED + WRAPPERS + ("fields", "optional_fields", "properties", "type",
                                         "$ref", "oneOf", "anyOf", "allOf")
        if not set(spec).intersection(markers):
            # A direct field map can include an ordinary field named "items".
            direct = {k: v for k, v in spec.items() if k not in ("required_files", "required_artifacts")}
            if "case_id" in direct or all(
                    (isinstance(v, dict) and ("type" in v or "required" in v)) or
                    (isinstance(v, str) and v.lower() in TYPES) for v in direct.values()):
                add(direct, True)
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
    if mandatory and isinstance(value, list) and len(value) == 1 and isinstance(
            value[0], str) and PLACEHOLDER.fullmatch(value[0].strip()):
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
                file_info(safe_path(out, rel))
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
    try:
        path = safe_path(out, TABLE)
        actual = digest(path)
        if journal.get("manifest_sha256", actual) != actual:
            warnings.append("manifest.csv SHA-256 differs from journal")
        csv.field_size_limit(2**31 - 1)
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f, strict=True))
    except (OSError, ValueError, csv.Error) as exc:
        warnings.append(f"{TABLE}: {exc}")
        return []


def check_versions(current, warnings):
    ids, links = {}, []
    for (src, dst), row in current.items():
        if row.get("status") not in OK:
            continue
        key = str(row.get("doc_id") or src)
        for label in (key, src, dst):
            ids.setdefault(label, key)
        prior = row.get("supersedes")
        if prior:
            if not (row.get("differences") and row.get("evidence")):
                warnings.append(f"{src}: check version difference and evidence")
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


def inspect_artifacts(root, out, work, result, warnings):
    inventory = optional(work / "library_inventory.json", warnings)
    journal = optional(out / LOG, warnings)
    rows = manifest(out, journal, warnings)
    known = {r["path"]: r for r in inventory.get("files", [])}
    files_seen, hashes, verified = set(), {}, set()

    def actual(base, rel):
        key = (base, rel)
        if key not in hashes:
            try:
                hashes[key] = digest(safe_path(base, rel, archive=base == out))
            except (OSError, ValueError) as exc:
                warnings.append(f"{rel}: cannot verify SHA-256 ({exc})")
                hashes[key] = None
        return hashes[key]

    def pair(row):
        return str(row.get("source", "")), str(row.get("target", ""))

    by_pair = {pair(row): row for row in rows}
    current = {}
    for op in journal.get("operations", []):
        current[pair(op)] = op
        if op.get("status") == "pending":
            warnings.append(f"interrupted operation: {pair(op)}")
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
    result_text = json.dumps(result, ensure_ascii=False)
    noted = set()
    for (src, dst), op in current.items():
        if src:
            files_seen.add(src)
        state = op.get("status")
        if op.get("reason") and op.get("reason") != "excluded by plan" and op.get("recovery"):
            noted.add(src)
        if state not in OK:
            if not (op.get("reason") and op.get("recovery")) or (
                    state in ("failed", "conflict", "pending") and src not in result_text):
                warnings.append(f"{src} -> {dst}: explain {state} and recovery")
            continue
        if not src or not dst:
            warnings.append(f"{src} -> {dst}: missing mapping")
            continue
        source, dest = actual(root, src), actual(out, dst)
        expected = known.get(src, {}).get("sha256")
        if not source or source != dest or source != op.get("sha256") or (
                dest != op.get("target_sha256")) or (expected and source != expected):
            warnings.append(f"{src} -> {dst}: SHA-256 mismatch or missing evidence")
        else:
            verified.add(dst)
        if state == "copied" and not op.get("undo"):
            warnings.append(f"{dst}: missing rollback record")
        meta, refs = op.get("metadata"), op.get("provenance")
        if isinstance(meta, dict):
            for key, val in meta.items():
                if val is not None and (not isinstance(refs, dict) or not refs.get(key)):
                    warnings.append(f"{src}: missing provenance for {key}")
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
    for group in inventory.get("duplicate_groups", []):
        paths = group["paths"]
        dispositions = {src: op for (src, _), op in current.items() if src in paths}
        explicit = any(op.get("action") == "duplicate" and op.get("status") in OK
                       for op in dispositions.values())
        described = group["sha256"] in result_text and re.search(
            r"duplicat|dedup|重复|副本|同哈希|去重", result_text, re.I)
        if set(paths) - files_seen or not (explicit or described):
            warnings.append(f"review identical copies: {paths}")
    for group in inventory.get("name_collisions", []):
        if not set(group["paths"]) <= files_seen:
            warnings.append(f"unaccounted name collision: {group['paths']}")
    try:
        if not file_info(safe_path(out, "library_report.md")).st_size:
            warnings.append("empty library_report.md")
    except (OSError, ValueError) as exc:
        warnings.append(f"library_report.md: {exc}")
    return {"inventory_files": len(known), "manifest_rows": len(rows),
            "verified_targets": len(verified)}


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
        report = {"errors": list(dict.fromkeys(errors)), "warnings": warnings, **counts}
        data = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8", "backslashreplace")
        atomic(work / "delivery_check.json", data + b"\n")
        print(data.decode("utf-8"))
        return int(bool(errors))
    except (OSError, ValueError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
