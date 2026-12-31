"""Read-only result checks. The only write is a diagnostic report in --work."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata


REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields",
            "required_result_fields", "required_json_fields")
OPTIONAL = ("optional", "optional_fields")
WRAPPERS = ("result.json", "/app/output/result.json", "result_json", "result_schema",
            "json_schema", "schema")
TYPES = {"string": str, "object": dict, "array": list, "boolean": bool,
         "integer": int, "number": (int, float), "null": type(None)}
ALIASES = {"str": "string", "dict": "object", "list": "array", "bool": "boolean",
           "int": "integer", "float": "number", "字符串": "string", "数组": "array",
           "对象": "object", "整数": "integer", "布尔": "boolean", "数字": "number"}


def declarations(rows, required):
    """Accept names, field descriptors or a name-to-specification mapping."""
    if isinstance(rows, dict):
        entries = rows.items()
    elif isinstance(rows, list):
        entries = []
        for item in rows:
            if isinstance(item, dict):
                key = next((item[k] for k in ("name", "field", "key", "field_name") if k in item), None)
                if key is None and len(item) == 1:
                    entries.extend(item.items())
                else:
                    entries.append((key, item))
            elif isinstance(item, str):
                key, _, kind = item.partition(":")
                entries.append((key, kind.strip()))
    else:
        return
    for name, spec in entries:
        if not isinstance(name, str):
            continue
        name = name.strip()
        flags = spec if isinstance(spec, dict) else {}
        optional = (spec is False or name.endswith("?") or flags.get("optional") is True
                    or flags.get("required") is False
                    or isinstance(spec, str) and re.search(r"\boptional\b|可选", spec, re.I))
        name = name.rstrip("?")
        if re.fullmatch(r"[\w$][\w$.-]*", name):
            yield name, spec, not optional and (required or flags.get("required") is True)


def rules(contract, root=True):
    """Return field -> (spec, required). Respect JSON Schema's optional properties."""
    if isinstance(contract, list):
        return {k: (v, req) for k, v, req in declarations(contract, True)}
    if not isinstance(contract, dict):
        return {}
    explicit = any(isinstance(contract.get(k), (list, dict)) for k in REQUIRED)
    fields = {}
    if not explicit and not any(k in contract for k in ("properties", "fields")):
        if not root:
            return {}
        for key in WRAPPERS:
            if isinstance(contract.get(key), (dict, list)):
                return rules(contract[key])
        if contract.get("type") == "object" and not any(k in contract for k in OPTIONAL):
            return {}
        skip = set(OPTIONAL) | {"$schema", "description", "example", "examples", "instructions",
                                "artifacts", "additionalProperties", "field_types", "types"}
        # A flat, typed field map is common. Free-form instructions and filenames
        # beside it are not necessarily additional required result fields.
        plain = {k: v for k, v in contract.items() if k not in skip and (
            type_names(v) or isinstance(v, dict) and v.get("required") is True)}
        fields.update({k: (v, req) for k, v, req in declarations(plain, True)})
    for key in ("properties", "fields", "field_types", "types", *OPTIONAL, *REQUIRED):
        default = key in REQUIRED or (key == "fields" and not explicit)
        for k, spec, req in declarations(contract.get(key), default):
            previous, was_required = fields.get(k, (contract.get(k), False))
            if previous and not type_names(spec) and (type_names(previous) or not spec):
                spec = previous
            fields[k] = (spec or previous, req or was_required)
    return fields


def contract_fields(contract):
    return [k for k, (_, req) in rules(contract).items() if req]


def type_names(spec):
    kind = spec.get("type") if isinstance(spec, dict) else spec
    if isinstance(kind, str):
        kind = re.split(r"[|/]", kind)
    elif not isinstance(spec, dict) or not isinstance(kind, list):
        return set()
    names = set()
    for part in kind:
        if not isinstance(part, str):
            return set()
        part = part.strip().lower()
        name = ALIASES.get(part, part)
        if name not in TYPES:
            return set()  # Unfamiliar prose is not a type constraint.
        names.add(name)
    if isinstance(spec, dict) and spec.get("nullable") is True:
        names.add("null")
    return names


def placeholder(value):
    if isinstance(value, str):
        return bool(re.fullmatch(r"(?:todo|tbd|placeholder|fill[_ ]?me|待填(?:写)?|待补充|占位符?|"
                                 r"\.{3,}|…+|<[^<>]+>|\{\{[^{}]+\}\})?", value.strip(), re.I))
    return isinstance(value, list) and bool(value) and all(placeholder(v) for v in value)


def check_contract(value, spec, errors, path="$", required=True):
    types = type_names(spec) if path != "$" else set()
    if required and (placeholder(value) or (value is None and "null" not in types)):
        errors.append(f"placeholder {path}")
        return
    if types and not any(isinstance(value, TYPES[t]) and
                         (t not in ("integer", "number") or not isinstance(value, bool))
                         for t in types):
        errors.append(f"type_conflict {path} expected {'|'.join(sorted(types))}")
        return
    if isinstance(value, dict):
        for name, (child, req) in rules(spec, path == "$").items():
            if name not in value:
                if req:
                    errors.append(f"missing_required {path}.{name}")
            else:
                check_contract(value[name], child, errors, f"{path}.{name}", req)
    elif isinstance(value, list) and isinstance(spec, dict) and isinstance(spec.get("items"), dict):
        for n, child in enumerate(value):
            check_contract(child, spec["items"], errors, f"{path}[{n}]", False)


def norm(text):
    # Retain decimals, comparison operators and signs in scientific claims.
    return "".join(unicodedata.normalize("NFKC", str(text)).casefold().split())


def matches(quote, full):
    if not quote.strip(".… \t\r\n"):
        return False
    start = 0
    for part in re.split(r"\.{3,}|…+", quote):
        fragment = norm(part)
        pos = full.find(fragment, start)
        if pos < 0:
            return False
        start = pos + len(fragment)
    return True


PATHS = {"path", "paths", "file", "files", "filename", "file_name", "file_path", "source",
         "sources", "source_path", "source_file", "source_files", "relative_path", "document",
         "document_path", "doc_path", "evidence", "citation", "来源", "文件", "路径", "来源文件"}
QUOTES = {"quote", "quotes", "quotation", "snippet", "excerpt", "source_quote", "evidence_quote",
          "text_quote", "original_text", "verbatim", "原文", "原文片段", "引文"}
ANN_IDS = {"annotation_id", "annotation_ids", "source_annotation_id", "source_annotation_ids",
           "annot_id", "annot_ids", "批注ID"}


def strings(value):
    for part in value if isinstance(value, list) else [value]:
        if isinstance(part, str):
            yield part


def first(row, keys, default=None):
    return next((row[k] for k in keys.split() if row.get(k) is not None), default)


def line_range(node, inherited):
    raw = first(node, "line line_number line_start start_line 行号")
    if raw is None:
        return inherited
    m = re.fullmatch(r"[Ll]?(\d+)(?:\s*[-–:]\s*[Ll]?(\d+))?", str(raw).strip())
    if m:
        end = first(node, "end_line line_end", m[2] or m[1])
        if str(end).lstrip("Ll").isdigit():
            return int(m[1]), int(str(end).lstrip("Ll"))


def check_sources(result, index, warnings, out=None):
    files = {f["path"]: f for f in index["files"]}
    directories = {d["path"] for d in index.get("directories", [])}
    anns = {a["id"]: a for a in index.get("annotations", [])}
    pages = {(path, str(p["page"])): norm(p.get("text", ""))
             for path, f in files.items() for p in f.get("pages", [])}
    # HTML line numbers refer to the saved source. Visible text and decoded
    # structured records may contain a quote split by tags or escape sequences.
    lines = {p: (f["text"].split("\n") if "paragraph_count" in f else
                 f.get("raw_text", f.get("text", "")).splitlines())
             for p, f in files.items() if not f.get("pages")}
    corpus = {p: " ".join(norm(f.get(k, "")) for k in ("text", "decoded_text"))
              for p, f in files.items()}
    for p in files:
        if not corpus[p].strip():
            corpus[p] = " ".join(t for (path, _), t in pages.items() if p == path)
    line_quotes, comments = {}, {}
    for a in anns.values():
        path = a["path"]
        key = (path, str(a.get("page")))
        comment = norm(a.get("comment") or "")
        if comment:
            comments.setdefault(path, []).append(comment)
        text = norm(a.get("quote") or "")
        if not text:
            continue
        if path in corpus and text not in corpus[path]:
            corpus[path] += " " + text
        if key in pages and text not in pages[key]:
            pages[key] += " " + text
        if a.get("line"):
            line_quotes.setdefault((path, str(a["line"])), []).append(text)

    def at_line(p, span, quote):
        start, end = span
        if not 1 <= start <= end <= len(lines[p]):
            return False
        return (matches(quote, norm("\n".join(lines[p][start-1:end]))) or
                any(matches(quote, text) for text in line_quotes.get((p, str(start)), [])))

    def resolve(raw):
        if "://" in raw or raw.startswith("/app/"):
            return None
        name = re.sub(r"^(?:/input/|\./)", "", raw.strip().replace("\\", "/"))
        if name in files:
            return name
        name = re.split(r"#|:(?:L|p)?\d+\b", name)[0]
        if name in files:
            return name
        if "/" not in name:
            choices = [k for k in files if k.endswith("/" + name)]
            if len(choices) == 1:
                return choices[0]
            if choices:
                warnings.append(f"ambiguous_file {name}")
                return None
        if (name not in directories and name not in ("result.json", "knowledge_notes.md") and
                re.search(r"\.[a-zA-Z0-9]{1,9}$", name) and
                not (out and local_file(out, name))):
            warnings.append(f"unknown_file {name}")
        return None

    def visit(node, scope=(), page=None, span=None, parent_marks=()):
        if isinstance(node, list):
            for child in node:
                visit(child, scope, page, span, parent_marks)
        if not isinstance(node, dict):
            return
        refs = [s for k, val in node.items() if k in PATHS for s in strings(val)]
        paths = {p for s in refs for p in [resolve(s)] if p}
        linked = []
        for k, val in node.items():
            if k in ANN_IDS:
                for aid in strings(val):
                    if aid in anns:
                        linked.append(anns[aid])
                    else:
                        warnings.append(f"unknown_annotation {aid}")
        if not paths and not set(node).intersection(ANN_IDS):
            linked = parent_marks
        by_id = {a["path"] for a in linked}
        if paths and by_id and paths.isdisjoint(by_id):
            warnings.append(f"annotation_source_mismatch {sorted(paths)} vs {sorted(by_id)}")
        if (paths or by_id) and (paths or by_id) != scope:
            page = span = None
        scope = paths or by_id or scope
        if len(refs) == 1 and paths and refs[0] not in files:
            fragment = re.search(r"[#:]([Lp]|page=)(\d+)(?:-L?(\d+))?$", refs[0], re.I)
            if fragment:
                if fragment[1].lower() == "l":
                    span = int(fragment[2]), int(fragment[3] or fragment[2])
                else:
                    page = fragment[2]
        page = first(node, "page physical_page 页码", page)
        span = line_range(node, span)
        if len(linked) == 1:
            a = linked[0]
            if page is None:
                page = a.get("page")
            elif a.get("page") is not None and str(page) != str(a["page"]):
                warnings.append(f"page_mismatch {a['id']} {page} vs {a['page']}")
            if not span and a.get("line"):
                span = a["line"], a.get("end_line", a["line"])
            if span and a.get("line") is not None and str(span[0]) != str(a["line"]):
                warnings.append(f"line_mismatch {a['id']} L{span[0]} vs L{a['line']}")
            for k in ("row", "pointer", "paragraph", "column"):
                if node.get(k) is not None and a.get(k) is not None and str(node[k]) != str(a[k]):
                    warnings.append(f"{k}_mismatch {a['id']} {node[k]} vs {a[k]}")
            r, expected = node.get("rect"), a.get("rect")
            if (isinstance(r, list) and isinstance(expected, list) and len(r) == len(expected) == 4
                    and all(isinstance(v, (int, float)) for v in r + expected)
                    and max(abs(x - y) for x, y in zip(r, expected)) > 2):
                warnings.append(f"rect_mismatch {a['id']}")
        if len(scope) == 1:
            p = next(iter(scope))
            digest = node.get("sha256")
            if isinstance(digest, str) and files[p].get("sha256") and digest.lower() != files[p]["sha256"]:
                warnings.append(f"hash_mismatch {p}")
            source_hash = node.get("source_sha256")
            if source_hash and files[p].get("sha256") and str(source_hash).lower() != files[p]["sha256"]:
                warnings.append(f"source_hash_mismatch {p}")
            if page is not None and files[p].get("pages") and (p, str(page)) not in pages:
                warnings.append(f"unknown_page {p} p.{page}")
            if span and p in lines and not 1 <= span[0] <= span[1] <= len(lines[p]):
                warnings.append(f"line_mismatch {p} L{span[0]}-{span[1]} out of range")
        for k, val in node.items():
            if k in QUOTES:
                for q in strings(val):
                    if not norm(q):
                        continue
                    if not scope:
                        warnings.append(f"unlocated_quote {q[:90]}")
                    candidates = sorted(scope) or (p for p in files if files[p].get("role") != "control")
                    found = [p for p in candidates if p in corpus and matches(q, corpus[p])]
                    if not found:
                        if any(matches(q, text) for p in scope or comments for text in comments.get(p, [])):
                            warnings.append(f"comment_only_quote {sorted(scope)} {q[:90]}")
                        else:
                            warnings.append(f"quote_not_found {sorted(scope)} {q[:90]}")
                    elif page is not None and all((p, str(page)) in pages and
                            not matches(q, pages[p, str(page)]) for p in found):
                        warnings.append(f"page_mismatch {found} p.{page} {q[:90]}")
                    elif span and all(p in lines and not at_line(p, span, q) for p in found):
                        warnings.append(f"line_mismatch {found} L{span[0]}-{span[1]} {q[:90]}")
                    elif len(linked) == 1 and linked[0].get("quote") and not matches(q, norm(linked[0]["quote"])):
                        warnings.append(f"annotation_quote_mismatch {linked[0]['id']} {q[:90]}")
            if isinstance(val, (dict, list)):
                if k in {"metadata", "metadata_records", "metadata_links", "pages", "fields", "attributes"}:
                    # File inventory annotation_ids enumerate the file's marks, not the
                    # anchors of a frontmatter block or a separate catalogue record.
                    visit(val, scope)
                else:
                    visit(val, scope, page, span, linked)

    visit(result)


def records(node, label=""):
    """Keep a label on records in arrays, including free-text log entries."""
    if isinstance(node, dict):
        yield label, node
        for k, val in node.items():
            if isinstance(val, (dict, list)):
                yield from records(val, k)
    elif isinstance(node, list):
        for val in node:
            yield from records(val, label)
    elif isinstance(node, str):
        yield label, {"entry": node}


def json_text(value):
    return json.dumps(value, ensure_ascii=False).replace("\\\\", "/")


def has_recovery(row):
    for key, value in row.items():
        if re.search(r"recovery|remedy|retry|next_(?:step|action)|fallback|恢复|补救|下一步", key, re.I):
            if value and not placeholder(value) and not isinstance(value, bool):
                return True
    return re.search(r"request |authori[sz]|retry|re-?export|inspect|obtain |manual|cannot restore|"
                     r"申请|授权|人工|复核|重试|重导|重新|无法恢复|不可恢复|待补|需提供",
                     json_text(list(row.values())), re.I)


def mentions(text, path):
    return re.search(r"(?<![\w./-])(?:/input/|\./)?" + re.escape(path) + r"(?![\w/-])", text)


def check_disclosures(result, index, warnings):
    """A filename such as scan.pdf or copies/paper.pdf is not a disposition."""
    rows = []
    for label, node in records(result):
        short = {k: v for k, v in node.items() if not isinstance(v, dict)
                 and not (isinstance(v, list) and any(isinstance(x, (list, dict)) for x in v))}
        text = label + " " + json_text(short)
        rows.append((text, first(short, "page physical_page 页码"), has_recovery(short)))
    for group in index.get("duplicates", []):
        members = sorted(group["paths"], key=len, reverse=True)
        disclosed = set()
        for text, _, _ in rows:
            terms, mentioned = text, set()
            for ref in members:
                if mentions(terms, ref):
                    mentioned.add(ref)
                    terms = terms.replace(ref, "")
            if re.search(r"dupli|copy|copies|dedup|identical|重复|同哈希|副本|去重|同一份", terms, re.I):
                disclosed.update(mentioned)
        missing = sorted(set(members) - disclosed)
        if missing:
            warnings.append(f"unreported_duplicate {missing} in {group['paths']}")
    for issue in index.get("issues", []):
        code, path = issue.get("code", ""), issue.get("path", "")
        if not path or not re.search(r"encrypt|damag|no_text|scan|unavail|unread|unsupported|"
                                     r"skip|error|denied|corrupt|fail|unanchored|repaired", code, re.I):
            continue
        terms = r"scan|no.text|empty.page|blank|ocr|扫描|无文本|空页|无文字" if re.search(
            r"scan|no_text", code, re.I) else (
            r"encrypt|password|加密|密码" if "encrypt" in code else
            r"unread|skip|damag|corrupt|unavail|denied|unsupported|error|fail|invalid|unanchored|repaired|"
            r"损坏|跳过|无法|不可|失败|异常|缺失|不支持|权限|锚点|修复")
        related = [(text.replace(path, ""), remedy) for text, page, remedy in rows
                   if mentions(text, path) and (page is None or "page" not in issue or str(page) == str(issue["page"]))]
        ref = f"{path} {code} {issue.get('page', '')}".strip()
        if not any(re.search(terms, text, re.I) for text, _ in related):
            warnings.append(f"unreported_issue {ref}")
        if not any(remedy for _, remedy in related):
            warnings.append(f"missing_recovery_boundary {ref}")


def check_link(row, warnings):
    """Flag missing two-sided support; no attempt to judge research meaning."""
    left = first(row, "source from source_id from_id from_note src left 起点")
    right = first(row, "target to target_id to_id to_note dst right 终点")
    if left is None and right is None:
        return
    support = set()
    for key, value in row.items():
        if key in ANN_IDS or re.search(r"evidence|anchor|citation|support|证据|锚点", key, re.I):
            if isinstance(value, dict):
                if any(a in value and b in value for a, b in (
                        ("source", "target"), ("from", "to"), ("left", "right"))):
                    value = list(value.values())
                elif set(value) & ANN_IDS:
                    value = [s for k in value if k in ANN_IDS for s in strings(value[k])]
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, dict) and set(item) & ANN_IDS:
                    support.update(json_text(s) for k in item if k in ANN_IDS for s in strings(item[k]) if s)
                elif item and not placeholder(item):
                    support.add(json_text(item))
    reason = json_text([row[k] for k in ("basis", "type", "reason", "rationale", "依据", "理由") if k in row])
    generic = re.search(r"shared[_ -]?(?:term|word|keyword|tag)|keyword[_ -]?overlap|"
                        r"(?:同一|共有|共享|相同)(?:一个|单个)?(?:泛词|关键词|标签|术语)|关键词重合", reason, re.I)
    why = first(row, "basis reason rationale explanation 依据 理由")
    if (left in (None, "") or right in (None, "") or left == right or len(support) < 2
            or generic or not why or placeholder(why)):
        warnings.append(f"unsubstantiated_link {left} -> {right} (check both anchors and rationale)")


def local_file(root, name):
    """Never dereference paths outside the requested output tree."""
    try:
        root = root.resolve()
        name = str(name).replace("\\", "/").removeprefix("/app/output/")
        if name.startswith("//") or ".." in Path(name).parts:
            return None
        path = root / name
        if not path.is_relative_to(root):
            return None
        path = path.resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    except (ValueError, RuntimeError, OSError):
        pass
    return None


def check_deliverables(result, out, warnings):
    notes = local_file(out, "knowledge_notes.md")
    if not notes or not notes.stat().st_size:
        warnings.append("missing_knowledge_notes")
    for label, node in records(result):
        if label in {"links", "knowledge_links", "edges", "relations", "relationships", "关联", "知识关联"}:
            check_link(node, warnings)
            continue
        action = first(node, "action operation 操作", "")
        expected = first(node, "target_sha256 restored_sha256 destination_sha256")
        if not (action or expected):
            continue
        status = str(first(node, "status outcome 状态", ""))
        name = first(node, "target target_path destination restored_path output_path 目标")
        if re.search(r"fail|skip|blocked|pending|not_done|失败|跳过|待处理|未完成", status, re.I):
            if not has_recovery(node):
                warnings.append(f"missing_recovery_boundary {action} {name or node.get('source', '')}")
            continue
        if not isinstance(name, str) or not (expected or re.search(
                r"copy|recover|restore|write|export|复制|恢复|写入|导出", str(action), re.I)):
            continue
        path = local_file(out, name)
        if not path:
            warnings.append(f"missing_target {name}")
            continue
        if not expected:
            warnings.append(f"missing_target_hash {name}")
            continue
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(block)
        if h.hexdigest() != str(expected).lower():
            warnings.append(f"target_hash_mismatch {name}")
        if re.fullmatch(r"copy|restore_copy|exact_copy|复制|原样恢复", str(action), re.I):
            source = node.get("source_sha256")
            if source and h.hexdigest() != str(source).lower():
                warnings.append(f"copy_hash_mismatch {name}")


def invalid_constant(value):
    raise ValueError(f"invalid constant {value}")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_constant)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("out", "case", "work"):
        cli.add_argument("--" + flag, type=Path, required=True)
    args = cli.parse_args()
    errors, warnings = [], []
    try:
        result = read_json(args.out / "result.json")
        if not isinstance(result, dict):
            errors.append("type_conflict result.json expected object")
        elif result.get("case_id") in (None, [], {}) or placeholder(result["case_id"]):
            errors.append("missing case_id or placeholder")
    except (ValueError, OSError, RecursionError) as e:
        result = None
        errors.append(f"invalid result.json {e}")
    if isinstance(result, dict):
        try:
            case = read_json(args.case)
            if "case_id" in case and result.get("case_id") != case["case_id"]:
                warnings.append("case_id_mismatch")
            contract = case.get("output_contract")
            if not rules(contract):
                warnings.append("no_recognized_contract_fields")
            check_contract(result, contract, errors)
        except (ValueError, OSError, TypeError, AttributeError, RecursionError) as e:
            warnings.append(f"contract_unavailable {e}")
        try:
            check_deliverables(result, args.out, warnings)
        except (ValueError, OSError, TypeError, RecursionError) as e:
            warnings.append(f"artifact_check_unavailable {e}")
        try:
            index = read_json(args.work / "annotations_index.json")
            check_sources(result, index, warnings, args.out)
            check_disclosures(result, index, warnings)
        except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError) as e:
            warnings.append(f"index_unavailable {e}")
    report = {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    temp = None
    try:
        work, out, source = args.work.resolve(), args.out.resolve(), args.case.resolve()
        target = work / "delivery_check.json"
        protected = {out, Path("/app/output").resolve(), Path("/input").resolve()}
        protected.add(source.parent)
        if (target == source or work == source.parent or
                any(work.is_relative_to(folder) for folder in protected)):
            raise ValueError("--work must be separate from output and input")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=work, delete=False) as f:
            temp = Path(f.name)
            json.dump(report, f, indent=2, ensure_ascii=False)
        os.replace(temp, target)  # Never follows an existing report symlink or truncates a hard link.
    except (OSError, ValueError, RuntimeError) as e:
        report["warnings"].append(f"report_unavailable {e}")
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
