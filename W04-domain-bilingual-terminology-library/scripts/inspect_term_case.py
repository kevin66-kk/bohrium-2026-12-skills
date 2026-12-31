"""Offline W04 inventory and shared provenance checks. No output generation."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
from datetime import datetime, timezone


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


def scan(root, warnings, exclude=()):
    files, docs = [], {}
    if not root.is_dir():
        warn(warnings, "missing", root, "input directory")
        return files, docs
    csv.field_size_limit(2**31 - 1)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            warn(warnings, "unread", rel, "symbolic link")
            continue
        if not path.is_file() or any(inside(path.resolve(), x) for x in exclude):
            continue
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
    try:
        path = (root / ref[7:] if ref.startswith("/input/") else root / Path(base).parent / ref)
        return path.resolve().relative_to(root).as_posix()
    except (ValueError, OSError, RuntimeError):
        return None


def select_case(root, docs, case_path, warnings):
    wrapper = as_dict(docs.get(case_path))
    choices = {name: as_dict(doc) for name, doc in docs.items() if Path(name).name == "input.json"}
    cid = wrapper.get("case_id")
    embedded = as_dict(wrapper.get("input")) or as_dict(wrapper.get("case_input"))
    refs = [relative(root, case_path, obj.get(k)) for obj in (wrapper, embedded)
            for k in ("input", "input_path", "input_file", "input_json", "path")]
    matches = [p for p, obj in choices.items() if cid and obj.get("case_id") == cid]
    selected = next((p for p in refs if p in docs), None)
    if not selected and len(matches) == 1:
        selected = matches[0]
    if not selected and "input.json" in choices and not matches:
        selected = "input.json"
    if not selected and len(choices) == 1:
        selected = next(iter(choices))
    if not selected and len(choices) > 1 and not embedded.get("mode"):
        warn(warnings, "ambiguous_case", case_path, "select by input path or case_id, do not mix cases")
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
    for field, name in (("source_index", "sources.json"), ("existing_library", "existing-library.json"),
                        ("evidence_file", "existing-evidence.json"), ("change_requests", "change-requests.json"),
                        ("brief", "brief.json"), ("provenance", "provenance.json")):
        if field in refs or field in values or (field in cfg and cfg[field] is None):
            continue
        matches = [n for n in docs if Path(n).name.replace("_", "-") == name and "templates" not in Path(n).parts]
        if len(matches) == 1:
            refs[field] = matches[0]
            values[field] = docs[matches[0]]
    return refs, values


def originals(root, base, cfg, refs, values, files, docs):
    """Index original quote fields and raw sources only. Never search an old table."""
    sources = records(values.get("source_index", cfg.get("sources")), "sources", "items")
    by_id, excerpts, raw, bound = {}, {}, {}, {}
    excluded = {refs.get(k) for k in INPUT_KEYS if k not in ("source_cards", "source_index")}
    source_path = refs.get("source_index") or base

    def add_source(row, primary=False):
        sid = key(row.get("source_id"))
        if not sid or "evidence_id" in row or "term_id" in row:
            return
        by_id.setdefault(sid, row)
        for ex in records(row.get("excerpts"), "excerpts") + ([row] if "quote" in row else []):
            pair = (sid, key(ex.get("excerpt_id")))
            if not primary and pair in excerpts:
                continue
            if isinstance(ex.get("quote"), str) and ex["quote"].strip():
                excerpts.setdefault(pair, []).append(ex)
        for field in ("text", "full_text", "original_text", "verbatim"):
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
        if (re.search(r"(^|/)(templates?|outputs?|raw-output|notes?|old|existing)(/|$)", p, re.I)
                or re.match(r"(existing|old|library|evidence|terms|pending|changes?|requests?|task|input|case|"
                            r"brief|summary|provenance|readme|instructions?|editor|editorial|notes?|"
                            r"scoring|task-instruction|output-requirements|run-log)([-_.]|$)", path.name, re.I)):
            continue
        sid = bound.get(p) or next((s for s in by_id if path.stem == s), "")
        if p in docs:
            doc = docs[p]
            rows = [doc] if isinstance(doc, dict) and ("source_id" in doc or sid) else records(doc, "sources", "excerpts")
            for row in rows:
                add_source({"source_id": sid, **row})
            continue
        content = item["content"]
        if "card" in p.lower() or "来源卡" in p:
            # A reading card may include editorial notes. Trust only marked quotations.
            if sid and any(s == sid for s, _ in excerpts):
                continue
            marked = re.findall(r"(?im)^\s*(?:>\s*|(?:原文|引文|quote|excerpt)\s*[:：]\s*)(.+)$", content)
            raw.setdefault(sid, []).extend(marked)
        elif path.suffix.lower() in (".md", ".txt", ".pdf", ".tex", ".rst"):
            raw.setdefault(sid, []).append(content)
    return by_id, excerpts, raw


def check_quote(corpus, row, at, warnings):
    sources, excerpts, raw = corpus
    sid, xid, quote = key(row.get("source_id")), key(row.get("excerpt_id")), row.get("quote")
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
        if key(ev.get("support_type")) not in SUPPORT:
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


def inventory(root, case_path="case.json", exclude=()):
    started = datetime.now(timezone.utc).isoformat()
    warnings = []
    files, docs = scan(root, warnings, exclude)
    base, cfg, wrapper, choices = select_case(root, docs, case_path, warnings)
    # Do not use a neighbouring case's evidence even if a whole dataset is mounted.
    others = [Path(p).parent for p in choices if p != base and Path(p).parent != Path(".")
              and not inside(Path(base), Path(p).parent)]
    active = [f for f in files if not any(inside(Path(f["path"]), d) for d in others)]
    scoped = {f["path"]: docs[f["path"]] for f in active if f["path"] in docs}
    refs, values = resolve_inputs(root, base, cfg, scoped, active, warnings)
    corpus = originals(root, base, cfg, refs, values, active, scoped)
    old = values.get("existing_library")
    terms = records(old, "terms", "entries") + records(as_dict(old), "pending", "pending_terms")
    evidence = records(values.get("evidence_file") or values.get("existing_evidence"), "evidence", "items")
    mode = cfg.get("mode")
    if mode in ("update", "maintain", "audit") and not terms:
        warn(warnings, "missing_library", base, "no old entries available for review")
    if not corpus[1] and not any(corpus[2].values()):
        warn(warnings, "missing_originals", base, "no attributable original extracts indexed")
    check_terms(terms, evidence, corpus, warnings, legacy=True)
    works = {}
    for sid, source in corpus[0].items():
        work = key(source.get("work_id") or source.get("doi"))
        if work:
            works.setdefault(work, []).append(sid)
    requests = records(values.get("change_requests"), "requests", "change_requests", "changes")
    index = dict(started_at=started, case_id=wrapper.get("case_id") or cfg.get("case_id"),
                 input_path=base, available_cases=choices, mode=mode, config=cfg, references=refs,
                 old_version=as_dict(old).get("library_version"), old_term_ids=[t.get("term_id") for t in terms],
                 work_sources=works, request_ids=[r.get("request_id", r.get("id")) for r in requests],
                 files=files, warnings=warnings)
    return index, corpus, terms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root, work = args.input.resolve(), args.out.resolve()
    delivery = Path("/app/output").resolve()
    index, _, _ = inventory(root, exclude=(work, delivery))
    write_report(work, "term_case_index.json", index, (root, delivery))
    print(f"indexed {len(index['files'])} files, {len(index['warnings'])} review flags")


if __name__ == "__main__":
    main()
