"""Inventory immutable inputs, search exact text, and append replayable observations."""
import argparse
import base64
import bisect
import csv
import datetime as dt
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
import uuid
import zlib
from functools import lru_cache


# Limited offline PDF reader. Keep object references (int), strings (bytes),
# operators and names (str) separate so printed text cannot act as operators.
_PDF_TOKEN = re.compile(
    rb'%[^\r\n]*|(\d+)\s+\d+\s+R\b|<<|>>|<[^>]*>|/?[^\s%()/<>[\]]+|\S')


def _pdf_items(raw):
    pos = 0

    def unescape(m):
        code = m[1]
        if code.isdigit() and code[0] < 56:
            return bytes([int(code, 8) & 255])
        return {b'r': b'\r', b'n': b'\n', b'b': b'\b', b't': b'\t',
                b'f': b'\f', b'\r': b'', b'\n': b'', b'\r\n': b''}.get(code, code)

    def read(end=None):
        nonlocal pos
        while (m := _PDF_TOKEN.search(raw, pos)):
            t, pos = m[0], m.end()
            if t == end:
                return
            if t.startswith(b'%'):
                continue
            if m[1]:
                yield int(m[1])
            elif t == b'<<':
                pairs = read(b'>>')
                yield {k: next(pairs) for k in pairs}
            elif t == b'[':
                yield list(read(b']'))
            elif t == b'(':
                start, depth = pos, 1
                while depth:
                    c = raw[pos]
                    depth += (c == 40) - (c == 41)
                    pos += 1 + (c == 92)
                yield re.sub(rb'\\([0-7]{1,3}|\r\n?|.)', unescape, raw[start:pos-1], flags=re.S)
            elif t.startswith(b'<'):
                hexstr = b''.join(t[1:-1].split())
                yield bytes.fromhex((hexstr + b'0' * (len(hexstr) % 2)).decode())
            elif t == b'BI':  # Skip inline image data.
                marker = re.search(rb'\sEI(?=\s|$)', raw[pos:])
                if not marker:
                    return
                pos += marker.end()
            else:
                yield t.decode('latin1')

    return read()


def _pdf_cmap(raw):
    table = {}
    for mode, block in re.findall(rb'beginbf(char|range)\b(.*?)endbf\1', raw, re.S):
        tokens = iter(_pdf_items(block))
        for start in tokens:
            end = next(tokens) if mode == b'range' else start
            dst = next(tokens)
            code = int.from_bytes(start, 'big')
            count = int.from_bytes(end, 'big') - code + 1
            if not 0 < count <= 65536:
                raise ValueError('Invalid CMap range')
            for n in range(count):
                if isinstance(dst, list):
                    text = dst[n]
                else:
                    text = (int.from_bytes(dst, 'big') + n).to_bytes(len(dst), 'big')
                table[(code + n).to_bytes(len(start), 'big')] = text.decode('utf-16-be', 'replace')
    return table, sorted({len(k) for k in table if k}, reverse=True)


def pdf_fallback(data: bytes) -> list[str]:
    """Read page-tree order, never guess pages from stream or object order."""
    if re.search(rb'/Encrypt\b', data):
        raise ValueError('Encrypted PDF')
    objects, streams = {}, {}
    for m in re.finditer(rb'(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b', data, re.S):
        ref, body = int(m[1]), m[2]
        obj = objects[ref] = next(_pdf_items(body), None)
        head = re.search(rb'\bstream[ \t]*(?:\r\n?|\n)', body)
        if head and isinstance(obj, dict):
            length = obj.get('/Length')
            if isinstance(length, str) and length.isdigit():
                end = head.end() + int(length)
            else:
                end = body.rfind(b'endstream')
            streams[ref] = body[head.end():end]

    def resolve(value):
        return objects.get(value) if isinstance(value, int) else value

    def stream(ref):
        raw = streams[ref]
        filters = resolve(objects[ref].get('/Filter', []))
        for f in filters if isinstance(filters, list) else [filters]:
            if f in ('/FlateDecode', '/Fl'):
                raw = zlib.decompress(raw)
            elif f in ('/ASCII85Decode', '/A85'):
                raw = base64.a85decode(raw.strip(), adobe=True)
            elif f in ('/ASCIIHexDecode', '/AHx'):
                raw = bytes.fromhex(raw.strip().rstrip(b'>').decode())
            else:
                raise ValueError('Unsupported PDF stream filter')
        return raw

    for ref in list(streams):
        if objects[ref].get('/Type') == '/ObjStm':
            raw = stream(ref)
            first = int(objects[ref]['/First'])
            offsets = iter(map(int, raw[:first].split()))
            positions = list(zip(offsets, offsets))
            ends = [offset for _, offset in positions[1:]] + [len(raw) - first]
            for (key, start), end in zip(positions, ends):
                objects.setdefault(key, next(_pdf_items(raw[first+start:first+end]), None))

    @lru_cache(maxsize=None)
    def chars(ref):
        return _pdf_cmap(stream(ref))

    def decode(raw, font):
        if font.get('/ToUnicode'):
            table, widths = chars(font['/ToUnicode'])
            i, result = 0, []
            while i < len(raw):
                for width in widths:
                    code = raw[i:i+width]
                    if code in table:
                        result.append(table[code])
                        i += width
                        break
                else:
                    result.append('\ufffd')
                    i += 1
            return ''.join(result)
        if raw.startswith((b'\xfe\xff', b'\xff\xfe')):
            return raw.decode('utf-16', 'replace')
        encoding = font.get('/Encoding')
        if font.get('/Subtype') == '/Type0':
            if re.fullmatch(r'/Uni\w+-(?:UTF16|UCS2)-[HV]', str(encoding)):
                return raw.decode('utf-16-be', 'replace')
            return ''  # Unknown character IDs are not Unicode.
        if encoding == '/MacRomanEncoding':
            return raw.decode('mac_roman', 'replace')
        try:
            return raw.decode()
        except UnicodeDecodeError:
            return raw.decode('cp1252', 'replace')

    def content(raw, resources, depth=0):
        fonts = resolve(resources.get('/Font')) or {}
        forms = resolve(resources.get('/XObject')) or {}
        font, operands, lines, line, active = {}, [], [], [], False
        for op in _pdf_items(raw):
            if not isinstance(op, str) or op.startswith('/') or re.fullmatch(r'[-+.\d]+', op):
                operands.append(op)
                continue
            if op in ('BT', 'ET', 'T*', 'Td', 'TD', 'Tm', "'", '"', 'Do') and line:
                lines.append(''.join(line))
                line.clear()
            if op in ('BT', 'ET'):
                active = op == 'BT'
            elif op == 'Tf' and len(operands) >= 2:
                font = resolve(fonts.get(operands[-2])) or {}
            elif active and op in ('Tj', 'TJ', "'", '"') and operands:
                for part in operands[-1] if op == 'TJ' else [operands[-1]]:
                    if isinstance(part, bytes):
                        line.append(decode(part, font))
                    elif float(part) <= -120:
                        line.append(' ')
            elif op == 'Do' and operands and depth < 8:
                ref = forms.get(operands[-1])
                form = resolve(ref) or {}
                if form.get('/Subtype') == '/Form':
                    local = resolve(form.get('/Resources')) or resources
                    lines.append(content(stream(ref), local, depth+1))
            operands.clear()
        if line:
            lines.append(''.join(line))
        return '\n'.join(lines)

    pages, seen = [], set()

    def walk(ref, resources):
        if ref in seen:
            raise ValueError('Repeated PDF page node')
        seen.add(ref)
        node = resolve(ref)
        resources = resolve(node.get('/Resources')) or resources
        if node.get('/Type') == '/Pages':
            for child in resolve(node['/Kids']):
                walk(child, resources)
        elif node.get('/Type') == '/Page':
            try:
                refs = node.get('/Contents', [])
                if isinstance(resolve(refs), list):
                    refs = resolve(refs)
                else:
                    refs = [refs]
                pages.append(content(b'\n'.join(stream(r) for r in refs), resources))
            except (KeyError, IndexError, ValueError, TypeError, AttributeError,
                    zlib.error, StopIteration, RuntimeError, OverflowError):
                pages.append('')  # Keep page numbers stable on failed extraction.
        else:
            raise ValueError('Invalid PDF page node')

    roots = [obj['/Pages'] for obj in objects.values()
             if isinstance(obj, dict) and obj.get('/Type') == '/Catalog']
    if not roots:
        raise ValueError('Missing PDF catalog')
    walk(roots[-1], {})
    if not pages or int(resolve(roots[-1]).get('/Count', len(pages))) != len(pages):
        raise ValueError('Inconsistent PDF page tree')
    return pages


INDEX = "research_index.json"
TRACE = "research_trace.jsonl"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def workspace(path, root=None):
    base = path.resolve()
    if base == Path(base.anchor) or base.name.lower() in {"output", "input"}:
        raise ValueError("choose a dedicated work directory")
    if root is not None and (base == root or root in base.parents or base in root.parents):
        raise ValueError("keep the input and work trees disjoint")
    for forbidden in (Path("/input").resolve(), Path("/app/output").resolve()):
        if forbidden in base.parents or base == forbidden:
            raise ValueError("work cannot be inside input or output")
    base.mkdir(parents=True, exist_ok=True)
    for name in (TRACE, INDEX):
        file = base / name
        if file.is_symlink() or (file.exists() and file.stat().st_nlink > 1):
            raise ValueError("refusing linked workspace files")
    return base


def save_index(work, index):
    tmp = tempfile.NamedTemporaryFile(dir=work, mode="w", encoding="utf-8", delete=False)
    try:
        with tmp as f:
            json.dump(index, f, ensure_ascii=False, allow_nan=False)
        os.replace(tmp.name, work / INDEX)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def log_step(work, args, status, summary):
    step = {
        "step_id": args.step_id,
        "utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"),
        "action": getattr(args, "action", args.cmd), "subq": args.subq,
        "params": args.params, "status": status, "summary": summary, "retry_of": args.retry_of,
    }
    with (work / TRACE).open("a", encoding="utf-8", newline="\n") as f:
        f.write(encode(step) + "\n")
    return step["step_id"]


def pdf_pages(data, warnings):
    # Optional system utility, always fed the actual bytes on stdin. No shell or file output.
    exe = shutil.which("pdftotext")
    if exe:
        try:
            proc = subprocess.run([exe, "-layout", "-enc", "UTF-8", "-", "-"], input=data,
                                  capture_output=True, timeout=45, check=True)
            pages = proc.stdout.decode("utf-8").split("\f")
            if len(pages) > 1 and not pages[-1].strip():
                pages.pop()
            if proc.stderr:
                warnings.append(proc.stderr.decode("utf-8", "replace")[:400])
            return "pdftotext", pages
        except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
            warnings.append(f"pdftotext failed: {exc}")
    warnings.append("Limited stdlib PDF extraction. Verify layout, glyphs and figures on the source page.")
    return "stdlib-pdf", pdf_fallback(data)


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", data.decode("utf-16")
    if b"\x00" in data:
        raise ValueError("binary or unsupported encoding")
    for charset in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            return charset, data.decode(charset)
        except UnicodeError:
            continue
    raise ValueError("unrecognized encoding")


def preview_table(file, text, delimiter):
    csv.field_size_limit(max(csv.field_size_limit(), len(text)))
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    file.update(preview=[], preview_lines=[], rows=0)
    for row in reader:
        if file["rows"] < 6:
            start = file["preview_lines"][-1][1] + 1 if file["preview_lines"] else 1
            file["preview"].append(row)
            file["preview_lines"].append([start, reader.line_num])
        file["rows"] += 1


def extract(file, data):
    suffix = Path(file["path"]).suffix.lower()
    warnings = file["warnings"]
    if suffix == ".pdf" or data.startswith(b"%PDF-"):
        file["parser"], pages = pdf_pages(data, warnings)
    else:
        file["parser"], source = decode_text(data)
        pages = [source]
        if file["parser"] in ("gb18030", "cp1252"):
            warnings.append("inferred encoding, check original characters")
    file["pages"] = [{"page": i, "text": s.replace("\r\n", "\n").replace("\r", "\n")}
                     for i, s in enumerate(pages, 1)]
    file["empty_pages"] = [p["page"] for p in file["pages"] if not p["text"].strip()]
    if len(file["empty_pages"]) == len(pages):
        file["status"] = "empty"
        warnings.append("No text extracted. Check scan, access or encoding. No OCR performed.")
        return
    if file["empty_pages"]:
        warnings.append("Some pages have no extractable text. Inspect original before exclusion.")
    file["status"] = "partial" if warnings else "ok"
    text = file["pages"][0]["text"]
    try:
        if suffix in {".csv", ".tsv"}:
            preview_table(file, text, "\t" if suffix == ".tsv" else ",")
        elif suffix == ".json":
            obj = json.loads(text)
            if isinstance(obj, dict):
                file["fields"] = list(obj)
            elif isinstance(obj, list):
                file["records"] = len(obj)
        elif suffix in {".bib", ".bibtex"}:
            file["bib_keys"] = re.findall(r"(?mi)^\s*@\w+\s*[{(]\s*([^,\s}]+)\s*,", text)
    except (ValueError, csv.Error, RecursionError) as exc:
        warnings.append(f"structure unavailable, full text retained: {exc}")
        file["status"] = "partial"


def read_file(root, path, seen):
    rel = path.relative_to(root).as_posix()
    role = {"case.json": "case", "task.md": "task"}.get(rel, "source")
    file = dict(path=rel, role=role, pages=[], warnings=[], status="error", sha256=None)
    try:
        if path.is_symlink() or not path.is_file() or root not in path.resolve().parents:
            raise ValueError("skipped link or non-regular file")
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        file.update(sha256=sha, bytes=len(data))
        if role == "source" and sha in seen:
            original = seen[sha]
            file.update(status="duplicate", duplicate_of=original["path"])
            original.setdefault("aliases", []).append(rel)
        else:
            extract(file, data)
            if role == "source":
                seen[sha] = file
    except Exception as exc:
        # A single unreadable source must not hide the rest of the corpus.
        file["warnings"].append(f"{type(exc).__name__}: {exc}")
    return file


def link_records(case, sources):
    """Join only explicit local paths or a source ID with an explicit path."""
    files = {f["path"]: f for f in sources}
    keys = ("file", "path", "source_file", "source_path", "filename", "relative_path", "files")

    def paths(row):
        if isinstance(row, str):
            row = {"file": row}
        if not isinstance(row, dict):
            return []
        result = []
        for key in keys:
            entries = row.get(key, [])
            for s in entries if isinstance(entries, list) else [entries]:
                if isinstance(s, str):
                    result.append(s.replace("\\", "/").removeprefix("/input/").removeprefix("./"))
        return list(dict.fromkeys(result))

    known, links = {}, []
    catalog = case.get("sources", [])
    if isinstance(catalog, dict):
        known.update({key: paths(row) for key, row in catalog.items()})
    elif isinstance(catalog, list):
        for row in catalog:
            if isinstance(row, dict):
                sid = row.get("source_id", row.get("id"))
                if isinstance(sid, (str, int)):
                    known.setdefault(str(sid), []).extend(paths(row))
    records = case.get("records", [])
    if not isinstance(records, (dict, list)):
        return links
    for pos, row in (records.items() if isinstance(records, dict) else enumerate(records)):
        fields = row if isinstance(row, dict) else {}
        sid = fields.get("source_id")
        rid = fields.get("record_id", fields.get("id", pos if isinstance(records, dict) else None))
        targets = paths(row) or (known.get(str(sid), []) if sid is not None else [])
        ref = {"record_key": pos, "record_id": rid, "source_id": sid}
        resolved, missing = [], []
        for path in dict.fromkeys(targets):
            if path not in files:
                missing.append(path)
                continue
            primary = files[path].get("duplicate_of", path)
            resolved.append({"file": path, "canonical": primary})
            refs = files[primary].setdefault("record_refs", [])
            if ref not in refs:
                refs.append(ref)
        links.append(dict(ref, resolved=resolved, missing=missing))
    return links


def index_input(args, work):
    from verify_delivery import contract_fields
    root = args.input.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"missing input directory {root}")
    problems, files, seen = [], [], {}
    for here, dirs, names in os.walk(root, onerror=lambda e: problems.append(str(e))):
        dirs.sort()
        for folder in list(dirs):
            d = Path(here) / folder
            if d.is_symlink() or getattr(d, "is_junction", lambda: False)():
                dirs.remove(folder)
                problems.append(f"skipped linked directory {d.relative_to(root)}")
        for name in sorted(names):
            files.append(read_file(root, Path(here) / name, seen))
    case = {}
    meta = next((f for f in files if f["role"] == "case"), None)
    try:
        if not meta or not meta["pages"]:
            raise ValueError("case.json missing or unreadable")
        obj = json.loads(meta["pages"][0]["text"])
        if not isinstance(obj, dict):
            raise ValueError("expected an object in case.json")
        case = obj
    except (ValueError, RecursionError) as exc:
        problems.append(str(exc))
    contract = case.get("output_contract")
    sources = [f for f in files if f["role"] == "source"]
    links = link_records(case, sources)
    audit = [{"file": f["path"], "status": f["status"], "warnings": f["warnings"],
              "empty_pages": f.get("empty_pages", [])} for f in files if f["warnings"]]
    summary = {
        "case_id": case.get("case_id"), "files": len(files), "source_files": len(sources),
        "linked_records": sum(bool(link["resolved"]) for link in links),
        "unresolved_records": [link["record_key"] for link in links
                               if not link["resolved"] or link["missing"]],
        "unique_source_hashes": len({f["sha256"] for f in sources if f["sha256"]}),
        "duplicates": {f["path"]: f["duplicate_of"] for f in sources if "duplicate_of" in f},
        "case_lists": {k: len(v) for k, v in case.items() if isinstance(v, list)},
        "issues": audit, "problems": problems,
    }
    info = {"index_step_id": args.step_id, "case_id": case.get("case_id"),
            "case_fields": list(case), "output_contract": contract,
            "required_fields": contract_fields(contract), "summary": summary}
    save_index(work, dict(info, files=files, record_links=links))
    catalog = [{"path": f["path"], "status": f["status"], "pages": len(f["pages"]),
                "parser": f.get("parser"), "sha256": f["sha256"]} for f in files]
    status = "partial" if audit or problems or summary["unresolved_records"] else "ok"
    return status, dict(summary, catalog=catalog), dict(info, catalog=catalog)


def locations(page, pattern):
    text = page["text"]
    matches = pattern.finditer(text)
    lines, paragraphs = [], []
    for match in matches:
        if not lines:
            lines = [0] + [m.end() for m in re.finditer("\n", text)]
            paragraphs = [0] + [m.end() for m in re.finditer(r"\n[ \t]*\n(?:[ \t]*\n)*", text)]
        a, b = match.span()
        line = bisect.bisect_right(lines, a)
        end_line = bisect.bisect_right(lines, b - 1)
        start = max(lines[line - 1], a - 110)
        stop = min(lines[end_line] - 1 if end_line < len(lines) else len(text), b + 110)
        yield {"page": page["page"], "line": line, "line_end": end_line,
               "paragraph": bisect.bisect_right(paragraphs, a), "column": a - lines[line - 1] + 1,
               "match": match.group(), "quote": text[start:stop]}


def search(args, work):
    if not all(q.strip() for q in args.query):
        raise ValueError("empty query")
    # Each term is a literal phrase. Permit PDF line wraps without rewriting quoted text.
    parts = [r"\s+".join(map(re.escape, q.split())) for q in args.query]
    pattern = re.compile("|".join(sorted(parts, key=len, reverse=True)), re.IGNORECASE)
    index = json.loads((work / INDEX).read_text(encoding="utf-8"))
    args.params["index_step_id"] = index.get("index_step_id")
    by_name = {f["path"]: f for f in index["files"]}
    if args.file and args.file not in by_name:
        raise ValueError(f"file not in index: {args.file}")
    selected = [by_name[args.file]] if args.file else [
        f for f in by_name.values() if f["role"] == "source" and "duplicate_of" not in f]
    counts, hits, searched, unavailable = {}, [], [], []
    total = 0
    for file in selected:
        name = file["path"]
        source = by_name[file.get("duplicate_of", name)]
        aliases = [p for p in [source["path"], *source.get("aliases", [])] if p != name]
        pages = [p for p in source["pages"] if not args.page or p["page"] == args.page]
        if not any(p["text"].strip() for p in pages):
            unavailable.append(name)
            continue
        searched.append(name)
        for page in pages:
            for hit in locations(page, pattern):
                if args.offset <= total < args.offset + args.limit:
                    hits.append(dict(hit, file=name, aliases=aliases,
                                     record_refs=source.get("record_refs", [])))
                counts[name] = counts.get(name, 0) + 1
                total += 1
    following = args.offset + len(hits)
    summary = {"case_id": index.get("case_id"), "total": total, "counts": counts,
               "searched": searched, "unavailable": unavailable,
               "next_offset": following if following < total else None}
    refs = [{k: hit[k] for k in ("file", "page", "line", "column")} for hit in hits]
    return "ok" if total else "empty", dict(summary, returned=refs), dict(summary, hits=hits)


def positive(value):
    if int(value) < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return int(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    index = commands.add_parser("index", help="inventory and extract into a separate work tree")
    index.add_argument("--input", type=Path, required=True)
    index.add_argument("--out", type=Path, required=True)
    find = commands.add_parser("search", help="case-insensitive literal phrases, OR across --query")
    find.add_argument("--work", type=Path, required=True)
    find.add_argument("--query", action="append", required=True)
    find.add_argument("--file", help="exact POSIX path relative to input")
    find.add_argument("--page", type=positive)
    find.add_argument("--limit", type=positive, default=20)
    find.add_argument("--offset", type=int, default=0)
    note = commands.add_parser("note", help="record an actual manual step or computation")
    note.add_argument("--work", type=Path, required=True)
    note.add_argument("--action", required=True)
    note.add_argument("--params", required=True, help="input expression or JSON parameters")
    note.add_argument("--summary", required=True)
    note.add_argument("--status", choices=("ok", "empty", "failed", "partial", "fallback", "retry"),
                      default="ok")
    for sub in (index, find, note):
        sub.add_argument("--subq")
        sub.add_argument("--retry-of")
    args = parser.parse_args()
    args.step_id = "S" + uuid.uuid4().hex[:12]
    if args.cmd == "index":
        args.params = {"input": str(args.input.resolve()), "out": str(args.out.resolve())}
        work = workspace(args.out, args.input.resolve())
    else:
        work = workspace(args.work)
        if args.cmd == "search":
            args.params = {k: getattr(args, k) for k in ("file", "page", "offset", "limit")}
            args.params["index"] = str(work / INDEX)
            args.params["query"] = args.query[0] if len(args.query) == 1 else args.query
        else:
            try:
                obj = json.loads(args.params)
                if isinstance(obj, dict):
                    encode(obj)
                    args.params = obj
            except ValueError:
                pass
    try:
        if args.cmd == "index":
            status, summary, response = index_input(args, work)
        elif args.cmd == "search":
            if args.offset < 0:
                raise ValueError("negative offset")
            status, summary, response = search(args, work)
        else:
            status, summary, response = args.status, args.summary, {"action": args.action}
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        step = log_step(work, args, "failed", message)
        print(encode(dict(step_id=step, status="failed", error=message)))
        return 2
    step = log_step(work, args, status, summary)
    print(encode(dict(response, step_id=step, status=status)))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.dont_write_bytecode = True
    sys.exit(main())
