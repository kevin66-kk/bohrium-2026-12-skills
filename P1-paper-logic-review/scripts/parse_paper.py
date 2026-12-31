#!/usr/bin/env python3
"""Index every readable page of a scientific manuscript. Cues and links are retrieval aids only."""

import argparse
import codecs
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path
import re


FORMATS = {".pdf", ".md", ".markdown", ".txt", ".text"}
HEADINGS = {
    "Abstract": r"abstract|summary|摘\s*要|概述",
    "Introduction": r"intro(?:duction)?|background|motivation|引言|绪论|前言|研究背景",
    "Methods": r"(?:(?:materials?|patients?|subjects?|data)\s*(?:and|&)\s*)?"
               r"methods?|methodology|experimental(?:\s+(?:design|section|setup|procedures?))?"
               r"|study design|approach|(?:材料与|材料和|对象与|研究|实验|数据与)?方法|实验设计",
    "Results": r"results?(?:\s*(?:and|&)\s*discussion)?|findings|experiments?"
               r"|(?:研究|实验)?结果(?:与讨论|和讨论)?",
    "Discussion": r"discussion(?:\s*(?:and|&)\s*conclusions?)?|limitations?|讨论|局限性",
    "Conclusion": r"conclusions?(?:\s*(?:and|&)\s*future work)?|结论(?:与展望)?|总结",
    "Tables": r"tables?|表格|附表",
    "Figures": r"figures?|figure legends?|插图|附图|图注",
    "References": r"references?|bibliography|literature cited|参考文献|引用文献",
    "Appendix": r"appendi(?:x|ces)(?:\s+[A-Z0-9])?|supplement(?:ary (?:material|information))?"
                r"|acknowledg[e]?ments?|附录|补充材料|致谢",
}
HEADER = re.compile(
    r"^\s*#{0,6}\s*\**\s*(?:(?:\d+(?:\.\d+)*|[IVX]+|[一二三四五六七八九十]+)[.)、．]?\s*)?"
    + "(?:" + "|".join(f"(?P<{k}>{v})" for k, v in HEADINGS.items()) + ")"
    + r"\**(?:\s*(?:[:：—–。]|\.(?=\s))\s*\**\s*|\s*\.?\s*#*\s*$)", re.I)
CAPTION = re.compile(r"^\s*\**((?i:fig(?:ure)?\.?|table|图|表))\s*[SsAa]?\d+[a-zA-Z]?\**"
                     r"(?:[.:：、—|)]|\s*$|\s+(?!(?:显示|表明|给出|展示|说明))(?=[A-Z\u4e00-\u9fff]))")
END = re.compile(r"(?:[。！？]+[”’」』）】]*|[.!?]+[\"')\]”’]*(?=\s|$))")
ABBR = re.compile(r"\b(?:(?i:et\s+al|e\.g|i\.e|etc|figs?|eqs?|refs?|dr|prof|mrs?|vs|no|sec|vol|pp)\.|(?:[A-Z]\.){2,})$")
PAGE_LABEL = re.compile(r"(?im)^\s*(?:page\s*(\d+)\s*(?:of|/)\s*(\d+)"
                        r"|第\s*(\d+)\s*页\s*[,，/]?\s*共\s*(\d+)\s*页)\s*$")
ABSTRACT_START = re.compile(r"^\**(?:background|context|aims?|objectives?|purpose|背景|目的)\**\s*[:：]", re.I)
ABSTRACT_LABEL = re.compile(r"^\**(?:(?:materials? (?:and|&) )?methods?|design|results?|findings|conclusions?"
                            r"|方法|结果|结论)\**\s*[:：]", re.I)


def decode(data):
    for bom, encoding in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                          (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return data.decode(encoding), encoding
    return data.decode("utf-8-sig"), "utf-8"


def read_pdf(data, warnings, unchecked, name):
    """Retry failed/empty pages with a second reader, retaining physical page numbers."""
    texts, readers, problems = [], set(), {}
    for engine in ("pymupdf", "pypdf"):
        doc = None
        try:
            if engine == "pymupdf":
                try:
                    import pymupdf
                except ImportError:
                    import fitz as pymupdf
                doc = pymupdf.open(stream=data, filetype="pdf")
                if doc.needs_pass:
                    raise ValueError("encrypted PDF")
                pages, count = doc, len(doc)
                if getattr(doc, "is_repaired", False):
                    warnings.append(f"{name}: PDF repaired on read; verify page sequence")
            else:
                from pypdf import PdfReader
                pages = PdfReader(io.BytesIO(data), strict=False).pages
                count = len(pages)
            if not count:
                raise ValueError("no PDF pages")
            if texts and len(texts) != count:
                unchecked.append(f"{name}: conflicting PDF page counts {len(texts)} / {count}")
            texts.extend([""] * (count - len(texts)))
            readers.add(engine)
            for i in range(count):
                if texts[i].strip() and i not in problems:
                    continue
                try:
                    page = pages[i]
                    if engine == "pymupdf":
                        text = texts[i] = page.get_text("text")
                        if len(text.strip()) < 100 and hasattr(page, "get_image_info"):
                            if any(pymupdf.Rect(im["bbox"]).get_area() > page.rect.get_area() * .6
                                   for im in page.get_image_info()):
                                problems[i] = "large image with sparse text; inspect scan"
                    else:
                        text = page.extract_text() or ""
                        if len(text.strip()) >= len(texts[i].strip()):
                            texts[i] = text
                            if len(text.strip()) >= 100:
                                problems.pop(i, None)
                except Exception as exc:
                    warnings.append(f"{name} p.{i+1}: {engine} {type(exc).__name__}")
            if all(t.strip() for t in texts) and not problems:
                break
        except Exception as exc:
            warnings.append(f"{name}: {engine} {type(exc).__name__} {exc}")
        finally:
            if doc is not None:
                doc.close()
    return texts, "+".join(sorted(readers)), problems


def sentences(text):
    """Yield half-open ranges into the exact extracted string, including internal line breaks."""
    start = 0
    caption = CAPTION.match(text)
    for match in END.finditer(text):
        end = match.end()
        if match[0] == "." and end < len(text):
            prior = text[max(0, end-16):end]
            if ABBR.search(prior) or (caption and end == caption.end()):
                continue
            if re.search(r"\b[A-Z]\.$", prior) and re.match(r"\s+[A-Z][a-z]+\s+(?:et al|[A-Z]\.)", text[end:end+40]):
                continue
        yield start, end
        start = end
    if start < len(text):
        yield start, len(text)


def paragraphs(text, state, headings, file, page):
    """Group wrapped prose. A caption or a table row never changes the following section."""
    start, offset = None, 0
    for line in text.splitlines(keepends=True):
        loc, offset = offset, offset + len(line)
        body = line.strip()
        heading = HEADER.match(body) if body else None
        # Structured abstract sublabels are not independent results or methods sections.
        if state["section"] == "Abstract" and ABSTRACT_START.match(body):
            state["structured"] = True
        sublabel = state.get("structured") and (ABSTRACT_LABEL.match(body) or ABSTRACT_START.match(body))
        if sublabel:
            heading = None
        caption = CAPTION.match(body) if body else None
        table = body.startswith("|") or body.count("|") >= 2 or "\t" in body
        prior = text[max(0, loc-32):loc].rstrip()
        ended = re.search(r"""[.?!。！？]["'”’)]?$""", prior) and not ABBR.search(prior)
        if caption and start is not None and not ended and caption.end() == len(body):
            caption = None  # The previous line may end in "See also".
        separate = heading or sublabel or caption or table or re.match(r"^#{1,6}\s|^[-*•]\s", body)
        if start is not None and (not body or separate or ended):
            yield start, loc, state["section"]
            start = None
        if heading:
            state["section"] = heading.lastgroup
            headings.append(dict(file=file, page=page, section=heading.lastgroup, text=heading[0].strip()))
            loc += len(line) - len(line.lstrip()) + heading.end()
            body = body[heading.end():].strip()
            state["structured"] = heading.lastgroup == "Abstract" and bool(ABSTRACT_START.match(body))
        if not body:
            continue
        if caption:
            yield loc, offset, "Figures" if caption[1].lower().startswith(("fig", "图")) else "Tables"
        elif table:
            yield loc, offset, "Tables"
        elif start is None:
            start = loc
    if start is not None:
        yield start, offset, state["section"]


CAUSAL = (r"\b(?:caus(?:e[sd]?|ing|al(?:ly|ity)?)|leads? to|led to|results? in|drives?|due to|"
          r"prevents?|prevented|induces?|induced|attributable to|eliminates?)\b|导致|引起|致使|诱发|归因于|防止|因果")
STRONG = (r"\b(?:proves?|proved|proven|demonstrates?|demonstrated|confirms?|confirmed|guarantees?|"
          r"always|all|never|universally|any|conclusive(?:ly)?)\b|证明|证实|必然|所有|任何|普遍适用")
ROLES = {
    "cited_view": r"\bet al\b|\b(?:according to|as reported by|(?:previous|prior|other|earlier) (?:\w+ )?(?:studies|work|research|reports?|authors))\b"
                  r"|\b(?!(?:we|our|results?|authors?|this|study)\b)(?-i:[A-Z][a-z-]+)\s+"
                  r"(?:(?:\(\d{4}[a-z]?\)|\[\d+\])\s*(?:argu|report|found|claim|show|suggest|propos)"
                  r"|(?:argued|reported|claimed|proposed|found that)\b)"
                  r"|前人|(?:既往|以往|已有|先前)研究|据报道|等(?:人)?(?:提出|认为|指出|发现|报道)",
    "limitation": r"\b(?:limitations?|caveats?|cannot|could not|can(?:not|'t) rule out|limited by|remain[s]? unclear|not designed to)\b"
                  r"|局限|不足之处|尚不清楚|不能排除|无法证明|无法排除",
    "hypothesis_or_control": r"\b(?:hypoth(?:es[ei]s|esi[sz]\w*)|if|assum(?:e[ds]?|ing|ptions?)|suppose|counterfactual|"
                             r"baseline|controls?|placebo|comparator|simulation scenario)\b|假设|假定|对照|基线|若|如果",
}
QUESTION = r"\b(?:aim\w*|objectives?|goals?|question\w*|whether|investigat\w*|explor\w*|examin\w*|assess\w*|evaluat\w*|test\w*|seek|sought)\b|[?？]|旨在|目的|研究问题|考察|探讨|检验|是否|拟"


def hints(text, section):
    s = " ".join(text.split())
    roles = [kind for kind, pattern in ROLES.items() if re.search(pattern, s, re.I)]
    cues = list(roles)
    causal = re.findall(CAUSAL, s, re.I)
    strong = re.findall(STRONG, s, re.I)
    if causal:
        cues.append("causal")
    if causal or strong:
        cues.append("strong_assertion")
    cues.extend(dict.fromkeys(word.lower() for word in causal + strong))
    if "cited_view" in roles or re.search(r"\[\d+|\([^)]{0,80}\b(?:19|20)\d\d", s):
        cues.append("citation")
    if re.search(QUESTION, s, re.I):
        cues.append("research_question")
    if section in {"Results", "Figures", "Tables"} or re.search(r"\bwe (?:found|observed|report)\b|结果显示|我们发现", s, re.I):
        cues.append("result_delivery")
    if re.search(r"\b(?:not|no|may|might|possibly|unlikely|suggests?)\b|未能|可能|尚未|并非", s, re.I):
        cues.append("qualified")
    return roles[0] if roles else "author_claim", cues


TARGETS = {
    "Abstract": {"Methods", "Results", "Discussion", "Conclusion"},
    "Introduction": {"Methods", "Results", "Discussion"},
    "Methods": {"Results", "Tables", "Figures"},
    "Results": {"Tables", "Figures"},
    "Discussion": {"Methods", "Results"},
    "Conclusion": {"Methods", "Results"},
}
STOP = set("that this these those were with from which have more their results study found observed between than "
           "data there also using subjects method methods first table figure fig shows shown after before "
           "the was one all not for and our are has had but two its can such may into out each used".split())


def terms(text):
    # Prefer a figure/table number over an isolated digit shared by unrelated items.
    def ref(match):
        prefix = "fig" if match[1].startswith(("fig", "图")) else "table"
        return " " + prefix + match[2] + " "

    text = re.sub(r"(\bfig(?:ure)?\.?|\btable|图|表)\s*([sa]?\d+[a-z]?)", ref, text.lower())
    features = set(re.findall(r"[a-z][a-z0-9-]{2,}|\d+(?:\.\d+)?%?", text)) - STOP
    for chars in re.findall(r"[\u3400-\u9fff]{2,}", text):
        features.update(chars[i:i+2] for i in range(len(chars)-1))
    return features


def link_candidates(rows):
    """Sparse retrieval within a single file. Keep two candidates per target section."""
    index = defaultdict(list)
    indexed_sections = set().union(*TARGETS.values())
    for i, row in enumerate(rows):
        if row["section"] in indexed_sections:
            for key in terms(row["text"]):
                index[key].append(i)
    for row in rows:
        section = row["section"]
        if section not in TARGETS or (section == "Introduction" and "research_question" not in row["cues"]):
            continue
        matches = defaultdict(list)
        for key in sorted(terms(row["text"])):
            if 1 <= len(index[key]) <= min(250, max(15, len(rows)//6)):
                for i in index[key]:
                    if rows[i]["section"] in TARGETS[section]:
                        matches[i].append(key)
        counts = Counter()
        for i in sorted(matches, key=lambda x: (-len(matches[x]), x)):
            dest = rows[i]["section"]
            if counts[dest] < 2:
                counts[dest] += 1
                yield {"from": row["sentence_id"], "to": rows[i]["sentence_id"], "shared": matches[i]}


def select(root, only, out):
    if root.is_file():
        if only:
            raise ValueError("--only requires a directory")
        return root.parent, [root]
    if only:
        paths = [(root / name).resolve() for name in only]
        for path in paths:
            path.relative_to(root)  # Reject paths outside the case.
    else:
        paths = [p for p in root.rglob("*") if p.suffix.lower() in FORMATS
                 and p.name.lower() not in {"task.md", "task.txt", "readme.md"}
                 and p != out / "sentences.txt" and p.is_file() and not p.is_symlink()]
    return root, sorted(set(paths), key=lambda p: p.as_posix())


def check_manifest(base, paths, warnings, unchecked):
    """Flag explicit manuscript paths missing from a mixed-material case. Never open paths from JSON."""
    manifest = base / "case.json"
    if not manifest.is_file():
        return
    try:
        case = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        unchecked.append("Cannot read case.json; verify required manuscripts")
        return
    declared = set()
    def collect(value, key="", material=False):
        if isinstance(value, dict):
            for field, item in value.items():
                if field not in {"output_contract", "outputs", "examples", "references"}:
                    inside = material or field in {"inputs", "input", "input_files", "materials",
                                                    "files", "attachments", "paper", "manuscript", "sources"}
                    collect(item, field, inside)
        elif isinstance(value, list):
            for item in value:
                collect(item, key, material)
        elif isinstance(value, str) and (key in {
                "paper", "paper_path", "paper_file", "manuscript", "manuscript_path",
                "source_path", "source_file", "input_file", "input_files", "materials",
                "files", "attachments", "pdf_path"} or
                (material and key in {"file", "file_path", "path", "filename", "relative_path"})):
            name = value.strip().replace("\\", "/").removeprefix("/input/").removeprefix("./")
            if (Path(name).suffix.lower() in FORMATS and "://" not in name and "\n" not in name
                    and Path(name).name.lower() not in {"task.md", "task.txt", "readme.md"}):
                declared.add(name)
    collect(case)
    found = {p.relative_to(base).as_posix() for p in paths}
    for name in sorted(declared - found):
        same = [f for f in found if Path(f).name == Path(name).name]
        if len(same) == 1:
            warnings.append(f"Verify path: {name} vs {same[0]}")
        else:
            unchecked.append(f"{name}: declared file missing or not selected")


def build_map(root, only=None, out=Path(".")):
    base, paths = select(root, only, out)
    sources, pages, headings, rows, links = [], [], [], [], []
    warnings, unchecked = [], []
    check_manifest(base, paths, warnings, unchecked)
    if not paths:
        unchecked.append("No manuscript found (PDF/TXT/MD); verify case paths")
    n_paragraphs = 0
    for path in paths:
        name = path.relative_to(base).as_posix()
        source = dict(file=name, sha256=None, pages=None, reader=None)
        sources.append(source)
        try:
            data = path.read_bytes()
            source["sha256"] = hashlib.sha256(data).hexdigest()
            if path.suffix.lower() == ".pdf":
                texts, reader, problems = read_pdf(data, warnings, unchecked, name)
                if texts and b"%%EOF" not in data:
                    unchecked.append(f"{name}: missing PDF end marker, verify possible truncation")
            elif path.suffix.lower() in FORMATS:
                raw, reader = decode(data)
                texts, problems = raw.split("\f"), {}
                if raw.endswith("\f"):
                    texts.pop()
            else:
                raise ValueError("unsupported format")
        except (OSError, ValueError) as exc:
            unchecked.append(f"{name}: unreadable {type(exc).__name__}, verify path and encoding")
            continue
        source["reader"] = reader
        if not texts:
            unchecked.append(f"{name}: PDF unavailable, missing reader or unreadable PDF")
            continue
        source["pages"] = len(texts)
        state = {"section": "Unclassified"}
        first = len(rows)
        for number, text in enumerate(texts, 1):
            label = f"{name} p.{number}"
            pages.append(dict(file=name, page=number, text=text))
            if not re.search(r"[^\W\d_]", PAGE_LABEL.sub("", text)):
                unchecked.append(f"{label}: blank/scan or no readable prose, verify image")
            elif number-1 in problems:
                unchecked.append(f"{label}: {problems[number-1]}")
            elif "\x00" in text or "\ufffd" in text:
                unchecked.append(f"{label}: possible text corruption, verify against page")
            marker = PAGE_LABEL.search(text)
            if marker and int(marker[2] or marker[4]) > len(texts):
                unchecked.append(f"{label}: possible missing pages ({marker[0].strip()})")
            for a, b, section in paragraphs(text, state, headings, name, number):
                n_paragraphs += 1
                for left, right in sentences(text[a:b]):
                    part = text[a+left:a+right]
                    value = part.strip()
                    if not value:
                        continue
                    start = a + left + len(part) - len(part.lstrip())
                    role, cues = hints(value, section)
                    rows.append(dict(sentence_id=f"S{len(rows)+1:03d}", file=name, page=number,
                                     paragraph=n_paragraphs, section=section, text=value,
                                     start=start, end=start+len(value), role_hint=role, cues=cues))
        file_rows = rows[first:]
        if not file_rows:
            unchecked.append(f"{name}: no indexed body text")
        counts = Counter(r["section"] for r in file_rows)
        source["sections"] = dict(counts)
        missing = [s for s in ("Abstract", "Introduction", "Methods", "Results", "Discussion") if not counts[s]]
        if missing:
            warnings.append(f"{name}: headings not recognized or absent: {', '.join(missing)}; verify manually")
        links.extend(link_candidates(file_rows))
    coverage = dict(total_pages=len(pages), total_paragraphs=n_paragraphs, total_sentences=len(rows),
                    sections=dict(Counter(r["section"] for r in rows)), unchecked=unchecked)
    return dict(status="needs_review" if unchecked else "ok", input_root=str(base.resolve()), coverage=coverage, sources=sources,
                pages=pages, headings=headings, sentences=rows, links=links, warnings=warnings+unchecked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Case directory or one manuscript")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", action="append", help="Select a relative manuscript path (repeatable)")
    args = parser.parse_args()
    out = args.out.resolve()
    try:
        paper = build_map(args.input.resolve(), args.only, out)
    except ValueError as exc:
        parser.error(str(exc))
    out.mkdir(parents=True, exist_ok=True)
    (out / "paper_map.json").write_text(json.dumps(paper, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "sentences.txt").open("w", encoding="utf-8") as handle:
        for r in paper["sentences"]:
            display = " ".join(r["text"].split())
            print(r["sentence_id"], r["file"], r["page"], r["section"], r["paragraph"], r["role_hint"],
                  ",".join(r["cues"]), display, sep="\t", file=handle)
    with (out / "links.tsv").open("w", encoding="utf-8") as handle:
        for link in paper["links"]:
            print(link["from"], link["to"], " ".join(link["shared"]), sep="\t", file=handle)
    print(json.dumps({k: paper[k] for k in ("status", "coverage", "warnings")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
