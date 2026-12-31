"""Read a library without mutating it. Metadata are attributed clues, never merged across files."""

import argparse
import base64
import codecs
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zlib
from collections import defaultdict


RECOVERY = {
    "symlink": "Check the link's provenance and obtain an authorized local regular file.",
    "special_file": "Request a regular-file export before reading.",
    "unreadable": "Check permissions and source availability, then repeat the inventory.",
    "changed": "Repeat the inventory from a stable snapshot.",
    "encrypted_pdf": "Ask the owner for an authorized readable export, retain the encrypted original.",
    "damaged_pdf": "Recover a complete copy from the owner or backup and compare checksums.",
    "scan_or_blank": "Inspect listed pages visually. OCR a separate copy if authorized, then proofread.",
    "no_text": "Confirm whether empty, image-only or unsupported. Request a text export.",
    "garbled": "Verify encoding or font map with the owner and re-export as UTF-8.",
    "binary": "Inspect in a compatible reader and export searchable text separately.",
    "invalid_json": "Validate the source JSON and request a corrected copy.",
    "invalid_csv": "Check quoting, encoding and delimiter against the source.",
    "parse_error": "Inspect manually and retry extraction on a separately exported copy.",
}


def flag(item, code):
    if code not in item["issues"]:
        item["issues"].append(code)
        item["recovery"] = " ".join(RECOVERY[c] for c in item["issues"])


def decode(raw):
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                     (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc), enc
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


# Conservative PDF fallback for basic literal strings, hex strings and TJ arrays.
# Complex fonts, object streams and page trees need review or a full PDF reader.
ESCAPE = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
          b"\r\n": b"", b"\n": b"", b"\r": b""}


def pdf_string(operand):
    def unescape(m):
        val = m[1]
        if val[:1] in b"01234567":
            return bytes([int(val, 8) % 256])
        return ESCAPE.get(val, val)

    if operand.startswith(b"<"):
        digits = re.sub(rb"\s+", b"", operand[1:-1])
        raw = bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii"))
    else:
        raw = re.sub(rb"\\([0-7]{1,3}|\r\n|.)", unescape, operand[1:-1], flags=re.S)
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


PDF_TEXT_OPERATOR = re.compile(rb"\((?:\\.|[^()\\]|\((?:\\.|[^()\\])*\))*\)|<[a-fA-F0-9\s]+>|Tj|TJ|'|\"", re.S)


def simple_stream(obj):
    parts = re.split(rb"\bstream\r?\n", obj, maxsplit=1)
    if len(parts) != 2 or b"/Image" in parts[0]:
        return ""
    header, stream = parts
    stream = stream.rsplit(b"endstream", 1)[0]
    if b"/ASCII85Decode" in header:
        stream = base64.a85decode(stream.rstrip(), adobe=True)
    if b"/FlateDecode" in header:
        stream = zlib.decompress(stream)
    lines = []
    for block in re.finditer(rb"\bBT\b(.*?)\bET\b", stream, re.S):
        pieces = []
        for operand in PDF_TEXT_OPERATOR.findall(block[1]):
            if operand.startswith((b"(", b"<")):
                pieces.append(pdf_string(operand))
            elif pieces:
                lines.append("".join(pieces))
                pieces.clear()
    return "\n".join(lines)


def simple_pages(raw, item):
    item["notes"].append("Basic PDF extraction only. Verify glyphs, omitted streams and page order.")
    objects = {m[1]: m[2] for m in re.finditer(rb"(\d+\s+\d+)\s+obj\b(.*?)\bendobj\b", raw, re.S)}
    pages, streams = [], {}
    info = re.search(rb"/Info\s+(\d+\s+\d+)\s+R", raw)
    if info and "pdf_info" not in item:
        obj = objects.get(info[1], b"")
        for match in re.finditer(rb"/(Title|Author|Subject|Keywords)\s*", obj):
            operand = PDF_TEXT_OPERATOR.match(obj, match.end())
            if operand and operand[0].startswith((b"(", b"<")):
                item.setdefault("pdf_info", {})[match[1].decode("ascii")] = pdf_string(operand[0])
    for key, obj in objects.items():
        header = obj.partition(b"stream")[0]
        key = b" ".join(key.split())
        if re.search(rb"/Type\s*/Page\b", header):
            contents = re.search(rb"/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)", header, re.S)
            refs = re.findall(rb"(\d+\s+\d+)\s+R", contents[1]) if contents else []
            pages.append([b" ".join(ref.split()) for ref in refs])
        if b"stream" in obj:
            try:
                streams[key] = simple_stream(obj)
            except (ValueError, zlib.error):
                item["notes"].append("Unreadable PDF stream " + key.decode("ascii"))
    if not pages:
        item["notes"].append("No accessible page tree. Check text directly against the PDF.")
        if not objects:
            flag(item, "damaged_pdf")
        return [text for text in streams.values() if text] or [""]
    return ["\n".join(streams.get(ref, "") for ref in page) for page in pages]


def extract_pdf(raw, item):
    if b"%PDF-" not in raw[:1024] or b"%%EOF" not in raw:
        flag(item, "damaged_pdf")
    if re.search(rb"/Encrypt\b", raw):
        flag(item, "encrypted_pdf")
        return
    pages = None
    for name, options in (("pdfinfo", []), ("pdftotext", ["-enc", "UTF-8", "-layout"])):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            run = subprocess.run([exe, *options, "-", *(["-"] if options else [])],
                                 input=raw, capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired):
            item["notes"].append(name + " unavailable or timed out")
            continue
        if b"password" in run.stderr.lower():
            flag(item, "encrypted_pdf")
            return
        if run.returncode:
            item["notes"].append(name + " failed, verify PDF structure")
            if b"Syntax Error" in run.stderr:
                flag(item, "damaged_pdf")
            continue
        text = run.stdout.decode("utf-8", errors="replace")
        if name == "pdfinfo":
            item["pdf_info"] = dict(re.findall(
                r"^(Title|Author|Subject|Keywords|Pages|Encrypted):[ \t]*(.*)$", text, re.M))
        else:
            pages = text.removesuffix("\f").split("\f")
    item["extractor"] = "pdftotext" if pages is not None else "stdlib-pdf"
    if pages is None:
        pages = simple_pages(raw, item)
    item["text"] = "\f".join(pages)
    item["empty_pages"] = [i for i, page in enumerate(pages, 1) if not page.strip()]
    if item["empty_pages"] and "damaged_pdf" not in item["issues"]:
        if len(item["empty_pages"]) == len(pages):
            flag(item, "scan_or_blank")
        else:
            item["notes"].append(RECOVERY["scan_or_blank"])


def key(s):
    return re.sub(r"[\s_-]+", "", str(s).casefold())


LABELS = {
    "title": "title|标题|题名|篇名",
    "authors": "author|authors|creator|creators|作者|著者",
    "year": "year|publication_year|publication_date|published|date|年份|发表年份|出版年",
    "journal": "journal|publicationtitle|venue|booktitle|container-title|期刊|刊名",
    "doi": "doi", "arxiv": "arxiv|arxiv_id|eprint", "version": "version|版本|文献版本",
    "aliases": "aliases|alias|别名|别称", "keywords": "keywords|keyword|关键词|关键字",
}
FIELDS = {key(label): field for field, names in LABELS.items() for label in names.split("|")}
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-z0-9+]+", re.I)
ARXIV = re.compile(r"(?i)(?:arxiv\s*[:：]\s*|arxiv\.org/(?:abs|pdf)/)?"
                   r"(\b(?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?\b)")
ADMIN = re.compile(r"administrative[ _-]+(?:version|note|revision)|行政(?:性)?(?:版|修订|说明)|管理版本", re.I)
MENTION = re.compile(ADMIN.pattern + r"|arxiv\s*[:：]|arxiv\.org/(?:abs|pdf)/|alias(?:es)?|别名|别称|"
                     r"preprint|version|revision|revised|supplement(?:ary)?|预印本|版本|正式版|修订|补充材料", re.I)


def normalize(field, value):
    if isinstance(value, str) and value.strip().lower() in ("unknown", "n/a", "null", "未提供", "未知"):
        return ""
    if field in ("authors", "aliases", "keywords"):
        if isinstance(value, str):
            sep = r"\s+and\s+|[;；、]" if field == "authors" else r"[,，;；、]"
            value = re.split(sep, value.strip("[]"), flags=re.I)
        if not isinstance(value, list):
            value = [value]
        out = []
        for val in value:
            if isinstance(val, dict) and field == "authors":
                person = {key(k): v for k, v in val.items()}
                if key(person.get("creatortype") or person.get("role") or "author") != "author":
                    continue
                parts = (person.get("given") or person.get("firstname"),
                         person.get("family") or person.get("lastname"))
                val = person.get("name") or " ".join(s for s in parts if isinstance(s, str))
            if isinstance(val, str) and val.strip():
                out.append(val.strip(" \t'\""))
        return out
    if type(value) not in (str, int):
        return ""
    value = str(value).strip().strip("'\"")
    if field == "year":
        years = re.findall(r"(?<!\d)\d{4}(?!\d)", value)
        return years[0] if len(years) == 1 else ""
    if field == "doi":
        m = DOI.search(value)
        if not m:
            return ""
        value = m[0].lower().rstrip(".,;:")
        while value.count(")") > value.count("("):
            value = value[:-1]
    if field == "arxiv":
        m = ARXIV.search(value)
        return m[1] if m else ""
    return value


def json_records(obj, loc="$"):
    if isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from json_records(value, f"{loc}[{i}]")
    elif isinstance(obj, dict):
        yield loc, obj
        for name, value in obj.items():
            if key(name) not in FIELDS and isinstance(value, (dict, list)):
                suffix = "." + name if name.isidentifier() else "[" + json.dumps(name) + "]"
                yield from json_records(value, loc + suffix)


def records(text, fmt):
    if fmt == "json":
        yield from json_records(json.loads(text))
    elif fmt in ("csv", "tsv"):
        reader = csv.DictReader(io.StringIO(text, newline=""),
                                delimiter="\t" if fmt == "tsv" else ",", strict=True)
        for row in reader:
            yield f"L{reader.line_num}", row
    elif fmt in ("bib", "bibtex"):
        for part in re.split(r"(?im)^\s*@\w+\s*[{(]", text)[1:]:
            key, _, body = part.partition(",")
            fields = {}
            for m in re.finditer(r'(\w+)\s*=\s*(\{(?:[^{}]|\{[^{}]*\})*\}|"(?:\\.|[^"\\])*"|\d+)', body):
                value = m[2]
                fields[m[1]] = value if value.isdigit() else value[1:-1].replace("{", "").replace("}", "")
            yield "@" + key.strip(), fields


def clues(item):
    metadata, evidence, text = item["metadata"], item["evidence"], item["text"]
    fmt = item["format"]

    def add(field, value, location):
        val = normalize(field, value)
        if val and not metadata[field]:
            metadata[field] = val
            evidence[field] = location

    structured = fmt in ("json", "csv", "tsv", "bib", "bibtex")
    if structured:
        rows = []
        for loc, obj in records(text, fmt):
            record = {}
            for name, value in obj.items():
                field = FIELDS.get(key(name))
                if field == "version" and isinstance(value, int):
                    # Numeric Zotero synchronization counters are not paper revisions.
                    continue
                if field:
                    val = normalize(field, value)
                    if val:
                        record[field] = val
            if record:
                rows.append({"location": loc, "metadata": record})
        item["records"] = rows
        if len(rows) == 1 and (fmt in ("bib", "bibtex") or rows[0]["location"] in ("$", "$.metadata", "$.data")):
            metadata.update(rows[0]["metadata"])
            evidence.update(dict.fromkeys(rows[0]["metadata"], rows[0]["location"]))

    header = True
    page = 1
    for i, line in enumerate(text.split("\n"), 1):
        for j, value in enumerate(line.split("\f")):
            page += int(j > 0)
            value = value.strip()
            location = f"p{page}/L{i}" if fmt == "pdf" else f"L{i}"
            for match in DOI.finditer(value):
                item["doi_mentions"].append({"doi": normalize("doi", match[0]), "location": location})
            for match in MENTION.finditer(value):
                item["mentions"].append({"term": match[0], "location": location, "offset": match.start()})
            if structured:
                continue
            if re.match(r"^(?:#+\s*)?(references|bibliography|参考文献|参考资料)\s*[:：]?$", value, re.I):
                header = False
            if not header or page > 1:
                continue
            label = re.match(r"^(?:[-*#]+\s*)?([^:：=]{1,40})[:：=]\s*(.*)$", value)
            field = FIELDS.get(key(label[1].strip(" *"))) if label else None
            if field:
                add(field, label[2].strip("* "), location)
            if value.startswith("# "):
                add("title", value[2:].strip(), location)
            if re.match(r"^https?://(?:dx\.)?doi\.org/", value, re.I):
                add("doi", value, location)
            if re.match(r"^(?:(?:preprint|预印本)\s+)?(?:https?://arxiv\.org/|arxiv\s*[:：])", value, re.I):
                add("arxiv", value, location)
            if ADMIN.search(value):
                item["administrative_note"] = True
                if ADMIN.match(value.lstrip("# ")):
                    add("version", "administrative note", location)
            marker = re.match(r"^(preprint|version of record|accepted manuscript|supplementary material|"
                              r"预印本|正式版|修订版|补充材料)(?:\b|[:：])", value, re.I)
            if marker:
                add("version", marker[1], location)
    if metadata["arxiv"] and not metadata["version"]:
        add("version", "arXiv", evidence["arxiv"])
    if item.get("administrative_note"):
        item["notes"].append("Administrative version evidence alone cannot establish publisher revision.")


def inspect_file(path, rel, mode):
    item = {"path": rel, "source": rel, "role": "control" if rel in ("case.json", "task.md") else "material",
            "format": path.suffix[1:].lower(), "mode": stat.filemode(mode), "readable": False,
            "sha256": "", "size": None, "text": "", "encoding": "", "extractor": "",
            "metadata": {k: [] if k in ("authors", "aliases", "keywords") else "" for k in LABELS},
            "evidence": {}, "doi_mentions": [], "mentions": [], "empty_pages": [],
            "issues": [], "recovery": "", "notes": []}
    try:
        if mode == 0:
            flag(item, "unreadable")
            return item
        if stat.S_ISLNK(mode):
            flag(item, "symlink")
            return item
        if not stat.S_ISREG(mode):
            flag(item, "special_file")
            return item
        with path.open("rb") as f:
            before = os.fstat(f.fileno())
            raw = f.read()
            after = os.fstat(f.fileno())
        item.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw), readable=True)
        if before.st_mtime_ns != after.st_mtime_ns or before.st_size != len(raw):
            flag(item, "changed")
        if item["format"] == "pdf" or raw[:1024].lstrip().startswith(b"%PDF-"):
            item["format"] = "pdf"
            extract_pdf(raw, item)
        else:
            item["extractor"] = "text"
            if b"\0" in raw and not raw.startswith((b"\xff\xfe", b"\xfe\xff", b"\0\0\xfe\xff")):
                flag(item, "binary")
                return item
            item["text"], item["encoding"] = decode(raw)
            if item["encoding"] == "gb18030":
                item["notes"].append("Inferred GB18030, verify encoding against original.")
        if not item["text"].strip():
            if "encrypted_pdf" not in item["issues"]:
                flag(item, "no_text")
        elif re.search(r"[\uFFFD\x00-\x08\x0b\x0e-\x1f]", item["text"]):
            flag(item, "garbled")
        elif item["role"] == "material":
            clues(item)
    except UnicodeDecodeError:
        flag(item, "garbled")
    except json.JSONDecodeError:
        flag(item, "invalid_json")
    except csv.Error:
        flag(item, "invalid_csv")
    except OSError:
        flag(item, "unreadable")
    except (ValueError, RecursionError, OverflowError, MemoryError):
        flag(item, "parse_error")
    return item


def group_files(files):
    hashes, links = defaultdict(list), defaultdict(list)
    for item in files:
        if item["role"] == "control" or not item["sha256"]:
            continue
        hashes[item["sha256"]].append(item["path"])
        if item["issues"] or item.get("administrative_note"):
            continue
        for row in item.get("records", [item]):
            m = row["metadata"]
            ref = {"path": item["path"], "location": row.get("location", item["evidence"])}
            if m.get("doi"):
                links["doi", m["doi"]].append(ref)
            if m.get("arxiv"):
                links["arxiv", re.sub(r"v\d+$", "", m["arxiv"], flags=re.I).lower()].append(ref)
            if m.get("authors") and m.get("title") and m.get("year"):
                parts = [m["title"], m["authors"][0], m["year"]]
                norm = "|".join(re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", p).casefold()) for p in parts)
                links["title_author_year", norm].append(ref)
    return ([{"sha256": key, "paths": paths} for key, paths in hashes.items() if len(paths) > 1],
            [{"basis": kind, "value": value, "paths": sorted({r["path"] for r in refs}), "refs": refs}
             for (kind, value), refs in links.items() if len(refs) > 1])


def scan(root: Path) -> dict:
    root = Path(root).resolve()
    files, directories, pending = [], [], [root]
    while pending:
        folder = pending.pop()
        info = {"path": folder.relative_to(root).as_posix(), "issues": [], "recovery": ""}
        directories.append(info)
        try:
            info["mode"] = stat.filemode(folder.stat().st_mode)
            entries = sorted(folder.iterdir())
        except OSError:
            flag(info, "unreadable")
            continue
        for path in entries:
            try:
                s = path.lstat()
                mode = s.st_mode
                if getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    mode = stat.S_IFLNK
            except OSError:
                mode = 0
            if stat.S_ISDIR(mode):
                pending.append(path)
            else:
                files.append(inspect_file(path, path.relative_to(root).as_posix(), mode))
    files.sort(key=lambda x: x["path"])
    directories.sort(key=lambda x: x["path"])
    case = {}
    for item in files:
        if item["path"] == "case.json":
            try:
                obj = json.loads(item["text"])
                if isinstance(obj, dict):
                    case = obj
                else:
                    flag(item, "invalid_json")
            except (ValueError, RecursionError):
                flag(item, "invalid_json")
    duplicates, candidates = group_files(files)
    return {"input_root": str(root), "case_id": case.get("case_id"), "output_contract": case.get("output_contract"),
            "files": files, "directories": directories, "duplicate_groups": duplicates,
            "relation_candidates": candidates}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root, work = args.input.resolve(), args.out.resolve()
    if not root.is_dir() or root == work or root in work.parents:
        parser.error("Provide an existing input directory and separate work directory outside it.")
    profile = scan(root)
    work.mkdir(parents=True, exist_ok=True)
    target = work / "collection_profile.json"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", errors="backslashreplace",
                                     dir=work, delete=False) as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    os.replace(f.name, target)
    print(json.dumps({"profile": str(target), "files": len(profile["files"]),
                      "duplicates": len(profile["duplicate_groups"]),
                      "issues": sum(bool(x["issues"]) for x in profile["files"])}))


if __name__ == "__main__":
    main()
