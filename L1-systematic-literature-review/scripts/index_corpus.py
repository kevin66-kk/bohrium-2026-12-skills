"""Index local review materials, search the index, or recount a screening ledger."""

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
from collections import defaultdict

sys.dont_write_bytecode = True
from verify_delivery import (audit_counts, contract_fields, invalid_constant, read_json,
                             recount, screening_tables)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(data, warnings):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        for encoding in ("gb18030", "cp1252"):
            try:
                text = data.decode(encoding)
                warnings.append("check inferred encoding " + encoding)
                return text
            except UnicodeDecodeError:
                continue
        warnings.append("undecodable bytes replaced; inspect original file")
        return data.decode("utf-8", "replace")


# Fallback only for PDFs with simple, unencrypted text operators.
PDF_LEXEME = re.compile(
    rb"\((?:\\[\s\S]|[^\\()]|\((?:\\[\s\S]|[^\\()])*\))*\)"
    rb"|<[0-9A-Fa-f\s]+>|[^\s<>()\[\]]+|[\[\]]"
)


def pdf_string(lexeme, cmap):
    if lexeme.startswith(b"<"):
        h = b"".join(lexeme[1:-1].split())
        data = bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
    else:
        escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"f": b"\f",
                   b"b": b"\b", b"\r\n": b"", b"\n": b"", b"\r": b""}

        def unescape(match):
            s = match[1]
            return bytes([int(s, 8) % 256]) if s.isdigit() else escapes.get(s, s)

        data = re.sub(rb"\\([0-7]{1,3}|\r\n|[\s\S])", unescape, lexeme[1:-1])
    if cmap:
        table, widths = cmap
        out, i = [], 0
        while i < len(data):
            unit = next((data[i:i+w] for w in widths if data[i:i+w] in table), data[i:i+1])
            out.append(table.get(unit, "\ufffd"))
            i += len(unit)
        return "".join(out)
    if data.startswith((b"\xfe\xff", b"\xff\xfe")):
        return data.decode("utf-16", "replace")
    if data.startswith(b"\x00") and len(data) % 2 == 0:
        return data.decode("utf-16-be", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def stream_data(obj):
    parts = re.split(rb"\bstream(?:\r\n|\r|\n)", obj, maxsplit=1)
    if len(parts) < 2:
        return b""
    header, raw = parts
    data = raw.rsplit(b"endstream", 1)[0]
    filters = re.search(rb"/Filter\s*(\[[^]]*]|/\w+)", header)
    for name in re.findall(rb"/(\w+)", filters[1] if filters else b""):
        if name in (b"FlateDecode", b"Fl"):
            data = zlib.decompress(data)
        elif name in (b"ASCII85Decode", b"A85"):
            data = base64.a85decode(data.strip(), adobe=True)
        elif name in (b"ASCIIHexDecode", b"AHx"):
            data = bytes.fromhex(data.split(b">")[0].decode())
        else:
            raise ValueError("unsupported PDF filter " + name.decode())
    return data


def unicode_map(data):
    """Read common PDF ToUnicode bfchar and bfrange entries."""
    code = rb"<([0-9a-fA-F]+)>"
    cmap = {}
    for part in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        for src, dst in re.findall(code + rb"\s*" + code, part):
            cmap[bytes.fromhex(src.decode())] = bytes.fromhex(dst.decode()).decode("utf-16-be", "replace")
    for part in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        ranges = code + rb"\s*" + code + rb"\s*(<[0-9a-fA-F]+>|\[[^]]*])"
        for first, last, target in re.findall(ranges, part):
            items = re.findall(code, target)
            count = int(last, 16) - int(first, 16) + 1
            if not items or count > 65536:
                raise ValueError("invalid CMap range")
            for i in range(count):
                src = (int(first, 16) + i).to_bytes(len(first)//2, "big")
                if target.startswith(b"["):
                    if i >= len(items):
                        break
                    dst = bytes.fromhex(items[i].decode())
                else:
                    dst = (int(items[0], 16) + i).to_bytes(len(items[0])//2, "big")
                cmap[src] = dst.decode("utf-16-be", "replace")
    return (cmap, sorted(set(map(len, cmap)), reverse=True)) if cmap else None


def simple_stream(obj, fonts):
    data = stream_data(obj)
    text, operands, active = [], [], False
    selected, cmap = b"", None
    for lexeme in PDF_LEXEME.findall(data):
        if lexeme == b"BT":
            active = True
        elif active:
            if lexeme.startswith(b"/"):
                selected = lexeme[1:]
            elif lexeme == b"Tf":
                cmap = fonts.get(selected)
            elif lexeme.startswith((b"(", b"<")):
                operands.append(pdf_string(lexeme, cmap))
            elif lexeme in (b"Tj", b"TJ", b"'", b'"'):
                if lexeme in (b"'", b'"'):
                    text.append("\n")
                text.extend(operands)
                operands.clear()
            elif lexeme in (b"Td", b"TD", b"Tm", b"T*", b"ET"):
                text.append("\n")
                operands.clear()
                active = lexeme != b"ET"
            elif operands and re.fullmatch(rb"-\d+(?:\.\d*)?", lexeme) and float(lexeme) <= -200:
                operands.append(" ")
    return "".join(text).strip()


def simple_pdf(data, warnings):
    warnings.append("basic PDF fallback; verify all pages (limited font support, no OCR or object streams)")
    if re.search(rb"/Encrypt\b", data):
        warnings.append("encrypted PDF")
        return []
    objects = dict(re.findall(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.S))
    refs = re.compile(rb"(\d+)\s+\d+\s+R\b")
    pages, seen = [], set()

    def visit(key):
        if key in seen:
            return
        seen.add(key)
        obj = objects.get(key, b"")
        if re.search(rb"/Type\s*/Page\b", obj):
            pages.append(obj)
        elif re.search(rb"/Type\s*/Pages\b", obj):
            kids = re.search(rb"/Kids\s*\[([^]]*)]", obj)
            for child in refs.findall(kids[1] if kids else b""):
                visit(child)

    for obj in objects.values():
        if re.search(rb"/Type\s*/Catalog\b", obj):
            root = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R\b", obj)
            if root:
                visit(root[1])
    if not pages:
        for key in objects:
            visit(key)
    results, cache = [], {}
    for n, obj in enumerate(pages, 1):
        contents = re.search(rb"/Contents\s*(\[[^]]*]|\d+\s+\d+\s+R\b)", obj)
        resources, fonts = obj, {}
        for tag in (b"Resources", b"Font"):
            link = re.search(b"/" + tag + rb"\s+(\d+)\s+\d+\s+R\b", resources)
            if link:
                resources = objects.get(link[1], b"")
        for name, key in re.findall(rb"/([\w.+-]+)\s+(\d+)\s+\d+\s+R\b", resources):
            to_unicode = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R\b", objects.get(key, b""))
            if to_unicode:
                ref = to_unicode[1]
                if ref not in cache:
                    try:
                        cache[ref] = unicode_map(stream_data(objects[ref]))
                    except (KeyError, ValueError, OverflowError, zlib.error) as exc:
                        cache[ref] = {}
                        warnings.append(f"page {n} font error: {exc}")
                fonts[name] = cache[ref]
        parts = []
        for ref in refs.findall(contents[1] if contents else b""):
            try:
                parts.append(simple_stream(objects[ref], fonts))
            except (ValueError, KeyError, zlib.error) as exc:
                warnings.append(f"page {n} stream error: {exc}")
        results.append("\n".join(parts))
    return results


def pdf_pages(data, warnings):
    binary = shutil.which("pdftotext")
    if binary:
        try:
            run = subprocess.run([binary, "-enc", "UTF-8", "-", "-"], input=data,
                                 capture_output=True, check=True, timeout=30)
            pages = run.stdout.decode("utf-8").split("\f")
            if len(pages) > 1 and not pages[-1].strip():
                pages.pop()
            if run.stderr.strip():
                warnings.append("pdftotext: " + run.stderr.decode("utf-8", "replace").strip())
            return pages
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            warnings.append(f"pdftotext failed: {exc}")
    return simple_pdf(data, warnings)


def key(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(s)).casefold())


def value(x):
    if x is None:
        return ""
    if isinstance(x, list):
        return "; ".join(map(value, x))
    if isinstance(x, dict):
        return json.dumps(x, ensure_ascii=False)
    return str(x).strip()


def record(path, locator, text, metadata, kind="record", fallback=""):
    fields = {key(k): value(v) for k, v in metadata.items() if k is not None}

    def get(*names):
        return next((fields[k] for k in names if fields.get(k)), "")

    row_id = get("recordid", "citationid", "id", "uid", "key", "pmid", "编号", "记录号")
    source_id = get("sourceid", "documentid", "docid", "paperid", "articleid", "来源编号")
    if (kind == "record" and source_id and not row_id and key(Path(path).stem) in SOURCE_KEYS
            and path.lower().endswith((".csv", ".tsv", ".jsonl", ".ndjson"))):
        kind = "source"
    title = get("title", "articletitle", "文献标题", "题名", "标题", "篇名")
    authors = get("authors", "author", "au", "作者")
    year = get("year", "publicationyear", "pubyear", "date", "issued", "py", "年份", "出版年")
    doi = get("doi", "digitalobjectidentifier", "di")
    if kind == "plain":
        heading = next((s.strip("# \t") for s in text.splitlines() if s.strip()), "")
        if not title and not path.casefold().endswith(".json") and 0 < len(heading) <= 500:
            title = heading
        if not doi:
            body = re.split(r"(?im)^[ \t#]*(?:references|bibliography|参考文献)[ \t:：]*$", text, maxsplit=1)[0]
            label = re.search(r"(?i)(?:\bdoi\s*[:：]?\s*|doi\.org/)(10\.\d{4,9}/[^\s<>]+)", body)
            doi = label[1] if label else ""
    doi = re.sub(r"(?i)^(?:doi\s*:\s*)?(?:(?:https?://)?(?:dx\.)?doi\.org/)?", "",
                 unicodedata.normalize("NFKC", doi)).strip()
    date = re.search(r"(?<!\d)(?:1[5-9]|20|21)\d{2}(?!\d)", year)
    file_ref = get("fulltextpath", "pdfpath", "filepath", "sourcepath", "documentpath",
                   "relativepath", "localpath", "path", "filename", "file", "pdf",
                   "sourcefile", "fulltextfile", "文件", "路径", "全文路径")
    fulltext = get("fulltext", "全文")
    if not file_ref and re.fullmatch(r"[^\r\n]{1,1024}\.(pdf|txt|json|md|csv|bib|tsv)", fulltext, re.I):
        file_ref, fulltext = fulltext, ""
    return {
        "id": row_id or fallback or source_id or f"{path}#{locator}",
        "source": path, "locator": locator, "title": title, "authors": authors,
        "venue": get("journal", "venue", "booktitle", "publicationtitle", "期刊"),
        "language": get("language", "lang", "语言"),
        "abstract": get("abstract", "摘要"),
        "year": date[0] if date else year, "doi": doi.rstrip(".,;。").casefold(),
        "sha256": digest(text.encode("utf-8")), "text": text,
        "_kind": kind, "_file": file_ref or get("source"), "_sid": source_id,
        "_embedded": bool(fulltext or get("text", "content", "body", "正文")),
    }


def lines(start, end):
    return f"L{start}" if start == end else f"L{start}-{end}"


def table_rows(path, text):
    csv.field_size_limit(2**31 - 1)
    sep = "\t" if path.lower().endswith(".tsv") else ","
    try:
        sep = csv.Sniffer().sniff(text[:8192], delimiters=",\t;").delimiter
    except csv.Error:
        pass
    physical = io.StringIO(text, newline="").readlines()
    rows = csv.reader(physical, delimiter=sep)
    headers = next(rows, [])
    last = rows.line_num
    for cells in rows:
        end = rows.line_num
        if any(s.strip() for s in cells):
            yield record(path, lines(last + 1, end), "".join(physical[last:end]),
                         dict(zip(headers, cells)))
        last = end


def balanced(s, i):
    """Index after a BibTeX braced, parenthesized or quoted value."""
    opener, braces, quote = s[i], 0, False
    end = {"{": "}", "(": ")", '"': '"'}[opener]
    i += 1
    while i < len(s):
        c = s[i]
        i += 1
        if c == "\\":
            i += 1
        elif not braces and not quote and c == end:
            return i
        elif c == "{":
            braces += 1
        elif c == "}":
            braces = max(0, braces - 1)
        elif c == '"' and not braces:
            quote = not quote
    raise ValueError("unclosed BibTeX value")


def bib_rows(path, text):
    start = re.compile(r"(?m)(?:^|(?<=[})]))[ \t]*@(\w+)\s*[\({]")
    field = re.compile(r"[\w-]+\s*=\s*")
    pos, line = 0, 1
    while True:
        hit = start.search(text, pos)
        if not hit:
            return
        end = balanced(text, hit.end() - 1)
        first = line + text.count("\n", pos, hit.start())
        line = first + text.count("\n", hit.start(), end)
        pos = end
        if hit[1].lower() in ("comment", "preamble", "string"):
            continue
        citekey, _, body = text[hit.end():end-1].partition(",")
        fields, offset = {}, 0
        while True:
            name = field.search(body, offset)
            if not name or name.end() >= len(body):
                break
            i = name.end()
            if body[i] in '{"':
                offset = balanced(body, i)
                item = body[i+1:offset-1]
            else:
                item = body[i:].partition(",")[0]
                offset = i + len(item)
            fields[name[0].split("=")[0].strip()] = item.strip()
        yield record(path, lines(first, line), text[hit.start():end], fields,
                     fallback=citekey.strip())


RECORD_KEYS = {"record", "records", "bibliography", "citations", "articles", "papers",
               "studies", "screeningrecords", "searchresults", "references", "文献", "题录",
               "candidaterecords", "bibliographicrecords", "literaturerecords"}
SOURCE_KEYS = {"sources", "documents", "docs", "sourcedocuments", "sourcefiles", "files", "文档"}


def json_rows(path, obj, pointer="", kind="", fallback=""):
    # Preserving JSON pointers lets readers recover even repeated external IDs.
    if isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from json_rows(path, item, f"{pointer}/{i}", kind, "")
        return
    if isinstance(obj, dict):
        names = set(map(key, obj))
        container = names & (RECORD_KEYS | SOURCE_KEYS)
        if names & {"abstract", "doi", "fulltext", "摘要"}:
            container -= {"references", "citations", "files"}
        if not kind and not container:
            if pointer and "recordid" in names:
                kind = "record"
            elif pointer and "sourceid" in names and names & {"path", "file", "filepath", "text"}:
                kind = "source"
            elif path != "case.json" and (names & {"title", "doi", "abstract", "recordid", "题名", "摘要"} or
                    names & {"id", "sourceid"} and names & {"text", "content", "fulltext", "body", "正文"}):
                kind = "record" if pointer else "plain"
        mapping = obj and (all(isinstance(v, dict) for v in obj.values()) or (
            all(isinstance(v, str) for v in obj.values()) and
            not names & {"recordid", "id", "sourceid", "title", "doi", "path", "file",
                         "filename", "filepath", "sourcepath", "text", "fulltext", "abstract", "题名"}))
        if kind and not mapping:
            yield record(path, pointer or "$", json.dumps(obj, ensure_ascii=False), obj,
                         kind, fallback=fallback)
            return
        for name, item in obj.items():
            k = key(name)
            if k in {"outputcontract", "rubric", "examples", "template", "schema"}:
                continue
            child = "record" if k in RECORD_KEYS else "source" if k in SOURCE_KEYS else kind
            segment = str(name).replace("~", "~0").replace("/", "~1")
            yield from json_rows(path, item, f"{pointer}/{segment}", child, str(name) if kind else "")
    elif kind and isinstance(obj, str) and obj.strip():
        yield record(path, pointer, obj, {"path": obj}, kind,
                     fallback=fallback or Path(obj).stem)


def read_source(file, src, rows, case):
    path, warnings = src["path"], src["warnings"]
    data = file.read_bytes()
    src["sha256"] = digest(data)
    ext = file.suffix.lower()
    is_pdf = ext == ".pdf" or data.startswith(b"%PDF")
    if is_pdf:
        texts = pdf_pages(data, warnings)
    elif b"\x00" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        warnings.append("binary file: inspect original")
        texts = []
    else:
        texts = [decode(data, warnings)]
    if not texts:
        warnings.append("no text extracted; check access, format and OCR needs")
    for n, t in enumerate(texts, 1):
        src["pages"].append({"page": n, "text": t})
        if not t.strip():
            warnings.append(f"page {n}: no text, possibly blank or scanned; inspect manually")
        if "\ufffd" in t or "\x00" in t or "(cid:" in t:
            warnings.append(f"page {n}: possible encoding loss")
    text = "\f".join(texts)
    if src["role"] == "task":
        return
    before = len(rows)
    if ext == ".json":
        obj = json.loads(text)
        if src["role"] == "case" and isinstance(obj, dict):
            case.update(obj)
        family = key(file.stem)
        kind = ""
        if isinstance(obj, list):
            kind = "record" if family in RECORD_KEYS else "source" if family in SOURCE_KEYS else ""
        rows.extend(json_rows(path, obj, kind=kind))
    elif ext in (".jsonl", ".ndjson"):
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    rows.extend(json_rows(path, json.loads(line), f"L{n}", "record"))
                except ValueError as exc:
                    warnings.append(f"L{n}: {exc}")
    elif ext in (".csv", ".tsv"):
        rows.extend(table_rows(path, text))
    elif ext in (".bib", ".bibtex"):
        rows.extend(bib_rows(path, text))
    elif src["role"] == "source":
        fields = {}
        for name, item in re.findall(
            r"(?im)^[ \t#*]*(record[_ ]?id|id|title|authors?|year|publication year|doi|"
            r"作者|年份|出版年|标题|题名)[ \t*]*[:：][ \t*]*([^\r\n]+)", text
        ):
            fields.setdefault(key(name), item.strip())
        locator = "p1" if is_pdf else "L1"
        item = record(path, locator, text, fields, "plain", file.stem)
        item["sha256"] = src["sha256"]
        rows.append(item)
    if before == len(rows) and src["role"] == "source":
        warnings.append("no records recognized; review structure against source")


def link(rows, paths, warnings):
    """Attach explicitly referenced files, retaining every bibliographic row."""
    names = defaultdict(set)
    for path in paths:
        for label in (path, Path(path).name, Path(path).stem):
            names[label.casefold()].add(path)

    def lookup(ref, origin):
        ref = ref.replace("\\", "/").removeprefix("/input/").removeprefix("./")
        local = (Path(origin).parent / ref).as_posix()
        for candidate in (ref, local, Path(ref).name):
            if candidate in paths:
                return candidate
            hits = names[candidate.casefold()]
            if len(hits) == 1:
                return next(iter(hits))
        return None

    descriptors, plain, tables = {}, {}, defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["_kind"] == "source":
            for name in (r["id"], r["_sid"]):
                if name:
                    descriptors[name] = r
        elif r["_kind"] == "plain":
            plain[r["source"]] = r
        else:
            tables[r["source"]][r["id"]].append(r)

    # Resolve before removing file-only entries. The order of files must not matter.
    attached, referenced, bindings = set(), set(), []
    for r in rows:
        if r["_kind"] == "plain":
            continue
        is_row = r["_kind"] == "record"
        sid, ref = r["_sid"], r["_file"]
        manifest = (descriptors.get(sid) or descriptors.get(ref)) if is_row else None
        target = lookup(ref, r["source"]) if ref else None
        mapped = None
        if manifest:
            attached.add(id(manifest))
            if not target and (manifest["_file"] or sid):
                target = lookup(manifest["_file"] or sid, manifest["source"])
            if not target and manifest["_embedded"]:
                target, mapped = manifest["source"], manifest
        elif not target and sid:
            target = lookup(sid, r["source"])
        if not target:
            if (sid and not r["_embedded"]) or re.search(r"\.(?:pdf|json|md|txt|csv|bib)$", ref, re.I):
                missing = manifest["_file"] if manifest and manifest["_file"] else ref or sid
                warnings.append(f"{r['id']}: no unambiguous file for {missing}")
            continue
        if is_row:
            referenced.add(target)
        if target in tables and target != r["source"] and mapped is None:
            if not is_row:
                attached.add(id(r))
                continue
            table = tables[target]
            matches = table.get(r["id"]) or table.get(sid)
            if matches and len(matches) == 1:
                mapped = matches[0]
                attached.add(id(mapped))
                bindings.append((r, mapped))
            else:
                warnings.append(f"{r['id']}: verify row binding in {target}")
        if target in plain:
            attached.add(id(plain[target]))
        r["fulltext_path"] = target
        if mapped:
            r.update(fulltext_locator=mapped["locator"], fulltext_text=mapped["text"])
        for info in (manifest, mapped, plain.get(target)):
            if info:
                for field in ("title", "authors", "year", "doi", "venue", "language", "abstract"):
                    r[field] = r[field] or info[field]

    # A case can point to a catalogue row that itself identifies the PDF.
    for r, catalogue in bindings:
        file = catalogue.get("fulltext_path")
        if file in plain:
            r["catalogue_path"] = r["fulltext_path"]
            r["catalogue_locator"] = r.pop("fulltext_locator")
            r["catalogue_text"] = r.pop("fulltext_text")
            r["fulltext_path"] = file
            for field in ("title", "authors", "year", "doi", "venue", "language", "abstract"):
                r[field] = r[field] or catalogue[field]

    result = [r for r in rows if id(r) not in attached and
              not (r["_kind"] == "source" and r.get("fulltext_path") in referenced)]

    used, groups = set(), defaultdict(list)
    for r in result:
        r.pop("_kind")
        r.pop("_file")
        r.pop("_embedded")
        sid = r.pop("_sid")
        if sid:
            r["source_id"] = sid
        base, n = r["id"], 1
        while r["id"] in used:
            n += 1
            r["id"] = f"{base}#{n}"
        if n > 1:
            r["original_id"] = base
            warnings.append(f"repeated ID {base}; locally distinguished as {r['id']}")
        used.add(r["id"])
        for field in ("doi", "sha256"):
            if r[field]:
                groups[field, r[field]].append(r["id"])
        title = key(r["title"])
        if title:
            groups["title", title].append(r["id"])
        if r.get("fulltext_path"):
            location = r["fulltext_path"]
            # Different catalogues can link identical reports under different filenames.
            # For a table, fingerprint only the bound row, never the whole catalogue.
            report = plain.get(location)
            if report and location.lower().endswith(".json") and not r.get("fulltext_locator"):
                r.update(fulltext_locator=report["locator"], fulltext_text=report["text"])
            if r.get("fulltext_text") or report:
                sha = digest(r["fulltext_text"].encode("utf-8")) if r.get("fulltext_text") else report["sha256"]
                r["fulltext_sha256"] = sha
                if sha != r["sha256"]:
                    groups["sha256", sha].append(r["id"])
            if r.get("fulltext_locator"):
                location += "#" + r["fulltext_locator"]
            groups["fulltext_path", location].append(r["id"])
    duplicates = [{"basis": k, "value": v, "ids": ids}
                  for (k, v), ids in groups.items() if len(ids) > 1]
    return result, duplicates


def build(root):
    case, sources, rows, warnings = {}, [], [], []
    for file in sorted(root.rglob("*")):
        path = file.relative_to(root).as_posix()
        if file.is_symlink():
            warnings.append(f"{path}: skipped symbolic link")
            continue
        if not file.is_file():
            continue
        role = {"case.json": "case", "task.md": "task"}.get(path, "source")
        src = {"path": path, "role": role, "pages": [], "warnings": []}
        sources.append(src)
        try:
            read_source(file, src, rows, case)
        except (OSError, ValueError, RecursionError, csv.Error) as exc:
            src["warnings"].append(f"read error: {exc}; inspect original")
        warnings.extend(f"{path}: {msg}" for msg in src["warnings"])
    if not case:
        warnings.append("case.json missing, unreadable or empty")
    paths = {s["path"] for s in sources if s["role"] == "source"}
    records, duplicates = link(rows, paths, warnings)
    contract = case.get("output_contract", {})
    return {"case_id": case.get("case_id"), "output_contract": contract,
            "contract_fields": contract_fields(contract), "sources": sources,
            "records": records, "duplicate_candidates": duplicates, "warnings": warnings}


def search(index, queries):
    for term in queries:
        words = unicodedata.normalize("NFKC", term).split()
        if not words:
            continue
        pattern = re.compile(r"\s+".join(map(re.escape, words)), re.I)
        for src in index["sources"]:
            for page in src["pages"]:
                t = unicodedata.normalize("NFKC", page["text"])
                line, pos = 1, 0
                for hit in pattern.finditer(t):
                    line += t.count("\n", pos, hit.start())
                    pos = hit.start()
                    context = t[max(0, pos-90):hit.end()+90]
                    print(json.dumps({"path": src["path"], "page": page["page"],
                                      "line": line, "context": context}, ensure_ascii=False))


def check_prisma(path, target):
    """Pure read-only mode. A standalone ledger needs neither an index nor a result."""
    obj = json.load(sys.stdin, parse_constant=invalid_constant) if path == "-" else read_json(Path(path))
    rows, flows = screening_tables(obj, standalone=True)
    if rows is None:
        raise ValueError("expected a JSON row array or an object containing screening rows")
    index = read_json(target) if target.is_file() else {}
    records = index.get("records")
    expected = {str(r["id"]) for r in records} if isinstance(records, list) else None
    report = recount(rows, expected)
    if isinstance(obj, dict) and "case_id" in obj and index.get("case_id") not in (None, obj["case_id"]):
        report["warnings"].append("COVERAGE case_id differs from index")
    for flow in flows:
        if flow:  # An empty object is common in the first direct-delivery draft.
            audit_counts(flow, report, report["warnings"])
    report["ok"] = not report["warnings"]
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, help="rebuild from this directory")
    p.add_argument("--out", type=Path, default=Path("/app/work"))
    p.add_argument("--search", action="append", help="literal phrase, repeatable; omit --input to reuse index")
    p.add_argument("--check-prisma", nargs="?", const="/app/output/result.json", metavar="JSON",
                   help="recount screening from a file or - (stdin), write only to stdout")
    argv = sys.argv[1:]
    if argv[:1] == ["check-prisma"]:
        argv[0] = "--check-prisma"
    args = p.parse_args(argv)
    target = args.out / "corpus_index.json"
    if args.check_prisma is not None:
        if args.input or args.search:
            p.error("--check-prisma cannot rebuild or search the index")
        try:
            check_prisma(args.check_prisma, target)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            p.error(str(exc))
        return
    if args.search and not args.input:
        index = json.loads(target.read_text(encoding="utf-8"))
    else:
        root = (args.input or Path("/input")).resolve()
        if not root.is_dir() or args.out.resolve().is_relative_to(root):
            p.error("provide an existing input directory and separate work directory")
        index = build(root)
        args.out.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=args.out, delete=False, encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False)
        os.replace(f.name, target)
    if args.search:
        search(index, args.search)
    else:
        counts = {k: len(index[k]) for k in ("sources", "records", "duplicate_candidates")}
        counts["material_sources"] = sum(s["role"] == "source" for s in index["sources"])
        print(json.dumps({**counts, **{k: index[k] for k in ("case_id", "contract_fields", "warnings")}},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
