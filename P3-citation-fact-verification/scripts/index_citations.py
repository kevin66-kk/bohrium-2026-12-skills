"""Offline text index and candidate signals. A match is never a verdict."""
import argparse
import bisect
import hashlib
import io
import json
import re
import sys
import tempfile
import unicodedata
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

FORMATS = {".pdf", ".md", ".markdown", ".txt", ".text", ".json", ".jsonl",
           ".csv", ".tsv", ".htm", ".html", ".xhtml", ".bib", ".bibtex"}
REF_HEAD = re.compile(r"references?(?: and notes| cited)?|bibliography|literature cited|"
                      r"works cited|参考文献(?:目录)?|引用文献|參考文獻", re.I)
HEADING = re.compile(
    r"abstract|summary|background|introduction|related work|objectives?|design|"
    r"(?:materials? and |experimental |research )?methods?(?: and materials?)?|"
    r"methodology|experiments?|participants|statistical analysis|discussion|"
    r"results?(?: and discussion)?|findings|limitations|conclusions?|"
    r"acknowledg[e]?ments?|author contributions?|funding|ethics(?: approval)?|"
    r"(?:competing|conflicts? of) interests?|declarations|"
    r"(?:data|code|data and code) availability(?: statement)?|"
    r"supplement(?:ary (?:material|information|data)s?)?|appendix(?: \w)?|"
    r"摘要|引言|背景|目的|方法|材料[与和]方法|研究方法|统计学分析|结果|讨论|"
    r"结果与讨论|局限性|结论|致谢|作者贡献|伦理(?:审批)?|利益冲突(?:声明)?|"
    r"数据可用性(?:声明)?|经费来源|附录\w?|补充材料", re.I)
CAPTION = re.compile(r"^(?:tab(?:le)?\.?|fig(?:ure)?\.?|表|图)\s*S?\d+[a-z]?", re.I)
SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹"
TO_SUP = str.maketrans("0123456789", SUP)
FROM_SUP = str.maketrans(SUP + "⁻", "0123456789-")


def raised(text):
    """Retain the typography of raised numeric markers in visible text."""
    return text.translate(TO_SUP) if re.fullmatch(r"[\d,，;；\-–—−\s]+", text) else text


class Visible(HTMLParser):
    """Keep block boundaries and table cells. Line numbers refer to rendered text."""
    blocks = set("p br tr div section article li ul ol h1 h2 h3 h4 h5 h6 figcaption caption hr".split())

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0
        self.sup = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1
        elif not self.hidden:
            if tag == "sup":
                self.sup = True
            elif tag in self.blocks:
                self.parts.append("\n")
            elif tag in {"td", "th"}:
                self.parts.append("\t")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag == "sup":
            self.sup = False
        elif not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(raised(data) if self.sup else data)


def plain(data, suffix):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text, codec = data.decode("utf-16"), "utf-16"
    else:
        try:
            text, codec = data.decode("utf-8-sig"), "utf-8"
        except UnicodeDecodeError:
            text, codec = data.decode("gb18030"), "gb18030?"
    if suffix in {".html", ".htm", ".xhtml"}:
        parser = Visible()
        parser.feed(text)
        parser.close()
        text = "\n".join(line.strip() for line in "".join(parser.parts).splitlines()
                         if line.strip())
        codec += " html-text"
    return text, codec


def pdf_text(page):
    # The ordinary text layer flattens superscripts. Only replace digits on
    # lines we can align exactly to a raised PyMuPDF span, preserving breaks.
    text = page.get_text("text") or ""
    if not re.search(r"\d", text):
        return text
    try:
        blocks = page.get_text("dict", flags=0)["blocks"]
        pos = 0
        parts = []
        for block in blocks:
            for line in block.get("lines", []):
                spans = line["spans"]
                raw = "".join(s["text"] for s in spans)
                start = text.find(raw, pos)
                if not raw or start < 0:
                    continue
                parts.append(text[pos:start])
                parts.extend(raised(s["text"]) if s["flags"] & 1 else s["text"] for s in spans)
                pos = start + len(raw)
        return "".join(parts) + text[pos:]
    except (KeyError, ValueError, RuntimeError, TypeError, AttributeError):
        return text


def pdf_pages(data, warn):
    """Retry missing/empty pages only. Never append both engines' text for a page."""
    pages, errors, engines = {}, [], []
    count = 0
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ValueError("password required")
            count = len(doc)
            engines.append("pymupdf")
            for i in range(count):
                try:
                    page = doc[i]
                    pages[i] = pdf_text(page)
                    if 0 < len(pages[i].strip()) < 60 and page.get_images():
                        warn(f"p{i+1}: sparse text with image, possible scan")
                except Exception as exc:
                    errors.append(f"p{i+1} {type(exc).__name__}")
    except Exception as exc:
        errors.append(f"pymupdf {exc}")
    if not count or not all(pages.get(i, "").strip() for i in range(count)):
        try:
            from pypdf import PdfReader
            doc = PdfReader(io.BytesIO(data))
            count = max(count, len(doc.pages))
            engines.append("pypdf")
            for i in range(count):
                if not pages.get(i, "").strip():
                    try:
                        pages[i] = doc.pages[i].extract_text() or ""
                    except Exception as exc:
                        errors.append(f"p{i+1} {type(exc).__name__}")
        except Exception as exc:
            errors.append(f"pypdf {exc}")
    if not count:
        warn("PDF unavailable, check readers/encryption: " + ", ".join(errors))
    for i in range(count):
        if not pages.get(i, "").strip():
            if i in pages:
                warn(f"p{i+1}: empty page or possible scan, inspect image/OCR")
            else:
                warn(f"p{i+1}: PDF extraction failed")
    return [pages.get(i, "") for i in range(count)], "+".join(engines)


def header(text):
    raw = text.strip()
    if len(raw) > 120:
        return ""
    name = raw.strip("# *:_：\t")
    name = re.sub(r"^(?:\d+(?:\.\d+)*[.、)]?|[IVX]+\.)\s*", "", name).strip()
    supplement = re.match(r"^(?:Appendix\b|Supplement(?:ary)? (?:figures?|tables?|information)\b|"
                          r"Supporting information\b|附录[ ：:A-Za-z\d]|补充材料)", name, re.I)
    if REF_HEAD.fullmatch(name) or HEADING.fullmatch(name) or raw.startswith("#") or supplement:
        return name
    return ""


def extract(path, key, warnings):
    def warn(message):
        warnings.append(f"{key}: {message}")

    record = dict(path=key, sha256="", role="source", lines=[], pages=0, reader="")
    try:
        data = path.read_bytes()
        record["sha256"] = hashlib.sha256(data).hexdigest()
        suffix = path.suffix.lower()
        if suffix == ".pdf" or data.startswith(b"%PDF-"):
            pages, reader = pdf_pages(data, warn)
        else:
            text, reader = plain(data, suffix)
            pages = [text]
            if "?" in reader:
                warn("encoding guessed as GB18030, check characters")
            if not text.strip():
                warn("empty text")
        record.update(pages=len(pages), reader=reader)
        section, table = "", ""
        for number, text in enumerate(pages, 1):
            for line in text.splitlines():
                heading = header(line)
                prefix = re.split(r"[:：]", line[:100], maxsplit=1)[0].strip("#* \t")
                prefix = re.sub(r"^\d+(?:\.\d+)*[.、)]?\s*", "", prefix)
                if HEADING.fullmatch(prefix):
                    heading = prefix
                section = heading or section
                caption = CAPTION.match(line.lstrip("#* \t"))
                if heading or not line.strip() or caption:
                    table = ""
                if caption:
                    table = caption[0]
                label = caption[0] if caption else table or section
                record["lines"].append(dict(page=number, line=len(record["lines"])+1,
                                            section=label, text=line))
    except (OSError, UnicodeError, ValueError) as exc:
        warn(f"read failed ({exc})")
    return record


def location(path, a, b=None):
    loc = f"{path}#p{a['page']}:L{a['line']}"
    if b and a["line"] != b["line"] and a["page"] == b["page"]:
        loc += f"-L{b['line']}"
    return loc


def choose(files, case, override, warnings):
    def resolve(value):
        if isinstance(value, dict):
            value = value.get("path") or value.get("file")
        if not isinstance(value, str):
            return None
        name = re.sub(r"^(?:/input/|\./)", "", value.replace("\\", "/"))
        matches = [f for f in files if f["path"] == name]
        return matches[0] if matches else None

    if override:
        target = resolve(override)
        if not target:
            raise ValueError("--main must name an indexed relative file")
        return target
    for field in ("manuscript", "manuscript_path", "manuscript_file", "main_file",
                  "paper_path", "paper_file", "document_path", "article_file"):
        target = resolve(case.get(field))
        if target:
            return target

    def score(f):
        name = Path(f["path"]).stem.lower()
        rank = bool(re.search(r"manuscript|article|main|^paper|full[_-]?text|主稿|正文|论文", name))
        other = bool(re.search(r"source|cited|supplem|metadata|ref[e_.-]?\d|附录|被引", name))
        labels = {line["section"] for line in f["lines"] if line["section"]}
        return (int(rank)-int(other), any(REF_HEAD.fullmatch(s) for s in labels),
                min(8, len(labels)), sum(len(a["text"]) for a in f["lines"]))

    options = [f for f in files if f["role"] != "control"]
    if not options:
        warnings.append("no manuscript candidate, inspect case/task for inline material")
        return None
    target = max(options, key=score)
    if len(options) > 1:
        warnings.append(f"auto-selected {target['path']}, verify role or rerun --main")
    return target


YEAR = r"(?<!\d)(?:18|19|20)\d{2}[a-z]?(?![a-z\d])"
SURNAME = r"(?:[A-ZÀ-Þ][a-zA-ZÀ-ž'’\-]{1,55}|[\u3400-\u9fff]{2,4})"
NUMBERED = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:[\[［【(（]\s*(\d{1,5})\s*[\]］】)）]"
    r"|(?!(?:18|19|20)\d{2}\.)(\d{1,5})[.)、](?!\d)\s*"
    r"|(\d{1,3})(?=\s+[A-ZÀ-Þ\u3400-\u9fff]))\s*")
DOI = re.compile(r"(?<!\d)10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)


def get_doi(text):
    m = DOI.search(text)
    if not m:
        return ""
    value = m[0].lower().rstrip(".,;:")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    return value


def first_author(text):
    m = re.match(r"(?:[A-Z]\.\s*)*([^\W\d_]+(?:[-'’][^\W\d_]+)*)", text.strip(" \t*#"))
    return m[1].removesuffix("等") if m else ""


def key(value):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", value).casefold())


def metadata(entry):
    """Conservative title boundaries for year-first (APA) and year-last styles."""
    without_doi = re.split(r"(?:https?://(?:dx\.)?doi\.org/|doi\s*[:：]|(?<!\d)10\.\d{4,9}/)",
                           entry, maxsplit=1, flags=re.I)[0].strip()
    year = re.search(YEAR, without_doi)
    title = ""
    if year:
        before = without_doi[:year.start()].strip(" ,，.。(*（")
        after = without_doi[year.end():].strip(" )）.。,，:：*")
        # For initials, e.g. "A. B. Smith" or "Li H. J.", prefer the year boundary.
        parts = re.split(r"[.。]\s*(?=[^\s.])", before)
        prior = [p for p in parts[1:] if len(key(p)) >= 3 and
                 not re.match(r"^(?:[&]|and |et al\b|[^,]{1,24}, [A-Z]\b)", p)]
        if prior and not re.search(r"[(（]\s*$", without_doi[:year.start()]):
            title = prior[0]
        elif after and not after[0].isdigit():
            title = re.split(r"(?<!\d)\.\s+|[。]|\[[A-Z]\]|[.]\s*$", after)[0]
    title = re.sub(r"\[[A-Z](?:/OL)?\]$", "", title)
    return dict(author=first_author(entry), year=year[0] if year else "",
                title=title.strip(" \t*“”\".。"), doi=get_doi(entry))


def reference_rows(path, rows, warnings):
    """Split only the manuscript's bibliography. Preserve wrapped and multi-page entries."""
    heads = [i for i, row in enumerate(rows) if REF_HEAD.fullmatch(header(row["text"]))]
    start, end = None, len(rows)
    if heads:
        # Repeated page headers must not discard early references. Prefer a
        # heading followed by reference markers over one in a contents page.
        start = heads[-1] + 1
        for i in heads:
            if any(NUMBERED.match(r["text"]) or re.search(YEAR, r["text"])
                   for r in rows[i+1:i+5]):
                start = i+1
                break
    else:
        # Conservative fallback for lost headings. Reject isolated sentence citations.
        markers = []
        for i, row in enumerate(rows):
            m = NUMBERED.match(row["text"])
            if m and (re.search(YEAR, row["text"]) or DOI.search(row["text"])):
                markers.append((i, next(int(v) for v in m.groups() if v)))
        for (i, a), (_, b) in zip(markers, markers[1:]):
            if a == 1 and b == 2:
                start = i
                warnings.append("inferred reference block without heading, inspect split")
                break
    if start is None:
        warnings.append("no reference block recognized; check layout and attachments")
        return [], rows

    for i in range(start, end):
        text = rows[i]["text"]
        label = header(text)
        if (label and not REF_HEAD.fullmatch(label)) or CAPTION.match(text.lstrip("#* \t")):
            end = i
            break

    block = [r for r in rows[start:end] if r["text"].strip() and
             not REF_HEAD.fullmatch(header(r["text"]))]
    numbered = any(NUMBERED.match(r["text"]) for r in block)
    groups = []
    for row in block:
        text = row["text"].strip()
        m = NUMBERED.match(text)
        rid = next((v for v in m.groups() if v), None) if m else None
        begins = (re.match(r"^(?:[-+*]\s+)?" + SURNAME + r"(?:[,，]|\s+[A-Z]\b|\s+[A-Z]{1,4}[, .]|\s+et al)", text)
                  or re.match(r"^(?:[-+*]\s+)?" + SURNAME + r"\s*[(（]?" + YEAR, text))
        if rid or (not numbered and (not groups or begins)):
            groups.append((rid, []))
        if groups:
            groups[-1][1].append(row)

    refs = []
    used = set()
    for rid, group in groups:
        text = " ".join(r["text"].strip() for r in group)
        entry = NUMBERED.sub("", text, count=1).lstrip("-*+ ")
        fields = metadata(entry)
        if not rid:
            base = fields["author"] + fields["year"] or f"ref{len(refs)+1}"
            rid, seq = base, 1
            while rid in used:
                seq += 1
                rid = f"{base}~{seq}"
        if rid.isdecimal():
            rid = str(int(rid))
        used.add(rid)
        segments = defaultdict(list)
        for r in group:
            segments[r["page"]].append(r)
        locs = [location(path, part[0], part[-1]) for part in segments.values()]
        ref = dict(id=rid, text=text, location=locs[0], **fields)
        if len(locs) > 1:
            ref["segments"] = locs
        refs.append(ref)
    if not refs:
        warnings.append("reference heading found but no entries recognized")
    return refs, rows[:start] + rows[end:]


MARKERS = r"\d{1,5}(?:\s*[,，、;；–—−\-]\s*\d{1,5})*"
BRACKET = re.compile(r"[\[［【]\s*(" + MARKERS + r")\s*[\]］】](?!\()")
RAISED = re.compile(
    r"[" + SUP + r"]+(?:\s*[,，、;；–—−⁻\-]\s*[" + SUP + r"]+)*"
    r"|<sup\b[^>]*>\s*" + MARKERS + r"\s*</sup>"
    r"|\^\{\s*" + MARKERS + r"\s*\}|\^" + MARKERS + r"\^?", re.I)
INTERVAL = re.compile(r"(?:\bCI|\bIQR|\bCrI|\brange|\bconfidence interval|"
                      r"置信区间|四分位距|范围)\s*(?:[:：=,，]|\bof)?\s*$", re.I)
NAME_YEAR = re.compile(
    r"(?:[(（]|(?<![\w'’\-]))(" + SURNAME + r")(?:(?:\s+et\s+al\.?|等)|"
    r"(?:\s+(?:and|&)\s+" + SURNAME + r"))?"
    r"(?:\s*[,，(（\[［]\s*|\s+)(" + YEAR + r")(?:[)）\]］])?")
EXTRA_YEAR = re.compile(r"\s*[,，;；]\s*(" + YEAR + r"|[a-z](?=[,，;；)）]))[)）]?")
NON_AUTHORS = set(("In By Since From During Between Figure Fig Table Jan Feb Mar Apr May Jun Jul "
                   "Aug Sep Oct Nov Dec January February March April June July August "
                   "September October November December Published Accessed Copyright Updated "
                   "Retrieved Accepted Received Revised Year Volume Issue Version See Also "
                   "Ref Refs Reference References Source Sources Appendix Supplement").split())


def expand(group):
    ids = []
    for part in re.split(r"[,，、;；]", group):
        pair = re.split(r"[-–—−]", part)
        if any(not re.fullmatch(r"\s*\d{1,5}\s*", s) for s in pair):
            return []
        a, b = int(pair[0]), int(pair[-1])
        if a > b or b-a > 1000:
            return []
        ids.extend(str(i) for i in range(a, b+1))
    return ids


def citation_hits(text, known):
    for match in BRACKET.finditer(text):
        if re.fullmatch(YEAR, match[1]) and match[1] not in known:
            continue
        if INTERVAL.search(text[max(0, match.start()-60):match.start()]):
            continue
        yield match, "number", expand(match[1]), None
    for match in RAISED.finditer(text):
        left = text[max(0, match.start()-24):match.start()]
        # Avoid common powers, measurement units and formulae.
        if re.search(r"\d$|\b(?:[kcmnµμ]?m|[a-z]|mol|kg|mg|cmol|Hz)$|[=+×/]$", left):
            continue
        marker = re.sub(r"</?sup\b[^>]*>|[\^{}]", "", match[0], flags=re.I)
        yield match, "superscript", expand(marker.translate(FROM_SUP)), None
    for match in NAME_YEAR.finditer(text):
        if match[1] in NON_AUTHORS:
            continue
        year = match[2]
        yield match, "author_year", [], (match[1], year)
        # A citation cluster may omit the surname or even the year stem.
        part = match
        while not part[0].endswith((")", "）", "]", "］")):
            part = EXTRA_YEAR.match(text, part.end())
            if not part or (len(part[1]) == 1 and len(year) != 5):
                break
            year = part[1] if len(part[1]) > 1 else year[:4] + part[1]
            yield part, "author_year", [], (match[1], year)


def citations(path, body, signals):
    refs = signals["references"]
    by_id, authors, years = defaultdict(list), defaultdict(list), defaultdict(list)
    for ref in refs:
        by_id[ref["id"]].append(ref)
        if ref["author"]:
            authors[key(ref["author"])].append(ref)
        if ref["year"]:
            years[ref["year"]].append(ref)
    numeric = sorted(int(n) for n in by_id if n.isdigit())
    previous = 0
    for n in numeric:
        if n > previous + 1:
            signals["numbering_gaps"].append(dict(
                first=previous+1, last=n-1, before_id=str(n), location=by_id[str(n)][0]["location"]))
        previous = n

    starts, size = [], 0
    for row in body:
        starts.append(size)
        size += len(row["text"]) + 1
    joined = "\n".join(r["text"] for r in body)
    used = set()
    for match, style, ids, byline in sorted(citation_hits(joined, by_id), key=lambda x: x[0].start()):
        first = body[bisect.bisect_right(starts, match.start())-1]
        last = body[bisect.bisect_right(starts, match.end()-1)-1]
        hit = dict(location=location(path, first, last), text=match[0], ids=ids, style=style,
                   section=first["section"])
        if first["page"] != last["page"]:
            hit["ends_at"] = location(path, last)
        left = joined[max(0, match.start()-160):match.start()]
        right = joined[match.end():match.end()+160]
        if style != "author_year":
            if not ids:
                hit["ambiguity"] = "invalid or unusually large range"
            for rid in ids:
                if rid not in by_id:
                    certain = numeric and style == "number" and len(ids) <= 50
                    signals["orphans"].append(dict(id=rid, location=hit["location"], text=match[0],
                                                   confidence="high" if certain else "low"))
                elif len(by_id[rid]) > 1:
                    hit["ambiguity"] = "repeated reference number"
            if len(ids) == 1 and len(by_id.get(ids[0], [])) == 1:
                # Compare explicit adjacent metadata only, never a whole paragraph.
                doi = re.match(r"\s*[,(:：]?\s*(?:doi\s*[:：]?\s*|https?://doi.org/)?(10\.\d{4,9}/\S+)", right, re.I)
                title = re.search(r'[《“"]([^》”"\n]{3,130})[》”"]\s*$', left)
                ref = by_id[ids[0]][0]
                observed = dict(doi=get_doi(doi[1]) if doi else "", title=title[1] if title else "")
                compare_metadata(signals, ref, observed, hit["location"], "inline")
        else:
            author, year = byline[0].removesuffix("等"), byline[1]
            hit.update(author=author, year=year)
            candidates = authors[key(author)]
            aligned = [r for r in candidates if r["year"] == year]
            adjacent = BRACKET.match(right.lstrip()) or re.search(r"(\[\s*\d+\s*\])\s*$", left)
            numbered = expand(adjacent[1].strip("[]")) if adjacent else []
            explicit = len(numbered) == 1 and numbered[0] in by_id
            if explicit:
                aligned = [r for r in aligned if r["id"] == numbered[0]]
            if aligned:
                hit["ids"] = [r["id"] for r in aligned]
                if len(aligned) > 1:
                    hit["ambiguity"] = "multiple references"
            else:
                if explicit:
                    ids, reason = numbered, "adjacent number disagrees with name/year"
                    if len(by_id[ids[0]]) == 1:
                        compare_metadata(signals, by_id[ids[0]][0], dict(author=author, year=year),
                                         hit["location"], "inline")
                elif candidates:
                    ids, reason = [r["id"] for r in candidates], "same author, year differs or missing"
                elif len(years[year]) == 1:
                    ids, reason = [years[year][0]["id"]], "year only; author differs (weak candidate)"
                else:
                    ids, reason = [], "no author-year match"
                hit.update(candidate_ids=ids, ambiguity=reason)
                if ids:
                    signals["author_year_mismatches"].append(dict(hit, ids=ids, reason=reason))
                if not explicit:
                    clear = re.search(r"[（(,，]|et al\.?|等", match[0])
                    signals["orphans"].append(dict(hit, id=author+year,
                                                   confidence="high" if clear and authors and not ids else "low"))
        used.update(hit["ids"])
        signals["citations"].append(hit)
    signals["uncited"] = [ref for ref in refs if ref["id"] not in used]


def duplicates(refs):
    for field in ("id", "doi", "text"):
        groups = defaultdict(list)
        for ref in refs:
            val = ref[field]
            if field == "text":
                val = key(NUMBERED.sub("", val, count=1))
                if ref["doi"]:
                    continue
            if val:
                groups[val].append(ref)
        for group in groups.values():
            if len(group) > 1:
                yield dict(reason=f"same {field}", ids=[r["id"] for r in group],
                           confidence="high",
                           location=group[0]["location"], locations=[r["location"] for r in group])
    editions = defaultdict(list)
    for ref in refs:
        title = key(ref["title"])
        if ref["author"] and ref["year"] and len(title) >= 8:
            editions[(key(ref["author"]), ref["year"], title)].append(ref)
    for group in editions.values():
        # Typographic variation, missing DOI or different edition. Keep these
        # out of the delivery checker's high-confidence duplicate warning.
        if len({key(NUMBERED.sub("", r["text"], count=1)) for r in group}) < 2:
            continue
        if group[0]["doi"] and len({r["doi"] for r in group}) == 1:
            continue
        yield dict(reason="same author/year/title", ids=[r["id"] for r in group],
                   confidence="low", location=group[0]["location"],
                   locations=[r["location"] for r in group])


def compare_metadata(signals, ref, observed, loc, origin):
    conflicts = []
    for field in ("author", "year", "title", "doi"):
        a, b = ref[field], observed.get(field)
        if not a or not b:
            continue
        if field == "year" and origin != "inline":
            same = a[:4] == b[:4]  # bibliography-specific 2020a/b suffixes
        elif field == "doi":
            same = a == b
        else:
            same = key(a) == key(b)
        if not same:
            conflicts.append(field)
            signals["metadata_mismatches"].append(dict(
                id=ref["id"], field=field, expected=a, observed=b, origin=origin,
                reference_location=ref["location"], location=loc))
    return conflicts


def source_header(file):
    """Use opening metadata, never search an attachment's bibliography for identity."""
    path = file["path"]
    stem = Path(path).stem
    rows, body = [], False
    for row in file["lines"]:
        value = row["text"].strip("#* \t")
        if not value:
            continue
        if REF_HEAD.fullmatch(value):
            break
        if len(rows) == 12 or row["page"] > 1 or HEADING.fullmatch(value):
            body = True
            break
        rows.append(row)
    if not rows:
        if not body or not file["lines"]:
            return None
        rows = [file["lines"][0]]
    lines = [r["text"].strip("#* \t")[:800] for r in rows]
    first = NUMBERED.sub("", lines[0], count=1)
    header_text = "\n".join(lines)[:3000]
    fields = dict(doi=get_doi(header_text), title="", author="", year="")
    labelled = re.compile(r"^(title|authors?|year|doi|题名|标题|作者|年份)\s*[:：]\s*(.+)$", re.I)
    ids = re.search(r"(?:^|[ _.-])(?:ref(?:erence)?|source|cited|文献|引文)[ _#.-]*0*(\d{1,5})(?!\d)", stem, re.I)
    if not ids:
        ids = re.match(r"^0*(\d{1,3})(?:[ _.-]|$)", stem)
    num = ids[1] if ids else ""
    marker = re.match(r"^(?:(?:ref(?:erence)?|source|文献)\s*[:#]?\s*)?[\[【](\d+)[\]】]", lines[0], re.I)
    if not num and marker:
        num = marker[1]
    # Typical excerpt starts with the complete bibliographic entry or a
    # title followed by a byline. Avoid treating ordinary prose as a byline.
    entry = metadata(first)
    citation_line = bool(entry["year"] and re.match(
        SURNAME + r"(?:[,，、]|\s+[A-Z]{1,3}\b|\s+et al\b|等|\s*[(（]|\s+" + YEAR + ")", first))
    if citation_line:
        fields.update({k: v for k, v in entry.items() if v})
    consumed = {0} if citation_line else set()
    for i, line in enumerate(lines):
        m = labelled.match(line)
        if m:
            consumed.add(i)
            name, value = m[1].lower(), m[2]
            if name in ("author", "authors", "作者"):
                fields["author"] = first_author(value)
            elif name in ("title", "题名", "标题"):
                fields["title"] = value
            elif name in ("year", "年份") and re.search(YEAR, value):
                fields["year"] = re.search(YEAR, value)[0]
        elif i in (1, 2) and not fields["author"] and re.match(
                SURNAME + r"(?:,|\s+et al\b|\s+[A-Z]\b|\s*[(（]|\s+" + YEAR + ")", line):
            info = metadata(line)
            consumed.add(i)
            fields["author"], fields["year"] = info["author"], info["year"]
            if not fields["title"] and not labelled.match(first) and not get_doi(first):
                fields["title"] = first
                consumed.add(0)
    if not fields["year"]:
        year = re.search(YEAR, DOI.sub("", header_text[:400]))
        if year and (fields["author"] or fields["title"]):
            fields["year"] = year[0]
    if Path(path).suffix.lower() == ".json":
        body = False
        try:
            data = json.loads("\n".join(r["text"] for r in file["lines"]))
            if isinstance(data, dict):
                if "ref_id" in data and str(data["ref_id"]).isdigit():
                    num = str(data["ref_id"])
                for k in fields:
                    value = data.get(k, data.get("authors") if k == "author" else None)
                    if isinstance(value, list) and value:
                        value = value[0]
                    if isinstance(value, (str, int)):
                        fields[k] = (get_doi(str(value)) if k == "doi" else
                                     first_author(str(value)) if k == "author" else str(value))
                body = any(data.get(k) for k in ("text", "abstract", "excerpt", "full_text", "results", "content"))
        except ValueError:
            pass
    else:
        body = body or any(
            not (i in consumed or re.fullmatch(YEAR, line) or
                 re.fullmatch(r"(?:https?://(?:dx\.)?doi.org/)?10\.\S+", line, re.I))
            for i, line in enumerate(lines))
    catalog = Path(path).suffix.lower() in {".bib", ".bibtex", ".csv", ".tsv", ".jsonl"}
    notice = re.search(r"retraction notice|correction (?:to|notice)|撤稿公告|更正公告", first, re.I)
    return dict(path=path, location=location(path, rows[0], rows[-1]), fields=fields,
                number=num, header=key(header_text), readable=bool(body and not catalog and not notice))


def pair_sources(files, signals):
    headers = [h for f in files if f["role"] == "source" and (h := source_header(f))]
    peers = defaultdict(int)
    for ref in signals["references"]:
        peers[key(ref["author"]), ref["year"][:4]] += 1
    for ref in signals["references"]:
        candidates = []
        title = key(ref["title"])
        for h in headers:
            info = h["fields"]
            evidence = []
            if ref["doi"] and ref["doi"] == info["doi"]:
                evidence.append("doi")
            if ref["id"] == h["number"]:
                evidence.append("number")
            if len(title) >= 4 and (title == key(info["title"]) or
                                     (not info["title"] and title in h["header"])):
                evidence.append("title")
            if ref["author"] and key(ref["author"]) == key(info["author"]):
                evidence.append("author")
            if ref["year"] and ref["year"][:4] == info["year"][:4]:
                evidence.append("year")
            if not {"doi", "number", "title"}.intersection(evidence):
                if not {"author", "year"}.issubset(evidence):
                    continue
                # A different work by the same author that year is not a
                # metadata conflict with every other entry in that cluster.
                if peers[key(ref["author"]), ref["year"][:4]] > 1 and (
                        (info["title"] and title) or (info["doi"] and ref["doi"])):
                    continue
            conflicts = compare_metadata(signals, ref, info, h["location"], "attachment")
            strong = ("doi" in evidence or {"title", "author", "year"}.issubset(evidence))
            candidates.append(dict(path=h["path"], location=h["location"], evidence=evidence,
                                   conflicts=conflicts, readable=h["readable"],
                                   strong=bool(strong and not conflicts and h["readable"])))
        eligible = [c for c in candidates if c["readable"]]
        strong = [c for c in eligible if c["strong"]]
        if len(strong) == 1:
            status = "matched"
        elif len(eligible) > 1:
            status = "ambiguous"
        elif eligible:
            status = "candidate"
        else:
            status = "missing"
            signals["missing_sources"].append(dict(id=ref["id"], location=ref["location"],
                                                   reason="metadata only" if candidates else "no readable match"))
        signals["source_pairs"].append(dict(
            id=ref["id"], reference_location=ref["location"], status=status,
            path=strong[0]["path"] if status == "matched" else "", candidates=candidates))


_COUNT = r"\d+(?:,\d{3})*"
_VAL = r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+−-]?\d+)?"
_UNIT = r"(?:mg|kg|[μµu]g|ng|g|ml|mmHg|mm|cm|[μµu]m|ms|°C|mmol|mol)[²³]?(?:/(?:kg|dl|ml|l|day|m2))?(?![A-Za-z])"
_EFFECT = r"(?<![a-z])(?:a?OR|a?RR|a?HR|SD|SE|mean|median|SMD|MD|β|r[²2]?|AUC)"
STAT = re.compile(
    rf"(?P<fraction>(?<![\d/.-])(?:(?<![a-z])n\s*[:=＝：]\s*)?{_COUNT}(?:\s*/\s*|\s+of\s+){_COUNT}(?![\d/]))"
    rf"|(?P<n>(?<![a-z0-9])n[*_]*\s*[:=＝：]\s*{_COUNT}|"
    rf"(?:样本量|共(?:计|纳入)?|纳入|入组|完成随访|sample size)\s*(?:为|是|[:：=]|of|was)?\s*{_COUNT}|"
    rf"(?<![\d.]){_COUNT}\s*(?:名(?:患者|受试者|参与者)|例|(?:subjects|patients|participants|samples|cases)\b))"
    rf"|(?P<p>(?<![a-z])p(?:[- ]?value|值)?[*_]*\s*(?:<=|>=|[=<>≤≥＝＜＞:：])\s*{_VAL})"
    rf"|(?P<ci>(?:(?<!\d)\d+(?:\.\d+)?\s*[%％]\s*)?(?:(?<![a-z])(?:CrI|CI)(?![a-z])|confidence intervals?|置信区间)"
    rf"(?:\s*(?:[:：=,，]|of|为)?\s*[\[(（]?\s*(?P<lower>{_VAL})\s*[%％]?\s*"
    rf"(?:[,，;；–−—~\-]|to|至)\s*(?P<upper>{_VAL})[%％]?[\])）]?)?)"
    rf"|(?P<percent>(?<![\d.]){_VAL}\s*[%％])"
    rf"|(?P<measure>{_EFFECT}\s*[:：=＝]\s*{_VAL}(?:\s*(?:{_UNIT}|[%％]))?|"
    rf"(?<![\d.]){_VAL}\s*(?:±\s*{_VAL}(?:\s*(?:{_UNIT}|[%％]))?|{_UNIT}))"
    r"|(?P<significance>\b(?:(?:did not reach|failed to reach|not|no)\s+|non[- ]?)?"
    r"(?:statistical(?:ly)?\s+)?significan(?:ce|t(?:ly)?)\b|"
    r"(?:无|不|未见|未达|未达到|有|具有)?(?:统计学显著性?|显著|统计学意义))", re.I)

DECLARATION = {
    "ethics": r"\bethic(?:s|al)\b|review board|\b(?:IRB|IACUC)\b|informed consent|approval number|伦理|知情同意|批件号",
    "registration": r"(?:trial|study|protocol) registration|pre[- ]?register|ClinicalTrials\.gov|PROSPERO|注册(?:号|编号|平台|登记)|预注册",
    "coi": r"conflicts? of interests?|competing (?:financial )?interests?|\bCOI\b|disclosures?|"
           r"(?:no|declare).{0,32}(?:interests?|conflicts?)|利益冲突|竞争性利益",
    "data": r"(?:\bdata(?:sets?)?|\bobservations?\b).{0,48}?\b(?:availab\w*|shar\w*|access\w*|can be|public|statement|deposited|request)|"
            r"availability of data|数据(?:与代码|和代码)?(?:开放|可用|共享|获取|可获得|可按|已存)",
    "code": r"\b(?:code|scripts?|software)\b.{0,48}?\b(?:availab\w*|shar\w*|access\w*|can be|statement|deposited|request)|"
            r"availability of code|git(?:hub|lab)|代码|开源",
    "authorship": r"authors?['’s]* (?:contribut\w*|statement|approved)|contributed equally|\bCRediT\b.{0,12}(?:author|statement|contribut)|"
                  r"作者(?:贡献|分工)|共同(?:第一|通讯)|署名",
    "funding": r"\bfunding\b|\bgrants?\b|supported by|funded by|sponsor|基金|经费|资助",
    "overlap": r"previously published|duplicate publication|published elsewhere|重复发表|一稿多投",
}
_ID = r"\s*[:：#]?\s*(?=[A-Z0-9/_-]{0,25}\d)[A-Z0-9]+(?:[-_/][A-Z0-9]+)*"
DECLARATION_ID = {
    "ethics": re.compile(
        r"(?<![A-Z0-9])(?:IRB|IACUC|REC|IEC)[-/]?[A-Z]*\d+(?:[-_/][A-Z0-9]+)*|"
        r"(?:(?:approval|IRB|IACUC|protocol(?=\s*(?:no\.?|number|ID|#)))\s*[(（]?\s*(?:no\.?|number|ID)?|"
        r"伦理(?:审[批查]|批准)?(?:编?号|码)|批件号|批准号)\s*[:：#]?\s*"
        rf"([一-鿿]{{1,10}}[（(]\d{{4}}[）)]第?\d+号?|{_ID})", re.I),
    "registration": re.compile(
        r"(?<![A-Z0-9])(?:NCT\d{8}|ChiCTR(?:-[A-Z]+-?)?\d{6,}|(?:ISRCTN|ACTRN|CRD|DRKS|UMIN|KCT)\d{6,}|"
        r"EudraCT[: ]+\d{4}-\d{6}-\d{2})(?![A-Z0-9])|"
        rf"(?:registration\s*(?:no\.?|number|ID)?|注册(?:编?号|码))({_ID})", re.I),
}


def stat_key(text, hit):
    """Normalize for comparison only. The exact match and surrounding text stay in numbers."""
    raw = unicodedata.normalize("NFKC", hit[0]).lower().replace("−", "-")
    kind = hit.lastgroup
    left = CAPTION.sub("", text[max(0, hit.start()-80):hit.start()].strip("#* \t")).lower()
    if kind == "n":
        # Distinguish enrolment, analysis sets, follow-up and study arms where explicit.
        words = (re.split(r"[,;。，；]", left[-48:])[-1] + raw +
                 re.split(r"[,;。，；]", text[hit.end():hit.end()+24])[0]).lower()
        tags = re.findall(r"(?:group|arm)\s+[a-z0-9]\b|control|placebo|treatment|screened|"
                          r"randomi[sz]ed|enrolled|analy[sz]ed|completed|follow[- ]?up|"
                          r"对照组|实验组|治疗组|干预组|筛查|纳入|入组|随机|分析|随访", words)
        return " ".join([kind, *sorted(set(tags))]), re.search(_COUNT, raw)[0].replace(",", "")
    if kind == "p":
        value = re.sub(r"^p(?:[- ]?value|值)?[*_]*\s*[:：=]?", "", raw)
    elif kind == "fraction":
        value = re.sub(r"^n\s*[:=]\s*", "", raw).replace("of", "/").replace(",", "")
    elif kind == "significance":
        value = "negative" if re.match(r"did not|failed|no|无|不|未", raw) else "mention"
    else:
        value = raw
    # Compare like labels only. Omit sections with competing values for the same label.
    left = re.sub(r"^(?:abstract|methods?|results?|summary|摘要|方法|结果)\s*[:：]", "", left)
    label = re.sub(r"[\W_]+", " ", left)[-36:].strip()
    metric = (kind + " " + label).strip()
    effect = re.match(_EFFECT, raw, re.I) if kind == "measure" else None
    if effect:
        metric += " " + effect[0]
    value = re.sub(r"\s+", "", value).replace("≤", "<=").replace("≥", ">=")
    value = re.sub(r"(?<!\d)\.(?=\d)", "0.", value)
    value = re.sub(r"\.\d+", lambda m: m[0].rstrip("0").rstrip("."), value)
    return metric, value


def table_numbers(text, columns):
    """Only bare cells under explicit n/p headers, in pipe- or tab-delimited tables."""
    if "|" not in text and "\t" not in text:
        columns.clear()
        return
    headers = {}
    for index, cell in enumerate(re.finditer(r"(?:^|[|\t])([^|\t]*)", text)):
        value = cell[1].strip(" *")
        if re.fullmatch(r"n|sample size|样本量|例数|p(?:[- ]?value|值)?", value, re.I):
            headers[index] = "p" if value.lower().startswith("p") else "n"
        elif index in columns:
            kind = columns[index]
            if re.fullmatch(_COUNT if kind == "n" else rf"[<>≤≥]?{_VAL}", value, re.I):
                yield kind, cell.start(1)+cell[1].index(value), value
    if headers:
        columns.clear()
        columns.update(headers)


def scan_body(path, body, signals):
    groups = defaultdict(list)
    signals["cross_section"] = []
    columns = {}
    for row in body:
        text = row["text"]
        attrs = dict(location=location(path, row), section=row["section"])
        for kind, col, value in table_numbers(text, columns):
            metric = kind if kind == "n" else "p " + text[max(0, col-36):col].strip(" |*\t").lower()
            item = dict(attrs, kind=kind, text=value, column=col+1, metric=metric.strip(),
                        context=text[max(0, col-56):col+48], value=value.replace(",", ""))
            signals["numbers"].append(item)
            if row["section"]:
                groups[item["metric"]].append(item)
        for hit in STAT.finditer(text):
            metric, value = stat_key(text, hit)
            item = dict(attrs, kind=hit.lastgroup, text=hit[0], column=hit.start()+1,
                        context=text[max(0, hit.start()-56):hit.end()+48], metric=metric, value=value)
            signals["numbers"].append(item)
            if hit.lastgroup == "fraction":
                item["numerator"], item["denominator"] = value.split("/")
            if hit.lastgroup == "ci":
                if not hit["lower"]:
                    continue
                item.update(lower=hit["lower"], upper=hit["upper"])
            if row["section"]:
                groups[metric].append(item)
        for kind, pattern in DECLARATION.items():
            ids = list(DECLARATION_ID[kind].finditer(text)) if kind in DECLARATION_ID else []
            for hit in ids or [re.search(pattern, text, re.I)]:
                if hit:
                    item = dict(attrs, kind=kind, text=hit[0], column=hit.start()+1,
                                context=text[max(0, hit.start()-36):hit.end()+72])
                    if ids:
                        item["identifier"] = (hit[1] or hit[0]).strip(" \t:：#")
                    signals["declarations"].append(item)
    for metric, items in groups.items():
        by_section = defaultdict(dict)
        for item in items:
            by_section[item["section"].casefold()].setdefault(item["value"], item)
        representatives = [next(iter(group.values())) for group in by_section.values() if len(group) == 1]
        if len(representatives) < 2:
            continue
        observations = [{k: i[k] for k in ("location", "section", "value", "text")}
                        for i in representatives]
        signals["cross_section"].append(dict(
            kind=items[0]["kind"], metric=metric, observations=observations,
            comparison="same" if len({i["value"] for i in representatives}) == 1 else "different"))


VERSION = {
    "preprint": r"pre[- ]?prints?|(?:bio|med)rxiv|arxiv|ssrn|research\s*square|10\.1101/|"
                r"(?:not(?: yet)?(?: been)?|non)[- ]peer[- ]reviewed|not (?:yet )?(?:been )?certified by peer review|"
                r"预印本|未经?同行评审",
    "publication": r"version of record|peer[- ]reviewed|\bpublished\b|final version|正式发表|正式版",
    "notice": r"retract(?:ed|ion|ing)?|\berrat(?:a|um)\b|\bcorrigend(?:um|a)\b|"
              r"expression of concern|correction (?:notice|to)|撤稿|更正|勘误",
}


def scan(files, warnings):
    signals = {k: [] for k in ("citations", "references", "orphans", "uncited",
                               "author_year_mismatches", "metadata_mismatches", "duplicates",
                               "numbering_gaps", "source_pairs", "missing_sources", "preprints", "cross_section",
                               "publication_clues", "numbers", "declarations")}
    for f in files:
        if f["role"] == "control":
            continue
        path = f["path"]
        for row in f["lines"]:
            for kind, pattern in VERSION.items():
                for m in re.finditer(pattern, row["text"], re.I):
                    if kind == "publication" and re.search(
                            r"(?:\bnot(?: yet)?(?: been)?|\bnon|\bun)[- ]?$", row["text"][:m.start()], re.I):
                        continue
                    name = "preprints" if kind == "preprint" else "publication_clues"
                    signals[name].append(dict(location=location(path, row),
                                              kind=kind, text=m[0], section=row["section"]))
        if f["role"] != "manuscript":
            continue
        refs, body = reference_rows(path, f["lines"], warnings)
        signals["references"] = refs
        signals["duplicates"] = list(duplicates(refs))
        citations(path, body, signals)
        seen = {}
        for ref in refs:
            if ref["doi"]:
                prior = seen.setdefault(ref["doi"], ref)
                if prior is not ref:
                    compare_metadata(signals, prior, ref, ref["location"], "same doi")
        pair_sources(files, signals)
        scan_body(path, body, signals)
    return signals


def build_index(root, case, main=None):
    root = Path(root)
    files, warnings = [], []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            warnings.append(f"{rel}: symbolic link skipped")
        elif path.is_file():
            if path.suffix.lower() not in FORMATS:
                warnings.append(f"{rel}: unsupported format, inspect separately")
                continue
            file = extract(path, rel, warnings)
            if rel.lower() in ("case.json", "task.md"):
                file["role"] = "control"
            files.append(file)
    selected = choose(files, case, main, warnings)
    if selected:
        selected["role"] = "manuscript"
    signals = scan(files, warnings)
    index = dict(case_id=case.get("case_id"), manuscript=selected["path"] if selected else "",
                 files=files, warnings=warnings, references=signals["references"])
    signals.update(case_id=index["case_id"], manuscript=index["manuscript"],
                   note="Heuristic candidates only. Verify layout, scope, identity and meaning.")
    return index, signals


def query(index, options):
    lo, hi = 1, sys.maxsize
    if options.lines:
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", options.lines)
        if not match:
            raise ValueError("--lines expects e.g. 2-8")
        lo, hi = int(match[1]), int(match[2] or match[1])
    limit = options.limit
    if limit is None:
        limit = 0 if options.lines else 80
    regex = re.compile(options.find, re.I) if options.find else None
    docs = [f for f in index["files"] if not options.show or f["path"] == options.show]
    if not docs:
        raise ValueError("--show must match a path from the index")
    count = 0
    for f in docs:
        for row in f["lines"]:
            if not lo <= row["line"] <= hi:
                continue
            text = row["text"]
            if regex:
                m = regex.search(text)
                if not m:
                    continue
                if len(text) > 500 and not options.lines:
                    a, b = max(0, m.start()-180), m.end()+180
                    text = ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")
            if limit and count >= limit:
                print("More matches. Narrow --lines or increase --limit (0 = all).")
                return
            print(location(f["path"], row), f"[{row['section']}]", text)
            count += 1


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        json.dump(obj, stream, ensure_ascii=False)
        stream.write("\n")
    Path(stream.name).replace(path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, help="material root containing case.json")
    cli.add_argument("--out", type=Path, required=True, help="work directory outside input")
    cli.add_argument("--main", help="override manuscript with relative path")
    cli.add_argument("--show", help="query existing index by relative path")
    cli.add_argument("--lines", help="global 1-based line number or range e.g. 2-8")
    cli.add_argument("--find", help="case-insensitive line regex on existing index")
    cli.add_argument("--signals", help="query comma-separated signal lists in the work directory")
    cli.add_argument("--limit", type=int, help="max displayed lines or signals per list, 0 unlimited")
    options = cli.parse_args()
    target = options.out / "manuscript_index.json"
    if options.signals:
        signals = json.loads((options.out / "citation_signals.json").read_text(encoding="utf-8"))
        limit = 25 if options.limit is None else options.limit
        for name in options.signals.split(","):
            rows = signals.get(name.strip())
            if not isinstance(rows, list):
                cli.error(f"unknown signal list: {name}")
            print(name.strip(), len(rows))
            for row in rows[:limit or None]:
                print(json.dumps(row, ensure_ascii=False))
            if limit and len(rows) > limit:
                print("More results. Increase --limit (0 = all).")
        return
    if options.show or options.find or options.lines:
        return query(json.loads(target.read_text(encoding="utf-8")), options)
    if not options.input or not options.input.is_dir():
        cli.error("indexing requires --input directory")
    work = options.out.resolve()
    destinations = (work, *work.parents)
    if options.input.resolve() in destinations or any(
            d.name == "output" and d.parent.name == "app" for d in destinations):
        cli.error("--out must be a work directory outside /app/output and the input tree")
    case = json.loads((options.input / "case.json").read_text(encoding="utf-8-sig"))
    if not isinstance(case, dict):
        cli.error("case.json must be an object")
    index, signals = build_index(options.input, case, options.main)
    index["output_contract"] = case.get("output_contract")
    write_json(target, index)
    write_json(options.out / "citation_signals.json", signals)
    for file in index["files"]:
        print(file["role"], file["path"], file["reader"], f"{file['pages']}p",
              f"{len(file['lines'])} lines")
    print(json.dumps(dict(case_id=index["case_id"], output_contract_keys=list(case.get("output_contract", {}).keys()) if isinstance(case.get("output_contract"), dict) else case.get("output_contract"),
                          signal_counts={k: len(v) for k, v in signals.items() if isinstance(v, list)}), ensure_ascii=False))
    for message in index["warnings"]:
        print("WARNING", message)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, re.error, ImportError) as exc:
        sys.exit(f"index: {exc}")
