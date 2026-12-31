"""Index one offline case. Only the work report is writable."""
import getopt
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
import unicodedata


def paths(*names):
    usage = "usage: " + Path(sys.argv[0]).name + "".join(" --" + n + " PATH" for n in names)
    try:
        opts, rest = getopt.getopt(sys.argv[1:], "h", ["help", *(n + "=" for n in names)])
    except getopt.GetoptError:
        raise SystemExit(usage)
    values = dict(opts)
    if "-h" in values or "--help" in values:
        print(usage)
        raise SystemExit
    if rest or any(not values.get("--" + n) for n in names):
        raise SystemExit(usage)
    return [Path(values["--" + n]).resolve() for n in names]


def warn(items, code, where, detail=""):
    items.append(dict(code=code, where=str(where), detail=str(detail)))


def obj(x):
    return x if isinstance(x, dict) else {}


def seq(x):
    return x if isinstance(x, list) else []


def first(row, keys):
    return next((row[k] for k in keys.split() if row.get(k) is not None), None)


def rows(data, keys=""):
    values = first(data, keys) if isinstance(data, dict) else data
    return [v for v in seq(values) if isinstance(v, dict)]


def key(x):
    return str(x).strip() if x is not None else ""


def norm(x):
    return " ".join(unicodedata.normalize("NFKC", key(x)).casefold().split())


def report(work, name, data, *protected):
    for path in (*protected, Path("/app/output").resolve()):
        if path == work or path in work.parents:
            raise ValueError("use a separate work directory")
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / (name + str(time.time_ns()))
    with tmp.open("x", encoding="utf8", errors="backslashreplace") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(work / name)


def output_dir(cfg, warnings):
    value = first(obj(cfg.get("output_contract")), "output_directory output_dir")
    path = PurePosixPath(key(value or first(cfg, "output_directory output_dir")).replace("\\", "/"))
    root = PurePosixPath("/app/output")
    dest = root / path
    if root not in (dest, *dest.parents) or ".." in dest.parts or ":" in str(path):
        warn(warnings, "check_output_path", path)
        return str(root)
    return str(dest)


def groups(sources):
    """Unite strong identifiers first. A title must not bridge conflicting DOIs."""
    parent = {s: s for s in sources}
    doi, names, seen = {}, {}, {}

    def find(s):
        while parent[s] != s:
            parent[s] = parent[parent[s]]
            s = parent[s]
        return s

    for sid, row in sources.items():
        url = norm(row.get("url"))
        d = norm(row.get("doi") or (url if "doi.org/" in url else ""))
        doi[sid] = re.sub(r"^(?:https?://(?:dx\.)?doi.org/|doi:\s*)", "", d)
        for tag in (("work", key(row.get("work_id"))), ("doi", doi[sid])):
            if tag[1]:
                parent[find(sid)] = find(seen.setdefault(tag, sid))
        title = norm(row.get("title"))
        if title:
            names.setdefault(title, []).append(sid)
    ids = {}
    for sid, d in doi.items():
        ids.setdefault(find(sid), set()).update([d] if d else [])
    for same in names.values():
        a = find(same[0])
        for sid in same[1:]:
            b = find(sid)
            if not (ids[a] and ids[b]):
                parent[b] = a
                ids[a].update(ids[b])
    members = {}
    for sid in sources:
        members.setdefault(find(sid), []).append(sid)
    result = {}
    for s, group in members.items():
        work = next((key(sources[v]["work_id"]) for v in group if sources[v].get("work_id")), "")
        work = work or min(ids[s], default="") or norm(sources[s].get("title")) or s
        result[work] = group
    return result


def quote_check(corpus, row, label, issues):
    _, passages, text = corpus
    sid, xid, q = key(row.get("source_id")), key(row.get("excerpt_id")), row.get("quote")
    ex = passages.get((sid, xid))
    originals = [ex["quote"]] if ex else text.get(sid, [])
    if not ex and any(s == sid for s, x in passages):
        warn(issues, "original_excerpt_id", label, (sid, xid))
        return False
    if not originals:
        warn(issues, "unverified_source", label, sid)
        return False
    if not isinstance(q, str) or not q.strip() or not any(q in t for t in originals):
        warn(issues, "quote_not_verbatim", label, (sid, xid))
        return False
    if ex and ex.get("locator") and ex["locator"] != row.get("locator"):
        warn(issues, "locator_mismatch", label, ex["locator"])
    return True


def legacy(terms, evidence, corpus, issues):
    seen, valid, owner = {}, {}, {}
    for e in evidence:
        eid = key(e.get("evidence_id"))
        owner[eid] = key(e.get("term_id"))
        valid[eid] = norm(e["quote"]) if quote_check(corpus, e, eid, issues) else ""
    for t in terms:
        tid = key(t.get("term_id"))
        links = list(map(key, seq(t.get("evidence_ids"))))
        if not links:
            warn(issues, "missing_evidence", tid)
        for eid in links:
            if eid not in valid:
                warn(issues, "dangling_evidence", tid, eid)
            elif owner[eid] and owner[eid] != tid:
                warn(issues, "wrong_term", tid, eid)
        pair = [norm(t.get(k)) for k in ("zh", "en")]
        for i, form in enumerate(pair):
            if not form:
                continue
            prev, old = seen.setdefault((i, form), (tid, pair))
            if prev != tid:
                warn(issues, "duplicate_term" if pair == old else "term_conflict", tid, prev)
        if not all(v and any(v in valid.get(k, "") for k in links) for v in pair):
            warn(issues, "missing_bilingual", tid, "review source and aliases")


FIELDS = ("source_index existing_library evidence_file existing_evidence change_requests brief "
          "instructions output_requirements provenance templates source_cards")


def inventory(root, case="case.json", exclude=(), inspect=True):
    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    issues, files, docs = [], {}, {}
    for folder, dirs, names in os.walk(root):
        here = Path(folder)
        dirs[:] = [d for d in sorted(dirs) if d not in ("raw", "outputs", "output")
                   and here / d not in exclude and not (here / d).is_symlink()]
        for name in sorted(names):
            p = here / name
            if not p.is_symlink():
                rel = p.relative_to(root).as_posix()
                files[rel] = dict(path=rel, state="unread")

    def read(p):
        if p not in files or p in docs:
            return obj(docs.get(p))
        item = files[p]
        docs[p] = None
        try:
            path = root / p
            ext = path.suffix.lower()
            if ext == ".pdf":
                raise ValueError("read PDF locally and check pages")
            raw = path.read_bytes()
            if b"\0" in raw:
                raise ValueError("binary")
            content = raw.decode("utf-8-sig")
            if ext == ".json":
                docs[p] = json.loads(content)
            elif ext in (".csv", ".tsv"):
                import csv
                csv.field_size_limit(2**31 - 1)
                table = csv.DictReader(content.splitlines(keepends=True), delimiter="," if ext == ".csv" else "\t")
                docs[p] = table.fieldnames if "templates" in path.parts else list(table)
            item.update(content=content, state="indexed")
        except (OSError, ValueError, RecursionError) as e:
            item["state"] = "access_failed" if isinstance(e, OSError) else "unread"
            warn(issues, item["state"], p, e)
        return obj(docs[p])

    def ref(base, value):
        if not isinstance(value, str) or not value or "://" in value:
            return None
        v = value.replace("\\", "/")
        p = Path(v[7:]) if v.startswith("/input/") else Path(base).parent / v
        path = Path(os.path.normpath(p))
        if path.is_absolute():
            if root not in path.parents:
                return None
            path = path.relative_to(root)
        if ".." not in path.parts:
            return path.as_posix()

    outer = read(case)
    inner = obj(outer.get("input")) or obj(outer.get("case_input"))
    cid = outer.get("case_id") or inner.get("case_id")
    choices = {p: read(p).get("case_id") for p in files if Path(p).name == "input.json"
               and "templates" not in Path(p).parts}
    base = None
    for src in (outer, inner):
        for k in ("input_path", "input_file", "input_json", "input", "path"):
            p = ref(case, src.get(k))
            if p in files:
                base = p
                break
        if base:
            break
    if not base:
        matches = [p for p in choices if cid and choices[p] == cid]
        if len(matches) == 1:
            base = matches[0]
        elif len(choices) == 1 and not inner.get("mode") and (not cid or not any(choices.values())):
            base = next(iter(choices))
        elif choices and not inner.get("mode"):
            warn(issues, "ambiguous_case", case, list(choices))
    base = base or case
    cfg = {**outer, **inner, **read(base)}
    for k in ("output_contract", "output_directory"):
        if k in outer:
            cfg[k] = outer[k]
    other = tuple(Path(p).parent.as_posix() + "/" for p in choices
                  if "/" in p and Path(p).parent not in Path(base).parents)
    active = [p for p in files if not p.startswith(other)]
    if any(w["code"] == "ambiguous_case" for w in issues):
        active = [case] if case in files else []
    templates, refs, values = {}, {}, {}
    for p in active:
        read(p)
        if "templates" in Path(p).parts:
            templates[p] = docs[p] if docs[p] is not None else files[p].get("content")
    for k in FIELDS.split():
        v = cfg.get(k)
        if isinstance(v, (dict, list)):
            values[k] = v
        elif isinstance(v, str) and v:
            p = refs[k] = ref(base, v)
            if p in active:
                values[k] = docs[p]
            elif not p or not any(f.startswith(p + "/") for f in active):
                warn(issues, "missing", k, v)
    for k, name in zip("source_index existing_library evidence_file change_requests brief provenance".split(),
                       "sources existing-library existing-evidence change-requests brief provenance".split()):
        found = [p for p in active if p not in templates and Path(p).name == name + ".json"]
        if k not in cfg and len(found) == 1:
            refs[k] = found[0]
            values[k] = docs[found[0]]

    sources, passages, text, bound, notes = {}, {}, {}, {}, set()
    corpus = sources, passages, text

    def add(s, fallback=""):
        sid = key(s.get("source_id") or fallback)
        if not sid or "term_id" in s or "evidence_id" in s:
            return
        if re.search("旧笔记|编者注|old_note|editorial", norm(first(s, "source_type material_type type"))):
            notes.add(sid)
        if sid in notes:
            return
        sources.setdefault(sid, s)
        for x in rows(s.get("excerpts")) + [s]:
            if isinstance(x.get("quote"), str) and x["quote"].strip():
                passages.setdefault((sid, key(x.get("excerpt_id"))), x)
        for k in ("text", "full_text", "original_text", "verbatim"):
            if isinstance(s.get(k), str):
                text.setdefault(sid, []).append(s[k])
        for k in ("file", "path", "local_path", "card_path", "file_path", "source_card"):
            for anchor in (base, refs.get("source_index") or base):
                p = ref(anchor, s.get(k))
                if p in active:
                    bound[p] = sid
                    break

    for s in rows(values.get("source_index", cfg.get("sources")), "sources items"):
        add(s)
    for p in active:
        if p in templates or p in refs.values() or p in (base, case):
            continue
        path = Path(p)
        sid = bound.get(p, path.stem)
        card = "card" in p.lower() or "来源卡" in p
        if not card and sid not in sources:
            continue
        if docs[p] is not None:
            data = docs[p]
            for row in rows(data, "sources") or [obj(data)]:
                if row:
                    add(row, sid)
        else:
            body = files[p].get("content", "")
            if card:
                match = re.search(r"(?im)^source_id\s*[:：]\s*(\S+)", body)
                sid = match[1] if match else sid
                parts = re.findall(r"(?im)^\s*(?:>\s*|(?:原文|引文|quote|excerpt)\s*[:：]\s*)(.+)$", body)
            else:
                parts = [body] if body else []
            if parts and sid not in notes:
                text.setdefault(sid, []).extend(parts)
    old = values.get("existing_library")
    terms = rows(old, "terms entries") + rows(obj(old), "pending pending_terms")
    mode = cfg.get("mode")
    if mode in ("audit", "maintain", "update") and not terms:
        warn(issues, "missing_library", base)
    if not passages and not any(text.values()):
        warn(issues, "missing_originals", base)
    if inspect:
        legacy(terms, rows(first(values, "evidence_file existing_evidence"), "evidence items"), corpus, issues)
    requests = rows(values.get("change_requests"), "requests change_requests changes items")
    if mode in ("maintain", "update") and not requests:
        warn(issues, "missing_requests", base)
    works = groups(sources)
    catalogue = [{**{k: sources[ids[0]].get(k) for k in ("title", "doi", "language")},
                  "work_id": w, "source_ids": ids} for w, ids in works.items()]
    directory = output_dir(cfg, issues)
    index = dict(started_at=start, case_id=cid or cfg.get("case_id"), mode=mode,
                 input_path=base, available_cases=choices, output_dir=directory,
                 delivery_directory=directory, config=cfg, references=refs,
                 templates=templates, old_version=obj(old).get("library_version"),
                 old_term_ids=[t.get("term_id") for t in terms],
                 request_ids=[first(r, "request_id id") for r in requests], requests=requests,
                 work_sources=works, works=catalogue, warnings=issues,
                 files=[files[p] for p in active])
    return index, corpus, terms


if __name__ == "__main__":
    root, work = paths("input", "out")
    index, _, _ = inventory(root, exclude=(work, Path("/app/output").resolve()))
    report(work, "term_case_index.json", index, root)
    print(json.dumps({k: index[k] for k in ("case_id", "mode", "input_path", "output_dir",
                      "old_term_ids", "request_ids", "works", "templates")}, ensure_ascii=False))
