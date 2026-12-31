"""Offline text index and candidate signals. A match is never a verdict."""
import bisect
import getopt
import hashlib
import io
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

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


class Visible(HTMLParser):
    """Keep block boundaries and table cells. Line numbers refer to rendered text."""
    blocks = set("p br tr div section article li ul ol h1 h2 h3 h4 h5 h6 figcaption caption hr".split())

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1
        elif not self.hidden:
            if tag in self.blocks:
                self.parts.append("\n")
            elif tag in {"td", "th"}:
                self.parts.append("\t")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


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
                    pages[i] = page.get_text("text") or ""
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
                section = heading or section
                caption = CAPTION.match(line.lstrip("#* \t"))
                if heading or not line.strip() or caption:
                    table = ""
                if caption and caption[0].lower().startswith(("tab", "表")):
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


YEAR = r"(?<!\d)(?:18|19|20)\d{2}[a-z]?(?!\d)"
SURNAME = r"(?:[A-ZÀ-Þ][a-zA-ZÀ-ž'’\-]{1,55}|[\u3400-\u9fff]{2,4})"
NUMBERED = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:[\[［【(（]\s*(\d{1,5})\s*[\]］】)）]"
    r"|(?!(?:18|19|20)\d{2}\.)(\d{1,5})[.)、](?!\d)\s*"
    r"|(\d{1,3})(?=\s+[A-ZÀ-Þ\u3400-\u9fff]))\s*")
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)


def first_author(text):
    m = re.match(r"(?:[A-Z]\.\s*)*([^\W\d_]+(?:[-'’][^\W\d_]+)*)", text.strip(" \t*"))
    return m[1].removesuffix("等") if m else ""


def key(value):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", value).casefold())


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
        begins = (re.match(r"^(?:[-+*]\s+)?" + SURNAME + r"(?:,|\s+[A-Z]\b|\s+[A-Z]{1,4}[, .]|\s+et al)", text)
                  or (re.match(SURNAME, text) and re.search(YEAR, text[:100])))
        if rid or (not numbered and (not groups or begins)):
            groups.append((rid, []))
        if groups:
            groups[-1][1].append(row)

    refs = []
    used = set()
    for rid, group in groups:
        text = " ".join(r["text"].strip() for r in group)
        entry = NUMBERED.sub("", text, count=1).lstrip("-*+ ")
        author = first_author(entry)
        year = re.search(YEAR, entry)
        year = year[0] if year else ""
        if not rid:
            base = author + year or f"ref{len(refs)+1}"
            rid, seq = base, 1
            while rid in used:
                seq += 1
                rid = f"{base}~{seq}"
        used.add(rid)
        doi = DOI.search(entry)
        segments = defaultdict(list)
        for r in group:
            segments[r["page"]].append(r)
        locs = [location(path, part[0], part[-1]) for part in segments.values()]
        ref = dict(id=rid, text=text, location=locs[0], author=author, year=year,
                   doi=doi[0].lower().rstrip(".,;)") if doi else "")
        if len(locs) > 1:
            ref["segments"] = locs
        refs.append(ref)
    if not refs:
        warnings.append("reference heading found but no entries recognized")
    return refs, rows[:start] + rows[end:]


BRACKET = re.compile(r"[\[［【]\s*(\d{1,5}(?:\s*[,，、;；‐‑‒–—−-]\s*\d{1,5})*)\s*[\]］】](?!\([^\s(),，;；]*\))")
INTERVAL = re.compile(r"(?:\bCI|\bIQR|\bCrI|\brange|\bconfidence interval|"
                      r"置信区间|四分位距|范围)\s*(?:[:：=,，]|\bof)?\s*$", re.I)
NAME_YEAR = re.compile(
    r"(?<![A-Za-zÀ-ž'’\-])(" + SURNAME + r")(?:(?:\s+et\s+al\.?|等)|"
    r"(?:(?:\s+and\s+|\s*&\s*)" + SURNAME + r"))?"
    r"(?:\s*([(（\[［,，])\s*|\s+)(" + YEAR + r"(?:\s*[,，;；]\s*(?:" + YEAR + r"|[a-z]\b))*)")
NON_AUTHORS = set(("See In By Since From During Between Figure Fig Table Jan Feb Mar Apr May Jun Jul "
                   "Aug Sep Oct Nov Dec January February March April June July August "
                   "September October November December").split())


def expand(group):
    ids = []
    for part in re.split(r"[,，、;；]", group):
        pair = [s.strip() for s in re.split(r"[‐‑‒–—−-]", part)]
        if len(pair) == 1:
            ids.append(pair[0])
        else:
            a, b = map(int, pair)
            if a > b or b-a > 10000:
                return []
            ids.extend(str(i) for i in range(a, b+1))
    return ids


def citations(path, body, signals):
    refs = signals["references"]
    known = {r["id"] for r in refs}
    authors, years = defaultdict(list), defaultdict(list)
    for ref in refs:
        if ref["author"]:
            authors[key(ref["author"])].append(ref)
        if ref["year"]:
            years[ref["year"]].append(ref)
    starts, size = [], 0
    for row in body:
        starts.append(size)
        size += len(row["text"]) + 1
    joined = "\n".join(r["text"] for r in body)
    used = set()
    matches = (m for p in (BRACKET, NAME_YEAR) for m in p.finditer(joined))
    for match in sorted(matches, key=lambda m: m.start()):
        numeric = match.re is BRACKET
        end = match.end()
        if not numeric and match[2] in ("(", "（", "[", "［") and joined[end:end+1] in (")", "）", "]", "］"):
            end += 1
        year_list = [""] if numeric else re.split(r"\s*[,，;；]\s*", match[3])
        for year in year_list:
            first = body[bisect.bisect_right(starts, match.start())-1]
            last = body[bisect.bisect_right(starts, end-1)-1]
            hit = dict(location=location(path, first, last), text=joined[match.start():end], ids=[],
                       section=first["section"])
            if first["page"] != last["page"]:
                hit["ends_at"] = location(path, last)
            if numeric:
                if re.fullmatch(YEAR, match[1]) and match[1] not in known:
                    continue
                if not match[1].isdigit() and INTERVAL.search(joined[max(0, match.start()-50):match.start()]):
                    continue
                hit["ids"] = expand(match[1])
                if not hit["ids"]:
                    hit["ambiguity"] = "invalid or unusually large range"
                for rid in hit["ids"]:
                    if rid not in known:
                        signals["orphans"].append(dict(id=rid, location=hit["location"], text=match[0]))
            else:
                author = match[1]
                if author in NON_AUTHORS:
                    continue
                year = match[3][:4] + year if len(year) == 1 else year
                candidates = authors[key(author.removesuffix("等"))]
                aligned = [r for r in candidates if r["year"] == year]
                # A trailing number can resolve a tie, never erase a valid author-year.
                adjacent = BRACKET.match(joined[end:end+40].lstrip())
                numbered = expand(adjacent[1]) if adjacent else []
                if len(numbered) == 1:
                    aligned = [r for r in aligned if r["id"] == numbered[0]] or aligned
                if aligned:
                    hit["ids"] = [r["id"] for r in aligned]
                    if (match[2] in ("(", "（") and len(year_list) == len(numbered) == 1
                            and numbered[0] in known and numbered[0] not in hit["ids"]):
                        signals["author_year_mismatches"].append(dict(hit, candidate_ids=numbered,
                                                                    reason="adjacent number differs"))
                    if len(aligned) > 1:
                        hit["ambiguity"] = "multiple references"
                else:
                    if len(numbered) == 1 and numbered[0] in known:
                        ids, reason = numbered, "adjacent number disagrees with name/year"
                    elif candidates:
                        ids, reason = [r["id"] for r in candidates], "same author, year differs or missing"
                    elif len(years[year]) == 1:
                        ids, reason = [years[year][0]["id"]], "year only; author differs (weak candidate)"
                    else:
                        ids, reason = [], "no author-year match"
                    hit.update(candidate_ids=ids, ambiguity=reason)
                    if ids:
                        signals["author_year_mismatches"].append(dict(hit, ids=ids, reason=reason))
                    else:
                        signals["orphans"].append(dict(hit, id=author+year))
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
                           location=group[0]["location"], locations=[r["location"] for r in group])


def source_pairs(refs, files):
    """Use filenames and document headers only. Never use another paper's bibliography."""
    docs = []
    for f in files:
        path = Path(f["path"])
        if f["role"] != "source" or path.suffix.lower() in {".bib", ".bibtex", ".csv", ".tsv"}:
            continue
        head = []
        for row in f["lines"][:12]:
            line = row["text"].strip()
            heading = header(line)
            if REF_HEAD.fullmatch(heading) or HEADING.fullmatch(heading):
                break
            if line:
                head.append(line[:300])
        stem = path.stem.casefold()
        number = re.match(r"(?:ref(?:erence)?|source|paper|文献)?[\s_.#\[-]*0*(\d{1,5})(?!\d)", stem)
        label = stem + " " + " ".join(head[:5])
        names = set(re.findall(r"[^\W\d_]+", label.casefold()))
        readable = any(r["text"].strip() for r in f["lines"])
        kind = "document" if readable else "unreadable"
        if readable and re.search(r"excerpt|abstract|摘要|摘录", stem):
            kind = "excerpt"
        elif readable and (re.search(r"metadata|书目信息", stem) or
                           (head and len(head) == len(f["lines"]) and DOI.search(head[-1]))):
            kind = "metadata"
        docs.append((f["path"], number and number[1], key(label), names, re.findall(YEAR, label), kind))

    counts = Counter((key(r["author"]), r["year"][:4]) for r in refs)
    for ref in refs:
        rid, author, year = ref["id"], key(ref["author"]), ref["year"]
        entry = NUMBERED.sub("", ref["text"])
        tail = entry.partition(year)[2].lstrip(")., :。") if year else ""
        if not tail or tail[0].isdigit():
            tail = re.sub(r"^.*?[.。]\s*", "", entry, count=1)
        title = re.split(r"[.。]", tail)[0]
        exact = key(title)
        words = set(re.findall(r"[a-zà-ž]{4,}|[\u3400-\u9fff]{4,}", title.casefold()))
        candidates = []
        for path, number, label, names, dates, kind in docs:
            reasons = []
            if rid == number:
                reasons.append("number")
            same_year = year and any(y == year or y == year[:4] for y in dates)
            if author and (author in names or author + year in label) and same_year:
                reasons.append("author_year")
            if (len(exact) >= 6 and exact in label) or (len(words) >= 2 and
                    len(words & names) >= max(2, .75 * len(words))):
                reasons.append("title")
            if reasons:
                shared = reasons == ["author_year"] and counts[author, year[:4]] > 1
                uncertain = shared or bool(year and dates and not same_year) or kind in {"unreadable", "metadata"}
                candidates.append(dict(path=path, via=reasons, kind=kind, uncertain=uncertain))
        candidates = [c for c in candidates if c["via"] != ["author_year"]] or candidates
        status = "ambiguous" if candidates else "missing"
        if len(candidates) == 1:
            status = "candidate" if candidates[0]["uncertain"] else "matched"
        path = candidates[0]["path"] if status == "matched" else ""
        yield dict(id=rid, status=status, path=path, candidates=candidates)


STAT = re.compile(
    r"(?P<n>\bn\s*[:=＝]\s*\d+(?:,\d{3})*|(?:样本量|共|纳入)\s*\d+|\b\d+\s+(?:subjects|patients|participants|samples|cases)\b)"
    r"|(?P<p>\bp(?:[- ]?value)?\s*(?:<=|>=|[=<>≤≥＝])\s*(?:\d*\.?\d+)(?:e[+−-]?\d+)?)"
    r"|(?P<ci>(?<!\d)\d+(?:\.\d+)?\s*[%％]\s*(?:CI\b|confidence intervals?|置信区间)|\bCI\b|置信区间)"
    r"|(?P<percent>(?<!\d)\d+(?:\.\d+)?\s*[%％])"
    r"|(?P<measure>\b(?:OR|RR|HR|SD|SE|mean|median)\s*[:=]\s*[-−]?\d*\.?\d+|"
    r"(?<!\d)\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?|mg|kg|μg|ml|mm|cm|μm|ms|°C|mmHg)\b)"
    r"|(?P<significance>\bsignifican(?:ce|t(?:ly)?)\b|显著|统计学意义)", re.I)
DECLARATION = {
    "ethics": r"\bethic(?:s|al)\b|review board|\bIRB\b|informed consent|approval number|伦理|知情同意",
    "coi": r"conflicts? of interests?|competing (?:financial )?interests?|\bCOI\b|disclosures?|"
           r"(?:no|declare).{0,32}(?:interests?|conflicts?)|利益冲突|竞争性利益",
    "data": r"data(?:sets?)? (?:and code )?(?:(?:are|is) )?(?:availab|shar|access|can be|public|statement|deposited)|"
            r"availability of data|\bobservations?\b.{0,48}\b(?:available|deposited|shared)|"
            r"\b(?:up)?on (?:reasonable )?request|数据(?:与代码)?(?:开放|可用|共享|获取|可获得)",
    "code": r"(?:source |analysis )?code (?:availab|shar|access|can be|is|are|statement)|availability of code|"
            r"\bscripts?\b.{0,48}\b(?:available|deposited|shared|request)|git(?:hub|lab)|software availability|代码|开源",
    "authorship": r"authors?(?:'s|s'|’s)? (?:contribut|statement|approved)|contributed equally|"
                  r"\bCRediT authorship|作者贡献|共同(?:第一|通讯)|署名",
    "funding": r"\bfunding\b|\bgrants?\b|supported by|funded by|sponsor|基金|经费|资助",
    "overlap": r"previously published|duplicate publication|published elsewhere|重复发表|一稿多投",
}
VERSION = {
    "preprint": r"\b(?:pre[- ]?prints?|(?:bio|med)?rxiv|arxiv|ssrn)\b|10\.1101/|预印本",
    "publication": r"version of record|peer[- ]reviewed|\bpublished\b|final version|正式发表|正式版",
    "notice": r"retract(?:ed|ion|ing)?|\berrat(?:a|um)\b|\bcorrigend(?:um|a)\b|"
              r"expression of concern|correction (?:notice|to)|撤稿|更正|勘误",
}


def scan(files, warnings):
    signals = {k: [] for k in ("citations", "references", "orphans", "uncited",
                               "author_year_mismatches", "duplicates", "preprints",
                               "publication_clues", "numbers", "declarations")}
    for f in files:
        if f["role"] == "control":
            continue
        path = f["path"]
        for row in f["lines"]:
            for kind, pattern in VERSION.items():
                m = re.search(pattern, row["text"], re.I)
                if m:
                    name = "preprints" if kind == "preprint" else "publication_clues"
                    signals[name].append(dict(location=location(path, row),
                                              kind=kind, text=m[0], section=row["section"]))
        if f["role"] != "manuscript":
            continue
        refs, body = reference_rows(path, f["lines"], warnings)
        signals["references"] = refs
        signals["source_pairs"] = list(source_pairs(refs, files))
        signals["duplicates"] = list(duplicates(refs))
        citations(path, body, signals)
        for row in body:
            attrs = dict(location=location(path, row), section=row["section"])
            for m in STAT.finditer(row["text"]):
                signals["numbers"].append(dict(attrs, kind=m.lastgroup, text=m[0]))
            for kind, pattern in DECLARATION.items():
                m = re.search(pattern, row["text"], re.I)
                if m:
                    signals["declarations"].append(dict(attrs, kind=kind, text=m[0]))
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
                   note="仅作线索。matched 已提供候选，确认身份后核查全文，摘录仅核所见。"
                        "candidate/ambiguous 待甄别。missing 复查后若未提供原件，仅核稿内和书目。")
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
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("x", encoding="utf-8") as stream:
        json.dump(obj, stream, ensure_ascii=False)
        stream.write("\n")
    tmp.replace(path)


def main():
    names = "input out main show lines find limit".split()
    flags, extra = getopt.getopt(sys.argv[1:], "h", ["help"] + [k+"=" for k in names])
    if any(k in ("-h", "--help") for k, _ in flags):
        print("--out WORK --input DIR [--main FILE]  |  --out WORK [--show FILE] [--lines 1-20] [--find REGEX] [--limit N]")
        return
    options = SimpleNamespace(**dict.fromkeys(names))
    for k, v in flags:
        setattr(options, k[2:], Path(v) if k in ("--input", "--out") else int(v) if k == "--limit" else v)
    if extra or not options.out:
        sys.exit(2)
    target = options.out / "manuscript_index.json"
    if options.show or options.find or options.lines:
        return query(json.loads(target.read_text(encoding="utf-8")), options)
    if not options.input or not options.input.is_dir():
        sys.exit("indexing requires --input directory")
    work = options.out.resolve()
    if options.input.resolve() in (work, *work.parents) or "output" in work.parts:
        sys.exit(2)
    case = json.loads((options.input / "case.json").read_text(encoding="utf-8-sig"))
    if not isinstance(case, dict):
        sys.exit("case.json must be an object")
    index, signals = build_index(options.input, case, options.main)
    index["output_contract"] = case.get("output_contract")
    write_json(target, index)
    write_json(options.out / "citation_signals.json", signals)
    for file in index["files"]:
        print(file["role"], file["path"], file["reader"], f"{file['pages']}p",
              f"{len(file['lines'])} lines")
    contract = index["output_contract"]
    print(json.dumps(dict(case_id=index["case_id"], output_contract_keys=list(contract) if isinstance(contract, dict) else contract,
                          signal_counts={k: len(v) for k, v in signals.items() if isinstance(v, list)}), ensure_ascii=False))
    for message in index["warnings"]:
        print("WARNING", message)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, re.error, ImportError, getopt.GetoptError) as exc:
        sys.exit(f"index: {exc}")
