"""Check the supplied delivery in place. Only the work directory receives a report."""

import argparse
import hashlib
import json
import re
import stat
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
    """Normalize field declarations."""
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
    """Preserve optional fields and explicit types."""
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
        # No keys in annotations.
        if spec.get("type") == "object" or "$schema" in spec or "$ref" in spec:
            return [], {}
        if spec.keys() <= {"$id", "$defs", "$comment", "title", "description", "examples", "default",
                           "additionalProperties", "unevaluatedProperties", "patternProperties",
                           "minProperties", "maxProperties", "propertyNames", "dependentRequired",
                           "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "enum", "const"} and not any(
                               type_names(v) for v in spec.values()):
            return [], {}
        fields = spec
    names = [k for k, desc in fields.items()
             if not isinstance(desc, dict) or
             (desc.get("required") is not False and desc.get("optional") is not True)]
    return names, fields


def contract_fields(contract):
    """Keep contract order."""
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
    # Distinguish mM/mm and m²/m2.
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])", "", text)
    text = text.translate(str.maketrans("“”‘’‐‑", "\"\"''--"))
    return re.sub(r"[\s\u00ad\u200b\ufeff]", "", text)


def first(obj, *keys):
    return next((obj[k] for k in keys if isinstance(obj.get(k), str) and obj[k].strip()), "")


def input_name(path):
    return path.replace("\\", "/").removeprefix("/input/").removeprefix("./")


def span_of(value):
    match = re.fullmatch(r"(?:[pPlL]\.?\s*)?(\d+)(?:\s*[-–]\s*[pPlL]?(\d+))?", str(value).strip())
    return (int(match[1]), int(match[2] or match[1])) if match else None


def located_match(ref, rows, needle, label, warnings):
    """Intersect all coordinates."""
    original = rows
    locator = first(ref, "location", "locator")
    for key, prefix in (("page", "p(?:age)?"), ("line", "l(?:ine)?")):
        m = re.search(rf"\b{prefix}\.?\s*(\d+(?:\s*[-–]\s*[PL]?\d+)?)", locator, re.I)
        if m:
            ref.setdefault(key, m[1])
    selected = False
    for key in ("page", "line", "page_line", "paragraph", "html_line", "table", "row", "column"):
        value = ref.get(key)
        if key == "line" and value is None and "line_start" in ref:
            value = f"{ref['line_start']}-{ref.get('line_end', ref['line_start'])}"
        if value is None:
            continue
        span = span_of(value)
        if not span:
            warnings.append(f"{label}: cannot check {key} {value!r}")
            continue
        selected = True
        rows = [r for r in rows if isinstance(r.get(key), int) and span[0] <= r[key] <= span[1]]
    for key in ("part", "sheet", "kind"):
        if ref.get(key) and (key != "kind" or ref[key] in ("value", "cached", "formula")):
            rows = [r for r in rows if r.get(key) == ref[key]]
    if ref.get("cell"):
        cell = str(ref["cell"]).upper()
        if (ref.get("line") or ref.get("line_start")) and any("row" in r for r in rows):
            physical = normalize("\n".join(r["text"].replace('""', '"') for r in rows))
            if needle not in physical:
                return False
        # Cells live on the row's first line.
        rows = [original[r["row_start"] - 1] if r.get("row_start") else r for r in rows]
        return any(item.get("cell") == cell and needle in normalize(item["text"])
                   for r in rows for item in r.get("cells", [r]))
    if not selected:
        warnings.append(f"{label}: missing checkable page/line or cell")
    return needle in normalize("\n".join(r["text"] for r in rows))


def citation_checks(result, sources, warnings):
    """Never open paths from citations."""
    cache, citations = {}, []
    for label, obj in objects(result):
        quote = first(obj, "quote", "excerpt", "snippet", "original_quote", "exact_quote",
                      "source_quote", "verbatim_quote", "quoted_text", "原文", "短引", "引文")
        ref = dict(obj)
        for key in ("source", "location", "locator"):
            if isinstance(ref.get(key), dict):
                ref.update(ref[key])
        path = input_name(first(ref, "file", "file_path", "source_file", "source_path", "input_path",
                                "document_path", "filename", "path", "source", "文件"))
        evidence = re.search(r"(?:evidence|citations?|refs|引用|证据)(?:\[\d+\])?$", label, re.I)
        cid = next((str(obj[k]) for k in ("evidence_id", "citation_id", "id")
                    if isinstance(obj.get(k), (str, int))), "")
        if sources.get(path, {}).get("role") == "control":
            if evidence or {"answer", "response", "答案", "回答", "evidence_id", "citation_id"} & obj.keys():
                warnings.append(f"{label}: control file {path}, exclude from scientific evidence")
                citations.append((label, cid, path, False))
            continue
        if not quote:
            if path and evidence and not isinstance(obj.get("source"), dict):
                warnings.append(f"{label}: check missing quote for {path}")
            continue
        if path not in sources:
            warnings.append(f"{label}: unknown file {path!r}, check source path")
            continue
        doc = sources[path]
        citations.append((label, cid, path, obj.get("counted") is not False))
        sha = first(ref, "sha256", "source_sha256").lower()
        if not sha or sha != doc.get("sha256"):
            warnings.append(f"{label}: sha256 mismatch or missing for {path}")
        version = str(ref.get("version") or "")
        known = [doc.get("version", ""), *doc.get("version_hints", [])]
        if not version or (doc.get("version") != "unknown" and not any(
                normalize(v).casefold() == normalize(version).casefold() for v in known)):
            warnings.append(f"{label}: check version {version!r} against source and notes for {path}")
        rows = doc.get("lines", [])
        if doc.get("type") == "pdf" and ref.get("page") is None:
            warnings.append(f"{label}: check missing PDF page for {path}")
        needle = normalize(quote)
        if needle and located_match(ref, rows, needle, label, warnings):
            continue
        if path not in cache:
            cache[path] = normalize("\n".join(r["text"] for r in rows))
        if needle and needle in cache[path]:
            warnings.append(f"{label}: quote exists in {path} but check page/line or sheet/cell")
        else:
            warnings.append(f"{label}: quote not found in full text of {path}, verify against source")
    return citations


def version_rank(doc):
    """Rank for review only."""
    label = doc.get("version", "")
    match = re.search(r"(?:\bv(?:er(?:sion)?)?|rev(?:ision)?|第)[. _-]?(\d+(?:\.\d+)*)", label, re.I)
    if match:
        return "numeric", tuple(int(n) for n in match[1].split("."))
    if re.search(r"old|draft|preprint|旧版|初稿|草稿", label, re.I):
        return "named", (0,)
    if re.search(r"new|revised|final|latest|新版|定稿|修订|终稿", label, re.I):
        return "named", (1,)
    return None, ()


def answer_sources(result, citations, warnings):
    """Resolve IDs per answer."""
    found = False
    known = {cid for _, cid, _, _ in citations if cid}
    for label, obj in objects(result):
        if not ({"answer", "response", "回答", "答案"} & obj.keys()
                or re.search(r"\.(?:answers|responses|qa|问答)\[\d+\]$", label, re.I)):
            continue
        ids = set()
        explicit = set()
        for _, child in objects(obj):
            for k, v in child.items():
                if k in ("evidence_ids", "citation_ids", "evidence_id", "citation_id",
                         "evidence", "citations", "refs", "证据"):
                    refs = {str(x) for x in (v if isinstance(v, list) else [v]) if isinstance(x, (str, int))}
                    ids.update(refs)
                    if k.endswith(("_id", "_ids")):
                        explicit.update(refs)
                if isinstance(v, str):
                    for group in re.findall(r"\[([^\[\]]+)\]", v):
                        ids.update(re.split(r"[\s,，、;；]+", group))
        missing = (explicit | {i for i in ids if re.fullmatch(r"[Ee]\d+", i)}) - known
        if missing:
            warnings.append(f"{label}: unresolved evidence ID(s): {', '.join(sorted(missing))}")
        paths = {p for loc, cid, p, counted in citations if counted and (
                 loc == label or loc.startswith(label + ".") or
                 (cid and cid in ids and not re.search(r"\.(answers|responses|qa|问答)\[", loc, re.I)))}
        if paths:
            found = True
            yield f"{label} {first(obj, 'question_id', 'id', 'qid')}", paths
    if not found:
        yield "$", {path for _, _, path, counted in citations if counted}


def version_checks(result, index, sources, citations, warnings):
    related = {path: set(doc.get("related_paths", [])) for path, doc in sources.items()}
    # Older indexes lack related_paths.
    for group in index.get("family_candidates", []):
        paths = group.get("paths", [])
        for path in paths:
            if path in related:
                related[path].update(paths)
    for label, paths in answer_sources(result, citations, warnings):
        cited = {sources[p].get("sha256") for p in paths}
        hashes = [sources[p]["sha256"] for p in paths if sources[p].get("role") == "material" and sources[p].get("sha256")]
        if label != "$" and len(hashes) > len(set(hashes)):
            warnings.append(f"{label}: same hash across paths, count once")
        for path in sorted(paths):
            kind, rank = version_rank(sources[path])
            successors = sources[path].get("successors", [])
            if not kind and not successors:
                continue
            newer = []
            for name in sorted(related[path]):
                doc = sources.get(name)
                if not doc or doc.get("role") == "control" or doc.get("sha256") == sources[path].get("sha256"):
                    continue
                other, value = version_rank(doc)
                if name in successors or (kind and other == kind and value > rank):
                    newer.append(name)
            if newer and not any(name in paths or sources[name].get("sha256") in cited for name in newer):
                warnings.append(f"{label}: older version {path} cited alone; compare {', '.join(newer)} "
                                "and check administrative priority")


def output_file(out, name):
    """Regular files only. Reject links."""
    name = name.replace("\\", "/").removeprefix("/app/output/")
    relative = Path(name)
    root = out.absolute()
    if relative.anchor:
        relative = relative.relative_to(root)
    if not relative.parts or ".." in relative.parts or ":" in str(relative):
        raise ValueError("unsafe artifact path")
    path = root
    for part in ("", *relative.parts):
        path /= part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError("artifact link or reparse point")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected regular artifact file")
    return path


def artifact_checks(result, out, sources, warnings):
    checked, digests = 0, {}
    for label, obj in objects(result):
        if re.search(r"fail|skip|pending|planned|error|失败|跳过|未执行|待办|待恢复|计划",
                     first(obj, "status", "state", "result", "状态"), re.I):
            continue
        action = first(obj, "action", "operation", "操作")
        target = first(obj, "target_path", "output_path", "artifact_path", "target", "destination",
                       "restored_path", "recovered_path", "index_path", "catalog_path",
                       "destination_path", "目标路径", "产物路径")
        if not target and (re.search(r"\.(?:artifacts?|deliverables?|outputs?|output_files|"
                                     r"recovered_files|rebuilt_index|产物)(?:\[\d+\]|\.\w+)?$", label, re.I)
                           or re.search("restore|rebuild|copy|recover|export|index|catalog|恢复|重建|复制|导出|索引|目录",
                                        action, re.I)):
            target = first(obj, "path", "file", "filename")
        if not target:
            continue
        expected = first(obj, "target_sha256", "output_sha256", "artifact_sha256",
                         "after_sha256", "sha256_after", "sha256").lower()
        source = input_name(first(obj, "source_path", "source_file", "source", "来源路径", "源路径"))
        before = first(obj, "source_sha256", "before_sha256", "sha256_before").lower()
        if source and sources is not None:
            original = sources.get(source, {}).get("sha256")
            if not before or before != original:
                warnings.append(f"{label}: source sha256 mismatch or unavailable for {source}")
        try:
            path = output_file(out, target)
            if path not in digests:
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                digests[path] = digest.hexdigest()
        except (OSError, ValueError) as exc:
            warnings.append(f"{label}: artifact missing or unsafe {target!r}: {exc}")
            continue
        checked += 1
        actual = digests[path]
        if expected != actual:
            warnings.append(f"{label}: artifact sha256 mismatch or missing for {target} (actual {actual})")
        if before and before != actual and re.search(r"\bcopy\b|^restore$|byte.for.byte|原样|复制", action, re.I):
            warnings.append(f"{label}: copy differs from source {source} -> {target}")
    return len(digests), checked


def coverage_checks(result, index, warnings, out):
    # Check skips per path.
    try:
        report = output_file(out, "qa_report.md").read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        report = ""
    records = report.splitlines() + [str(result.get(k, "")) for k in ("six_dimensions", "governance")]
    if any(result.get(k) for k in ("answers", "responses", "qa", "问答")):
        text = "\n".join(records)
        if any(row.get("type") for _, row in objects(result.get("inventory"))):
            text += " 文件类型"
        dims = {"文件类型": "文件类型|格式|file.types?", "元数据字段": "元数据|字段|metadata",
                "目录层级": "目录|层级|directories", "重复文件": "重复|去重|同哈希|副本|duplicat",
                "版本差异": "版次|版本|新旧|versions?", "权限与来源": "权限|访问|可读|permission|access"}
        missing = [k for k, rx in dims.items() if not re.search(rx, text, re.I)]
        if missing:
            warnings.append("check six dimensions: " + "、".join(missing))
    for label, obj in objects(result):
        values = {}
        for k, v in obj.items():
            if isinstance(v, list):
                v = [item for item in v if isinstance(item, str)]
                if k in ("operations", "actions", "issues", "uncertainties", "logs"):
                    records.extend(label + "." + k + " " + item.replace("\\", "/") for item in v)
                    continue
                if not v:
                    continue
            if not isinstance(v, dict) and v not in (None, "", False):
                values[k] = v
        records.append(label + " " + json.dumps(values, ensure_ascii=False).replace("\\\\", "/"))
    for group in index.get("duplicate_groups", []):
        paths = group["paths"]
        linked = set()
        for text in records:
            present = []
            for p in sorted(paths, key=len, reverse=True):
                if p in text:
                    present.append(p)
                    text = text.replace(p, "")
            if re.search(r"duplic|same.hash|identical|canonical|重复|副本|同哈希|同一内容|去重", text, re.I):
                linked.update(present)
        if len(linked) != len(paths):
            warnings.append(f"check duplicate handling: {', '.join(paths)}")
    for doc in index["files"] + index.get("directories", []):
        if doc.get("status") == "ok" and not doc.get("issues"):
            continue
        path = doc["path"]
        text = " ".join(s.replace(path, "") for s in records if (path if path != "." else '"."') in s)
        if doc.get("encrypted"):
            reason = r"encrypt|password|加密|密码|口令"
        elif doc.get("empty_pages") or doc.get("status") == "no_text":
            reason = r"no.text|empty.page|blank|scan|image.only|ocr|扫描|空页|空白|无文本|无可提取|无文字|图像"
        elif doc.get("status") == "restricted":
            reason = r"restrict|permission|denied|encrypt|password|权限|受限|拒绝|加密|密码"
        else:
            reason = (r"unreadable|empty|error|unsupported|skip|fail|corrupt|damaged|partial|"
                      r"不可读|无法|未读|空文件|空白|失败|跳过|损坏|不支持|异常|损毁|不完整")
        recovery = re.search(r"recover|retry|ocr|restore|rebuild|request|补|重试|复查|重建|恢复|申请|重新", text, re.I)
        if not re.search(reason, text, re.I) or not recovery:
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
    report = {"errors": errors, "warnings": warnings, "citations_checked": 0,
              "artifacts_checked": 0, "artifact_records_checked": 0}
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
        result = read_object(output_file(out, "result.json"))
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"invalid result.json: {exc}")
    else:
        validate(result, contract, "$", errors)
        if "case_id" in case and "case_id" in result and case["case_id"] != result["case_id"]:
            warnings.append("case_id mismatch with case.json")
        sources = None
        try:
            index = read_object(work / "kb_index.json")
            if case.get("case_id") is not None and case["case_id"] != index.get("case_id"):
                warnings.append("index case_id differs from case.json, rebuild before relying on checks")
            sources = {doc["path"]: doc for doc in index["files"]}
            citations = citation_checks(result, sources, warnings)
            report["citations_checked"] = len(citations)
            version_checks(result, index, sources, citations, warnings)
            coverage_checks(result, index, warnings, out)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            warnings.append(f"incomplete index check: {exc}")
        report["artifacts_checked"], report["artifact_records_checked"] = artifact_checks(
            result, out, sources, warnings)
    report["ok"] = not errors
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    report = check(args.out, args.case, args.work)
    try:
        work = args.work.resolve()
        if any(work.is_relative_to(p.resolve()) for p in (
                args.out, args.case.parent, Path("/input"), Path("/app/output"))):
            raise OSError("choose a separate work directory")
        work.mkdir(parents=True, exist_ok=True)
        # Replace atomically without following links.
        with tempfile.NamedTemporaryFile("w", dir=work, encoding="utf-8", errors="backslashreplace", delete=False) as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        Path(f.name).replace(work / "delivery_check.json")
    except (OSError, ValueError, RuntimeError) as exc:
        report["warnings"].append(f"cannot save work report: {exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
