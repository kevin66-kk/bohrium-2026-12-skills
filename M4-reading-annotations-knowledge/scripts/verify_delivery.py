"""Read-only result checks. The only write is a diagnostic report in --work."""

import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata


REQUIRED = ("required", "required_fields", "required_keys", "required_top_level_fields")
OPTIONAL = ("optional", "optional_fields")
WRAPPERS = ("result.json", "result_json", "result_schema", "json_schema", "schema")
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
        optional = (name.endswith("?") or flags.get("optional") is True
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
        plain = {k: v for k, v in contract.items() if k not in skip}
        fields.update({k: (v, req) for k, v, req in declarations(plain, True)})
    for key in ("properties", "fields", "field_types", "types", *OPTIONAL, *REQUIRED):
        default = key in REQUIRED or (key == "fields" and not explicit)
        for k, spec, req in declarations(contract.get(key), default):
            previous, was_required = fields.get(k, (contract.get(k), False))
            if not type_names(spec) and type_names(previous):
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
    return "".join(c for c in unicodedata.normalize("NFKC", str(text)).casefold() if c.isalnum())


def matches(quote, full):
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


def check_sources(result, index, warnings):
    files = {f["path"]: f for f in index["files"]}
    anns = {a["id"]: a for a in index.get("annotations", [])}
    pages = {(path, str(p["page"])): norm(p.get("text", ""))
             for path, f in files.items() for p in f.get("pages", [])}
    corpus = {path: norm(f.get("text", "")) for path, f in files.items()}
    for (path, _), text in pages.items():
        if not corpus[path]:
            corpus[path] = " ".join(t for (p, _), t in pages.items() if p == path)
    for a in anns.values():
        path = a["path"]
        key = (path, str(a.get("page")))
        text = norm(a.get("quote") or "")
        if path in corpus and text and text not in corpus[path]:
            corpus[path] += " " + text
        if key in pages and text and text not in pages[key]:
            pages[key] += " " + text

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
        if (name not in ("result.json", "knowledge_notes.md") and
                re.search(r"\.[a-zA-Z0-9]{1,9}$", name)):
            warnings.append(f"unknown_file {name}")
        return None

    def visit(node, scope=(), page=None):
        if isinstance(node, list):
            for child in node:
                visit(child, scope, page)
        if not isinstance(node, dict):
            return
        paths = {p for k, val in node.items() if k in PATHS for s in strings(val)
                 for p in [resolve(s)] if p}
        linked = []
        for k, val in node.items():
            if k in ANN_IDS:
                for aid in strings(val):
                    if aid in anns:
                        linked.append(anns[aid])
                    else:
                        warnings.append(f"unknown_annotation {aid}")
        by_id = {a["path"] for a in linked}
        if paths and by_id and paths.isdisjoint(by_id):
            warnings.append(f"annotation_source_mismatch {sorted(paths)} vs {sorted(by_id)}")
        scope = paths or by_id or scope
        page = node.get("page", node.get("physical_page", node.get("页码", page)))
        if len(linked) == 1:
            a = linked[0]
            if page is None:
                page = a.get("page")
            elif a.get("page") is not None and str(page) != str(a["page"]):
                warnings.append(f"page_mismatch {a['id']} {page} vs {a['page']}")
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
            if page is not None and files[p].get("pages") and (p, str(page)) not in pages:
                warnings.append(f"unknown_page {p} p.{page}")
        for k, val in node.items():
            if k in QUOTES:
                for q in strings(val):
                    if not norm(q):
                        continue
                    found = [p for p in scope or corpus if p in corpus and matches(q, corpus[p])]
                    if not found:
                        warnings.append(f"quote_not_found {sorted(scope)} {q[:90]}")
                    elif page is not None and all((p, str(page)) in pages and
                            not matches(q, pages[p, str(page)]) for p in found):
                        warnings.append(f"page_mismatch {found} p.{page} {q[:90]}")
                    elif len(linked) == 1 and linked[0].get("quote") and not matches(q, norm(linked[0]["quote"])):
                        warnings.append(f"annotation_quote_mismatch {linked[0]['id']} {q[:90]}")
            if isinstance(val, (dict, list)):
                visit(val, scope, page)

    visit(result)


def check_disclosures(result, index, warnings):
    """Match observations against the part of the result discussing their disposition."""
    records = []

    def collect(node, label=""):
        if isinstance(node, dict):
            short = {k: v for k, v in node.items() if not isinstance(v, dict)
                     and not (isinstance(v, list) and any(isinstance(x, (list, dict)) for x in v))}
            records.append(label + " " + json.dumps(short, ensure_ascii=False))
            for k, val in node.items():
                if isinstance(val, (dict, list)):
                    collect(val, k)
        elif isinstance(node, list):
            for val in node:
                collect(val, label)
        elif isinstance(node, str):
            records.append(label + " " + node)

    collect(result)
    for group in index.get("duplicates", []):
        refs = [*group["paths"], group.get("sha256")]
        if not any(re.search(r"dupli|copy|copies|dedup|重复|同哈希|副本|去重|同一份", s, re.I)
                   and any(v and v in s for v in refs) for s in records):
            warnings.append(f"unreported_duplicate {group['paths']}")
    for issue in index.get("issues", []):
        code, path = issue.get("code", ""), issue.get("path", "")
        if not path or not re.search(r"encrypt|damag|no_text|scan|unavail|unread|unsupported|"
                                     r"skip|error|denied|corrupt|fail", code, re.I):
            continue
        terms = r"scan|no.text|empty.page|blank|ocr|扫描|无文本|空页|无文字" if re.search(
            r"scan|no_text", code, re.I) else (
            r"encrypt|password|加密|密码" if "encrypt" in code else
            r"unread|skip|damag|corrupt|unavail|denied|unsupported|error|fail|recover|invalid|"
            r"损坏|跳过|无法|不可|失败|异常|缺失|不支持|恢复|权限")
        if not any(path in s and re.search(terms, s, re.I) for s in records):
            warnings.append(f"unreported_issue {path} {code} {issue.get('page', '')}".strip())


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
        elif "case_id" not in result or result["case_id"] is None or placeholder(result["case_id"]):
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
            index = read_json(args.work / "annotations_index.json")
            check_sources(result, index, warnings)
            check_disclosures(result, index, warnings)
        except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError) as e:
            warnings.append(f"index_unavailable {e}")
    report = {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    temp = None
    try:
        work, out, source = args.work.resolve(), args.out.resolve(), args.case.resolve()
        target = work / "delivery_check.json"
        if (out == work or out in work.parents or target == source or work == source.parent
                or (source.parent.name == "input" and source.parent in work.parents)):
            raise ValueError("--work must be separate from output and input")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=work, delete=False) as f:
            temp = Path(f.name)
            json.dump(report, f, indent=2, ensure_ascii=False)
        os.replace(temp, target)  # Never follows an existing report symlink or truncates a hard link.
    except (OSError, ValueError) as e:
        report["warnings"].append(f"report_unavailable {e}")
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
