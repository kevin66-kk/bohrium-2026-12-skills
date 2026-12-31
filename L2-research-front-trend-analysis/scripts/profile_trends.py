"""Read a local research corpus without changing it. All metadata are candidates."""
import argparse
import csv
import hashlib
import io
import itertools
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path


def tabulate(rows, windows=(), topics=(), start=None, end=None):
    """Count screened studies once per topic. Years and window endpoints are inclusive."""
    by_year = defaultdict(list)
    labels, seen, unknown, excluded = set(topics), set(), [], []
    for row in rows:
        rid = row["id"]
        if not rid or rid in seen:
            raise ValueError(f"Missing or repeated study id: {rid!r}")
        seen.add(rid)
        if row.get("duplicate_of") or not row.get("include", True):
            excluded.append(rid)
            continue
        tags = row.get("topics", ())
        if isinstance(tags, str):
            raise ValueError(f"{rid}: supply a list of topic labels")
        tags = set(tags)
        labels.update(tags)
        year = row.get("year")
        if year in (None, ""):
            unknown.append(rid)
        elif re.fullmatch(r"[1-9][0-9]{3}", str(year)):
            by_year[int(year)].append((rid, tags))
        else:
            raise ValueError(f"{rid}: check year {year!r}")
    if start is None:
        start = min(by_year, default=None)
    if end is None:
        end = max(by_year, default=None)
    bounds = [] if start is None or end is None else [(start, end)]
    windows = list(windows)
    for group in (bounds, windows):
        previous = 0
        for a, b in group:
            if not previous < a <= b <= 9999:
                raise ValueError("Use ordered, disjoint, inclusive windows")
            previous = b

    def table(groups):
        result = []
        for a, b in groups:
            members = [r for y in range(a, b + 1) for r in by_year.get(y, ())]
            n = len(members)
            prev = result[-1] if result else None
            same = prev and prev["end"] - prev["start"] == b - a and prev["end"] + 1 == a
            base = prev["n"] if same else None
            cells = {}
            for t in sorted(labels):
                ids = [rid for rid, tags in members if t in tags]
                share = 100 * len(ids) / n if n else None
                diff = share - 100 * prev["topics"][t]["n"] / base if n and base else None
                cells[t] = {"n": len(ids), "ids": ids, "share_pct": share, "delta_pp": diff}
            result.append({"start": a, "end": b, "ids": [rid for rid, _ in members],
                           "n": n, "delta_n": n - base if base is not None else None,
                           "growth_pct": 100 * (n - base) / base if base else None,
                           "topics": cells})
        return result

    def outside(groups):
        return [rid for y, items in by_year.items() if not any(a <= y <= b for a, b in groups)
                for rid, _ in items]

    return {"annual": table((y, y) for a, b in bounds for y in range(a, b + 1)),
            "windows": table(windows), "unknown_year": unknown, "excluded": excluded,
            "outside_annual": outside(bounds), "outside_windows": outside(windows)}


def key(value):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", str(value)).casefold())


def clean(value):
    if isinstance(value, (list, tuple)):
        return "; ".join(map(clean, value))
    if isinstance(value, dict):
        if "date-parts" in value:
            return clean(value["date-parts"])
        return "; ".join(map(clean, value.values()))
    return "" if value is None else str(value).strip()


def load_json(text):
    def invalid(value):
        raise ValueError("Nonfinite number " + value)
    return json.loads(text, parse_constant=invalid)


YEAR = re.compile(r"(?<![0-9])(?:1[5-9]|20|21)[0-9]{2}(?![0-9])")
DOI = re.compile(r"(?i)\b10\.\d{4,9}/[^\s<>\"{}]+")
DATE_KEYS = {
    "online": "online onlinefirst earlyaccess epub epubdate epubyear firstonline onlinepublication "
              "firstpublishedonline datepublishedonline availableonline publishedelectronic "
              "publishedonline onlinepublished onlinedate onlineyear onlinepublicationdate "
              "onlinepublicationyear publishedonlinedate onlinefirstdate onlinefirstyear "
              "首次在线 在线发表 在线出版 在线年份 网络首发 在线出版年 在线发表年 在线发表日期",
    "print": "print printed publishedprint printpublished issuedate issueyear inprint "
             "printdate printyear dateprint publicationprint printpublicationdate journalyear "
             "journaldate publishedprintdate coverdate 见刊 见刊年 见刊年份 卷期年 正式见刊 纸刊年 印刷年",
    "preprint": "preprint preprintyear preprintdate posteddate dateposted firstposted posted "
                "arxivyear arxivdate arxivpublished 预印本 预印本年 预印本年份 预印本日期 预印本发布",
    "issued": "year py date issued published publication publishedyear pubyear publicationyear "
              "yearpublished publicationdate datepublished publisheddate pubdate firstpublished "
              "headingyear 年份 年 出版日期 发表年份 发表时间 发表年 出版年 发表日期 出版年份 发表",
}
KIND = {k: role for role, names in DATE_KEYS.items() for k in names.split()}
PRIORITY = ("online", "print", "issued", "preprint")
TITLE_KEYS = ("title", "articletitle", "papertitle", "documenttitle", "ti", "题名", "标题", "篇名")
SOURCE_KEYS = ("sourcepath", "filepath", "sourcefile", "pdffile", "pdfpath", "path", "file",
               "filename", "source", "文件", "来源文件")
ROW_KEYS = set(TITLE_KEYS + ("doi", "pmid", "arxivid", "recordid", "paperid", "abstract", "题录号"))
COLLECTIONS = {"records", "papers", "articles", "publications", "references", "studies",
               "citations", "documents", "items", "literature", "bibliography", "题录", "文献"}


def json_rows(obj, pointer="$", in_list=False):
    """Preserve JSON pointers. Do not flatten authors, date-parts or references of a paper."""
    if isinstance(obj, list):
        for i, value in enumerate(obj):
            if isinstance(value, (dict, list)):
                yield from json_rows(value, f"{pointer}/{i}", True)
    elif isinstance(obj, dict):
        names = {key(k) for k in obj}
        leaf = names & ROW_KEYS or (names & KIND.keys() and names & {"id", *SOURCE_KEYS})
        nested = any(key(k) in COLLECTIONS - {"references", "citations"} and
                     isinstance(v, (dict, list)) for k, v in obj.items())
        if not nested and (leaf or (in_list and names & set(SOURCE_KEYS))):
            yield pointer, obj
            return
        for k, value in obj.items():
            if isinstance(value, (list, dict)):
                part = str(k).replace("~", "~0").replace("/", "~1")
                yield from json_rows(value, pointer + "/" + part, key(k) in COLLECTIONS)


def bib_rows(text, warnings):
    """Scan balanced fields, including nested braces and quoted commas."""
    pos, counted, line = 0, 0, 1
    entry = re.compile(r"@(\w+)\s*([({])")
    while True:
        match = entry.search(text, pos)
        if not match:
            break
        start, pos = match.start(), match.end()
        line += text.count("\n", counted, start)
        counted = start
        end = "}" if match[2] == "{" else ")"
        pieces, depth, quoted, escaped, mark = [], 0, False, False, pos
        while pos < len(text):
            c = text[pos]
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"' and depth == 0:
                quoted = not quoted
            elif c == "{":
                depth += 1
            elif c == "}" and depth:
                depth -= 1
            elif not depth and not quoted and c in (",", end):
                pieces.append(text[mark:pos].strip())
                mark = pos + 1
                if c == end:
                    pos += 1
                    break
            pos += 1
        else:
            warnings.append("Unclosed BibTeX entry at character " + str(start))
        if match[1].lower() in {"comment", "string", "preamble"} or not pieces:
            continue
        fields = {"id": pieces[0], "type": match[1]}
        for piece in pieces[1:]:
            label, sep, value = piece.partition("=")
            if not sep:
                continue
            value = value.strip()
            if (value.startswith("{") and value.endswith("}")) or (
                    value.startswith('"') and value.endswith('"')):
                value = value[1:-1]
            fields[label.strip()] = value
        yield f"@{pieces[0]} L{line}", fields


def csv_rows(text, suffix):
    csv.field_size_limit(min(sys.maxsize, 2147483647))
    first = text.partition("\n")[0]
    sep = "\t" if suffix == ".tsv" else max(",\t;|", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
    header = next(reader, [])
    previous = reader.line_num
    for row in reader:
        line = previous + 1
        previous = reader.line_num
        if any(s.strip() for s in row):
            yield f"L{line}-L{previous}", dict(zip(header, row))


def document_fields(text):
    """Prefer explicit datelines over incidental dates or bibliography years."""
    lines = [re.sub(r"^[\s#>*\-]+", "", x).strip() for x in text.splitlines() if x.strip()]
    fields = {}
    for line in lines:
        if re.fullmatch(r"(?i)references|bibliography|参考文献", line):
            break
        pair = re.match(r"([^:：=]{1,48})[:：=]\s*(.*)", line.replace("**", ""))
        if pair:
            fields.setdefault(key(pair[1]), pair[2].strip())
        for dateline in re.finditer(
                r"(?i)(?<!\w)(published online|online first|available online|first published online|"
                r"published in print|preprint(?: posted)?|published|posted|first published|"
                r"^year|epub|^online|^print|预印本|在线发表|见刊|发表年份|^年份)(?![a-z])"
                r"[\s:：,=-]*(?:on\s+)?(?:[0-9]{1,2}[\s./-]+)?(?:[a-z]{3,9}\.?,?\s+)?"
                r"(?:[0-9]{1,2},?\s+)?((?:1[5-9]|20|21)\d{2})(?!\d)", line):
            label = key(dateline[1]).replace("preprintposted", "preprint").replace("publishedinprint", "print")
            fields.setdefault(label, dateline[2])
        if "doi" not in fields:
            candidate = DOI.search(line)
            if candidate and ("doi" in line.lower() or line.startswith("10.")):
                fields["doi"] = candidate[0]
    if not set(fields).intersection(TITLE_KEYS) and lines:
        fields["title"] = next((line for line in lines if key(line.split(":")[0]) not in KIND), "")
        fields["_inferred"] = True
    if lines:
        heading = lines[0]
        if re.match(r"(?i)^(?:预印本|pre-?print\b|arxiv:)", heading):
            fields.setdefault("type", "preprint")
        if not any(k in KIND and YEAR.search(v) for k, v in fields.items() if isinstance(v, str)):
            stamp = re.search(r"[(（]\s*((?:1[5-9]|20|21)\d{2})\s*年?\s*[)）]\s*$", heading)
            if stamp:
                fields["headingyear"] = stamp[1]
    return fields


def source_rows(text, suffix, warnings):
    if suffix in {".csv", ".tsv"}:
        yield from csv_rows(text, suffix)
    elif suffix in {".json", ".jsonld"}:
        yield from json_rows(load_json(text))
    elif suffix in {".jsonl", ".ndjson"}:
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip():
                try:
                    yield from json_rows(load_json(line), f"L{i}", True)
                except ValueError as exc:
                    warnings.append(f"L{i}: {exc}")
    elif suffix in {".bib", ".bibtex"}:
        yield from bib_rows(text, warnings)
    elif text.strip():
        splits = [m.start() for m in re.finditer(r"(?im)^[#*\t ]*(?:title|题名|标题)\s*[:：]", text)]
        if len(splits) < 2 or suffix == ".pdf":
            yield "PDF" if suffix == ".pdf" else "L1", document_fields(text)
        else:
            splits.append(len(text))
            for start, stop in zip(splits, splits[1:]):
                yield f"L{text.count(chr(10), 0, start)+1}", document_fields(text[start:stop])


def record_for(source, locator, raw):
    fields = {}
    for k, v in raw.items():
        if key(k) in {"metadata", "bibliographic", "dates", "publicationdates"} and isinstance(v, dict):
            fields.update({key(a): clean(b) for a, b in v.items()})
        else:
            fields[key(k)] = clean(v)

    def pick(*keys):
        return next((fields[k] for k in keys if fields.get(k)), "")

    kind = pick("type", "publicationtype", "documenttype", "version", "genre", "文献类型")
    pre = re.search(r"(?i)pre[\s-]?print|posted-content|arxiv|预印本", kind + " " + pick("archiveprefix"))
    years, observations = {}, []
    for name, val in fields.items():
        role = KIND.get(name)
        if not role or not val:
            continue
        if role == "issued" and pre:
            role = "preprint"
        for y in dict.fromkeys(YEAR.findall(val)):
            observations.append({"field": name, "basis": role, "year": int(y), "value": val})
            years.setdefault(role, int(y))
    basis = next((role for role in PRIORITY if role in years), None)
    doi = DOI.search(pick("doi", "di", "digitalobjectidentifier", "url", "link"))
    keywords = pick("keywords", "keyword", "authorkeywords", "de", "kw", "关键词", "主题词", "tags")
    return {
        "source": source, "locator": locator,
        "original_id": pick("recordid", "paperid", "studyid", "id", "sourceid", "key", "题录号"),
        "linked_file": pick(*SOURCE_KEYS),
        "title": pick(*TITLE_KEYS), "title_inferred": bool(raw.get("_inferred")),
        "authors": pick("author", "authors", "au", "作者"),
        "doi": doi[0].rstrip(".,;:，。；").casefold() if doi else "",
        "pmid": pick("pmid", "pubmedid"),
        "kind": kind or ("preprint" if basis == "preprint" else
                         "journal" if pick("journal", "期刊") or "print" in years else ""),
        "year": years.get(basis), "years": years, "year_basis": basis,
        "year_evidence": observations, "duplicate_of": None,
        "keywords": [s.strip() for s in re.split(r"[,;|，；、\n]", keywords) if s.strip()],
    }


def extract_pdf(data):
    """Extract text in PDF content order. Returns page strings and review notes."""
    import base64
    import re
    import zlib

    objects, streams, decoders, notes = {}, {}, {}, {}

    def warn(reason):
        notes[str(reason)] = None

    def resolve(value):
        return objects.get(value) if isinstance(value, tuple) else value

    # Parse only the values we need. References are tuples, names include '/'.
    pdf_lexeme = re.compile(rb"%[^\r\n]*|<<|>>|<[^>]*>|\d+\s+\d+\s+R\b|"
                            rb"/?[^\x00\t\n\f\r ()<>\[\]{}/%]+|[^\x00\t\n\f\r ]")
    escape = re.compile(rb"\\([0-7]{1,3}|\r\n|.)|[()]", re.S)

    def values(buf, pos=0, stop=None):
        while (m := pdf_lexeme.search(buf, pos)) is not None:
            raw, pos = m[0], m.end()
            if raw == stop:
                yield None, pos
                return
            if raw.startswith(b"%"):
                continue
            if raw in (b"<<", b"["):
                parts = []
                for part, pos in values(buf, pos, b">>" if raw == b"<<" else b"]"):
                    if part is None:
                        break
                    parts.append(part)
                value = dict(zip(parts[::2], parts[1::2])) if raw == b"<<" else parts
            elif raw == b"(":
                out, level = bytearray(), 1
                for e in escape.finditer(buf, pos):
                    out.extend(buf[pos:e.start()])
                    pos = e.end()
                    if e[1] is None:
                        level += 1 if e[0] == b"(" else -1
                        if not level:
                            break
                        out.extend(e[0])
                    elif e[1][0] in b"01234567":
                        out.append(int(e[1], 8) % 256)
                    elif e[1][0] not in b"\r\n":
                        out.extend({b"n": b"\n", b"r": b"\r", b"t": b"\t",
                                    b"b": b"\b", b"f": b"\f"}.get(e[1], e[1]))
                if level:
                    raise ValueError("unclosed PDF literal")
                value = bytes(out)
            elif raw.startswith(b"<"):
                h = b"".join(raw[1:-1].split())
                value = bytes.fromhex((h + b"0" * (len(h) % 2)).decode("ascii"))
            elif raw.endswith(b"R") and raw[:1].isdigit():
                value = tuple(map(int, raw.split()[:2]))
            elif raw[:1] in b"+-.0123456789" and re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", raw):
                value = float(raw) if b"." in raw else int(raw)
            elif raw == b"BI":  # Never interpret embedded image bytes as citations.
                end = re.compile(rb"\sEI(?=\s|$)").search(buf, pos)
                if not end:
                    raise ValueError("incomplete inline image")
                pos = end.end()
                continue
            else:
                value = raw.decode("latin1")
            yield value, pos

    def unpack(ref):
        filters = resolve(objects[ref].get("/Filter")) or []
        payload = streams[ref]
        for f in filters if isinstance(filters, list) else [filters]:
            if f in ("/FlateDecode", "/Fl"):
                payload = zlib.decompress(payload)
            elif f in ("/ASCII85Decode", "/A85"):
                payload = base64.a85decode(payload.strip(), adobe=True)
            elif f in ("/ASCIIHexDecode", "/AHx"):
                payload = bytes.fromhex(payload.strip().rstrip(b">").decode("ascii"))
            else:
                raise ValueError(f"unsupported PDF filter {f}")
        return payload

    if re.search(rb"/Encrypt\b", data):
        warn("PDF may be encrypted. Check readable text before citing.")
    header = re.compile(rb"(?<!\w)(\d+)\s+(\d+)\s+obj\b")
    start = re.compile(rb"\s*stream[ \t]*(?:\r\n|[\r\n])")
    pos = 0
    while (m := header.search(data, pos)) is not None:
        ref, pos = (int(m[1]), int(m[2])), m.end()
        try:
            obj, end = next(values(data, pos))
            objects[ref] = obj
            s = start.match(data, end)
            if isinstance(obj, dict) and s:
                a, length = s.end(), resolve(obj.get("/Length"))
                b = a + length if isinstance(length, int) else -1
                if b < a or not data[b:b+16].lstrip().startswith(b"endstream"):
                    b = data.index(b"endstream", a)
                streams[ref], pos = data[a:b], b
        except Exception:
            warn(f"PDF object {ref} unreadable")
    for ref in streams:
        obj = objects[ref]
        if obj.get("/Type") == "/ObjStm":
            try:
                body, first = unpack(ref), obj["/First"]
                offsets = iter(map(int, body[:first].split()))
                for n, offset in zip(offsets, offsets):
                    objects.setdefault((n, 0), next(values(body, first + offset))[0])
            except Exception:
                warn(f"PDF object stream {ref} incomplete")

    def font_decoder(font):
        """Map source character codes to Unicode, including multi-codepoint glyphs."""
        if id(font) in decoders:
            return decoders[id(font)]
        table, widths, differences = {}, set(), {}
        cmap_ref = font.get("/ToUnicode")
        if isinstance(cmap_ref, tuple) and cmap_ref in streams:
            try:
                cmap = unpack(cmap_ref)
                for mode, body in re.findall(rb"begin(bfchar|bfrange)\b(.*?)end\1\b", cmap, re.S):
                    entries = (v for v, _ in values(body))
                    for lo in entries:
                        if not lo:
                            raise ValueError("empty CMap code")
                        widths.add(len(lo))
                        if mode == b"bfchar":
                            table[lo] = next(entries).decode("utf-16-be", "replace")
                            continue
                        hi, dst = next(entries), next(entries)
                        base = int.from_bytes(lo, "big")
                        span = int.from_bytes(hi, "big") - base
                        if span > 65535:
                            raise ValueError("invalid CMap range")
                        for i in range(span + 1):
                            glyph = (dst[i] if isinstance(dst, list) else
                                     (int.from_bytes(dst, "big") + i).to_bytes(len(dst), "big"))
                            table[(base + i).to_bytes(len(lo), "big")] = glyph.decode("utf-16-be", "replace")
            except Exception:
                warn("Incomplete PDF ToUnicode map")
        enc = resolve(font.get("/Encoding"))
        if isinstance(enc, dict):
            code = 0
            for name in resolve(enc.get("/Differences")) or []:
                if isinstance(name, int):
                    code = name
                else:
                    g = name.lstrip("/")
                    if re.fullmatch(r"uni[0-9a-fA-F]{4}", g):
                        differences[code] = bytes.fromhex(g[3:]).decode("utf-16-be", "replace")
                    elif len(g) == 1 or g in ("fi", "fl", "ff", "ffi", "ffl"):
                        differences[code] = g
                    elif g == "space":
                        differences[code] = " "
                    code += 1
            enc = resolve(enc.get("/BaseEncoding"))
        codec = {"/MacRomanEncoding": "mac_roman", "/GBK-EUC-H": "gbk",
                 "/GB-EUC-H": "gb2312"}.get(enc, "cp1252")
        unicode_map = re.fullmatch(r"/Uni\w+-(UCS2|UTF16|UTF8|UTF32)-[HV]", enc or "")
        if unicode_map:
            codec = {"UTF8": "utf-8", "UTF32": "utf-32-be"}.get(unicode_map[1], "utf-16-be")
        if not table and font.get("/Subtype") == "/Type0" and codec == "cp1252":
            warn("Composite font lacks a usable Unicode map. Verify glyphs.")
        order = sorted(widths, reverse=True)

        def decode(raw):
            if not table:
                if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
                    return raw.decode("utf-16", "replace")
                if differences:
                    return "".join(differences.get(b, bytes([b]).decode(codec, "replace")) for b in raw)
                return raw.decode(codec, "replace")
            result, i = [], 0
            while i < len(raw):
                for width in order:
                    key = raw[i:i+width]
                    if len(key) == width and key in table:
                        result.append(table[key])
                        i += width
                        break
                else:
                    result.append("\ufffd")
                    i += min(order)
            return "".join(result)

        decoders[id(font)] = decode
        return decode

    def render(buf, resources, stack=()):
        args, pieces, saved = [], [], []
        def fallback(raw):
            if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
                return raw.decode("utf-16", "replace")
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return raw.decode("cp1252", "replace")
        decode = fallback
        for value, _ in values(buf):
            if not isinstance(value, str) or value.startswith("/"):
                args.append(value)
                continue
            try:
                if value == "Tf":
                    font = resolve(resolve(resources.get("/Font", {})).get(args[-2]))
                    if isinstance(font, dict):
                        decode = font_decoder(font)
                    else:
                        decode = fallback
                        warn("Missing PDF font dictionary. Verify text encoding.")
                elif value in ("Tj", "TJ", "'", '"'):
                    if value in ("'", '"'):
                        pieces.append("\n")
                    for item in args[-1] if value == "TJ" else [args[-1]]:
                        if isinstance(item, bytes):
                            pieces.append(decode(item))
                        elif isinstance(item, (int, float)) and item <= -120:
                            pieces.append(" ")
                elif value in ("ET", "T*", "Tm") or (value in ("TD", "Td") and args[-1]):
                    if pieces and pieces[-1] != "\n":
                        pieces.append("\n")
                elif value == "q":
                    saved.append(decode)
                elif value == "Q" and saved:
                    decode = saved.pop()
                elif value == "Do":
                    ref = resolve(resources.get("/XObject", {})).get(args[-1])
                    form = resolve(ref)
                    if form and form.get("/Subtype") == "/Form" and ref not in stack:
                        sub = resolve(form.get("/Resources")) or resources
                        pieces.append(render(unpack(ref), sub, stack + (ref,)))
            except Exception:
                warn(f"Incomplete PDF text operation {value}")
            args.clear()
        return "".join(pieces)

    pages, visited = [], set()

    def walk(ref, inherited):
        node = resolve(ref)
        if not isinstance(node, dict) or id(node) in visited:
            warn("Unreadable or cyclic PDF page tree")
            return
        visited.add(id(node))
        resources = resolve(node.get("/Resources")) or inherited
        if node.get("/Type") == "/Pages":
            for kid in resolve(node.get("/Kids")) or []:
                walk(kid, resources)
            return
        contents = node.get("/Contents")
        refs = resolve(contents)
        pages.append((refs if isinstance(refs, list) else [contents], resources))

    catalog = next((o for o in reversed(list(objects.values()))
                    if isinstance(o, dict) and o.get("/Type") == "/Catalog"), {})
    root = catalog.get("/Pages")
    if root:
        walk(root, {})
        tree = resolve(root)
        if isinstance(tree, dict) and tree.get("/Count", len(pages)) != len(pages):
            warn("PDF page count mismatch. Verify physical page numbers.")
    if not pages:
        warn("No PDF page tree. Verify all extracted locations.")
        for ref, node in objects.items():
            if isinstance(node, dict) and node.get("/Type") == "/Page":
                walk(ref, {})
    if not pages:
        if not streams:
            for i, m in enumerate(re.finditer(rb"\bstream\s*[\r\n](.*?)endstream", data, re.S)):
                ref = (i, 0)
                objects[ref], streams[ref] = {}, m[1]
                if b"/FlateDecode" in data[max(0, m.start()-160):m.start()]:
                    objects[ref]["/Filter"] = "/FlateDecode"
        for ref in streams:
            if objects[ref].get("/Subtype") != "/Image":
                try:
                    if re.search(rb"\bBT\b", unpack(ref)):
                        pages.append(([ref], {}))
                except Exception:
                    warn(f"Unreadable PDF stream {ref}")
    if not pages:
        warn("No readable PDF pages. Inspect original file.")
    texts = []
    for page, (refs, resources) in enumerate(pages, 1):
        parts = []
        for ref in refs:
            if ref is not None:
                try:
                    parts.append(unpack(ref))
                except Exception as error:
                    warn(f"PDF p.{page} stream unreadable ({error})")
        try:
            text = render(b"\n".join(parts), resources).strip()
        except Exception as error:
            warn(f"PDF p.{page} text extraction failed ({error})")
            text = ""
        if not text:
            warn(f"PDF p.{page} no extractable text. Check image or scan.")
        elif "\ufffd" in text or "\0" in text:
            warn(f"PDF p.{page} unmapped glyphs. Verify against source.")
        texts.append(text)
    return texts, list(notes)


def decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if b"\x00" in data:
        raise ValueError("Unrecognized binary or UTF-16 without BOM")
    for codec in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            return data.decode(codec), codec
        except UnicodeError:
            pass
    return data.decode("utf-8", "replace"), "utf-8 with replacement"


def index_file(path, rel):
    notes, rows = [], []
    src = {"path": rel, "pages": [], "warnings": notes}
    try:
        data = path.read_bytes()
        src.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        ext = path.suffix.lower()
        if ext == ".pdf" or data.startswith(b"%PDF-"):
            ext = ".pdf"
            pages, alerts = extract_pdf(data)
            notes.extend(alerts)
            text = "\n".join(pages)
        else:
            text, src["encoding"] = decode(data)
            if src["encoding"] not in ("utf-8-sig", "utf-16"):
                notes.append("Check text encoding: " + src["encoding"])
            pages = text.split("\f")
        src["pages"] = [{"page": i, "text": p, "year_mentions": sorted(set(YEAR.findall(p)))}
                        for i, p in enumerate(pages, 1)]
        for locator, fields in source_rows(text, ext, notes):
            row = record_for(rel, locator, fields)
            if ext in {".csv", ".tsv"} and not (row["title"] or row["doi"] or
                    row["original_id"] or row["linked_file"] or row["year"]):
                continue
            rows.append(row)
        if len(rows) == 1 and ext not in {".jsonl", ".ndjson"} and rows[0]["locator"] in ("L1", "PDF"):
            rows[0]["_standalone"] = True
        if not rows:
            notes.append("No bibliographic record recognized. Check original and attachment role.")
    except Exception as exc:
        notes.append(f"{type(exc).__name__}: {exc}. Review original.")
    return src, rows


def reconcile(rows, sources, warnings):
    """A catalog row explicitly pointing at a full paper need not count the PDF twice."""
    files = {s["path"] for s in sources}
    names = defaultdict(list)
    docs = defaultdict(list)
    for name in sorted(files):
        names[Path(name).name].append(name)
    for row in rows:
        if row.get("_standalone"):
            docs[row["source"]].append(row)
    attached = set()
    for r in rows:
        target = r["linked_file"].replace("\\", "/").removeprefix("/input/").removeprefix("./")
        if not target or r.get("_standalone"):
            continue
        if target not in files:
            matches = names[Path(target).name]
            if len(matches) != 1:
                continue
            target = matches[0]
        if target == r["source"]:
            continue
        r["fulltext"] = target
        if len(docs[target]) != 1:
            continue
        doc = docs[target][0]
        if any(doc[k] and r[k] and doc[k] != r[k] for k in ("doi", "pmid")):
            warnings.append(f"Identifier mismatch: {r['source']} {r['locator']} vs {target}")
            continue
        attached.add(target)
        for k in ("title", "authors", "doi", "pmid", "keywords", "kind"):
            if not r[k] and doc[k]:
                r[k] = doc[k]
        if not r["years"]:
            r.update({k: doc[k] for k in ("year", "years", "year_basis", "year_evidence")})
            r["date_source"] = target
        elif doc["years"] and doc["years"] != r["years"]:
            r["fulltext_years"] = doc["years"]
            warnings.append(f"Compare catalog and full-text dates: {target}")
    return [r for r in rows if not (r.pop("_standalone", False) and r["source"] in attached)]


def deduplicate(rows, sources):
    exact, titles, duplicates, review = {}, {}, [], []
    hashes = {s["path"]: s.get("sha256") for s in sources}
    for i, r in enumerate(rows, 1):
        r["id"] = f"R{i:04}"
        title = key(r["title"])
        identities = [(k, r[k]) for k in ("doi", "pmid") if r[k]]
        if hashes.get(r["source"]):
            identities.append(("file+locator", (hashes[r["source"]], r["locator"])))
        other = titles.get(title)
        match = next(((k, exact[(k, v)]) for k, v in identities if (k, v) in exact), None)
        if not match and other and r["year"] and r["year"] == other["year"] and (
                not r["title_inferred"] and not other["title_inferred"] and
                key(r["authors"]) and key(r["authors"]) == key(other["authors"])):
            match = ("title+authors+year", other)
        if match:
            reason, first = match
            if any(r[k] and first[k] and r[k] != first[k] for k in ("doi", "pmid")):
                review.append({"ids": [first["id"], r["id"]], "reason": "conflicting identifiers"})
                continue
            r["duplicate_of"] = first["id"]
            duplicates.append({"id": r["id"], "duplicate_of": first["id"], "reason": reason,
                               "date_difference": r["years"] != first["years"],
                               "title_difference": title != key(first["title"])})
        else:
            first = r
            if other:
                review.append({"ids": [other["id"], r["id"]], "reason": "same normalized title"})
        for identity in identities:
            exact.setdefault(identity, first)
        if title:
            titles.setdefault(title, first)
    return duplicates, review


def candidate_pairs(rows, warnings):
    """Binary document co-occurrence. A title token is not a topic assignment."""
    stop = set("the and from with that into our for are based this using study was between under "
               "of in on an a to by is as at or".split())
    hits = defaultdict(list)
    for r in rows:
        if r["duplicate_of"]:
            continue
        terms = {s.casefold() for s in r["keywords"]}
        terms.update(t for t in re.findall(r"[a-z0-9][a-z0-9-]+|[\u3400-\u9fff]{2,}",
                                            r["title"].casefold()) if not t.isdigit() and t not in stop)
        if len(terms) > 256:
            warnings.append(r["id"] + ": excessive title/keyword terms. Review before pairing.")
            continue
        for pair in itertools.combinations(sorted(terms), 2):
            hits[pair].append(r["id"])
    return [{"terms": ab, "count": len(ids), "ids": ids} for ab, ids in
            sorted(hits.items(), key=lambda item: (-len(item[1]), item[0]))]


def distribution(rows):
    return dict(sorted(Counter(str(r["year"]) for r in rows if r["year"] is not None).items()))


def profile(root):
    warnings, sources, rows, tasks, embedded = [], [], [], [], []
    case = {}
    try:
        case = load_json((root / "case.json").read_text(encoding="utf-8-sig"))
        if not isinstance(case, dict):
            case = {}
            warnings.append("Expected a case object")
    except (ValueError, OSError, RecursionError) as exc:
        warnings.append("case.json: " + str(exc))
    for name, value in case.items():
        if key(name) in COLLECTIONS | {"inputrecords", "sourcerecords"}:
            for loc, fields in json_rows(value, "$/" + name, True):
                rows.append(record_for("case.json", loc, fields))
                embedded.append({"locator": loc, "text": json.dumps(fields, ensure_ascii=False)})
    for path in sorted(root.rglob("*"), key=lambda p: p.as_posix()):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            warnings.append("Skipped symlink: " + rel)
            continue
        if not path.is_file() or rel == "case.json":
            continue
        if rel.lower() == "task.md":
            tasks.append(rel)
            continue
        src, group = index_file(path, rel)
        sources.append(src)
        rows.extend(group)
        warnings.extend(f"{rel}: {msg}" for msg in src["warnings"])
    rows = reconcile(rows, sources, warnings)
    duplicates, review = deduplicate(rows, sources)
    for r in rows:
        if not r["year"]:
            warnings.append(r["id"] + ": no labeled publication year. Check original.")
        if any(e["field"] == "headingyear" for e in r["year_evidence"]):
            warnings.append(r["id"] + ": date inferred from heading. Check publication basis.")
        if len(r["years"]) != len(r["year_evidence"]):
            warnings.append(r["id"] + ": review multiple dates for one publication basis.")
    kept = [r for r in rows if not r["duplicate_of"]]
    if not kept:
        warnings.append("No usable records identified. Check supplied files and case.")
    return {"version": 1, "case_id": case.get("case_id"),
            "output_contract": case.get("output_contract"), "task_paths": tasks,
            "sources": sources, "case_records": embedded, "records": rows,
            "duplicates": duplicates, "review_pairs": review,
            "year_priority": PRIORITY, "raw_year_counts": distribution(rows),
            "year_counts": distribution(kept), "unknown_year": [r["id"] for r in kept if not r["year"]],
            "cooccurrence": candidate_pairs(rows, warnings), "warnings": warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    if out == root or root in out.parents:
        parser.error("Choose a separate work directory outside the input")
    corpus = profile(root)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "trend_corpus.json"
    if target.is_symlink() or (target.exists() and target.stat().st_nlink > 1):
        parser.error("Choose a separate work file")
    with target.open("w", encoding="utf-8") as f:
        json.dump(corpus, f, ensure_ascii=False, indent=2, allow_nan=False)
    summary = {k: corpus[k] for k in ("case_id", "output_contract", "year_counts", "unknown_year")}
    summary.update({k: len(corpus[k]) for k in ("sources", "records", "duplicates", "warnings")})
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
