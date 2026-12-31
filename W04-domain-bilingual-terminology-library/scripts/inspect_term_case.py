"""Offline W04 inventory and shared provenance checks. No output generation."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timezone

from term_contract import collect_templates, skeleton


def warn(items, code, where, detail):
    items.append(dict(code=code, where=str(where), detail=str(detail)))


def as_dict(x):
    return x if isinstance(x, dict) else {}


def seq(x):
    return x if isinstance(x, list) else []


def records(data, *keys):
    if isinstance(data, dict):
        data = next((data[k] for k in keys if k in data), [])
    return [r for r in seq(data) if isinstance(r, dict)]


def first(row, *keys):
    return next((row[k] for k in keys if row.get(k) is not None), None)


def key(value):
    return str(value).strip() if value is not None else ""


def inside(path, root):
    return path == root or root in path.parents


def delivery_relative(cfg, warnings):
    """Map the logical POSIX mount without touching a directory on disk."""
    folder = first(as_dict(cfg.get("output_contract")), "output_directory", "output_dir")
    raw = key(folder or cfg.get("output_directory") or ".").replace("\\", "/")
    path = PurePosixPath(raw)
    if path.is_relative_to("/app/output"):
        path = path.relative_to("/app/output")
    if path.is_absolute() or ".." in path.parts or ":" in raw or "\x00" in raw:
        warn(warnings, "check_output_path", raw, "not a safe path under /app/output, verify contract")
        return PurePosixPath(".")
    return path


def delivery_dir(out, cfg, warnings):
    """Use the host's --out in place of the logical /app/output mount."""
    out = out.resolve()
    relative_path = delivery_relative(cfg, warnings)
    try:
        path = out.joinpath(*relative_path.parts).resolve()
        if inside(path, out):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    warn(warnings, "check_output_path", relative_path, "directory resolves outside --out")
    return out


def write_report(work, name, data, protected=()):
    work = work.resolve()
    if any(inside(work, p.resolve()) for p in protected):
        raise ValueError("work directory must be separate from input and delivery")
    work.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", errors="backslashreplace",
                                         dir=work, delete=False)
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(handle.name, work / name)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def decode_text(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    if b"\0" in raw:
        raise ValueError("binary, no verified text")
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


def pdf_text(raw):
    # Optional local reader, no temporary files, no network. Never quote a PDF byte stream.
    tool = shutil.which("pdftotext")
    if not tool:
        raise ValueError("no pdftotext, inspect all pages with a local reader")
    proc = subprocess.run([tool, "-enc", "UTF-8", "-layout", "-", "-"], input=raw,
                          capture_output=True, timeout=60, check=True)
    text = proc.stdout.decode("utf-8")
    if not text.strip():
        raise ValueError("no text layer, inspect pages locally")
    return text


def input_files(root, warnings, exclude):
    # Prune before descending. In a replay, delivery and input can share the example root.
    excluded = {p.resolve() for p in exclude} - {root}

    def failed(exc):
        warn(warnings, "access_failed", exc.filename, exc)

    for folder, dirs, names in os.walk(root, onerror=failed):
        here = Path(folder)
        keep = []
        for name in dirs + names:
            path = here / name
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                warn(warnings, "unread", path.relative_to(root), "symbolic link or junction")
                continue
            if any(inside(path, x) for x in excluded):
                continue
            if name in dirs:
                if name.casefold() not in ("outputs", "output", "raw-output", "__pycache__"):
                    keep.append(name)
            elif path != root / "result.json" and path.is_file():
                yield path
        dirs[:] = keep


def scan(root, warnings, exclude=()):
    files, docs = [], {}
    if not root.is_dir():
        warn(warnings, "missing", root, "input directory")
        return files, docs
    csv.field_size_limit(2**31 - 1)
    for path in sorted(input_files(root, warnings, exclude)):
        rel = path.relative_to(root).as_posix()
        item = {"path": rel}
        files.append(item)
        try:
            raw = path.read_bytes()
            ext = path.suffix.lower()
            item.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            if ext == ".pdf":
                content, encoding = pdf_text(raw), "pdftotext"
                pages = content.split("\f")
                if not pages[-1].strip():
                    pages.pop()
                item["pages"] = len(pages)
                blank = [i for i, page in enumerate(pages, 1) if not page.strip()]
                if blank:
                    warn(warnings, "unread", rel, f"check pages {blank}")
            else:
                content, encoding = decode_text(raw)
            item.update(state="indexed", encoding=encoding, content=content)
            if ext == ".json":
                docs[rel] = json.loads(content)
            elif ext in (".jsonl", ".ndjson"):
                docs[rel] = [json.loads(line) for line in content.splitlines() if line.strip()]
            elif ext in (".csv", ".tsv"):
                docs[rel] = list(csv.DictReader(io.StringIO(content, newline=""),
                                                delimiter="\t" if ext == ".tsv" else ","))
        except (OSError, ValueError, RecursionError, csv.Error, subprocess.SubprocessError) as exc:
            state = "access_failed" if isinstance(exc, OSError) else "unread"
            item["state"] = state
            warn(warnings, state, rel, exc)
    return files, docs


def relative(root, base, ref):
    """Resolve references only within the mounted input tree."""
    if not isinstance(ref, str) or not ref or "://" in ref:
        return None
    ref = ref.replace("\\", "/")
    if ref.startswith("//") or re.match(r"^[A-Za-z]:", ref):
        return None
    try:
        path = (root / ref[7:] if ref.startswith("/input/") else root / Path(base).parent / ref)
        return path.resolve().relative_to(root).as_posix()
    except (ValueError, OSError, RuntimeError):
        return None


def select_case(root, docs, case_path, warnings):
    wrapper = as_dict(docs.get(case_path))
    choices = {name: as_dict(doc) for name, doc in docs.items() if Path(name).name == "input.json"
               and "templates" not in Path(name).parts}
    cid = wrapper.get("case_id")
    embedded = as_dict(wrapper.get("input")) or as_dict(wrapper.get("case_input"))
    refs = [relative(root, case_path, obj.get(k)) for obj in (wrapper, embedded)
            for k in ("input", "input_path", "input_file", "input_json", "path")]
    matches = [p for p, obj in choices.items() if cid and obj.get("case_id") == cid]
    selected = next((p for p in refs if p in docs), None)
    if case_path in choices:
        selected = case_path
    if selected and cid and as_dict(docs[selected]).get("case_id") not in (None, cid):
        warn(warnings, "ambiguous_case", case_path, "input path and case_id disagree")
        selected = None
    if not selected and len(matches) == 1:
        selected = matches[0]
    if not selected and "input.json" in choices and not matches and (
            not cid or choices["input.json"].get("case_id") is None):
        selected = "input.json"
    if not selected and len(choices) == 1 and (not cid or not next(iter(choices.values())).get("case_id")):
        selected = next(iter(choices))
    if not selected and choices and not embedded.get("mode"):
        warn(warnings, "ambiguous_case", case_path, "select by input path or case_id, do not mix cases")
    if not selected and not wrapper:
        warn(warnings, "missing", case_path, "no selected case or readable input.json")
    base = selected or case_path
    cfg = {**wrapper, **embedded, **as_dict(docs.get(selected))}
    for field in ("output_contract", "output_directory"):
        if field in wrapper:
            cfg[field] = wrapper[field]
    return base, cfg, wrapper, {p: d.get("case_id") for p, d in choices.items()}


INPUT_KEYS = ("source_index", "existing_library", "evidence_file", "existing_evidence",
              "change_requests", "brief", "instructions", "output_requirements", "provenance",
              "templates", "source_cards")


def resolve_inputs(root, base, cfg, docs, files, warnings):
    refs, values = {}, {}
    names = {f["path"] for f in files}
    for field in INPUT_KEYS:
        ref = cfg.get(field)
        if isinstance(ref, (dict, list)):
            values[field] = ref
        elif isinstance(ref, str) and ref:
            p = relative(root, base, ref)
            refs[field] = p
            if p in names:
                values[field] = docs.get(p)
            elif not p or not any(n.startswith(p + "/") for n in names):
                warn(warnings, "missing", field, ref)
    templates = cfg.get("templates")
    explicit = templates.items() if isinstance(templates, dict) else ((p, p) for p in seq(templates))
    for name, ref in explicit:
        if isinstance(ref, str):
            p = relative(root, base, ref)
            if p in names:
                refs.setdefault("template_paths", {})[p] = name
            else:
                warn(warnings, "missing", "templates", ref)
    for field, name in (("source_index", "sources.json"), ("existing_library", "existing-library.json"),
                        ("evidence_file", "existing-evidence.json"), ("change_requests", "change-requests.json"),
                        ("brief", "brief.json"), ("provenance", "provenance.json")):
        if field in refs or field in values or (field in cfg and cfg[field] is None):
            continue
        matches = [n for n in names if Path(n).name.replace("_", "-") == name
                   and n not in refs.get("template_paths", {})
                   and not re.search(r"(^|/)(templates?|source-cards?|raw)(/|$)", n, re.I)]
        local = [n for n in matches if inside(Path(n), Path(base).parent)]
        matches = local or matches
        if len(matches) == 1:
            refs[field] = matches[0]
            values[field] = docs.get(matches[0])
        elif len(matches) > 1:
            warn(warnings, "ambiguous_material", field, sorted(matches))
    for field, dirname in (("templates", "templates"), ("source_cards", "source-cards")):
        dirs = {parent.as_posix() for n in names for parent in Path(n).parents
                if parent.name.replace("_", "-") == dirname}
        local_dirs = {d for d in dirs if inside(Path(d), Path(base).parent)}
        if field not in refs and field not in values and len(local_dirs or dirs) == 1:
            refs[field] = next(iter(local_dirs or dirs))
    return refs, values


def note_only(row):
    """Identify material explicitly labelled as an old/secondary note."""
    kind = " ".join(norm(row.get(k)) for k in (
        "kind", "type", "source_type", "material_type", "source_kind", "nature", "read_scope", "来源类型",
        "来源性质", "材料性质"))
    labels = " ".join([kind, norm(row.get("title")), norm(row.get("source_id"))])
    return bool(re.search(r"旧笔记|二手笔记|个人笔记|无学术来源|旧记录|(?:old|personal|legacy)[\s_-]*notes?", labels)
                or re.search(r"(?:^|[\s_-])(?:笔记|notes?)(?:$|[\s_-])", kind)
                or re.fullmatch(r"notes?[-_\d]*", norm(row.get("source_id"))))


def originals(root, base, cfg, refs, values, files, docs):
    """Index original quote fields and raw sources only. Never search an old table."""
    index = values.get("source_index", cfg.get("sources"))
    sources = [index] if as_dict(index).get("source_id") else records(index, "sources", "items", "records")
    by_id, excerpts, raw, bound = {}, {}, {}, {}
    excluded = {refs.get(k) for k in INPUT_KEYS if k not in ("source_cards", "source_index")}
    excluded.update(refs.get("template_paths", {}))
    source_path = refs.get("source_index") or base

    def add_source(row, primary=False, card=False):
        sid = key(row.get("source_id"))
        if not sid or "evidence_id" in row or "term_id" in row:
            return
        # A reading card can supply an absent field but cannot replace index metadata.
        data = by_id.setdefault(sid, {})
        for k, value in row.items():
            if data.get(k) in (None, ""):
                data[k] = value
        if note_only(data) or note_only(row):
            return
        for ex in records(row.get("excerpts"), "excerpts") + ([row] if "quote" in row else []):
            pair = (sid, key(ex.get("excerpt_id")))
            if not primary and pair in excerpts:
                continue
            if isinstance(ex.get("quote"), str) and ex["quote"].strip():
                excerpts.setdefault(pair, []).append(ex)
        text_fields = ("original_text", "verbatim") if card else ("text", "full_text", "original_text", "verbatim")
        for field in text_fields:
            if isinstance(row.get(field), str):
                raw.setdefault(sid, []).append(row[field])
        for field in ("path", "file", "local_path", "file_path", "card_path", "source_card", "pdf_path"):
            for anchor in (source_path, base):
                p = relative(root, anchor, row.get(field))
                if p:
                    bound[p] = sid

    for row in sources:
        add_source(row, primary=True)
    for item in files:
        p = item["path"]
        path = Path(p)
        if p in excluded or p == source_path or item.get("state") != "indexed":
            continue
        if (re.search(r"(^|/)(templates?|outputs?|raw|raw-output|notes?|old|existing)(/|$)", p, re.I)
                or re.match(r"(existing|old|library|evidence|terms|pending|changes?|requests?|task|input|case|"
                            r"result|brief|summary|provenance|readme|instructions?|editor|editorial|notes?|"
                            r"scoring|task-instruction|output-requirements|run-log)([-_.]|$)", path.name, re.I)):
            continue
        if refs.get("templates") and inside(path, Path(refs["templates"])):
            continue
        card = ("card" in p.lower() or "来源卡" in p or
                (refs.get("source_cards") and inside(path, Path(refs["source_cards"]))))
        sid = bound.get(p) or next((s for s in by_id if path.stem == s), "")
        if p in docs:
            doc = docs[p]
            rows = ([doc] if isinstance(doc, dict) and ("source_id" in doc or sid)
                    else records(doc, "sources", "excerpts"))
            for row in rows:
                if card or sid or any(k in row for k in ("quote", "excerpts", "full_text", "original_text")):
                    add_source({"source_id": sid, **row}, card=card)
            continue
        content = item["content"]
        if card:
            # Extract explicit short quotes only. Notes and context summaries are editorial.
            meta = {k.lower(): v.strip(" *\x60\"'") for k, v in re.findall(
                r"(?im)^[ \t#*\x60-]*(source_id|work_id|doi|title|kind|source_type|来源类型|来源性质|材料性质)"
                r"[ *\x60]*[:：][ *\x60]*(.+)$", content)}
            if re.search(r"(?im)^#+[ \t]*(?:旧笔记|二手笔记|个人笔记|old notes?)", content):
                meta["kind"] = "note"
            sid = meta.get("source_id") or sid
            if not sid:
                candidates = [s for s in by_id if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", path.stem)]
                sid = candidates[0] if len(candidates) == 1 else ""
            if sid:
                add_source({**meta, "source_id": sid})
            if note_only(meta) or note_only(by_id.get(sid, {})):
                continue
            marked = re.findall(
                r"(?im)^[ \t]*(?:>[ \t]*|[-*# \t\x60]*(?:原文(?:短引文|摘录|短引|引文)?|短引文|引文|quote|"
                r"excerpt)[ *\x60]*[:：][ *\x60]*)(.+)$", content)
            raw.setdefault(sid, []).extend(
                q for q in marked if not re.match(r"(?:编者|摘要说明|情境摘要|转述|editor|note)", q, re.I))
        elif path.suffix.lower() in (".md", ".txt", ".pdf", ".tex", ".rst") and (
                sid or not sources or any(d in ("originals", "papers") for d in path.parts)):
            raw.setdefault(sid, []).append(content)
    return by_id, excerpts, raw


def check_quote(corpus, row, at, warnings):
    sources, excerpts, raw = corpus
    sid, xid, quote = key(row.get("source_id")), key(row.get("excerpt_id")), row.get("quote")
    if note_only(sources.get(sid, {})):
        warn(warnings, "note_only_source", at, f"{sid}/{xid}: secondary note cannot attest the original")
        return False
    original = excerpts.get((sid, xid), [])
    texts = [e["quote"] for e in original]
    if not original:
        texts = [e["quote"] for (s, _), group in excerpts.items() if s == sid for e in group]
        if texts:
            warn(warnings, "original_excerpt_id", at, f"verify new excerpt ID {sid}/{xid}")
        texts.extend(raw.get(sid, []))
    if not texts and (not sources or sid in sources) and raw.get(""):
        texts = raw.get("", [])
        warn(warnings, "unbound_source", at, f"confirm which original belongs to {sid}")
    if not isinstance(quote, str) or not quote.strip() or not any(quote in t for t in texts):
        warn(warnings, "quote_not_verbatim", at, f"{sid}/{xid}: no continuous match in original source")
        return False
    if original and not any(quote in e["quote"] and e.get("locator") == row.get("locator") for e in original):
        warn(warnings, "locator_mismatch", at, f"check original {sid}/{xid}")
    return True


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", key(text)).casefold().split())


def doi_key(row):
    value = norm(row.get("doi") or row.get("DOI"))
    link = norm(first(row, "url", "link", "source_url"))
    if not value and re.match(r"^https?://(?:dx\.)?doi\.org/", link):
        value = link.split("?", 1)[0].split("#", 1)[0]
    return re.sub(r"^(?:doi\s*:\s*|https?://(?:dx\.)?doi\.org/)", "", value).rstrip("/")


def title_key(row):
    title = norm(first(row, "title", "document_title", "title_zh", "title_en"))
    return "" if title in ("未知", "未提供", "unknown", "untitled", "n/a", "-") else title


def group_works(rows):
    """Coalesce repeated entries transitively by work ID, DOI, then title.

    Title-only matches are review candidates. Do not let a title join two distinct DOIs.
    """
    data = [row for row in rows if key(row.get("source_id")) and not note_only(row)]
    parent = list(range(len(data)))
    dois = [{doi_key(r)} - {""} for r in data]

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for field in ("source_id", "work_id", "doi", "title"):
        seen = {}
        for i, row in enumerate(data):
            if field == "doi":
                match_key = doi_key(row)
            elif field == "title":
                match_key = title_key(row)
            else:
                match_key = key(row.get(field))
            if not match_key:
                continue
            a, b = root(seen.setdefault(match_key, i)), root(i)
            if a == b or (field == "title" and dois[a] and dois[b] and dois[a].isdisjoint(dois[b])):
                continue
            parent[b] = a
            dois[a].update(dois[b])

    groups, works = {}, {}
    for i, row in enumerate(data):
        groups.setdefault(root(i), []).append(row)
    for group in groups.values():
        ids = list(dict.fromkeys(key(r["source_id"]) for r in group))
        names = [key(r.get("work_id")) for r in group] + [doi_key(r) for r in group]
        canonical = next((k for k in names if k), title_key(group[0]) or ids[0])
        while canonical in works:
            canonical += "#" + ids[0]
        works[canonical] = ids
    return works


def work_sheet(works, sources, warnings):
    sheet = []
    for work, ids in works.items():
        rows = [sources[sid] for sid in ids]
        assigned = sorted({key(r.get("work_id")) for r in rows} - {""})
        dois = sorted({doi_key(r) for r in rows} - {""})
        titles = sorted({key(first(r, "title", "document_title", "title_zh", "title_en")) for r in rows} - {""})
        if len(assigned) > 1 or len(dois) > 1:
            warn(warnings, "review_work_identity", work, f"review sources {ids}, IDs {assigned}, DOI {dois}")
        sheet.append(dict(work_id=work, source_ids=ids, original_work_ids=assigned, dois=dois,
                          titles=titles, read_scopes=[r.get("read_scope") for r in rows],
                          full_text_status={key(r["source_id"]): r["full_text_status"]
                                            for r in rows if r.get("full_text_status")},
                          check_identity=(len(ids) > 1 or not assigned)))
    return sheet


def check_names(terms, warnings):
    seen = {}
    for t in terms:
        tid = key(t.get("term_id"))
        for lang, other in (("zh", "en"), ("en", "zh")):
            name = norm(t.get(lang))
            if not name:
                continue
            tag = (lang, name)
            if tag in seen:
                prev = seen[tag]
                code = "duplicate_term" if norm(t.get(other)) == norm(prev.get(other)) else "term_conflict"
                warn(warnings, code, tid, f"{prev.get('term_id')} shares {lang}={name}, review senses")
            seen[tag] = t
        en = norm(t.get("en"))
        if en:
            tag = ("plural?", en.removesuffix("s"))
            if tag in seen and norm(seen[tag].get("en")) != en:
                warn(warnings, "duplicate_term", tid, f"review possible variant of {seen[tag].get('term_id')}")
            seen[tag] = t


SUPPORT = {"term_usage", "definition", "bilingual_mapping"}


def check_terms(terms, evidence, corpus, warnings, legacy=False):
    sources, excerpts, _ = corpus
    check_names(terms, warnings)
    usable = {}
    for ev in evidence:
        eid = key(ev.get("evidence_id"))
        sid, xid = key(ev.get("source_id")), key(ev.get("excerpt_id"))
        if not isinstance(ev.get("support_type"), str) or ev["support_type"] not in SUPPORT:
            warn(warnings, "invalid_support_type", eid, ev.get("support_type"))
        if legacy:
            if sid not in sources:
                warn(warnings, "dangling_source", eid, sid)
            elif (sid, xid) not in excerpts:
                warn(warnings, "dangling_excerpt", eid, f"{sid}/{xid}")
        if legacy and eid in usable:
            warn(warnings, "duplicate_or_empty_id", "existing evidence", eid)
        usable[eid] = (ev, check_quote(corpus, ev, eid, warnings))
    for t in terms:
        tid = key(t.get("term_id"))
        links = seq(t.get("evidence_ids"))
        review = legacy or t.get("status") == "collected"
        if review and not links:
            warn(warnings, "missing_evidence", tid, "no evidence_ids")
        quotes = []
        for ref in links:
            eid = key(ref)
            if eid not in usable:
                warn(warnings, "dangling_evidence", tid, eid)
                continue
            ev, hit = usable[eid]
            if key(ev.get("term_id")) != tid:
                warn(warnings, "wrong_term", tid, eid)
            elif hit:
                quotes.append(norm(ev["quote"]))
        if review:
            zh, en = norm(t.get("zh")), norm(t.get("en"))
            pattern = r"(?<![a-z0-9])" + re.escape(en) + r"(?![a-z0-9])"
            missing = []
            if not zh or not any(zh in q for q in quotes):
                missing.append("zh")
            if not en or not any(re.search(pattern, q) for q in quotes):
                missing.append("en")
            if missing:
                warn(warnings, "missing_bilingual", tid, f"verify forms, aliases and mapping: {missing}")
            else:
                # Both spellings may occur in separate pairs in the very same sentence.
                paired = {v.strip() for q in quotes for v in re.findall(
                    re.escape(zh) + r"\s*\(\s*([a-z][a-z0-9 -]+)\)", q)}
                names = {en, *(norm(a) for a in seq(t.get("aliases")))}
                if paired and paired.isdisjoint(names):
                    warn(warnings, "mapping_risk", tid, f"compare {en} with bracketed forms {sorted(paired)}")
            if legacy and any(re.search(r"[<>≤≥]", q) for q in quotes):
                warn(warnings, "review_numeric_boundary", tid, "check units, geometry and interval endpoints")


def old_diagnostics(terms, evidence, corpus, warnings):
    """Triage only. No spelling rule, old note or lexical hit can settle equivalence."""
    findings, forms, sheet, seen = [], {}, [], set()
    check_terms(terms, evidence, corpus, findings, legacy=True)
    warnings.extend(findings)
    by_eid = {key(e.get("evidence_id")): e for e in evidence}
    flags = {}
    for problem in findings:
        flags.setdefault(problem["where"], set()).add(problem["code"])

    def spellings(row):
        names = [row.get("zh"), row.get("en"), *seq(row.get("aliases"))]
        for name in names:
            s = re.sub(r"[\s‐‑–-]", "", norm(name))
            if len(s) > 3 and s.endswith("s") and not s.endswith("ss"):
                s = s[:-1]
            if s:
                yield s

    for t in terms:
        for s in spellings(t):
            forms.setdefault(s, set()).add(key(t.get("term_id")))
    for pos, t in enumerate(terms):
        tid = key(t.get("term_id"))
        links = [key(i) for i in seq(t.get("evidence_ids"))]
        codes = set(flags.get(tid, ()))
        for eid in links:
            codes.update(flags.get(eid, ()))
        peers = set().union(*(forms[s] for s in spellings(t))) - {tid}
        risks = {}
        if not tid or tid in seen:
            risks["duplicate_or_empty_id"] = f"old row {pos}"
        seen.add(tid)
        if peers:
            risks["possible_variant"] = f"compare with {sorted(peers)} before merging"
        for field, code in (("usage_boundary", "missing_boundary"), ("definition", "missing_definition")):
            if norm(t.get(field)) in ("", "-", "?", "未知", "无", "待核对", "待补证", "待补", "未提供"):
                risks[code] = field
        sources = {key(by_eid[e].get("source_id")) for e in links if e in by_eid
                   and key(by_eid[e].get("term_id")) == tid}
        primary = [sid for sid in sources if sid in corpus[0] and not note_only(corpus[0][sid])]
        if not primary:
            risks["missing_academic_source"] = "no linked non-note source, check originals"
        if "mapping_risk" not in codes and codes.intersection(
                ("missing_bilingual", "term_conflict", "wrong_term", "quote_not_verbatim")):
            risks["mapping_risk"] = "check both expressions, object, dimension and scope"
        for code, detail in risks.items():
            warn(warnings, code, tid, detail)
        sheet.append(dict(term_id=tid, zh=t.get("zh"), en=t.get("en"), evidence_ids=links,
                          source_ids=sorted(sources), related_ids=sorted(peers),
                          flags=sorted(codes.union(risks))))
    return sheet


def inventory(root, case_path="case.json", exclude=()):
    started = datetime.now(timezone.utc).isoformat()
    warnings = []
    root = root.resolve()
    read_issues = []
    files, docs = scan(root, read_issues, exclude)
    base, cfg, wrapper, choices = select_case(root, docs, case_path, warnings)
    # Do not use a neighbouring case's evidence even if a whole dataset is mounted.
    all_inputs = [f["path"] for f in files if Path(f["path"]).name == "input.json"
                  and "templates" not in Path(f["path"]).parts]
    others = [Path(p).parent for p in all_inputs if p != base and Path(p).parent != Path(".")
              and not inside(Path(base), Path(p).parent)]
    branch = next((p for p in Path(base).parents if p.parent.name.casefold() == "cases"), None)
    destination = delivery_relative(cfg, warnings)
    delivery = (PurePosixPath("/app/output") / destination).as_posix()
    if destination.parts and (root / "result.json").is_file():
        others.append(Path(*destination.parts))

    def selected(path):
        if (branch and inside(Path(path), branch.parent) and not inside(Path(path), branch)
                and not inside(Path(path), branch.parent / "common")):
            return False
        return not any(inside(Path(path), d) for d in others)

    active = []
    for item in files:
        item["active"] = selected(item["path"])
        if item["active"]:
            active.append(item)
        else:
            item.pop("content", None)
            item["state"] = "other_case"
    warnings.extend(issue for issue in read_issues if selected(issue["where"]))
    scoped = {f["path"]: docs[f["path"]] for f in active if f["path"] in docs}
    refs, values = resolve_inputs(root, base, cfg, scoped, active, warnings)
    templates = collect_templates(active, scoped, refs, cfg, base)
    corpus = originals(root, base, cfg, refs, values, active, scoped)
    old = values.get("existing_library")
    terms = records(old, "terms", "entries") + records(as_dict(old), "pending", "pending_terms")
    evidence = records(values.get("evidence_file") or values.get("existing_evidence"), "evidence", "items")
    mode = cfg.get("mode")
    if mode in ("update", "maintain", "audit") and not terms:
        warn(warnings, "missing_library", base, "no old entries available for review")
    if not corpus[1] and not any(corpus[2].values()):
        warn(warnings, "missing_originals", base, "no attributable original extracts indexed")
    diagnostics = old_diagnostics(terms, evidence, corpus, warnings)
    works = group_works(corpus[0].values())
    requests = records(values.get("change_requests"), "requests", "change_requests", "changes")
    if mode in ("maintain", "update") and not requests:
        warn(warnings, "missing_requests", base, "no readable change requests")
    index = dict(started_at=started, case_id=wrapper.get("case_id") or cfg.get("case_id"),
                 input_path=base, available_cases=choices, mode=mode, config=cfg, references=refs,
                 delivery_directory=delivery, result_path="/app/output/result.json", templates=templates,
                 old_version=as_dict(old).get("library_version"), old_term_ids=[t.get("term_id") for t in terms],
                 old_diagnostics=diagnostics, work_sources=works, work_sheet=work_sheet(works, corpus[0], warnings),
                 requests=requests, request_ids=[r.get("request_id", r.get("id")) for r in requests],
                 files=files, warnings=warnings)
    return index, corpus, terms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default=Path("/input"), type=Path, help="Mounted input tree or case file")
    parser.add_argument("--out", type=Path, help="Work directory for term_case_index.json only")
    parser.add_argument("--emit-skeleton", action="store_true", help="Write schema_skeleton.json under --work")
    parser.add_argument("--work", type=Path, help="Separate scratch directory, never a delivery directory")
    args = parser.parse_args()
    root = args.input.resolve()
    case_path = "case.json"
    if root.is_file():
        root, case_path = root.parent, root.name
    work = args.work or args.out
    if not work:
        parser.error("supply --out for inventory or --work for a skeleton")
    delivery = Path("/app/output").resolve()
    protected = (root, delivery)
    if inside(root, delivery) or any(inside(path.resolve(), p) for path in (args.out or work, work)
                                     for p in protected):
        parser.error("use separate input, work and /app/output directories")
    index, _, _ = inventory(root, case_path, (work, delivery))
    if args.out or not args.emit_skeleton:
        write_report(args.out or work, "term_case_index.json", index, protected)
    if args.emit_skeleton:
        write_report(work, "schema_skeleton.json", skeleton(index, SUPPORT), protected)
    print(f"{index['case_id']} {index['mode']} | {len(index['work_sources'])} works | "
          f"{len(index['old_diagnostics'])} old rows | {len(index['requests'])} requests | "
          f"{len(index['warnings'])} flags | {index['delivery_directory']}")


if __name__ == "__main__":
    main()
