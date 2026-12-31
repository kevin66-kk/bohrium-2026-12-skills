"""Read local BibTeX records and the main text, direct marks and comments in Word XML."""
import re
from bisect import bisect_right
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


def _bib_parts(text, start, closing):
    """Split only on outer commas. Braces can nest inside a quoted field."""
    parts, depth, quoted, i = [], 0, False, start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}" and depth:
            depth -= 1
        elif not depth:
            if c == '"':
                quoted = not quoted
            elif not quoted and c in (",", closing):
                parts.append(text[start:i].strip())
                if c == closing:
                    return parts, i + 1
                start = i + 1
            elif not quoted and c == "%" and not text[start:i].strip():
                i = text.find("\n", i)
                if i < 0:
                    break
                start = i + 1
        i += 1
    raise ValueError("Unclosed BibTeX entry")


def extract_bib(text, record):
    """Preserve TeX, macros and concatenations as written, without evaluating them."""
    rows = record.setdefault("metadata_records", [])
    record["backend"] = "stdlib-bibtex"
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    header = re.compile(r"@([A-Za-z][\w-]*)\s*([({])")
    pos = 0
    while match := header.search(text, pos):
        line = bisect_right(starts, match.start())
        if text[starts[line - 1]:match.start()].lstrip().startswith("%"):
            pos = starts[line] if line < len(starts) else len(text)
            continue
        entry_type = match[1].lower()
        parts, pos = _bib_parts(text, match.end(), "}" if match[2] == "{" else ")")
        if entry_type in {"comment", "string", "preamble"}:
            continue
        fields = {"citation_key": parts[0], "entry_type": entry_type}
        for item in parts[1:]:
            name, eq, value = item.partition("=")
            if not eq:
                continue
            value = value.strip()
            if (len(value) >= 2 and (value[0], value[-1]) in {("{", "}"), ('"', '"')}
                    and not re.search(r'[}"]\s*#', value)):
                value = value[1:-1]
            fields[name.strip().lower()] = value
        rows.append(dict(line=line, end_line=bisect_right(starts, pos - 1), fields=fields))
    if len(rows) == 1:
        record.setdefault("metadata", {}).update(rows[0]["fields"])


_HIGHLIGHT = dict(zip(
    "black blue cyan green magenta red yellow white darkBlue darkCyan darkGreen darkMagenta "
    "darkRed darkYellow darkGray lightGray".lower().split(),
    "000000 0000ff 00ffff 00ff00 ff00ff ff0000 ffff00 ffffff 000080 008080 008000 800080 "
    "800000 808000 808080 c0c0c0".split()))


def _rgb(value):
    raw = (value or "").lower().lstrip("#")
    rgb = _HIGHLIGHT.get(raw, raw)
    if re.fullmatch("[a-f0-9]{6}", rgb):
        return [int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4)]


def _styles(run, ns):
    props = run.find(ns + "rPr")
    if props is None:
        return
    for key, kind in (("highlight", "Highlight"), ("u", "Underline"),
                      ("strike", "StrikeOut"), ("dstrike", "StrikeOut")):
        node = props.find(ns + key)
        if node is None:
            continue
        value = node.get(ns + "val", "")
        if value.lower() in {"none", "false", "0", "off"}:
            continue
        raw = value if key == "highlight" else node.get(ns + "color")
        yield kind, raw, key, value


_WORD_SYMBOLS = {"tab": "\t", "br": " ", "cr": " ", "noBreakHyphen": "\u2011",
                 "softHyphen": "\u00ad"}


def _word_text(node, ns):
    if node.tag == ns + "t":
        return re.sub(r"[\r\n]+", " ", node.text or "")
    return _WORD_SYMBOLS.get(node.tag[len(ns):], "") if node.tag.startswith(ns) else ""


def _comments(root):
    ns = root.tag.rpartition("}")[0] + "}" if "}" in root.tag else ""
    for c in root.iter(ns + "comment"):
        paragraphs = list(c.iter(ns + "p")) or [c]
        body = "\n".join("".join(_word_text(el, ns) for el in p.iter()) for p in paragraphs)
        yield c.get(ns + "id"), dict(comment=body, author=c.get(ns + "author"),
                                     created=c.get(ns + "date"))


def _document(root, comments, record, emit, warn):
    ns = root.tag.rpartition("}")[0] + "}" if "}" in root.tag else ""
    starts, parts, marks, positions = [], [], {}, {}
    offset = 0

    def visit(node, styles=()):
        nonlocal offset
        if node.tag.endswith("}Fallback"):
            return
        if node.tag.startswith(ns):
            name = node.tag[len(ns):]
            if name in {"del", "moveFrom", "rPr", "pPr"}:
                return
            if name == "p":
                if starts:
                    parts.append("\n")
                    offset += 1
                starts.append(offset)
            elif name == "r":
                styles = tuple(_styles(node, ns))
            elif name in {"commentRangeStart", "commentRangeEnd", "commentReference"}:
                cid = node.get(ns + "id")
                positions.setdefault(cid, {})[name] = offset
            fragment = _word_text(node, ns)
            if fragment:
                parts.append(fragment)
                for style in styles:
                    spans = marks.setdefault(style, [])
                    if spans and spans[-1][1] == offset:
                        spans[-1][1] += len(fragment)
                    else:
                        spans.append([offset, offset + len(fragment)])
                offset += len(fragment)
        for child in node:
            visit(child, styles)

    visit(root)
    record["text"] = text = "".join(parts)
    record["paragraph_count"] = len(starts)
    lines = text.split("\n")
    if not text.strip():
        warn("no_text", "No main-document text. Inspect drawings and page images separately.")

    def anchor(start, end):
        if start is None or not starts:
            return {}
        first = max(1, bisect_right(starts, start))
        last = max(first, bisect_right(starts, end - 1))
        return dict(paragraph=first, line=first, end_line=last, column=start - starts[first-1] + 1,
                    end_column=max(start + 1, end) - starts[last-1],
                    quote=text[start:end], context="\n".join(lines[first-1:last]))

    for (kind, raw, prop, value), spans in marks.items():
        for a, b in spans:
            emit(type=kind, raw_color=raw, color=_rgb(raw), word_property=prop,
                 word_value=value, **anchor(a, b))
    for cid in dict.fromkeys([*positions, *comments]):
        pos = positions.get(cid, {})
        start, end = pos.get("commentRangeStart"), pos.get("commentRangeEnd")
        if start is None or end is None or end < start:
            start = end = pos.get("commentReference", start if start is not None else end)
            if start is None or "commentRangeStart" in pos or "commentRangeEnd" in pos:
                warn("unanchored", f"Comment {cid} has no complete range.")
        if cid not in comments:
            warn("annotation_error", f"Missing comment body for {cid}.")
        emit(type="Comment", original_id=cid, **comments.get(cid, {}), **anchor(start, end))


def extract_docx(path, record, emit, issue):
    """Read standard OOXML parts in memory. Positions refer to paragraphs, never rendered pages."""
    record.update(backend="stdlib-ooxml", coord_space="word/document.xml, 1-based paragraph and column")

    def warn(code, detail):
        record["status"] = "partial"
        issue(code, detail, "Check the original in a native reader or request a verified export.")

    try:
        with ZipFile(path) as package:
            if package.getinfo("word/document.xml").flag_bits & 1:
                record["status"] = "encrypted"
                issue("encrypted", "Encrypted document part.", "Request an authorized readable export.")
                return
            root = ET.fromstring(package.read("word/document.xml"))
            comments = {}
            for part in ("docProps/core.xml", "word/comments.xml"):
                if part not in package.namelist():
                    continue
                try:
                    xml = ET.fromstring(package.read(part))
                    if part == "word/comments.xml":
                        comments = dict(_comments(xml))
                    else:
                        for item in xml:
                            name = item.tag.rsplit("}", 1)[-1].lower()
                            if item.text:
                                record.setdefault("metadata", {})["author" if name == "creator" else name] = item.text
                except (ET.ParseError, BadZipFile, RuntimeError) as exc:
                    warn("parse_error", f"{part}: {exc}")
            _document(root, comments, record, emit, warn)
    except (ET.ParseError, BadZipFile, KeyError) as exc:
        # Password-protected OOXML is often an OLE container rather than a ZIP.
        if isinstance(exc, BadZipFile) and hasattr(path, "open"):
            with path.open("rb") as stream:
                if stream.read(8) == bytes.fromhex("d0cf11e0a1b11ae1"):
                    raw = stream.read()
                    encrypted = all(name.encode("utf-16le") in raw
                                    for name in ("EncryptionInfo", "EncryptedPackage"))
                    record["status"] = "encrypted" if encrypted else "unsupported"
                    issue(record["status"], "Office binary container.",
                          "Request an authorized readable OOXML export.")
                    return
        record["status"] = "damaged"
        issue("damaged", str(exc), "Check the container and obtain an authorized readable DOCX copy.")
