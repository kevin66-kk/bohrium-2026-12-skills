"""Index supplied material without clipping extracted text. Flag extraction limitations."""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import zlib


def save_work(folder, name, value, protected):
    """Replace only a named work artifact. Never follow an existing file symlink."""
    folder = folder.resolve()
    for root in protected:
        root = root.resolve()
        if root == folder or root in folder.parents:
            raise ValueError("work path inside read-only area: " + str(root))
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w",
                                     encoding="utf-8", newline="\n") as tmp:
        temp = Path(tmp.name)
        try:
            json.dump(value, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.write("\n")
            tmp.close()
            temp.replace(folder / name)
        finally:
            tmp.close()
            if temp.exists():
                temp.unlink()


TYPE_NAMES = {
    "str": "string", "text": "string", "dict": "object", "map": "object",
    "list": "array", "bool": "boolean", "int": "integer", "float": "number",
    **{t: t for t in ("string", "object", "array", "boolean", "integer", "number", "null")}
}


def contract_schema(contract):
    """Interpret declared field lists/maps and JSON Schema without guessing a domain schema."""
    if isinstance(contract, str):
        type_name = contract.strip().lower()
        if type_name in TYPE_NAMES:
            return {"type": TYPE_NAMES[type_name]}
        if re.fullmatch(r"(?:list|array)\[\w+\]", type_name):
            return {"type": "array", "items": contract_schema(type_name.split("[")[1][:-1])}
        return {}
    if isinstance(contract, list):
        contract = {"required_fields": contract}
    if not isinstance(contract, dict):
        return {}
    for key in ("result.json", "/app/output/result.json", "result_json", "json_schema",
                "result_schema", "schema"):
        if isinstance(contract.get(key), (list, dict)) and not any(
                k in contract for k in ("required", "required_fields", "properties", "fields")):
            return contract_schema(contract[key])

    props, required = {}, []
    declared = ("required", "required_fields", "required_keys", "required_top_level_fields",
                "required_top_level_keys", "required_result_fields", "required_output_fields",
                "required_result_keys")
    include = contract.get("must_include")
    if isinstance(include, list) and all(isinstance(s, str) and s.isidentifier() for s in include):
        declared += ("must_include",)
    has_required = any(isinstance(contract.get(k), (dict, list)) for k in declared)
    optional = contract.get("optional_fields", [])

    def attach(entries, default_required):
        if isinstance(entries, dict):
            pairs = entries.items()
        elif isinstance(entries, list):
            pairs = []
            for entry in entries:
                if isinstance(entry, str):
                    pairs.append((entry, {}))
                elif isinstance(entry, dict):
                    name = entry.get("name") or entry.get("field") or entry.get("key")
                    if name:
                        pairs.append((name, entry))
                    elif len(entry) == 1:
                        pairs.extend(entry.items())
        else:
            return
        for field, spec in pairs:
            if not isinstance(field, str) or not field.strip():
                continue
            meta = spec if isinstance(spec, dict) else {}
            need = meta.get("required")
            if not isinstance(need, bool):
                need = default_required and (not isinstance(optional, (dict, list)) or field not in optional)
            if need and field not in required:
                required.append(field)
            child = contract_schema(spec) if not isinstance(spec, list) else {}
            props.setdefault(field, {}).update(child)

    schema = {}
    datatype = contract.get("type")
    if isinstance(datatype, str) and datatype.lower() in TYPE_NAMES:
        schema["type"] = TYPE_NAMES[datatype.lower()]
    if isinstance(datatype, list) and all(isinstance(t, str) and t in TYPE_NAMES for t in datatype):
        schema["type"] = [TYPE_NAMES[t] for t in datatype]
    if contract.get("nullable") is True and isinstance(schema.get("type"), str):
        schema["type"] = [schema["type"], "null"]
    if isinstance(contract.get("items"), (str, dict)):
        schema["items"] = contract_schema(contract["items"])
    for key in declared:
        attach(contract.get(key), True)
    if has_required:
        attach({k: v for k, v in contract.items() if k in props and k not in declared}, False)
    attach(contract.get("properties"), False)
    attach(contract.get("fields"), not has_required)
    attach(contract.get("field_types"), False)
    attach(contract.get("optional_fields"), False)
    # A compact field -> type/description map, distinct from schema annotations.
    if not has_required and not any(k in contract for k in ("fields", "properties", "field_types")):
        metadata = set("""
            title name field key description type items enum format required nullable optional
            optional_fields version instructions notes constraints additionalProperties default
            minimum maximum minLength maxLength minItems maxItems pattern examples example
            $schema $id $ref $defs oneOf anyOf allOf definitions uniqueItems
            file filename path result_path output_path files artifacts required_files outputs
            required_sections evidence_requirements output_format schema_version must_include
            rubric scoring criteria guidance output_dir contract_version allowed_status
            required_artifacts artifact_paths deliverables
        """.split())
        fields = {k: v for k, v in contract.items() if k not in metadata}
        if fields and not ("type" in schema or "items" in schema):
            attach(fields, True)
    if props:
        schema.update(properties=props, required=required)
    return schema


def folded(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split()).replace("\u00ad", "")


def strict_json(text):
    def reject(value):
        raise ValueError("non-JSON number: " + value)
    return json.loads(text, parse_constant=reject)


def _pdf_tokens(data):
    """Use bytes for PDF strings, str for operators, names and numbers."""
    lexeme = re.compile(rb"%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\(|/[^][()<>/\s%]*|[\[\]]|[^][()<>/\s%]+")
    escape = re.compile(rb"\\([0-7]{1,3}|\r\n?|.)", re.S)
    trans = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
             b"\r\n": b"", b"\r": b"", b"\n": b""}
    pos = 0
    while pos < len(data):
        match = lexeme.search(data, pos)
        if not match:
            return
        raw, pos = match.group(), match.end()
        if raw == b"(":
            buf, depth = bytearray(), 1
            while pos < len(data) and depth:
                esc = escape.match(data, pos)
                if esc:
                    code, pos = esc[1], esc.end()
                    buf.extend(bytes([int(code, 8) % 256]) if code.isdigit() and code[0] < 56
                               else trans.get(code, code))
                else:
                    c = data[pos]
                    pos += 1
                    depth += (c == 40) - (c == 41)
                    if depth:
                        buf.append(c)
            if not depth:
                yield bytes(buf)
        elif raw.startswith(b"<") and raw != b"<<":
            digits = b"".join(raw[1:-1].split())
            yield bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
        elif not raw.startswith(b"%"):
            yield raw.decode("latin1")


def _pdf_cmap(data):
    cmap = {}
    for kind, block in re.findall(rb"beginbf(char|range)\b(.*?)endbf\1", data, re.S):
        tokens = iter(_pdf_tokens(block))
        for start in tokens:
            stop = next(tokens) if kind == b"range" else start
            dst = next(tokens)
            array = dst == "["
            count = int.from_bytes(stop, "big") - int.from_bytes(start, "big") + 1
            if count > 65536:
                raise ValueError("unsupported ToUnicode range")
            for i in range(count):
                code = (int.from_bytes(start, "big") + i).to_bytes(len(start), "big")
                value = next(tokens) if array else (int.from_bytes(dst, "big") + i).to_bytes(len(dst), "big")
                cmap[code] = value.decode("utf-16-be", "replace")
            if array:
                next(tokens)  # ]
    return cmap, sorted({len(k) for k in cmap if k}, reverse=True)


def _pdf_decode(raw, font):
    if font and font[1]:
        cmap, widths = font
        out, i = [], 0
        while i < len(raw):
            for n in widths:
                code = raw[i:i + n]
                if code in cmap:
                    out.append(cmap[code])
                    i += n
                    break
            else:
                out.append("\ufffd")
                i += min(widths)
        return "".join(out)
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", "replace")
    if raw.startswith(b"\x00") and len(raw) % 2 == 0:
        return raw.decode("utf-16-be", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _pdf_text(data, fonts, warnings):
    parts, args, inside, font = [], [], False, None
    for t in _pdf_tokens(data):
        if t == "BT":
            inside = True
        elif t == "Do":
            warnings.add("PDF external objects may contain images or additional text")
        elif not inside:
            continue
        elif isinstance(t, bytes) or t.startswith("/") or t in ("[", "]") or re.fullmatch(r"[+\-.\d]+", t):
            args.append(t)
            continue
        elif t == "Tf" and len(args) >= 2:
            font = fonts.get(args[-2])
        elif t in ("Tj", "TJ", "'", '"'):
            if t in ("'", '"'):
                parts.append("\n")
            for v in (args if t == "TJ" else args[-1:]):
                if isinstance(v, bytes):
                    parts.append(_pdf_decode(v, font))
                elif re.fullmatch(r"-\d+\.?\d*", v) and float(v) <= -120:
                    parts.append(" ")
        elif t in ("ET", "T*", "Tm", "TD", "Td"):
            if parts and parts[-1] != "\n":
                parts.append("\n")
            if t == "ET":
                inside = False
        args.clear()
    return "".join(parts).strip()


def pdf_fallback(data: bytes):
    """Best effort only. A missing page tree gives unverified block order."""
    warnings = {"PDF fallback: verify layout, font decoding and figure/table content against original"}
    if re.search(rb"/Encrypt\b", data):
        return [], ["Encrypted PDF: text unavailable"]
    objects, streams, fonts = {}, {}, {}
    for n, body in re.findall(rb"\b(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.S):
        pair = re.split(rb"\bstream[ \t]*(?:\r\n?|\n)", body, maxsplit=1)
        objects[n] = pair[0]
        if len(pair) == 2:
            streams[n] = pair[1].rsplit(b"endstream", 1)[0]
    if not objects:
        for i, (head, raw) in enumerate(re.findall(rb"(<<[^>]*>>\s*)?\bstream\r?\n(.*?)endstream", data, re.S)):
            key = str(i).encode()
            objects[key], streams[key] = head, raw

    def unpack(n):
        raw = streams.get(n, b"")
        filters = re.search(rb"/Filter\s*(\[[^]]*\]|/\w+)", objects.get(n, b""))
        try:
            for kind in re.findall(rb"/(\w+)", filters[1] if filters else b""):
                if kind in (b"FlateDecode", b"Fl"):
                    raw = zlib.decompress(raw)
                elif kind in (b"ASCII85Decode", b"A85"):
                    raw = base64.a85decode(raw.strip(), adobe=True)
                elif kind in (b"ASCIIHexDecode", b"AHx"):
                    raw = bytes.fromhex(raw.strip().rstrip(b">").decode())
                else:
                    raise ValueError("unsupported filter " + kind.decode())
            return raw
        except (ValueError, zlib.error) as exc:
            warnings.add("PDF stream decode failed: " + str(exc))
            return b""

    for n, head in list(objects.items()):
        first = re.search(rb"/First\s+(\d+)", head)
        if first and re.search(rb"/Type\s*/ObjStm\b", head):
            try:
                raw, start = unpack(n), int(first[1])
                ids = raw[:start].split()
                offsets = [start + int(i) for i in ids[1::2]] + [len(raw)]
            except ValueError:
                warnings.add("PDF object stream has invalid offsets")
                continue
            for key, left, right in zip(ids[::2], offsets, offsets[1:]):
                objects.setdefault(key, raw[left:right])

    ref = rb"(\d+)\s+\d+\s+R\b"

    def one(head, name):
        m = re.search(b"/" + name + rb"\s+" + ref, head)
        return m[1] if m else None

    def many(head, name):
        key = one(head, name)
        if key:
            array = objects.get(key, b"").strip()
            return re.findall(ref, array) if array.startswith(b"[") else [key]
        m = re.search(b"/" + name + rb"\s*\[([^]]*)\]", head)
        return re.findall(ref, m[1]) if m else []

    def font_table(resources):
        table = {}
        sources = objects.get(one(resources, b"Font"), resources)
        for alias, n in re.findall(rb"(/[^\s/<>]+)\s+" + ref, sources):
            cmap_id = one(objects.get(n, b""), b"ToUnicode")
            if cmap_id:
                if cmap_id not in fonts:
                    try:
                        fonts[cmap_id] = _pdf_cmap(unpack(cmap_id))
                    except (StopIteration, TypeError, ValueError, AttributeError, OverflowError):
                        fonts[cmap_id] = None
                        warnings.add("PDF ToUnicode decoding incomplete")
                table[alias.decode("latin1")] = fonts[cmap_id]
        return table

    pages, seen = [], set()

    def visit(n, resources=b""):
        if n in seen or n not in objects:
            warnings.add("unverified-page-order: broken page reference")
            return
        seen.add(n)
        head = objects[n]
        if b"/Resources" in head:
            resources = objects.get(one(head, b"Resources"), head)
        if re.search(rb"/Type\s*/Pages\b", head):
            before = len(pages)
            for child in many(head, b"Kids"):
                visit(child, resources)
            count = re.search(rb"/Count\s+(\d+)", head)
            if count and str(len(pages) - before).encode() != count[1]:
                warnings.add("unverified-page-order: page count mismatch")
        elif re.search(rb"/Type\s*/Page\b", head):
            ids = many(head, b"Contents")
            if any(i not in streams for i in ids):
                warnings.add("PDF page has missing content streams")
            raw = b"\n".join(unpack(i) for i in ids)
            pages.append(_pdf_text(raw, font_table(resources), warnings))

    root = next((one(h, b"Pages") for h in objects.values() if re.search(rb"/Type\s*/Catalog\b", h)), None)
    if root:
        try:
            visit(root)
        except RecursionError:
            warnings.add("unverified-page-order: excessive page nesting")
    if not pages:
        warnings.add("unverified-page-order: PDF page tree unavailable, use block numbers only")
        for n, head in objects.items():
            if re.search(rb"/Type\s*/Page\b", head):
                visit(n)
    if not pages:
        for n in streams:
            if re.search(rb"/(?:Image|Metadata|ObjStm|XRef|FontFile\w*)\b", objects[n]):
                continue
            raw = unpack(n)
            if re.search(rb"\bBT\b", raw):
                text = _pdf_text(raw, {}, warnings)
                if text:
                    pages.append(text)
    if not pages or any(not page for page in pages):
        warnings.add("PDF missing text on one or more pages: inspect original or obtain OCR")
    if any("\ufffd" in page for page in pages):
        warnings.add("PDF has unmapped glyphs")
    return pages, sorted(warnings)


def pdf_text(path, data):
    issues = []
    tool = shutil.which("pdftotext")
    if tool:
        try:
            proc = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                  capture_output=True, timeout=35, check=True)
            pages = proc.stdout.decode("utf-8").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            if proc.stderr.strip():
                issues.append(proc.stderr.decode("utf-8", errors="replace").strip())
            if any(page.strip() for page in pages):
                return pages, "pdftotext", issues
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            issues.append("pdftotext: " + str(exc))
    pages, warnings = pdf_fallback(data)
    issues.extend(warnings)
    return pages, "stdlib-pdf", issues


def decode(data, issues):
    for mark, codec in [(b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                        (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")]:
        if data.startswith(mark):
            return data.decode(codec), codec
    if b"\x00" in data:
        raise ValueError("unrecognized binary input")
    for codec in ("utf-8-sig", "gb18030", "cp1252", "latin1"):
        try:
            text = data.decode(codec)
        except UnicodeError:
            continue
        if codec != "utf-8-sig":
            issues.append("inferred encoding " + codec + ": check against original")
        return text, codec


def segment(locator, text):
    return {"locator": locator, "text": text}


def json_units(obj, pointer="#"):
    if isinstance(obj, (dict, list)) and obj:
        for key, value in (obj.items() if isinstance(obj, dict) else enumerate(obj)):
            part = str(key).replace("~", "~0").replace("/", "~1")
            yield from json_units(value, pointer + "/" + part)
    else:
        yield segment(pointer, obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False))


def lines(text):
    return [segment("L%d" % i, line) for i, line in enumerate(text.splitlines(keepends=True), 1)]


def text_units(text, suffix, item):
    if suffix in (".json", ".jsonl", ".ndjson"):
        item["raw"] = text
        if suffix == ".json":
            return list(json_units(json.loads(text, parse_float=str, parse_int=str)))
        return [unit for i, line in enumerate(text.splitlines(), 1) if line.strip()
                for unit in json_units(json.loads(line, parse_float=str, parse_int=str), "L%d#" % i)]
    if suffix in (".csv", ".tsv"):
        stream = io.StringIO(text, newline="")
        csv.field_size_limit(2 ** 31 - 1)
        reader = csv.reader(stream, delimiter="\t" if suffix == ".tsv" else ",", strict=True)
        rows, offset, start = [], 0, 1
        for i, values in enumerate(reader, 1):
            end = stream.tell()
            loc = "row %d L%d" % (i, start)
            if reader.line_num > start:
                loc += "-%d" % reader.line_num
            rows.append(dict(segment(loc, text[offset:end]), cells=values))
            offset, start = end, reader.line_num + 1
        return rows
    if suffix in (".bib", ".bibtex"):
        result, key = [], ""
        for unit in lines(text):
            hit = re.match(r"\s*@[\w-]+\s*[{(]\s*([^,\s]+),", unit["text"])
            if hit:
                key = "@" + hit.group(1) + " "
            unit["locator"] = key + unit["locator"]
            result.append(unit)
        return result
    return lines(text)


PATTERNS = {
    "methods": r"method|approach|algorithm|procedure|model|baseline|protocol|cohort|control|方法|模型|对照|基线|设计|留出|分层|切分|校准",
    "metrics": r"metric|accuracy|precision|recall|\b(?:f1|auc|rmse|mae|ci|hr|effect size)\b|%|指标|误差|效率|精度|显著|区间|误报率|召回率|准确率|百分点|灵敏度|效应量",
    "limitations": r"limit|bias|fail|contradict|conflict|negative|however|uncertain|not significant|no improvement|fell|局限|偏倚|偏差|冲突|未见|无效|相反|不显著|失败|[未无](?:改善|提升|显著)|反升|下降|阴性",
    "constraints": r"constraint|resource|budget|cost|access|approv|gpu|hours?|weeks?|months?|deadline|约束|算力|预算|仪器|人力|权限|周期|成本|小时|周|个月|待批|排期|许可|授权|经费|上限",
    "screening": r"query|search|screen|inclus|exclus|eligible|duplicate|检索|筛选|纳入|排除|去重",
    "identity": r"\b10\.\d{4,9}/|doi|pmid|source[_ -]?id|record[_ -]?id|citation|文献编号|来源编号",
}


def extract(path, data, item):
    warnings = item["warnings"]
    if path.suffix.lower() == ".pdf" or data.startswith(b"%PDF-"):
        pages, item["reader"], issues = pdf_text(path, data)
        warnings.extend(issues)
        loc = "block" if any(x.startswith("unverified-page-order") for x in issues) else "p."
        units = [segment(loc + str(i), page) for i, page in enumerate(pages, 1)]
        for unit in units:
            if not unit["text"].strip() or "\ufffd" in unit["text"]:
                warnings.append(unit["locator"] + ": blank or uncertain text layer; inspect original")
    else:
        text, item["reader"] = decode(data, warnings)
        try:
            units = text_units(text, path.suffix.lower(), item)
        except (ValueError, csv.Error, RecursionError) as exc:
            warnings.append("structured parse failed; retained full text: " + str(exc))
            units = lines(text)
    item["segments"] = units
    if not any(unit["text"].strip() for unit in units):
        warnings.append("no readable text; recover original before drawing conclusions")
    for group, pattern in PATTERNS.items():
        regex = re.compile(pattern, re.I)
        item["clues"][group] = [u["locator"] for u in units if regex.search(u["locator"] + " " + u["text"])]


def record_links(files):
    """Surface explicit record/source associations without inferring study identity."""
    for item in files:
        groups = {}
        header = []
        for part in item["segments"]:
            loc = part["locator"]
            if "cells" in part:
                if not header:
                    header = [v.strip().lower() for v in part["cells"]]
                    continue
                fields = dict(zip(header, part["cells"]))
            elif "#/" in loc and not loc.startswith("@"):
                loc, key = loc.rsplit("/", 1)
                if loc.startswith("#/output_contract"):
                    continue
                fields = {key.lower(): part["text"]}
            else:
                continue
            for key in ("record_id", "source_id", "doi", "path", "file", "source_path"):
                if fields.get(key):
                    groups.setdefault(loc, {})[key] = fields[key]
        for loc, row in groups.items():
            if "record_id" in row or "source_id" in row:
                yield {"manifest": item["path"], "locator": loc, **row}


def build_index(root, cached=None):
    files, seen, case, issues = [], {}, {}, []
    for directory, dirs, names in os.walk(root, onerror=lambda e: issues.append(str(e))):
        for name in sorted(dirs):
            if (Path(directory) / name).is_symlink():
                dirs.remove(name)
                issues.append("skipped directory link: " + str(Path(directory) / name))
        dirs.sort()
        for name in sorted(names):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            item = dict(path=rel, sha256=None, duplicate_of=None, warnings=[], clues={}, segments=[])
            files.append(item)
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("not a regular input file")
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                item.update(sha256=digest, bytes=len(data))
                if rel == "case.json":
                    try:
                        raw = strict_json(data.decode("utf-8-sig"))
                        if isinstance(raw, dict):
                            case = raw
                        else:
                            issues.append("case.json must be an object")
                    except (ValueError, RecursionError) as exc:
                        issues.append("case.json: " + str(exc))
                if digest in seen:
                    item["duplicate_of"] = seen[digest]
                    continue
                previous = (cached or {}).get((rel, digest))
                if previous:
                    item.update(previous)
                else:
                    extract(path, data, item)
                seen[digest] = rel
            except Exception as exc:
                # Keep scanning independent documents even if a single parser fails.
                item["warnings"].append(type(exc).__name__ + ": " + str(exc))
    if "case_id" not in case or "output_contract" not in case:
        issues.append("check original case_id/output_contract in case.json")
    contract = case.get("output_contract")
    schema = contract_schema(contract)
    return dict(case_id=case.get("case_id"), output_contract=contract,
                contract_fields=list(schema.get("properties", {})),
                required_fields=schema.get("required", []), record_links=list(record_links(files)),
                files=files, warnings=issues)


def search(corpus, query):
    key = folded(query)
    count = 0
    for item in corpus["files"]:
        if item["duplicate_of"]:
            continue
        for part in item["segments"]:
            if key in folded(part["text"]) or key in folded(part["locator"]) or any(
                    key in folded(cell) for cell in part.get("cells", [])):
                print(json.dumps({"path": item["path"], **part}, ensure_ascii=False))
                count += 1
    print(json.dumps({"matching_segments": count, "duplicates_omitted": True}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="work directory")
    parser.add_argument("--search", help="literal segment/locator search across unique files")
    args = parser.parse_args()
    root = args.input.resolve()
    cached = {}
    if args.search:
        try:
            old = strict_json((args.out / "topic_corpus.json").read_text(encoding="utf-8"))
            cached = {(f["path"], f["sha256"]): f for f in old["files"]
                      if f.get("segments") and not f.get("duplicate_of")}
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
            pass  # Cold search and corrupt caches both fall back to the original files.
    corpus = build_index(root, cached)
    try:
        save_work(args.out, "topic_corpus.json", corpus, [root, Path("/app/output")])
    except (OSError, ValueError) as exc:
        print("Index not saved; inspect original files directly:", exc, file=sys.stderr)
    if args.search:
        search(corpus, args.search)
    else:
        summary = {k: v for k, v in corpus.items() if k != "files"}
        summary["files"] = [
            dict(path=f["path"], duplicate_of=f["duplicate_of"], segments=len(f["segments"]),
                 clues={k: len(v) for k, v in f["clues"].items() if v}, warnings=f["warnings"])
            for f in corpus["files"]]
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
