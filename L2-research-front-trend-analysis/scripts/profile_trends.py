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
    included, untagged = [], []
    for row in rows:
        rid = row["id"]
        if type(rid) not in (str, int) or not str(rid).strip() or rid in seen:
            raise ValueError(f"Missing or repeated study id: {rid!r}")
        seen.add(rid)
        if not isinstance(row.get("include", True), bool):
            raise ValueError(f"{rid}: include must be boolean")
        if row.get("duplicate_of") not in (None, "") or not row.get("include", True):
            excluded.append(rid)
            continue
        included.append(rid)
        tags = row.get("topics", ())
        if not isinstance(tags, (list, tuple, set)) or not all(
                isinstance(t, str) and t.strip() for t in tags):
            raise ValueError(f"{rid}: supply a list of topic labels")
        tags = set(tags)
        if not tags:
            untagged.append(rid)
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
                prior = prev["topics"][t]["n"] if same else None
                diff = (100 * (len(ids) * base - prior * n) / (n * base)
                        if n and base else None)
                cells[t] = {"n": len(ids), "N": n, "ids": ids, "share_pct": share,
                            "delta_n": len(ids) - prior if same else None,
                            "growth_pct": 100 * (len(ids) - prior) / prior if prior else None,
                            "delta_pp": diff, "sparse": len(ids) <= 2}
            result.append({"start": a, "end": b, "ids": [rid for rid, _ in members],
                           "n": n, "small_sample": n <= 2,
                           "delta_n": n - base if base is not None else None,
                           "growth_pct": 100 * (n - base) / base if base else None,
                           "topics": cells})
        return result

    def outside(groups):
        return [rid for y, items in by_year.items() if not any(a <= y <= b for a, b in groups)
                for rid, _ in items]

    return {"included_count": len(included), "included_ids": included, "untagged_ids": untagged,
            "annual": table((y, y) for a, b in bounds for y in range(a, b + 1)),
            "windows": table(windows), "unknown_year": unknown, "excluded": excluded,
            "outside_annual": outside(bounds), "outside_windows": outside(windows)}


def direction(delta):
    if delta is None:
        return "undefined"
    return "up" if delta > 0 else "down" if delta < 0 else "flat"


def stability(base, trials):
    if base == "undefined" or not trials:
        return "indeterminate"
    if any(d not in (base, "undefined") for d in trials):
        return "unstable"
    return "indeterminate" if "undefined" in trials else "stable"


def compare_pair(left, right, shifted, topic=None):
    """Delete each contributing study exactly once, using sufficient counts."""
    def delta(a, b, removed=None, side=None):
        na, nb = a["n"] - (side == 0), b["n"] - (side == 1)
        if topic is None:
            return nb - na
        if not na or not nb:
            return None
        x = a["topics"][topic]["n"] - (side == 0 and removed in hits)
        y = b["topics"][topic]["n"] - (side == 1 and removed in hits)
        return 100 * (y * na - x * nb) / (na * nb)

    hits = set(left["topics"][topic]["ids"] + right["topics"][topic]["ids"]) if topic else set()
    base = direction(delta(left, right))
    groups = defaultdict(list)
    values = []
    for side, cell in enumerate((left, right)):
        for rid in cell["ids"]:
            value = delta(left, right, rid, side)
            groups[direction(value)].append(rid)
            if value is not None:
                values.append(value)
    deltas = [delta(*s["windows"]) if s["within_range"] else None for s in shifted]
    shifts = [direction(d) for d in deltas]
    return {"direction": base,
            "leave_one_out": {"status": stability(base, groups), "by_direction": groups,
                              "delta_range": [min(values), max(values)] if values else None},
            "shift_directions": shifts, "shift_deltas": deltas, "shift_status": stability(base, shifts)}


def move_boundary(left, right, years):
    """Hold the study horizon fixed. With unequal durations, compare annual rates."""
    trials = []
    for offset in (-1, 1):
        cut = left["end"] + offset
        if not left["start"] <= cut < right["end"]:
            continue
        windows = []
        for a, b in ((left["start"], cut), (cut + 1, right["end"])):
            cells = [years[y] for y in range(a, b + 1)]
            ids = [rid for cell in cells for rid in cell["ids"]]
            n = len(ids)
            topics = {}
            for label in left["topics"]:
                members = [rid for cell in cells for rid in cell["topics"][label]["ids"]]
                topics[label] = {"n": len(members), "N": n, "ids": members,
                                 "share_pct": 100 * len(members) / n if n else None,
                                 "sparse": len(members) <= 2}
            windows.append({"start": a, "end": b, "n": n, "ids": ids, "topics": topics,
                            "annual_rate": n / (b - a + 1), "small_sample": n <= 2})
        trials.append({"offset": offset, "windows": windows})

    def check(topic=None):
        def change(a, b):
            if topic is None:
                x, y = a["end"] - a["start"] + 1, b["end"] - b["start"] + 1
                return (b["n"] * x - a["n"] * y) / (x * y)
            if not a["n"] or not b["n"]:
                return None
            return 100 * (b["topics"][topic]["n"] * a["n"] -
                          a["topics"][topic]["n"] * b["n"]) / (a["n"] * b["n"])
        base = direction(change(left, right))
        deltas = [change(*trial["windows"]) for trial in trials]
        directions = [direction(d) for d in deltas]
        return {"direction": base, "deltas": deltas, "directions": directions,
                "status": stability(base, directions)}

    return {"trials": trials, "volume_rate": check(),
            "topics": {label: check(label) for label in left["topics"]}}


def robustness(rows, stats, windows, start, end):
    if len(windows) < 2:
        return []
    # Keep width and adjacency fixed. A shifted edge outside coverage is censored.
    shifted_tables = {}
    for offset in (-1, 1):
        shifted = [(a + offset, b + offset) for a, b in windows]
        if shifted[0][0] >= 1 and shifted[-1][1] <= 9999:
            shifted_tables[offset] = tabulate(rows, shifted, start=start, end=end)["windows"]
    years = {c["start"]: c for c in stats["annual"]}
    result = []
    for i, (left, right) in enumerate(zip(stats["windows"], stats["windows"][1:])):
        test = {"windows": windows[i:i+2], "comparable": right["delta_n"] is not None,
                "small_sample": left["small_sample"] or right["small_sample"]}
        result.append(test)
        if not test["comparable"]:
            test["reason"] = "Requires consecutive equal-width windows"
            continue
        shifts = []
        for offset in (-1, 1):
            pair = shifted_tables.get(offset, [])[i:i+2]
            covered = bool(pair) and start <= pair[0]["start"] and pair[1]["end"] <= end
            shifts.append({"offset": offset, "within_range": covered, "windows": pair if covered else []})
        test["shifted"] = shifts
        test["boundary_shift"] = move_boundary(left, right, years)
        test["small_change"] = 0 < abs(right["delta_n"]) <= 2
        test["volume"] = compare_pair(left, right, shifts)
        test["topics"] = {t: compare_pair(left, right, shifts, t) for t in left["topics"]}
    return result


def coded_dates(row):
    """Preserve an explicit primary date, including an explicit unknown."""
    dates = {}
    supplied = row.get("years", {})
    if not isinstance(supplied, dict):
        raise ValueError("years must be a mapping of publication basis to year")
    for basis in PRIORITY:
        value = supplied.get(basis, row.get(basis, row.get(basis + "_year")))
        if value not in (None, ""):
            if not re.fullmatch(r"[1-9]\d{3}", str(value)):
                raise ValueError(f"{row['id']}: use four digits for {basis}")
            dates[basis] = int(value)
    year = row.get("year", next(iter(dates.values()), None))
    if year in ("", None):
        year = None
    elif re.fullmatch(r"[1-9]\d{3}", str(year)):
        year = int(year)
        if row.get("year_basis") in PRIORITY:
            dates.setdefault(row["year_basis"], year)
    else:
        raise ValueError(f"{row['id']}: check year {year!r}")
    return dict(row, year=year, years=dates)


def compute_slices(records, windows=(), start=None, end=None, width=2, candidate=False):
    """Return auditable counts and sensitivity estimates; never edit the input rows."""
    if not isinstance(records, list) or not all(isinstance(r, dict) and "id" in r for r in records):
        raise ValueError("Expected a list of study objects with id")
    rows = [coded_dates(r) if r.get("include", True) and r.get("duplicate_of") in (None, "")
            else r for r in records]
    kept = [r for r in rows if r.get("include", True) and r.get("duplicate_of") in (None, "")]
    dates = [r["year"] for r in kept if r["year"] is not None]
    windows = list(windows)
    limits = dates + [y for pair in windows for y in pair]
    if start is None:
        start = min(limits, default=end)
    if end is None:
        end = max(limits, default=start)
    if width < 1 or (start is not None and not 1000 <= start <= end <= 9999):
        raise ValueError("Check coverage years and positive window width")
    if any(not start <= a <= b <= end for a, b in windows):
        raise ValueError("Windows must be inside the declared coverage")
    if not windows and start is not None:
        windows = [(y, min(y + width - 1, end)) for y in range(start, end + 1, width)]
    stats = tabulate(rows, windows, start=start, end=end)
    stats.update(mode="candidate" if candidate else "coded", coverage=[start, end], warnings=[])
    notes = stats["warnings"]
    if candidate:
        notes.append("Unscreened index. Confirm duplicates, dates and topic coding before use.")
    if stats["untagged_ids"]:
        notes.append("Untagged studies stay in N. Keywords are not adjudicated topics.")
    if stats["unknown_year"]:
        notes.append("Unknown publication years are outside all time cells.")
    if len(windows) < 2:
        notes.append("Fewer than two windows. Direction cannot be tested.")
    if any(c["small_sample"] or any(v["sparse"] for v in c["topics"].values())
           for group in ("annual", "windows") for c in stats[group]):
        notes.append("N or topic n <= 2: descriptive only. No field-wide turning point inferred.")
    stats["robustness"] = robustness(rows, stats, windows, start, end)
    if any(t.get("small_change") for t in stats["robustness"]):
        notes.append("Window volume changed by just 1-2 studies. Report as a local fluctuation.")
    if any(not s["within_range"] for t in stats["robustness"] for s in t.get("shifted", [])):
        notes.append("Shifts beyond coverage are undefined. Check fixed-horizon boundary_shift separately.")

    if candidate and not any("raw_topics" in r for r in kept) and any(r.get("keywords") for r in kept):
        raw = [dict(r, topics=r.get("keywords", [])) for r in kept]
        stats["before_merge"] = tabulate(raw, windows, start=start, end=end)
        notes.append("before_merge uses raw index keywords only. No topic assignment inferred.")
    elif any("raw_topics" in r for r in kept):
        raw = [dict(r, topics=r.get("raw_topics", [])) for r in kept]
        stats["before_merge"] = tabulate(raw, windows, start=start, end=end)
        if any("raw_topics" not in r for r in kept):
            notes.append("Missing raw_topics counted as untagged before merging.")

    # Keep identical windows across scenarios. A missing strict date is unknown,
    # never filled from an unrelated date or counted as a second study.
    def earliest(r):
        return min([*r["years"].values()] + ([r["year"]] if r["year"] else []), default=None)

    stats["date_scenarios"] = {}
    policies = {
        "first_public": earliest,
        "print_preferred": lambda r: r["years"].get("print", r["year"]),
        "preprint": lambda r: r["years"].get("preprint"),
        "online": lambda r: r["years"].get("online"),
        "print": lambda r: r["years"].get("print"),
        "formal_only": lambda r: r["years"].get("online", r["years"].get("print")),
    }
    for name, policy in policies.items():
        alternative = [dict(r, year=policy(r)) for r in kept]
        table = tabulate(alternative, windows, start=start, end=end)
        table["changed"] = [{"id": a["id"], "from": a["year"], "to": b["year"]}
                            for a, b in zip(kept, alternative) if a["year"] != b["year"]]
        if name == "print_preferred":
            table["fallback_ids"] = [r["id"] for r in kept if "print" not in r["years"]]
        stats["date_scenarios"][name] = table
    # A change in coverage is not a publication lag. Show the common cohort explicitly.
    def period(y):
        return next(([a, b] for a, b in windows if a <= y <= b), None)

    stats["paired_dates"] = []
    for r in kept:
        dates = r["years"]
        if "preprint" in dates and "print" in dates:
            a, b = dates["preprint"], dates["print"]
            stats["paired_dates"].append({"id": r["id"], "preprint": a, "print": b,
                                          "lag_years": b - a, "from_window": period(a),
                                          "to_window": period(b)})
            if b < a:
                notes.append(f"{r['id']}: preprint follows print. Review dates and version linkage.")
    return stats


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


def drift_hints(rows, sources, duplicates, warnings, embedded=(), inline=None):
    """Surface candidate renamings and collisions; never change labels or inclusion."""
    years = {r["id"]: r["year"] for r in rows}
    kept = [r for r in rows if r["duplicate_of"] in (None, "")]

    def stats(ids):
        ids = sorted(set(ids), key=str)
        counts = Counter(years[i] for i in ids if years[i] is not None)
        return {"ids": ids, "count": len(ids), "year_counts": {str(y): counts[y] for y in sorted(counts)},
                "year_span": [min(counts), max(counts)] if counts else [],
                "unknown_year": [i for i in ids if years[i] is None]}

    groups, forms = defaultdict(list), defaultdict(lambda: defaultdict(set))
    for d in duplicates:
        groups[d["duplicate_of"]].append(d["id"])
    clusters = [dict(stats([first] + copies), duplicate_of=first) for first, copies in groups.items()]
    stop = set("a an the and in from for of with on to at or as by is are was using based".split())
    title_term = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-‐‑–][A-Za-z0-9]+)*|[\u3400-\u9fff]{2,}")
    marker = re.compile(r"\b(?:is another name for|(?:is )?(?:also|formerly|previously) "
                        r"(?:(?:known|referred to) as|called)|(?:is )?synonymous with|"
                        r"renamed (?:to|as)|abbreviated as|aka)\b|"
                        r"又称为?|亦称|也称为?|又名|又叫|旧名|原称|旧称|改称|简称|缩写为|即(?!使|将|可|便)", re.I)
    acronym = re.compile(r"[(（]\s*([A-Z][A-Za-z0-9-]{1,11})\s*[)）]")
    boundaries = re.compile(r"[\n\r,.;:，。；：!?！？()（）|\"“”]+")
    pairs, meanings = {}, defaultdict(set)

    def add(term, rid):
        norm = key(term)
        if 2 <= len(norm) <= 96 and norm not in stop and not norm.isdigit():
            forms[norm][term].add(rid)

    def scan(text, row, path, loc):
        rid = row["id"]
        for kind, pattern in (("alias", marker), ("acronym", acronym)):
            for match in pattern.finditer(text):
                prefix = text[max(0, match.start() - 96):match.start()].rstrip(" \t,，(（")
                left = boundaries.split(prefix)[-1].strip()
                if kind == "acronym":
                    right = match[1]
                    if len(re.findall("[A-Z0-9]", right)) < 2:
                        continue
                    # Require matching initials, so dates and parenthesized controls are not aliases.
                    words = list(re.finditer(r"[a-zA-Z0-9]+|[\u3400-\u9fff]+", left))
                    short = key(right.removesuffix("s"))
                    if words and re.fullmatch(r"[\u3400-\u9fff]+", words[-1][0]):
                        left = words[-1][0]
                    else:
                        seq = next((seq[-len(short):] for seq in
                                    (words, [w for w in words if w[0].casefold() not in stop])
                                    if "".join(w[0][0] for w in seq[-len(short):]).lower() == short), None)
                        if not seq:
                            continue
                        left = left[seq[0].start():]
                else:
                    suffix = text[match.end():match.end() + 96].lstrip(" \t:：")
                    right = boundaries.split(suffix)[0].strip()
                if min(len(key(left)), len(key(right))) < 2 or key(left) == key(right):
                    continue
                add(left, rid)
                add(right, rid)
                label = "acronym" if match[0].casefold() in {"简称", "缩写为", "abbreviated as"} else kind
                meanings[key(right)].add(key(left))
                meanings[key(left)].add(key(right))
                pair = pairs.setdefault((label, key(left), key(right)),
                                        {"kind": label, "terms": [left, right], "examples": [], "ids": set()})
                pair["ids"].add(rid)
                if len(pair["examples"]) < 3:
                    context = text[max(0, match.start() - len(left) - 3):match.end() + len(right) + 2].strip()
                    pair["examples"].append({"id": rid, "source": path, "locator": loc, "text": context})

    def scan_fields(fields, row, path, loc):
        for name, value in fields.items():
            if isinstance(value, str):
                scan(value, row, path, f"{loc} {name}")

    by_source = defaultdict(dict)
    for r in kept:
        by_source[r["source"]][r["locator"]] = r
        if r.get("fulltext"):
            by_source[r["fulltext"]].setdefault("PDF", r)
        for term in r["keywords"] + title_term.findall(r["title"]):
            add(term, r["id"])
        if inline is not None:
            scan_fields(inline[r["id"]], r, r["source"], r["locator"])
        if r["source"] == "case.json" and not embedded:
            scan(r["title"], r, r["source"], r["locator"] + " title")
    for item in embedded:
        loc = item["locator"]
        if loc in by_source["case.json"]:
            scan_fields(load_json(item["text"]), by_source["case.json"][loc], "case.json", loc)
    for source in sources:
        path, pages = source["path"], source["pages"]
        records = by_source.get(path, {})
        if not records:
            continue
        suffix = Path(path).suffix.lower()
        if suffix in {".csv", ".tsv", ".json", ".jsonld", ".jsonl", ".ndjson", ".bib", ".bibtex"}:
            # Isolate each field and row; never attribute a whole catalog to its first study.
            try:
                for loc, fields in source_rows("\f".join(p["text"] for p in pages), suffix, []):
                    if loc in records:
                        scan_fields(fields, records[loc], path, loc)
            except (ValueError, csv.Error, RecursionError) as exc:
                warnings.append(f"{path}: incomplete alias scan ({exc})")
        elif "PDF" in records:
            for page in pages:
                scan(page["text"], records["PDF"], path, f"p.{page['page']}")
        else:
            lines = "\f".join(p["text"] for p in pages).split("\n")
            starts = [i for i, line in enumerate(lines)
                      if re.match(r"(?i)^[#*\t ]*(?:title|题名|标题)\s*[:：]", line)]
            if len(starts) < 2:
                starts = [0]
            for a, b in zip(starts, starts[1:] + [len(lines)]):
                loc = f"L{a+1}"
                if loc in records:
                    scan("\n".join(lines[a:b]), records[loc], path, f"{loc}-L{b}")

    # A Chinese title may be a single unsegmented token. Revisit only explicit
    # alias/keyword strings, without segmenting every possible fragment as a term.
    chinese = {norm for norm in meanings if re.fullmatch(r"[\u3400-\u9fff]{2,}", norm)}
    chinese.update(key(t) for r in kept for t in r["keywords"]
                   if re.fullmatch(r"[\u3400-\u9fff]{2,32}", t))
    lengths = sorted({len(term) for term in chinese})
    for r in kept:
        for run in re.findall(r"[\u3400-\u9fff]{2,}", r["title"]):
            for length in lengths:
                if length > len(run):
                    break
                for start in range(len(run) - length + 1):
                    term = run[start:start+length]
                    if term in chinese:
                        add(term, r["id"])
        words = list(title_term.finditer(r["title"]))
        for i, word in enumerate(words):
            for end in words[i+1:i+6]:
                phrase = r["title"][word.start():end.end()]
                if key(phrase) in forms:
                    add(phrase, r["id"])
    summaries = {norm: dict(stats(itertools.chain.from_iterable(group.values())), forms=sorted(group))
                 for norm, group in forms.items() if len(group) > 1 or norm in meanings
                 or len(next(iter(group.values()))) > 1}
    for norm, summary in summaries.items():
        if len(summary["forms"]) > 1:
            summary["by_form"] = {form: stats(forms[norm][form]) for form in summary["forms"]}
    ranked = sorted(summaries.values(), key=lambda t: (-t["count"], t["forms"]))
    aliases = []
    for (kind, left, right), pair in pairs.items():
        # A shared abbreviation must not transfer every occurrence to every possible expansion.
        pair["ambiguous"] = len(meanings[right]) > 1 or len(meanings[left]) > 1
        pair["by_term"] = {term: summaries[norm] for term, norm in zip(pair["terms"], (left, right))
                           if norm in summaries}
        for norm in (left, right):
            if len(meanings[norm]) == 1 and norm in summaries:
                pair["ids"].update(summaries[norm]["ids"])
        pair.update(stats(pair["ids"]))
        aliases.append(pair)
    aliases.sort(key=lambda p: (-p["count"], p["terms"]))
    return {"candidate_only": True, "year_span": stats(r["id"] for r in kept)["year_span"],
            "frequent_terms": [t for t in ranked if t["count"] > 1][:50],
            "variants": [t for t in ranked if len(t["forms"]) > 1][:50],
            "aliases": aliases, "duplicate_clusters": clusters}


def distribution(rows):
    return dict(sorted(Counter(str(r["year"]) for r in rows if r["year"] is not None).items()))


def inline_hints(records):
    """Inspect supplied words only, never invent a mapping between two tag sets."""
    rows, fields, warnings = [], {}, []
    if not isinstance(records, list):
        raise ValueError("Supply the index or a JSON array of coded records")
    for i, r in enumerate(records):
        if not isinstance(r, dict) or "id" not in r:
            raise ValueError("Each record needs an id")
        if not r.get("include", True) and r.get("duplicate_of") in (None, ""):
            continue
        row = record_for("--records", f"$/{i}", r)
        row.update(id=r["id"], year=coded_dates(r)["year"], duplicate_of=r.get("duplicate_of"))
        tags = r.get("raw_topics", r.get("topics", []))
        if isinstance(tags, list):
            row["keywords"].extend(t for t in tags if isinstance(t, str))
        rows.append(row)
        fields[r["id"]] = r
    tabulate(rows)
    duplicates = [r for r in rows if r["duplicate_of"] in fields]
    return drift_hints(rows, [], duplicates, warnings, inline=fields)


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
    return {"version": 2, "case_id": case.get("case_id"),
            "output_contract": case.get("output_contract"), "task_paths": tasks,
            "sources": sources, "case_records": embedded, "records": rows,
            "duplicates": duplicates, "review_pairs": review,
            "year_priority": PRIORITY, "raw_year_counts": distribution(rows),
            "year_counts": distribution(kept), "unknown_year": [r["id"] for r in kept if not r["year"]],
            "drift_hints": drift_hints(rows, sources, duplicates, warnings, embedded),
            "cooccurrence": candidate_pairs(rows, warnings), "warnings": warnings}


def brief_slices(stats):
    """Keep full principal cells and condense repeated sensitivity tables for reading."""
    def counts(table):
        result = {"annual_n": [c["n"] for c in table["annual"]],
                  "windows": [{"ids": c["ids"], "n": c["n"], "growth_pct": c["growth_pct"],
                               "topic_n": {t: v["n"] for t, v in c["topics"].items()},
                               "share_pct": {t: v["share_pct"] for t, v in c["topics"].items()},
                               "delta_pp": {t: v["delta_pp"] for t, v in c["topics"].items()}}
                              for c in table["windows"]],
                  "unknown_year": table["unknown_year"], "outside_annual": table["outside_annual"],
                  "outside_windows": table["outside_windows"]}
        if "fallback_ids" in table:
            result["fallback_ids"] = table["fallback_ids"]
        return result

    brief = dict(stats)
    brief["date_scenarios"] = {name: dict(counts(table), changed=table["changed"])
                               for name, table in stats["date_scenarios"].items()}
    if "before_merge" in stats:
        brief["before_merge"] = counts(stats["before_merge"])
    brief["robustness"] = []
    for test in stats["robustness"]:
        item = dict(test)
        if "shifted" in test:
            item["shifted"] = [{"offset": s["offset"], "within_range": s["within_range"],
                                "ids": [c["ids"] for c in s["windows"]]} for s in test["shifted"]]
            boundary = item["boundary_shift"] = dict(test["boundary_shift"])
            boundary["trials"] = [{"offset": s["offset"], "ids": [c["ids"] for c in s["windows"]]}
                                  for s in boundary["trials"]]
        brief["robustness"].append(item)
    return brief


def slice_command(argv, drift_only):
    parser = argparse.ArgumentParser(
        description="Read coded studies or an unscreened index. Print JSON to stdout only.")
    parser.add_argument("--records", "--input", default="/app/work/trend_corpus.json",
                        help="JSON list, file, or - for stdin; index defaults to candidate mode")
    parser.add_argument("--slice", "--windows", nargs="?", const="", default="", metavar="RANGES",
                        help="Inclusive ranges, e.g. 2019-2020,2021-2022")
    parser.add_argument("--start", type=int, help="First covered year")
    parser.add_argument("--end", type=int, help="Last covered year")
    parser.add_argument("--width", type=int, default=2, help="Default window width in years")
    parser.add_argument("--check-drift", action="store_true", help="Show index hints")
    parser.add_argument("--brief", action="store_true", help="Shorten repeated scenario tables")
    args = parser.parse_args(argv)
    try:
        source = args.records
        if source == "-":
            raw = sys.stdin.read()
        elif source.lstrip().startswith(("[", "{")):
            raw = source
        else:
            raw = Path(source).read_text(encoding="utf-8-sig")
        obj = load_json(raw)
        meta = obj if isinstance(obj, dict) else {}
        hints = meta.get("drift_hints")
        records = meta.get("records", obj)
        if args.check_drift and hints is None:
            hints = inline_hints(records)
        if drift_only:
            result = hints
        else:
            windows = []
            if args.slice:
                for pair in args.slice.split(","):
                    m = re.fullmatch(r"\s*(\d{4})\s*[-:–]\s*(\d{4})\s*", pair)
                    if not m:
                        raise ValueError("Use --slice 2019-2020,2021-2022")
                    windows.append((int(m[1]), int(m[2])))
            result = compute_slices(records, windows, args.start, args.end,
                                    args.width, candidate="sources" in meta)
            if args.brief:
                result = brief_slices(result)
            if args.check_drift:
                result["drift_hints"] = hints
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        parser.error(str(exc))


def main():
    argv = sys.argv[1:]
    subcommand = argv[:1] == ["compute-slices"]
    slice_mode = any(arg.split("=")[0] in ("--slice", "--windows") for arg in argv)
    if subcommand or slice_mode or ("--check-drift" in argv and
                                    not any(arg.split("=")[0] == "--out" for arg in argv)):
        return slice_command(argv[1:] if subcommand else argv, not (subcommand or slice_mode))
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "For screened records use compute-slices --help. "
        "To read existing hints use --check-drift --records /app/work/trend_corpus.json."))
    parser.add_argument("--check-drift", action="store_true", help="Also print drift hints")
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
    if args.check_drift:
        summary["drift_hints"] = corpus["drift_hints"]
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
