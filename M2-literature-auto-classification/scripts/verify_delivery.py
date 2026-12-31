"""Read-only checks for a delivery. Only the check report is written, in work."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


def invalid_number(value):
    raise ValueError("non-JSON number " + value)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)


def is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400


def regular(root, name):
    """Do not open links, special files or paths outside the requested tree."""
    rel = Path(name)
    if rel.is_absolute():
        rel = rel.relative_to(root)
    if rel.anchor or ".." in rel.parts or not rel.parts or is_link(root):
        raise ValueError("unsafe path")
    path = root
    for component in rel.parts:
        if os.name == "nt" and ":" in component:
            raise ValueError("unsafe path")
        path = path / component
        if is_link(path):
            raise ValueError("link or reparse point")
    if not path.is_file():
        raise ValueError("not a regular file")
    return path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


# Validate explicit declarations only. Empty collections and unknown facts are valid.
REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields",
            "required_top_level_keys", "required_result_fields")
TYPES = {"object": dict, "dict": dict, "array": list, "list": list, "string": str,
         "str": str, "integer": int, "int": int, "boolean": bool, "bool": bool,
         "number": (int, float), "float": (int, float), "null": type(None)}
MARKER = re.compile(
    r"todo|tbd|fixme|placeholder|replace[_ ]?me|待填(?:写|充)?|待补(?:充|全)?|占位(?:符)?"
    r"|\.{3}|…+|\{\{[^{}]+\}\}|<[\w.-]+>|\[(?:todo|placeholder|待填写)\]", re.I)


def fields(value):
    if isinstance(value, dict):
        return value.copy()
    result = {}
    if isinstance(value, list):
        for entry in value:
            if isinstance(entry, str) and re.fullmatch(r"[\w-]+", entry):
                result[entry] = {}
            elif isinstance(entry, dict):
                key = entry.get("name") or entry.get("field") or entry.get("key")
                if isinstance(key, str) and key:
                    result[key] = entry
    return result


def declarations(spec, root):
    if root and isinstance(spec, list):
        spec = {"fields": spec}
    if not isinstance(spec, dict):
        return {}, set()
    if root:
        for wrapper in ("result.json", "result_json", "result_schema", "json_schema", "schema"):
            if isinstance(spec.get(wrapper), (dict, list)) and not any(k in spec for k in REQUIRED):
                return declarations(spec[wrapper], True)
    declared = fields(spec.get("properties"))
    declared.update(fields(spec.get("fields")))
    explicit = [fields(spec[k]) for k in REQUIRED if isinstance(spec.get(k), (list, dict))]
    required = set()
    for group in explicit:
        for k, v in group.items():
            shorthand = spec.get(k, {}) if k not in ("type", "properties", "fields", *REQUIRED) else {}
            declared[k] = v or declared.get(k) or shorthand
            if not (isinstance(v, dict) and v.get("required") is False):
                required.add(k)
    if not explicit and "properties" not in spec:
        if root and "fields" not in spec and spec.get("type") != "object":
            # Direct field-to-type shorthand. A path, example or prose is not a schema.
            declared = {k: v for k, v in spec.items()
                        if re.fullmatch(r"[\w-]+", k) and (
                            isinstance(v, str) and v.lower() in TYPES or
                            isinstance(v, dict) and v.keys() & {"type", "required", "properties", "items"})}
        required.update(declared)
    for label in ("types", "field_types"):
        for k, desc in fields(spec.get(label)).items():
            if not declared.get(k):
                declared[k] = desc
    for k, desc in declared.items():
        if isinstance(desc, dict) and desc.get("required") is True:
            required.add(k)
        if not explicit and isinstance(desc, dict) and desc.get("required") is False:
            required.discard(k)
    return declared, required


def validate(value, spec, errors, path="$", required=True):
    if isinstance(value, str) and (MARKER.fullmatch(value.strip()) or (required and not value.strip())):
        errors.append(f"{path}: placeholder")
    info = spec if isinstance(spec, dict) else {}
    kind = info.get("type", spec if isinstance(spec, str) else None)
    names = kind if isinstance(kind, list) else [kind]
    checks = [TYPES.get(str(n).lower()) for n in names]
    if info.get("nullable") is True:
        checks.append(type(None))
    # Using type(value) avoids treating JSON true/false as integers.
    if path != "$" and checks and all(checks) and not any(
            type(value) in (t if isinstance(t, tuple) else (t,)) for t in checks):
        errors.append(f"{path}: type conflict, expected {kind}")
    if isinstance(value, dict):
        props, needed = declarations(spec, path == "$")
        for key in sorted(needed - value.keys()):
            if key != "case_id" or path != "$":
                errors.append(f"{path}.{key}: missing required field")
        for key, child in value.items():
            validate(child, props.get(key), errors, f"{path}.{key}", key in needed)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            validate(child, info.get("items"), errors, f"{path}[{i}]", False)


def bad_name(name):
    return (re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((" ", "."))
            or re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", name, re.I))


def inventory(root, exclude, warnings):
    for parent, dirs, names in os.walk(root, onerror=lambda e: warnings.append(str(e))):
        for name in list(dirs) + names:
            p = Path(parent) / name
            try:
                if is_link(p) or p in exclude:
                    if name in dirs:
                        dirs.remove(name)
                    continue
            except OSError as exc:
                warnings.append(str(exc))
                continue
            yield p.relative_to(root).as_posix(), name in dirs


def text_values(value):
    """Do not count the presence of a key like recovery as an explanation."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for child in value if isinstance(value, list) else value.values():
            yield from text_values(child)


def audit(src, out, work, result, warnings):
    def optional(folder, name, reader=read_json, default=None):
        try:
            return reader(regular(folder, name))
        except (OSError, ValueError, RecursionError, csv.Error) as exc:
            warnings.append(f"{name}: missing or unreadable ({exc})")
            return default

    def catalog(path):
        csv.field_size_limit(max(csv.field_size_limit(), path.stat().st_size))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    profile = optional(work, "collection_profile.json") or {}
    mapping = optional(out, "rollback_map.json") or {}
    rows = optional(out, "catalog.csv", catalog)
    report = optional(out, "classification_report.md", lambda p: p.read_text(encoding="utf-8-sig"), "")
    evidence = "\n".join(text_values(result)) + "\n" + report
    operations = mapping.get("operations") or rows or result.get("operations") or []
    for message in mapping.get("warnings", []):
        warnings.append(f"organizer: {message}")
    index = {r["source"]: r for r in operations if isinstance(r, dict) and isinstance(r.get("source"), str)}
    if len(index) != len(operations):
        warnings.append("duplicate or missing source in operations")
    if rows is not None and "operations" in mapping:
        columns = ("source", "target", "action", "source_sha256", "target_sha256")
        def signatures(records):
            return sorted(tuple(str(r.get(k, "")) for k in columns) for r in records)
        if signatures(rows) != signatures(mapping["operations"]):
            warnings.append("catalog.csv entries disagree with rollback_map.json")
    for key, artifact in (("log_sha256", "rollback_map.json"), ("catalog_sha256", "catalog.csv")):
        if result.get(key):
            actual = optional(out, artifact, digest)
            if actual and actual != result[key]:
                warnings.append(f"{artifact} sha256 mismatch in result.json")
    for name, key, artifact in (("recovery_log.json", "log_sha256", "rollback_map.json"),
                                ("search_results.json", "catalog_sha256", "catalog.csv")):
        if not (out / name).exists():
            continue
        extra = optional(out, name)
        if not isinstance(extra, dict):
            continue
        if extra.get(key) and extra[key] != optional(out, artifact, digest):
            warnings.append(f"{name}: outdated {artifact} sha256")
        if name == "recovery_log.json":
            for op in extra.get("operations", []):
                if not isinstance(op, dict):
                    continue
                if op.get("action") == "error":
                    warnings.append(f"recovery failed: {op.get('source')}")
                elif op.get("target") and op.get("sha256"):
                    if op["sha256"] != optional(out, op["target"], digest):
                        warnings.append(f"restored sha256 mismatch: {op['target']}")
    files = {r["path"]: r for r in profile.get("files", [])
             if isinstance(r, dict) and r.get("role") != "control" and isinstance(r.get("path"), str)}
    for path, directory in inventory(src, {work, out}, warnings):
        if not directory and path not in ("case.json", "task.md"):
            files.setdefault(path, {})
    for path, _ in inventory(out, set(), warnings):
        if bad_name(Path(path).name):
            warnings.append(f"unsafe filename: {path}")
    for name in sorted(files.keys() | index.keys()):
        item, record = files.get(name, {}), index.get(name, {})
        if not record and (name not in evidence or "operations" in mapping):
            warnings.append(f"missing input record: {name}")
        if record.get("action") == "error":
            warnings.append(f"operation error: {name} {record.get('recovery', '')}")
        if record.get("action") == "skip" and not (record.get("reason") and record.get("recovery")):
            warnings.append(f"skip needs reason and recovery: {name}")
        if record.get("conflict") and str(record["conflict"]) not in evidence:
            warnings.append(f"explain filename conflict: {name} {record['conflict']}")
        if item.get("issues") and not (
                record.get("issues") and record.get("recovery") or
                name in evidence and re.search(r"损坏|异常|无文本|隔离|扫描|加密|恢复|跳过|"
                                               r"recover|corrupt|skip|scan|encrypt|quarantine", evidence, re.I)):
            warnings.append(f"issue needs disposition and recovery: {name} {item['issues']}")
        source_hash = None
        try:
            source_hash = digest(regular(src, name))
            if any(h and h != source_hash for h in (item.get("sha256"), record.get("source_sha256"))):
                warnings.append(f"source sha256 mismatch: {name}")
        except (OSError, ValueError) as exc:
            warnings.append(f"source unreadable: {name} ({exc})")
        target = record.get("target")
        if not target:
            if record and record.get("action") not in ("skip", "error"):
                warnings.append(f"missing target: {name}")
            continue
        if not isinstance(target, str):
            warnings.append(f"invalid target in map: {name}")
            continue
        if any(bad_name(part) for part in Path(target).parts if part != Path(target).anchor):
            warnings.append(f"unsafe filename in map: {target}")
        try:
            actual = digest(regular(out, target))
            if any(h and h != actual for h in (record.get("target_sha256"), source_hash, item.get("sha256"))):
                warnings.append(f"target sha256 mismatch: {name} -> {target}")
        except (OSError, ValueError) as exc:
            warnings.append(f"target missing or unsafe: {target} ({exc})")
    for group in profile.get("duplicate_groups", []):
        paths = group.get("paths", [])
        linked = sum(index.get(p, {}).get("duplicate_of") in paths for p in paths)
        if linked < len(paths) - 1 and not (all(p in evidence for p in paths) and
                               re.search(r"重复|去重|副本|duplicat|dedup", evidence, re.I)):
            warnings.append(f"duplicate group needs disposition: {paths}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("out", "case", "work"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    out, src, work = args.out.resolve(), args.case.parent.resolve(), args.work.resolve()
    if work == out or out in work.parents or work == src or src in work.parents:
        parser.error("work must be separate from input and output")
    errors, warnings = [], []
    try:
        case = read_json(regular(src, args.case.name))
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"unavailable case contract: {exc}")
        case = {}
    case = case if isinstance(case, dict) else {}
    try:
        result = read_json(regular(out, "result.json"))
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"missing or invalid result.json: {exc}")
        result = {}
    if not isinstance(result, dict):
        errors.append("result.json: type conflict, expected object with case_id")
        result = {}
    identifier = result.get("case_id")
    if identifier is None or isinstance(identifier, (dict, list, bool)) or not str(identifier).strip():
        errors.append("missing or invalid case_id")
    elif "case_id" in case and case["case_id"] != identifier:
        warnings.append("case_id mismatch")
    contract = case.get("output_contract")
    try:
        if not declarations(contract, True)[0]:
            warnings.append("no recognized output_contract fields, check case manually")
        validate(result, contract, errors)
        audit(src, out, work, result, warnings)
    except (TypeError, AttributeError, OSError, ValueError, KeyError, RecursionError) as exc:
        warnings.append(f"check incomplete, inspect artifacts: {exc}")
    check = {"ok": not errors, "errors": errors, "warnings": warnings}
    work.mkdir(exist_ok=True, parents=True)
    # Atomic replacement also avoids writing through a pre-existing linked report.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", errors="backslashreplace",
                                     dir=work, delete=False) as stream:
        json.dump(check, stream, ensure_ascii=False, indent=2)
    os.replace(stream.name, work / "delivery_check.json")
    print(f"delivery_check.json: {len(errors)} errors, {len(warnings)} warnings")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
