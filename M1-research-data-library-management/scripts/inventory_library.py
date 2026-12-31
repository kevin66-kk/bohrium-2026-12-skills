"""Read-only census. Candidate fields are evidence to inspect, never resolved identities."""
import argparse
import csv
import hashlib
import io
import json
import math
import mmap
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import defaultdict


HINTS = {
    "aliases": re.compile(r"alias|aka\b|alternate.?name|renam|别名|旧名|映射|改名", re.I),
    "version_notes": re.compile(
        r"supersed|version|revision|replace[ds]?|changelog|administrative|版本|替代|取代|修订|行政", re.I),
    "metadata": re.compile(
        r"metadata|catalog|bibliogr|manifest|zotero|author|creator|title|doi\b|isbn|year|journal|"
        r"\bdate\b|publisher|issued|keywords|published|project|instrument|license|rights|access|"
        r"permission|元数据|清单|目录|作者|标题|题名|年份|日期|期刊|关键词|项目|仪器|权限|许可|来源", re.I),
}
KEY_VALUE = re.compile(r"^\s*[-*]?\s*([^:=：\n]{1,100}?)\s*[:=：]\s*(.+?)\s*$")


def roles(label):
    return {group for group, pattern in HINTS.items() if pattern.search(label)}


def evidence(result, entry, locator, fields, hints=()):
    groups = set(hints).union(roles(" ".join(fields)))
    for group in groups:
        result[group].append({"source": entry["path"], "locator": locator, "fields": fields})


def issue(result, entry, code, detail=""):
    if code not in entry["issues"]:
        entry["issues"].append(code)
        result["issues"].append({"path": entry["path"], "code": code, "detail": str(detail)})


def json_rows(data, emit, hints, pointer=""):
    """Locate scalar fields of each record by JSON Pointer, retaining compound author lists."""
    if isinstance(data, list):
        for i, child in enumerate(data):
            json_rows(child, emit, hints, f"{pointer}/{i}")
    elif isinstance(data, dict):
        fields = {}
        for key, value in data.items():
            nested = isinstance(value, dict) or (isinstance(value, list)
                                                and any(isinstance(v, (dict, list)) for v in value))
            if nested and key.lower() not in {
                    "author", "authors", "creators", "tags", "keywords", "作者", "关键词"}:
                pointer_key = key.replace("~", "~0").replace("/", "~1")
                json_rows(value, emit, hints | roles(key), f"{pointer}/{pointer_key}")
            else:
                fields[key] = value
        if fields:
            emit("#" + pointer, fields, hints)
    elif hints:
        emit("#" + pointer, {"value": data}, hints)


def read_records(stream, result, entry):
    path, kind = entry["path"], entry["type"]
    hints = roles(Path(path).stem)

    def emit(locator, fields, groups):
        evidence(result, entry, locator, fields, groups)

    def reject(value):
        raise ValueError(f"Non-finite JSON value {value}")

    def real(token):
        value = float(token)
        return value if math.isfinite(value) else reject(token)

    def record(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            issue(result, entry, "duplicate_json_key", "Review raw keys before using values")
        return obj

    if kind in {"json", "jsonl", "ndjson"}:
        encoded = [stream.read()] if kind == "json" else stream
        for n, line in enumerate(encoded, 1):
            if kind != "json" and not line.strip():
                continue
            try:
                data = json.loads(line, parse_constant=reject, parse_float=real, object_pairs_hook=record)
                if path == "case.json":
                    if not isinstance(data, dict):
                        raise ValueError("case.json must contain an object")
                    for key in ("case_id", "output_contract"):
                        result[key] = data.get(key)
                    # Contract and instruction examples are not documentary evidence.
                    data = {k: v for k, v in data.items() if k != "output_contract" and roles(k)}
                if kind == "json":
                    json_rows(data, emit, hints)
                else:
                    json_rows(data, lambda p, f, h: emit(f"L{n}{p}", f, h), hints)
            except (ValueError, RecursionError) as exc:
                issue(result, entry, "invalid_json", f"Record {n}: {exc}")
    elif kind in {"csv", "tsv"}:
        rows = csv.reader(stream, delimiter="\t" if kind == "tsv" else ",", strict=True)
        header = next(rows, [])
        entry["columns"] = header
        unique = len(header) == len(set(header))
        if not unique or not header:
            issue(result, entry, "invalid_csv", "Duplicate or missing header")
        groups = hints | roles(" ".join(header))
        for row in rows:
            if not row:
                continue
            if len(row) != len(header) or not unique:
                issue(result, entry, "invalid_csv", f"Ambiguous columns at L{rows.line_num}")
                fields = {"raw_cells": row}
            elif groups:
                fields = dict(zip(header, row))
            else:
                continue
            emit(f"L{rows.line_num}", fields, groups)
        entry["lines"] = rows.line_num
    elif path != "task.md":
        for n, line in enumerate(stream, 1):
            text = line.strip()
            if not text:
                continue
            match = KEY_VALUE.match(text)
            if match:
                fields = {match[1]: match[2]}
            elif kind in {"bib", "ris"}:
                fields = {"text": text}
            elif hints or roles(text) & {"aliases", "version_notes"}:
                fields = {"text": text}
            else:
                continue
            groups = hints | (roles(text) & {"aliases", "version_notes"})
            if kind in {"bib", "ris"}:
                groups.add("metadata")
            emit(f"L{n}", fields, groups)


def inspect_zip(file, result, entry):
    # No extraction. Read only small core properties. Central directory ≠ CRC verification.
    with zipfile.ZipFile(file) as package:
        members = package.infolist()
        entry["member_count"] = len(members)
        if any(member.flag_bits & 1 for member in members):
            issue(result, entry, "encrypted_archive")
            return
        for part in ("docProps/core.xml", "meta.xml"):
            if part not in package.namelist():
                continue
            if package.getinfo(part).file_size > 1024 * 1024:
                issue(result, entry, "metadata_unverified", part)
                continue
            xml = package.read(part)
            if b"<!DOCTYPE" in xml.upper():
                issue(result, entry, "metadata_unverified", part)
                continue
            for i, node in enumerate(ET.fromstring(xml).iter()):
                if node.text and node.text.strip():
                    field = node.tag.split("}")[-1]
                    evidence(result, entry, f"{part} element {i}", {field: node.text}, {"metadata"})


OBJECT = re.compile(rb"\b(\d+\s+\d+)\s+obj\b")
REF = re.compile(rb"(\d+\s+\d+)\s+R\b")


def stream_signal(pdf, start, end, header):
    """Only simple, bounded streams. A text operator is not proof of extractable text."""
    limit = 8 * 1024 * 1024
    if end < start or end - start > limit:
        return "pdf_text_unverified"
    body = pdf[start:end]
    if b"/Filter" in header:
        if not re.search(rb"/Filter\s*/FlateDecode\b", header):
            return "pdf_text_unverified"
        decoder = zlib.decompressobj()
        try:
            body = decoder.decompress(body, limit)
        except zlib.error:
            return "pdf_text_unverified"
        if not decoder.eof:
            return "pdf_text_unverified"
    if re.search(rb"\bBT\b", body) and re.search(rb"\bT[jJ]\b|['\"]", body):
        return "text_operators"
    return "scan_or_blank"


def inspect_pdf(file, result, entry):
    # Object numbers identify evidence, not page ordinals. Never decode encrypted payloads.
    pages, streams = [], {}
    entry["pdf_pages"] = pages
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as pdf:
        if b"%PDF-" not in pdf[:1024] or b"%%EOF" not in pdf[-4096:]:
            issue(result, entry, "corrupt_pdf", "Missing header or EOF marker")
        if re.search(rb"/Encrypt\b", pdf):
            issue(result, entry, "encrypted_pdf")
            return
        info = re.search(rb"/Info\s+(\d+\s+\d+)\s+R\b", pdf)
        for obj in OBJECT.finditer(pdf):
            number = obj[1].decode("ascii")
            start = obj.end()
            end = pdf.find(b"endobj", start)
            if end < 0:
                issue(result, entry, "corrupt_pdf", "Missing endobj")
                break
            stream = pdf.find(b"stream", start, end)
            header_end = end if stream < 0 else stream
            if header_end - start > 1024 * 1024:
                issue(result, entry, "pdf_text_unverified", number)
                continue
            header = pdf[start:header_end]
            if info and info[1] == obj[1]:
                fields = {}
                for k, v in re.findall(rb"/(Title|Author|Subject|Keywords|CreationDate)\s*\(([^()\\]*)\)", header):
                    if v.isascii() and b"\x00" not in v:
                        fields[k.decode()] = v.decode()
                if fields:
                    evidence(result, entry, "Info object " + number, fields, {"metadata"})
            if re.search(rb"/Type\s*/Page\b", header):
                content = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", header)
                refs = [ref.decode() for ref in REF.findall(content[1])] if content else []
                pages.append({"object": number, "contents": refs})
            if stream >= 0:
                offset = stream + 6
                offset += 2 if pdf[offset:offset+2] == b"\r\n" else 1
                streams[number] = (offset, pdf.find(b"endstream", offset, end), header)
        if not pages:
            issue(result, entry, "pdf_text_unverified", "No directly readable page objects")
        for page in pages:
            signals = {stream_signal(pdf, *streams[ref]) if ref in streams else "pdf_text_unverified"
                       for ref in page["contents"]}
            if "text_operators" in signals:
                page["signal"] = "text_operators"
            else:
                code = "pdf_text_unverified" if "pdf_text_unverified" in signals else "scan_or_blank"
                page["signal"] = code
                issue(result, entry, code, "Inspect pdf_pages; object IDs are not page numbers")


def inspect(file, result, entry):
    kind = entry["type"]
    header = file.read(1024)
    file.seek(0)
    if not header:
        issue(result, entry, "empty")
        return
    if kind == "pdf" or header.lstrip().startswith(b"%PDF-"):
        if kind != "pdf":
            issue(result, entry, "type_mismatch", "PDF signature")
        inspect_pdf(file, result, entry)
    elif kind in {"zip", "docx", "pptx", "xlsx", "odt", "ods", "odp"} or header.startswith(b"PK\x03\x04"):
        try:
            inspect_zip(file, result, entry)
        except (zipfile.BadZipFile, ET.ParseError, zlib.error, EOFError) as exc:
            issue(result, entry, "corrupt_archive", exc)
    elif kind in {"csv", "tsv", "json", "jsonl", "ndjson", "md", "txt", "bib", "ris", "yml", "yaml"}:
        codec = "utf-16" if header.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        entry["encoding_attempted"] = codec
        with io.TextIOWrapper(file, encoding=codec, newline="") as stream:
            try:
                read_records(stream, result, entry)
            except UnicodeError as exc:
                issue(result, entry, "undecodable", exc)
            except csv.Error as exc:
                issue(result, entry, "invalid_csv", exc)


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024


def snapshot(path, root, result):
    rel = path.relative_to(root).as_posix()
    entry = {"path": rel, "type": path.suffix.lower()[1:] or "unknown", "size": None,
             "mode": None, "sha256": None, "issues": []}
    try:
        info = path.lstat()
    except OSError as exc:
        result["files"].append(entry)
        issue(result, entry, "unreadable", exc)
        return []
    entry.update(mode=f"{stat.S_IMODE(info.st_mode):04o}", mtime_ns=info.st_mtime_ns, size=info.st_size)
    link = is_link(info)
    directory = not link and stat.S_ISDIR(info.st_mode)
    result["directories" if directory else "files"].append(entry)
    if link:
        entry["type"] = "link"
        issue(result, entry, "symlink", "Link or reparse point not followed")
        return []
    if directory:
        entry["type"] = "directory"
    if not info.st_mode & 0o444 or (directory and os.name != "nt" and not info.st_mode & 0o111):
        issue(result, entry, "no_read_bits", "Confirm access before reading")
        return []
    try:
        if directory:
            return sorted(path.iterdir(), key=lambda p: p.name, reverse=True)
        if not stat.S_ISREG(info.st_mode):
            issue(result, entry, "non_regular")
            return []
        hashed = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                hashed.update(chunk)
            entry["sha256"] = hashed.hexdigest()
            file.seek(0)
            try:
                inspect(file, result, entry)
            except Exception as exc:
                # A single malformed container must not discard the census or its byte hash.
                issue(result, entry, "inspection_failed", f"{type(exc).__name__}: {exc}")
        after = path.lstat()
        if not os.path.samestat(info, after) or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            entry["sha256"] = None
            issue(result, entry, "changed", "Source changed during inventory; repeat on stable input")
    except OSError as exc:
        entry["sha256"] = None
        issue(result, entry, "unreadable", exc)
    return []


def inventory(root):
    result = {"case_id": None, "output_contract": None, "files": [], "directories": [],
              "issues": [], "metadata": [], "aliases": [], "version_notes": []}
    stack = [root]
    while stack:
        stack.extend(snapshot(stack.pop(), root, result))
    hashes, names = defaultdict(list), defaultdict(list)
    for entry in result["files"]:
        name = unicodedata.normalize("NFC", Path(entry["path"]).name).casefold()
        names[name].append(entry)
        if entry["sha256"]:
            hashes[entry["sha256"]].append(entry["path"])
    result["duplicate_groups"] = [{"sha256": key, "paths": paths}
                                  for key, paths in hashes.items() if len(paths) > 1]
    result["name_collisions"] = [
        {"name": name, "paths": [e["path"] for e in items]}
        for name, items in names.items() if len(items) > 1
        and (len({e["sha256"] for e in items}) > 1 or not items[0]["sha256"])]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="Separate working directory")
    args = parser.parse_args()
    for path in (args.input, args.out):
        try:
            if is_link(path.lstat()):
                parser.error("Do not use symlink roots")
        except FileNotFoundError:
            pass
    root, work = args.input.resolve(), args.out.resolve()
    if not root.is_dir() or work == root or root in work.parents or work in root.parents:
        parser.error("Use disjoint input and work directories")
    work.mkdir(parents=True, exist_ok=True)
    csv.field_size_limit(2**31 - 1)
    result = inventory(root)
    with tempfile.NamedTemporaryFile("w", dir=work, encoding="utf-8", errors="backslashreplace",
                                     delete=False) as temp:
        try:
            json.dump(result, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
            temp.close()
            os.replace(temp.name, work / "library_inventory.json")
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)
    print(json.dumps({key: len(value) for key, value in result.items()
                      if key != "output_contract" and isinstance(value, list)}))


if __name__ == "__main__":
    main()
