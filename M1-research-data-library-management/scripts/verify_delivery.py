"""Read the case, output and inventory. Only write a diagnostic into the work area."""
import argparse
import csv
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import re
import sys
import unicodedata

from apply_library_plan import (LOG, TABLE, OK, atomic, check_link, digest, disjoint,
                                existing_index, file_info, latest, read_journal, safe_path)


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
        (isinstance(v, dict) and ("type" in v or "required" in v or "enum" in v)) or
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


def validate(value, spec, path, errors, warnings, mandatory=True):
    names = type_names(spec)
    if names and all(n in TYPES for n in names):
        if not any(isinstance(value, TYPES[n]) and (not isinstance(value, bool)
                   or TYPES[n] is bool) for n in names):
            errors.append(f"{path}: expected {'|'.join(names)}, found {type(value).__name__}")
            return
    if mandatory and isinstance(value, str) and (
            not value.strip() or PLACEHOLDER.fullmatch(value.strip())):
        errors.append(f"{path}: placeholder")
        return
    choices = spec.get("enum") if isinstance(spec, dict) else None
    if isinstance(choices, list) and not any(value == c and isinstance(value, bool) == isinstance(c, bool)
                                             for c in choices):
        warnings.append(f"{path}: value outside output_contract enum {choices}")
    if mandatory and isinstance(value, list) and any(isinstance(item, str) and
            PLACEHOLDER.fullmatch(item.strip()) for item in value):
        errors.append(f"{path}: placeholder list")
    if isinstance(value, dict):
        required, props = fields(spec)
        for name in sorted(required - value.keys()):
            errors.append(f"{path}.{name}: missing required field")
        for key, child in props.items():
            if key in value:
                validate(value[key], child, f"{path}.{key}", errors, warnings, key in required)
    elif isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for i, item in enumerate(value):
            validate(item, spec["items"], f"{path}[{i}]", errors, warnings)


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
        validate(ident, {}, "$.case_id", errors, warnings)
        if ident != case.get("case_id"):
            warnings.append("case_id differs from case.json")
    validate(result, spec, "$", errors, warnings)
    return result


def ledger(out, warnings):
    """Use the latest mappings. Check the CSV against its reproducible journal prefix."""
    journal, rows = {}, []
    log, table = out / LOG, out / TABLE
    if log.exists():
        try:
            check_link(log)
            journal = read_journal(log)
        except (OSError, ValueError, RecursionError) as exc:
            warnings.append(f"{LOG}: {exc}")
    if journal or table.exists():
        try:
            check_link(table)
            file_info(table)
            csv.field_size_limit(2**31 - 1)
            with table.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream, strict=True))
            if journal:
                if existing_index(table, journal).get("restore_through_seq") != len(journal["operations"]):
                    warnings.append("manifest.csv does not cover the latest operations")
                history = journal.get("index_history")
                if history and history[-1].get("status") != "verified":
                    warnings.append("index rebuild not verified")
        except (OSError, ValueError, csv.Error, TypeError) as exc:
            warnings.append(f"{TABLE}: manifest and log disagree or unreadable ({exc})")
    return latest(journal.get("operations", [])), rows


def walk(value, key="", loc="$"):
    if isinstance(value, dict):
        yield key, loc, value
        for name, item in value.items():
            yield from walk(item, name.casefold(), f"{loc}.{name}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from walk(item, key, f"{loc}[{i}]")
    elif isinstance(value, str):
        yield key, loc, value


WEAK = re.compile(r"file[_ -]?name|mtime|timestamp|文件名|时间戳|修改时间|无(?:明确)?(?:依据|证据)|"
                  r"(?:^|[\W_])(?:final|v\d+)(?=$|[\W_])", re.I)
LOCATOR = re.compile(r"#(?:/|L|p|row)|\bL\d+|第?\d+[行页段]", re.I)
GUESS = re.compile(r"(?:^|[。；\n])\s*(?:按|根据|仅凭|依据)(?:文件名|时间戳|修改时间)"
                   r"[^不未无？?。\n]{0,12}(?:判定|推断|认定|确定).{0,10}(?:版本|最新|替代)[^？?。\n]*(?:。|\n|$)")


def supported(ref):
    if isinstance(ref, list):
        return any(map(supported, ref))
    if isinstance(ref, dict):
        return any(supported(v) for k, v in ref.items() if not WEAK.search(k))
    if not isinstance(ref, str) or ref.strip().casefold() in {"", "无", "未知", "unknown", "none", "no evidence", "猜测"}:
        return False
    return bool(LOCATOR.search(ref) or not WEAK.search(ref))


def versions(current, result, out, warnings):
    rows = [r for r in current.values() if r["status"] in OK]
    for key, loc, value in walk(result):
        if isinstance(value, dict):
            rows.append(value)
        elif key in ("answer", "reason", "basis", "conclusion", "依据", "结论") and GUESS.search(value):
            warnings.append(f"{loc}: check unsupported version inference")
    ids = {str(r[k]): str(r["doc_id"]) for r in rows if r.get("doc_id")
           for k in ("source", "target") if r.get(k)}
    graph, evidence = TopologicalSorter(), {}
    for row in rows:
        kind = row.get("relation") or row.get("version_kind")
        prior = row.get("supersedes") or row.get("version_of") or row.get("replaces") or row.get("替代")
        if not prior and kind in ("supersedes", "version_of", "replaces", "替代"):
            prior = row.get("to") or row.get("target")
        if not prior or row.get("status") in ("unknown", "unconfirmed", "candidate", "待核"):
            continue
        src = str(row.get("doc_id") or row.get("source") or row.get("from") or "?")
        refs = row.get("version_evidence") or row.get("evidence") or row.get("依据")
        relation = "supersedes" if row.get("supersedes") or kind == "supersedes" else "version_of"
        for old in prior if isinstance(prior, list) else [prior]:
            if str(old).casefold() in ("unknown", "none", "未知", "待核"):
                continue
            pair = ids.get(src, src), ids.get(str(old), str(old))
            key = (relation, *pair)
            evidence[key] = evidence.get(key) or supported(refs)
            if relation == "supersedes":
                graph.add(*pair)
    for pair, cited in evidence.items():
        if not cited:
            warnings.append(f"{pair}: unsupported version relation, cite explicit evidence")
    try:
        graph.prepare()
    except CycleError as exc:
        warnings.append(f"version cycle: {exc.args[1]}")
    report = safe_path(out, "library_report.md")
    if report.is_file() and GUESS.search(report.read_text(encoding="utf-8-sig")):
        warnings.append("library_report.md: check unsupported version inference")


TARGET_KEYS = ("target", "target_path", "target_file", "destination", "destination_path", "dest", "dst",
               "output_path", "output_file", "restored_path", "recovered_path", "archive_path",
               "dest_path", "restored_file", "recovered_file", "restored_to", "recovered_to",
               "archived_path", "目标路径", "恢复路径", "落库路径")
GROUP = re.compile(r"(?:restored|recovered|archived|copied)(?:_files?|_paths?)?|recoveries|restorations|恢复文件|落库文件")
SKIP = re.compile(r"fail|skip|conflict|missing|pending|plan|would_|blocked|denied|unavailable|not[_ -]|"
                  r"unrecover|跳过|失败|冲突|未恢复|缺失|待处理|无权", re.I)
HASHES = ("target_sha256", "output_sha256", "sha256", "source_sha256", "restored_sha256", "recovered_sha256",
          "destination_sha256", "sha_256", "SHA-256")


def claimed_files(result):
    for key, loc, row in walk(result):
        if isinstance(row, str):
            if GROUP.fullmatch(key) and ("/" in row or Path(row).suffix):
                yield loc, {}, row
            continue
        state = f"{row.get('status', '')} {row.get('action', '')}"
        if SKIP.search(state) or row.get("success") is False or row.get("restored") is False:
            continue
        transfer = GROUP.fullmatch(key) or re.search(r"cop|reus|recover|restor|archiv|duplicate|已恢复|落库", state, re.I)
        if not transfer and (row.get("relation") or key in ("aliases", "alias_map", "versions")):
            continue
        names = []
        for k in TARGET_KEYS:
            name = row.get(k)
            if not isinstance(name, str) or not name:
                continue
            if k in ("target", "destination", "dst", "dest") and not (transfer or
                    any(row.get(h) for h in HASHES) or (row.get("source") and ("/" in name or Path(name).suffix))):
                continue
            names.append(name)
        if not names and transfer:
            name = row.get("path") or row.get("file_path") or row.get("filename")
            if isinstance(name, str):
                names.append(name)
        for name in dict.fromkeys(names):
            yield loc, row, name


def relative(path, root, mount):
    for prefix in (mount, root.as_posix() + "/", str(root) + "/"):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path.removeprefix("./")


def inspect_artifacts(root, out, work, result, warnings):
    inventory = work / "library_inventory.json"
    data = optional(inventory, warnings) if inventory.exists() else {}
    known = {r["path"]: r.get("sha256") for r in data.get("files", [])}
    current, rows = ledger(out, warnings)
    hashes, destinations = {}, {}
    verified, checked, mapped = set(), set(), set()

    def actual(base, rel):
        key = base, rel
        if key not in hashes:
            try:
                path = safe_path(base, rel)
                hashes[key] = digest(path)
            except (OSError, ValueError):
                hashes[key] = None
        return hashes[key]

    def compare(src, dst, row, loc):
        dest = actual(out, dst)
        source = actual(root, src) if src else None
        if source:
            prior = destinations.setdefault(Path(dst), source)
            if prior != source:
                warnings.append(f"{dst}: overwrite risk, different SHA-256 values for one destination")
        proof = row.get("restore_check")
        if isinstance(proof, str) and proof:
            proof = json.loads(proof)
        if not dest:
            warnings.append(f"{dst}: claimed file missing or unreadable")
        elif current.get((src, dst), {}).get("sha256", dest) != dest:
            warnings.append(f"{dst}: SHA-256 mismatch with archived source")
        elif any(str(row[h]).lower() != dest for h in HASHES if row.get(h)):
            warnings.append(f"{loc}: claimed file {dst} SHA-256 mismatch")
        elif src and (source != dest or (known.get(src) and known[src] != source)
                      or (root / src).samefile(out / dst)):
            warnings.append(f"{src} -> {dst}: source SHA-256 mismatch or linked source")
        elif proof and (proof.get("source_sha256") != dest or proof.get("restored_sha256") != dest
                        or proof.get("bytes") != (out / dst).stat().st_size):
            warnings.append(f"{dst}: restore_check SHA-256 or size mismatch")
        else:
            if src:
                verified.add(dst)
            return True

    # The manifest must retain each original path even if the journal or result still lists it.
    for row in rows:
        if row.get("status") in OK or (row.get("status") == "skipped" and row.get("reason")
                                      and row["reason"] != "excluded by plan" and row.get("recovery")):
            mapped.add(row.get("source"))
    if not current:
        current = latest(r for r in rows if {"source", "target", "status"} <= r.keys())
    for (src, dst), row in current.items():
        if row["status"] in OK:
            compare(src, dst, row, src)
    for loc, row, path in claimed_files(result):
        dst = relative(path, out, "/app/output/")
        src = row.get("source") or row.get("source_path") or row.get("backup_path") or ""
        src = relative(src, root, "/input/") if isinstance(src, str) else ""
        if re.search(r"index|report|generate|transform|convert", str(row.get("action")), re.I):
            src = ""
        if not current and not rows:
            mapped.add(src)
        if compare(src, dst, row, loc):
            checked.add(dst)
    for group in data.get("name_collisions", []):
        missing = [p for p in group["paths"] if p not in mapped]
        if missing:
            warnings.append(f"same_name_diff_hash: overwrite risk, missing mappings {missing}")
    for group in data.get("duplicate_groups", []):
        missing = [p for p in group["paths"] if p not in mapped]
        if missing and len({unicodedata.normalize("NFC", Path(p).name).casefold() for p in group["paths"]}) > 1:
            warnings.append(f"diff_name_same_hash: missing source paths {missing}")
    versions(current, result, out, warnings)
    return {"inventory_files": len(known), "manifest_rows": len(rows),
            "verified_targets": len(verified), "checked_claims": len(checked)}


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
