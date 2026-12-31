"""Check the supplied delivery in place. Only the work directory receives a report."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple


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
                name = field.get("name") or field.get("field") or field.get("key") or field.get("field_name")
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
            # Some work orders separate the required name list and the type map.
            for field in ("field_types", "types"):
                mapping = spec.get(field)
                if not isinstance(mapping, dict) or type_names(declared[k]):
                    continue
                names = type_names(mapping.get(k))
                if names:
                    previous = declared[k] if isinstance(declared[k], dict) else {}
                    declared[k] = dict(previous, type=names)
        return list(required), declared
    if nested is not None:
        return nested, {**fields, **props}
    if "properties" in spec or not top and not fields:
        return [], props
    if not fields and "fields" not in spec:
        # A schema with only constraints or annotations declares no keys.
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
    # Keep unit case and superscripts distinct (mM/mm, m²/m2).
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"(?<=[a-z])[-‐]\s*\n\s*(?=[a-z])", "", text)
    text = text.translate(str.maketrans("“”‘’‐‑", "\"\"''--"))
    # Tolerate layout changes but do not join digits or turn "not able" into "notable".
    text = re.sub(r"[\u00ad\u200b\ufeff]", "", text)
    return re.sub(r"(?<![A-Za-z0-9])\s+|\s+(?![A-Za-z0-9])", "", " ".join(text.split()))


def first(obj, *keys):
    return next((obj[k] for k in keys if isinstance(obj.get(k), str) and obj[k].strip()), "")


def input_name(path):
    return path.replace("\\", "/").removeprefix("/input/").removeprefix("./")


def span_of(value):
    match = re.fullmatch(r"(?:[pPlL]\.?\s*)?(\d{1,12})(?:\s*[-–]\s*[pPlL]?(\d{1,12}))?", str(value).strip())
    return (int(match[1]), int(match[2] or match[1])) if match else None


def located_match(ref, rows, needle, label, warnings):
    """Intersect all coordinates before testing the quote, including CSV/XLSX cells."""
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
        # Multi-line CSV fields are recorded on the first physical line of the record.
        rows = [original[r["row_start"] - 1] if r.get("row_start") else r for r in rows]
        return any(item.get("cell") == cell and needle in normalize(item["text"])
                   for r in rows for item in r.get("cells", [r]))
    if not selected:
        warnings.append(f"{label}: missing checkable page/line or cell")
    return needle in normalize("\n".join(r["text"] for r in rows))


class Citation(NamedTuple):
    label: str
    cid: str
    path: str
    quote: str
    qid: str
    counted: bool


def identifier(obj, *keys):
    return next((str(obj[k]) for k in keys if type(obj.get(k)) in (str, int)), "")


def citation_checks(result, sources, source_digest, warnings):
    """Check the indexed coordinates and verify the bytes backing the snapshot."""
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
        is_evidence = re.search(r"(?:evidence|citations?|引用|证据)(?:\[\d+\]|\.[\w-]+)?$", label, re.I)
        if (quote or is_evidence) and sources.get(path, {}).get("role") == "control":
            warnings.append(f"{label}: control file {path}, cannot support a scientific claim")
        if not quote:
            if (path and is_evidence and not isinstance(obj.get("source"), dict)
                    and not label.endswith((".source", ".location", ".locator"))):
                warnings.append(f"{label}: check missing quote for {path}")
            continue
        if path not in sources:
            warnings.append(f"{label}: unknown file {path!r}, check source path")
            continue
        doc = sources[path]
        cid = identifier(obj, "evidence_id", "citation_id", "id")
        if not cid and re.search(r"\.(evidence|citations|证据)\.[\w-]+$", label, re.I):
            cid = label.rsplit(".", 1)[1]
        counted = not (obj.get("duplicate_of") or obj.get("counted") is False or
                       obj.get("independent") is False)
        qid = identifier(obj, "question_id", "qid", "问题编号")
        citations.append(Citation(label, cid, path, normalize(quote), qid, counted))
        source_digest(path)
        sha = first(ref, "sha256", "source_sha256").lower()
        if not sha or sha != doc.get("sha256"):
            warnings.append(f"{label}: sha256 mismatch or missing for {path}")
        version = str(ref.get("version") or "")
        known = [doc.get("version", ""), *doc.get("version_hints", [])]
        if not version or (doc.get("version") != "unknown" and not any(
                normalize(v).casefold() == normalize(version).casefold() for v in known)):
            warnings.append(f"{label}: check version {version!r} against source and notes for {path}")
        rows = doc.get("lines", [])
        needle = normalize(quote)
        matches = needle and located_match(ref, rows, needle, label, warnings)
        if doc.get("type") == "pdf" and ref.get("page") is None:
            warnings.append(f"{label}: check missing PDF page for {path}")
        if doc.get("type") == "xlsx" and not (ref.get("sheet") and ref.get("cell")):
            warnings.append(f"{label}: check missing XLSX sheet/cell for {path}")
        if matches:
            continue
        if path not in cache:
            cache[path] = normalize("\n".join(r["text"] for r in rows))
        if needle and needle in cache[path]:
            warnings.append(f"{label}: quote exists in {path} but check page/line or sheet/cell")
        else:
            warnings.append(f"{label}: quote not found in full text of {path}, verify against source")
    return citations


def version_rank(doc):
    """Order comparable labels only to flag candidates for human review."""
    label = doc.get("version", "")
    match = re.search(r"(?:\bv(?:er(?:sion)?)?|rev(?:ision)?|第|版本)[. _-]?(\d{1,12}(?:\.\d{1,12})*)", label, re.I)
    if match:
        return "numeric", tuple(int(n) for n in match[1].split("."))
    if re.search(r"old|draft|preprint|旧版|初稿|草稿", label, re.I):
        return "named", (0,)
    if re.search(r"new|revised|final|latest|新版|定稿|修订|终稿", label, re.I):
        return "named", (1,)
    return None, ()


ANSWER_KEYS = {"answer", "response", "回答", "答案"}
ANSWERS = {"answers", "responses", "qa", "qa_pairs", "question_answers", "问答", "回答列表"}


def answer_rows(result):
    """Support arrays, ID-keyed answers, and standalone answer objects."""
    seen = set()
    for label, obj in objects(result):
        if label not in seen and ANSWER_KEYS & obj.keys():
            yield label, identifier(obj, "question_id", "qid", "id", "问题编号"), obj
        for key in (key for key in obj if key in ANSWERS):
            group = obj[key]
            if isinstance(group, list):
                rows = [(f"{label}.{key}[{n}]", "", v) for n, v in enumerate(group)]
            elif isinstance(group, dict):
                rows = [(f"{label}.{key}.{k}", k, v) for k, v in group.items()]
            else:
                continue
            for name, fallback, answer in rows:
                seen.add(name)
                if isinstance(answer, str):
                    answer = {"answer": answer}
                if isinstance(answer, dict):
                    qid = identifier(answer, "question_id", "qid", "id", "问题编号") or fallback
                    yield name, qid, answer


def answer_sources(answers, citations, warnings):
    """Keep evidence cited by one answer from masking omissions in another."""
    known = {c.cid for c in citations if c.cid}
    found = False
    for label, qid, obj in answers:
        ids, explicit = set(), set()
        for _, child in objects(obj):
            for k, v in child.items():
                if k in ("evidence_ids", "citation_ids", "evidence_id", "citation_id",
                         "evidence", "citations", "refs", "证据"):
                    refs = {str(x) for x in (v if isinstance(v, list) else [v]) if type(x) in (str, int)}
                    ids.update(refs)
                    if k.endswith(("_id", "_ids")):
                        explicit.update(refs)
                if isinstance(v, str):
                    for group in re.findall(r"\[([^\[\]]+)\]", v):
                        ids.update(re.split(r"[\s,，、;；]+", group))
        missing = (explicit | {i for i in ids if re.fullmatch(r"[Ee]\d+", i)}) - known
        if missing:
            warnings.append(f"{label}: unresolved evidence ID(s): {', '.join(sorted(missing))}")
        linked = [c for c in citations if (c.cid and c.cid in ids) or c.label == label
                  or c.label.startswith(label + ".") or (qid and c.qid == qid)]
        if linked:
            found = True
            yield f"{label} {qid}".strip(), linked, obj
        elif not is_gap(obj) and first(obj, "answer", "response", "回答", "答案", "conclusion", "结论"):
            warnings.append(f"{label} {qid}: check missing evidence link for this answer")
    if not answers or (len(answers) == 1 and not found and not is_gap(answers[0][2])):
        groups = defaultdict(list)
        for c in citations:
            groups[c.qid].append(c)
        for qid, group in groups.items():
            yield f"$ {qid}".strip(), group, {}


def duplicate_checks(label, linked, answer, sources, warnings):
    """Several lines of one original can legitimately support different claims."""
    summary = first(answer, "answer", "response", "回答", "答案", "deduplication")
    if re.search(r"不重复计|不计为独立|仅计一|只计一|不另计|去重后|count(?:ed)? once|not independent",
                 summary, re.I):
        return
    groups = defaultdict(set)
    for c in linked:
        digest = sources[c.path].get("sha256")
        if digest and c.counted:
            groups[digest].add(c.path)
    for paths in groups.values():
        if len(paths) > 1:
            warnings.append(f"{label}: same hash across citations, count once: {', '.join(sorted(paths))}")


def version_checks(answers, index, sources, citations, warnings):
    related = {path: set(doc.get("related_paths", [])) for path, doc in sources.items()}
    for group in index.get("family_candidates", []):
        paths = group.get("paths", [])
        for path in paths:
            if path in related:
                related[path].update(paths)
    # Only a specific, applicable note can resolve a priority dispute. A different
    # quoted line from the same administration file must not mask an omission.
    notes = defaultdict(list)
    for note in index.get("administrative_notes", []):
        if sources.get(note["file"], {}).get("role") != "administration":
            continue
        for path in note.get("paths", []):
            if path in sources:
                notes[sources[path].get("sha256")].append(note)
    priority = re.compile(
        r"current|preferred|canonical|supersed|replac|retire|obsolete|priority|histor|archive|"
        r"采用|采信|为准|生效|当前|现行|主版|优先|追溯|替代|取代|作废|历史|存档|废止", re.I)
    for label, linked, answer in answer_sources(answers, citations, warnings):
        duplicate_checks(label, linked, answer, sources, warnings)
        paths = {c.path for c in linked}
        cited = {sources[p].get("sha256") for p in paths}
        missing = set()
        for path in sorted(paths):
            doc = sources[path]
            if doc.get("role") != "material":
                continue
            kind, rank = version_rank(doc)
            successors = doc.get("successors", [])
            newer, paired = [], False
            relevant = list(notes.get(doc.get("sha256"), []))
            for name in sorted(related[path]):
                peer = sources.get(name)
                if not peer or peer.get("role") != "material" or peer.get("sha256") == doc.get("sha256"):
                    continue
                other, value = version_rank(peer)
                if name in successors or (kind and other == kind and value > rank):
                    newer.append(name)
                    relevant.extend(notes.get(peer.get("sha256"), []))
                if peer.get("sha256") in cited:
                    paired = True
            if newer and not any(sources[n].get("sha256") in cited for n in newer):
                warnings.append(f"{label}: older version {path} cited alone; compare {', '.join(newer)} "
                                "and check administrative priority")
            stated = first(answer, "answer", "response", "回答", "答案", "status")
            if newer or paired or re.search(r"版本冲突|行政|主版|现行|新旧|采信|version.conflict", stated, re.I):
                rules = [n for n in relevant if priority.search(n["text"])] or relevant
                if not any(c.path == n["file"] and c.quote in normalize(n["text"]) for n in rules for c in linked):
                    missing.update(f"{n['file']} L{n['line']}" for n in rules)
        if missing:
            warnings.append(f"{label}: check missing administrative note: {', '.join(sorted(missing))}")


def regular_file(base, name):
    """Read only regular files below the chosen root. Do not follow links or junctions."""
    relative = Path(name.replace("\\", "/"))
    root = base.absolute()
    if relative.anchor:
        relative = relative.relative_to(root)
    if not relative.parts or ".." in relative.parts or ":" in str(relative):
        raise ValueError("unsafe path")
    path = root
    for part in ("", *relative.parts):
        path /= part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError("link or reparse point")
        if not info.st_mode & 0o444 or not os.access(path, os.R_OK):
            raise PermissionError("no read access")
        if os.name != "nt" and stat.S_ISDIR(info.st_mode) and (
                not info.st_mode & 0o111 or not os.access(path, os.X_OK)):
            raise PermissionError("directory traversal not allowed")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected regular file")
    return path


def output_file(out, name):
    return regular_file(out, name.replace("\\", "/").removeprefix("/app/output/"))


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def source_reader(root, sources, warnings, report):
    """Cache each physical input digest only during this invocation."""
    cache = {}

    def read(name):
        if name not in cache:
            try:
                cache[name] = digest(regular_file(root, name))
                report["sources_checked"] += 1
            except (OSError, ValueError) as exc:
                cache[name] = None
                warnings.append(f"source missing, unreadable or unsafe {name!r}: {exc}")
            doc = sources.get(name)
            if doc and doc.get("sha256") != cache[name]:
                warnings.append(f"source sha256 mismatch with index for {name}, rebuild and recheck quotes")
        return cache[name]
    return read


ARTIFACT_FIELDS = {"artifacts", "deliverables", "output_files", "outputs", "recovered_files", "产物"}


def artifact_records(result):
    """Also accept simple path lists, name-to-path maps and path-to-hash maps."""
    def path_like(value):
        return isinstance(value, str) and re.fullmatch(r"[^<>\n\r]+[.][a-zA-Z0-9]{1,12}", value)

    for label, obj in objects(result):
        yield label, obj
        for key, group in obj.items():
            if key not in ARTIFACT_FIELDS or not isinstance(group, (list, dict)):
                continue
            rows = enumerate(group) if isinstance(group, list) else group.items()
            for k, v in rows:
                if k in ("path", "file", "filename", "target", "target_path", "output_path", "source",
                         "source_file", "source_path", "input_path", "input", "sources"):
                    continue
                name = f"{label}.{key}[{k}]"
                if path_like(v):
                    yield name, {"target": v}
                elif path_like(k) and isinstance(v, str):
                    yield name, {"target": k, "target_sha256": v}
                elif path_like(k) and isinstance(v, dict) and not ({"path", "target", "file"} & v.keys()):
                    yield name, dict(v, target=k)


def artifact_checks(result, out, source_digest, warnings):
    checked, digests, declared, unverified = 0, {}, set(), {}
    for label, obj in artifact_records(result):
        if re.search(r"fail|skip|pending|planned|error|失败|跳过|未执行|待办|待恢复|计划",
                     first(obj, "status", "state", "result", "状态"), re.I):
            continue
        action = first(obj, "action", "operation", "操作")
        target = first(obj, "target_path", "output_path", "artifact_path", "target", "destination",
                       "restored_path", "recovered_path", "index_path", "catalog_path",
                       "destination_path", "目标路径", "产物路径")
        expected = first(obj, "target_sha256", "output_sha256", "artifact_sha256",
                         "after_sha256", "sha256_after").lower()
        if isinstance(obj.get("target"), dict):
            target = first(obj["target"], "path", "file", "filename")
            expected = expected or first(obj["target"], "sha256", "target_sha256").lower()
        if not target and (expected or re.search(
                r"\.(?:artifacts?|deliverables?|outputs?|output_files|recovered_files|rebuilt_index|产物)"
                r"(?:\[\d+\]|\.\w+)?$", label, re.I) or re.search(
                "restore|rebuild|copy|recover|export|index|catalog|恢复|重建|复制|导出|索引|目录", action, re.I)):
            target = first(obj, "path", "file", "filename")
        if not target:
            if expected:
                warnings.append(f"{label}: missing artifact path for target_sha256")
            if "source_sha256" in obj and not re.search(r"\.(?:additional_)?sources\[\d+\]$", label):
                path = input_name(first(obj, "source_path", "source_file", "input_path", "file", "path"))
                recorded = first(obj, "source_sha256").lower()
                if path and recorded and source_digest(path) != recorded:
                    warnings.append(f"{label}: source sha256 mismatch or unavailable for {path}")
            continue
        expected = expected or first(obj, "sha256").lower()
        source = first(obj, "source_path", "source_file", "source", "input_path", "来源路径", "源路径")
        before = first(obj, "source_sha256", "before_sha256", "sha256_before").lower()
        if isinstance(obj.get("source"), dict):
            source = first(obj["source"], "path", "file", "filename", "source_path")
            before = before or first(obj["source"], "sha256", "source_sha256").lower()
        source = input_name(source)
        copy = re.search(r"\bcopy\b|^restore$|byte.for.byte|原样|复制|恢复副本", action, re.I)
        original = None
        if source:
            original = source_digest(source)
            if not before or before != original:
                warnings.append(f"{label}: source sha256 mismatch or unavailable for {source}")
        elif before or copy:
            warnings.append(f"{label}: check missing source_path for {target}")
        for field in ("sources", "additional_sources"):
            if not isinstance(obj.get(field), list):
                continue
            for i, item in enumerate(obj[field]):
                if not isinstance(item, dict):
                    continue
                src = input_name(first(item, "source_path", "file", "path"))
                src_hash = first(item, "source_sha256", "sha256").lower()
                if src and source_digest(src) != src_hash:
                    warnings.append(f"{label}.{field}[{i}]: source sha256 mismatch or unavailable for {src}")
                elif src_hash and not src:
                    warnings.append(f"{label}.{field}[{i}]: check missing source_path")
        try:
            path = output_file(out, target)
            if path not in digests:
                digests[path] = digest(path)
        except (OSError, ValueError) as exc:
            warnings.append(f"{label}: artifact missing or unsafe {target!r}: {exc}")
            continue
        checked += 1
        actual = digests[path]
        if not expected:
            unverified[path] = (label, target)
        elif expected != actual:
            warnings.append(f"{label}: artifact sha256 mismatch or missing for {target} (actual {actual})")
        if expected:
            declared.add(path)
        if copy and original and original != actual:
            warnings.append(f"{label}: copy differs from source {source} -> {target}")
    for path, (label, target) in unverified.items():
        if path not in declared:
            warnings.append(f"{label}: artifact sha256 missing for {target} (actual {digests[path]})")
    return len(digests), checked


def coverage_checks(result, index, markdown, warnings):
    # Match each file against its own records. Global status alone cannot explain a skip.
    records = markdown.replace("\\", "/").splitlines()
    for label, obj in objects(result):
        values = {}
        for k, v in obj.items():
            if isinstance(v, list):
                if re.search(r"duplic|same.hash|重复|副本|去重", k, re.I):
                    records.extend(k + " " + " ".join(group).replace("\\", "/") for group in v
                                   if isinstance(group, list) and all(isinstance(p, str) for p in group))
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


GAP = re.compile(r"无依据|无证据|证据不足|缺证|待核|没有(?:相关|明确|充分)?(?:依据|证据)|"
                 r"未找到(?:相关)?(?:依据|证据)|no[ _-]?(?:evidence|support|basis)|"
                 r"insufficient|unsupported|not[ _-]?(?:found|supported)", re.I)
QUERY_KEYS = set("query queries query_text search_query search_queries search_terms terms keywords regex "
                 "expression search_expression 检索式 检索词 关键词 关键字 查询式 原式 扩展式".split())
SCOPE_KEYS = set("scope search_scope scope_checked searched_files files_searched checked_files searched_paths "
                 "checked_paths search_range searched_documents 范围 检索范围 排查范围 覆盖范围 已查文件".split())


def is_gap(obj):
    keys = ANSWER_KEYS | {"status", "certainty", "conclusion", "verdict", "result", "state", "结论", "状态"}
    return GAP.search(" ".join(str(v) for k, v in obj.items() if k in keys))


def gap_checks(result, answers, markdown, warnings):
    """Match a search log to its actual question, not to any gap in the case."""
    gaps = [row for row in answers if is_gap(row[2])]
    if not gaps:
        return
    logs, notes = defaultdict(list), defaultdict(list)
    ids = {qid for _, qid, _ in answers if qid}
    for _, obj in objects(result):
        ref = identifier(obj, "question_id", "qid", "id", "问题编号")
        if ref in ids:
            logs[ref].append(obj)
    if ids:
        pattern = re.compile(r"(?<![a-zA-Z0-9_-])(" + "|".join(re.escape(i) for i in sorted(ids)) +
                             r")(?![a-zA-Z0-9_-])")
        current = ""
        for line in markdown.splitlines():
            match = pattern.search(line)
            if match:
                current = match[1]
            elif line.startswith("#"):
                current = ""
            if current:
                notes[current].append(line)
        for key in ("operations", "searches", "search_log", "retrieval_log", "logs", "queries"):
            rows = result.get(key)
            if isinstance(rows, list):
                for entry in rows:
                    if isinstance(entry, str):
                        match = pattern.search(entry)
                        if match:
                            notes[match[1]].append(entry)
            elif isinstance(rows, dict):
                for qid in ids.intersection(rows):
                    logs[qid].append(rows[qid])
    for label, qid, obj in gaps:
        details = [obj, *logs[qid]]
        keys = {k.lower() for _, child in objects(details) for k, v in child.items()
                if (isinstance(v, str) and v.strip()) or (isinstance(v, (list, dict)) and v)}
        records = [v for _, child in objects(details) for k, v in child.items()
                   if isinstance(v, str) and k not in ("question", "prompt", "quote", "问题")]
        records.extend(notes[qid] if qid or len(answers) > 1 else [markdown])
        text = "\n".join(records)
        name = f"{label} {qid}".strip()
        if not keys.intersection(QUERY_KEYS) and not re.search(
                r"(?:检索式|检索词|关键词|搜索词|查询式|正则|原式|query|keywords?|regex|--search)"
                r"[为：:= \t]*(?:[^\s，。；：:=]|[a-z])", text, re.I):
            warnings.append(f"{name}: evidence gap, check search query")
        if not keys.intersection(SCOPE_KEYS) and not re.search(
                r"全库|全部可读|可读(?:材料|范围|文件|正文)|范围[为：:= \t]*[^\s，。；：:=]|"
                r"排查了|查遍|scope\s*[:=]?\s*\S|all (?:readable )?(?:files|documents)", text, re.I):
            warnings.append(f"{name}: evidence gap, check search scope")


DIMENSIONS = {
    "file_types": r'文件类型|文件格式|文档类型|file.?types?|file.?formats?|"type"',
    "metadata": r"元数据|著录字段|metadata|bibliograph",
    "directories": r"目录层级|目录结构|层级|空目录|目录树|director(?:y|ies)|folder|hierarchy|parent",
    "duplicates": r"重复|副本|同哈希|去重|duplicat|dedup|same.hash",
    "versions": r"版本|新旧|版次|version|revision",
    "permissions_and_sources": r'权限|访问限制|可读性|permission|access|"mode"',
}


def governance_checks(result, markdown, report, warnings):
    text = markdown + "\n" + json.dumps(result, ensure_ascii=False)
    missing = [k for k, pattern in DIMENSIONS.items() if not re.search(pattern, text, re.I)]
    if "permissions_and_sources" not in missing and not re.search(
            r"来源|源文件|原件|原路径|source|provenance|origin|\"(?:path|file)\"", text, re.I):
        missing.append("permissions_and_sources")
    report["governance_missing"] = missing
    # For isolated evidence or operation fragments, expose the checklist without
    # turning it into six irrelevant warnings about a report not yet supplied.
    if missing and (markdown or not result.keys() <= {"case_id", "evidence", "operations"}):
        warnings.append("six dimensions: review coverage of " + ", ".join(missing))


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
              "sources_checked": 0, "artifacts_checked": 0, "artifact_records_checked": 0}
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
        answers = list(answer_rows(result))
        markdown = ""
        try:
            markdown = output_file(out, "qa_report.md").read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            if answers or "inventory" in result:
                warnings.append("check missing qa_report.md")
        except (OSError, ValueError) as exc:
            warnings.append(f"cannot read qa_report.md: {exc}")
        sources = {}
        source_digest = source_reader(case_path.parent, sources, warnings, report)
        try:
            index = read_object(regular_file(work, "kb_index.json"))
            if case.get("case_id") is not None and case["case_id"] != index.get("case_id"):
                warnings.append("index case_id differs from case.json, rebuild before relying on checks")
            sources.update({doc["path"]: doc for doc in index["files"]})
            citations = citation_checks(result, sources, source_digest, warnings)
            report["citations_checked"] = len(citations)
            version_checks(answers, index, sources, citations, warnings)
            coverage_checks(result, index, markdown, warnings)
        except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError) as exc:
            warnings.append(f"incomplete index check: {exc}")
        report["artifacts_checked"], report["artifact_records_checked"] = artifact_checks(
            result, out, source_digest, warnings)
        gap_checks(result, answers, markdown, warnings)
        governance_checks(result, markdown, report, warnings)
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
        # Replace a work file atomically, without writing through stale links.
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
