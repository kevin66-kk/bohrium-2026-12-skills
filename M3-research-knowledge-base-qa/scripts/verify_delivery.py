"""Check the supplied delivery in place. Only the work directory receives a report."""

import argparse
import json
import re
import sys
import tempfile
import unicodedata
from pathlib import Path


REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields",
            "required_result_fields", "required_top_level_keys", "required_top_level",
            "required_result_json_fields", "required_result_keys", "required_output_fields")
TYPES = {"string": (str,), "object": (dict,), "array": (list,), "boolean": (bool,),
         "integer": (int,), "number": (int, float), "null": (type(None),)}
ALIASES = {"str": "string", "list": "array", "dict": "object", "bool": "boolean",
           "int": "integer", "float": "number"}
PLACEHOLDER = re.compile(r"(?:todo|tbd|fixme|placeholder|fill[_ ]?me|待填(?:写)?|待补充|"
                         r"占位(?:符)?|\.\.\.|…+|\{\{[^{}]+\}\}|<(?:todo|填入[^>]*|placeholder)>)?", re.I)


def field_map(fields):
    """Accept a name list, named descriptors, or a direct field-to-spec map."""
    if isinstance(fields, dict):
        return dict(fields)
    result = {}
    if isinstance(fields, list):
        for field in fields:
            if isinstance(field, str) and field.strip():
                result[field.strip()] = {}
            elif isinstance(field, dict):
                name = field.get("name") or field.get("field") or field.get("key")
                if isinstance(name, str) and name:
                    result[name] = field
    return result


def declaration(spec, top=False):
    """Keep JSON Schema optional properties optional. Do not infer types from prose."""
    if isinstance(spec, list) and top:
        spec = {"fields": spec}
    if not isinstance(spec, dict):
        return [], {}
    explicit = next((spec[k] for k in REQUIRED if isinstance(spec.get(k), (dict, list))), None)
    props = field_map(spec.get("properties"))
    fields = field_map(spec.get("fields"))
    nested = None
    if top:
        for key in ("result.json", "result_json", "result_schema", "json_schema", "schema"):
            if isinstance(spec.get(key), (dict, list)):
                nested, types = declaration(spec[key], True)
                props = {**types, **props}
                break
    if explicit is not None:
        required = field_map(explicit)
        inline = {k: spec[k] for k in required if k in spec}
        declared = {**required, **inline, **fields, **props}
        for k, desc in required.items():
            if not declared[k] and desc:
                declared[k] = desc
        return list(required), declared
    if nested is not None:
        return nested, {**fields, **props}
    if "properties" in spec or not top and not fields:
        return [], props
    if not fields and "fields" not in spec:
        # A schema with only constraints or annotations declares no keys.
        if spec.get("type") == "object" or "$schema" in spec or "$ref" in spec:
            return [], {}
        fields = spec
    names = [k for k, desc in fields.items()
             if not isinstance(desc, dict) or
             (desc.get("required") is not False and desc.get("optional") is not True)]
    return names, fields


def contract_fields(contract):
    """Shared with the inventory command, in the order declared by the case."""
    return declaration(contract, True)[0]


def type_names(spec):
    raw = spec.get("type") if isinstance(spec, dict) else spec
    names = []
    for value in raw if isinstance(raw, list) else [raw]:
        if not isinstance(value, str):
            return []
        name = value.strip().lower()
        if re.fullmatch(r"(list|array|dict|object)\[.*\]", name):
            name = name.split("[", 1)[0]
        name = ALIASES.get(name, name)
        if name not in TYPES:
            return []
        names.append(name)
    if names and isinstance(spec, dict) and spec.get("nullable") is True:
        names.append("null")
    return names


def validate(value, spec, path, errors, required=True):
    expected = type_names(spec) if path != "$" else ["object"]
    if required and isinstance(value, str) and PLACEHOLDER.fullmatch(value.strip()):
        errors.append(f"{path}: placeholder")
    if expected and not any(type(value) in TYPES[k] for k in expected):
        errors.append(f"{path}: type mismatch, expected {'/'.join(expected)}")
        return
    if isinstance(value, dict):
        names, props = declaration(spec, path == "$")
        if path == "$" and "case_id" not in names:
            names = ["case_id", *names]
        for key in names:
            if key not in value or (path == "$" and key == "case_id" and value[key] is None):
                errors.append(f"{path}.{key}: missing required field")
        for key in value:
            if key in props or key in names:
                validate(value[key], props.get(key), f"{path}.{key}", errors, key in names)
    elif isinstance(value, list):
        item = spec.get("items") if isinstance(spec, dict) else None
        for i, elem in enumerate(value):
            validate(elem, item, f"{path}[{i}]", errors, required)


def objects(value, path="$"):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from objects(child, f"{path}.{key}")
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from objects(child, f"{path}[{i}]")


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])", "", text)
    text = text.translate(str.maketrans("“”‘’‐‑", "\"\"''--"))
    return re.sub(r"[\s\u00ad\u200b\ufeff]", "", text)


def citation_checks(result, index, warnings):
    """Only look up paths present in the index. Never open a path from the answer."""
    sources = {doc["path"]: doc for doc in index["files"]}
    cache = {}
    checked = 0
    for label, obj in objects(result):
        quote = next((obj[k] for k in ("quote", "excerpt", "snippet", "original_quote", "原文", "短引")
                      if isinstance(obj.get(k), str) and obj[k].strip()), "")
        ref = dict(obj)
        for key in ("location", "locator", "source"):
            if isinstance(obj.get(key), dict):
                ref.update(obj[key])
        path = next((ref[k] for k in ("file", "file_path", "source_file", "source_path",
                                      "filename", "path", "source", "文件")
                     if isinstance(ref.get(k), str) and ref[k].strip()), "")
        path = path.replace("\\", "/").removeprefix("/input/").removeprefix("./")
        if not quote and not (path and ("file" in obj or "source_file" in obj or
                                       re.search("evidence|citat|sources|引用|证据", label, re.I))):
            continue
        if path not in sources:
            warnings.append(f"{label}: unknown file {path!r}, check source path")
            continue
        doc = sources[path]
        sha = str(ref.get("sha256") or "").casefold()
        if sha and not str(doc.get("sha256")).startswith(sha):
            warnings.append(f"{label}: sha256 mismatch for {path}")
        version = str(ref.get("version") or "")
        known = [doc.get("version", ""), *doc.get("version_hints", [])]
        if version and doc.get("version") != "unknown" and not any(
                normalize(v) == normalize(version) for v in known):
            warnings.append(f"{label}: check version {version!r} against source and notes for {path}")
        if not quote:
            continue
        checked += 1
        rows = doc.get("lines", [])
        if path not in cache:
            cache[path] = normalize("\n".join(r["text"] for r in rows))
        needle = normalize(quote)
        if not needle or needle not in cache[path]:
            warnings.append(f"{label}: quote not found in full text of {path}, verify against source")
            continue
        for key in ("page", "line", "page_line", "paragraph"):
            if key == "paragraph" and not any("paragraph" in r for r in rows):
                continue
            coord = str(ref.get(key, ""))
            span = re.fullmatch(r"(?:[pPlL]\.?\s*)?(\d+)(?:\s*[-–]\s*[lL]?(\d+))?", coord)
            if span:
                start = int(span[1])
                end = int(span[2] or span[1])
                rows = [r for r in rows if isinstance(r.get(key), int) and start <= r[key] <= end]
        for key in ("sheet", "cell"):
            if ref.get(key):
                rows = [r for r in rows if r.get(key) == ref[key]]
        if needle not in normalize("\n".join(r["text"] for r in rows)):
            warnings.append(f"{label}: quote exists in {path} but check page/line or sheet/cell")
    return checked


def coverage_checks(result, index, warnings):
    # Match each file against its own records. Global status alone cannot explain a skip.
    records = []
    for label, obj in objects(result):
        values = {}
        for k, v in obj.items():
            if isinstance(v, list):
                v = [item for item in v if isinstance(item, str)]
                if not v:
                    continue
            if not isinstance(v, dict):
                values[k] = v
        records.append(label + " " + json.dumps(values, ensure_ascii=False).replace("\\\\", "/"))
    for group in index.get("duplicate_groups", []):
        paths = group["paths"]
        linked = set()
        for text in records:
            present = [p for p in paths if p in text]
            for p in present:
                text = text.replace(p, "")
            if re.search(r"duplic|same.hash|identical|canonical|重复|副本|同哈希|同一内容|去重", text, re.I):
                linked.update(present)
        if len(linked) != len(paths):
            warnings.append(f"check duplicate handling: {', '.join(paths)}")
    for doc in index["files"] + index.get("directories", []):
        if doc.get("status") == "ok":
            continue
        path = doc["path"]
        text = " ".join(s.replace(path, "") for s in records if path in s)
        explained = re.search(r"unreadable|no.text|empty|scan|ocr|restrict|error|unsupported|skip|fail|"
                              r"不可读|无法|未读|受限|权限|扫描|空页|空白|无文本|失败|跳过|损坏|不支持", text, re.I)
        recovery = re.search(r"recover|retry|ocr|restore|rebuild|request|补|重试|复查|重建|恢复|申请|重新", text, re.I)
        if not explained or not recovery:
            warnings.append(f"check unreadable/skipped file and recovery: {doc['path']} ({doc.get('status')})")


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def read_object(path):
    obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


def check(out, case_path, work):
    errors, warnings = [], []
    report = {"errors": errors, "warnings": warnings, "citations_checked": 0}
    try:
        case = read_object(case_path)
    except (OSError, ValueError, RecursionError) as exc:
        warnings.append(f"cannot check contract: {exc}")
        case = {}
    contract = case.get("output_contract")
    report["required_fields"] = contract_fields(contract)
    if not report["required_fields"]:
        warnings.append("no explicit required fields detected, review output_contract manually")
    try:
        result = read_object(out / "result.json")
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"invalid result.json: {exc}")
    else:
        validate(result, contract, "$", errors)
        if "case_id" in case and "case_id" in result and case["case_id"] != result["case_id"]:
            warnings.append("case_id mismatch with case.json")
        try:
            index = read_object(work / "kb_index.json")
            report["citations_checked"] = citation_checks(result, index, warnings)
            coverage_checks(result, index, warnings)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            warnings.append(f"incomplete index check: {exc}")
    report["ok"] = not errors
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    report = check(args.out, args.case, args.work)
    work = args.work.resolve()
    try:
        if any(work.is_relative_to(p.resolve()) for p in (
                args.out, args.case.parent, Path("/input"), Path("/app/output"))):
            raise OSError("choose a separate work directory")
        work.mkdir(parents=True, exist_ok=True)
        # Replace a work file atomically, without writing through stale links.
        with tempfile.NamedTemporaryFile("w", dir=work, encoding="utf-8", delete=False) as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        Path(f.name).replace(work / "delivery_check.json")
    except OSError as exc:
        report["warnings"].append(f"cannot save work report: {exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
