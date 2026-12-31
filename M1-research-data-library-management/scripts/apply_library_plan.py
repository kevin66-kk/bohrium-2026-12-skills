"""Archive selected library files without replacing existing content, or query the index."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import sys
import tempfile
from datetime import datetime, timezone


LOG, TABLE = "operations_log.json", "manifest.csv"
RESERVED = {LOG, TABLE, "result.json", "library_report.md"}
FORMAT = "library-log-v1"
CHUNK = 1024 * 1024
OK = {"copied", "reused"}
TRANSFERS = {"copy", "duplicate", "recover", "quarantine"}
COLUMNS = ("source target action status sha256 target_sha256 type size mode mtime_ns target_mode doc_id aliases "
           "metadata provenance supersedes differences evidence rights reason recovery "
           "undo created_dirs seq utc extra version_kind version_of restore_check").split()
FACTS = "doc_id aliases metadata provenance supersedes version_of differences evidence rights version_kind".split()


def disjoint(a, b):
    a, b = Path(a).resolve(), Path(b).resolve()
    if a == b or a in b.parents or b in a.parents:
        raise ValueError(f"overlapping roots: {a}, {b}")


def check_link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError(f"link or reparse point: {path}")


def safe_path(root, rel, archive=False, inspect=True):
    """Use POSIX-relative names. Check each component, including broken links."""
    if not isinstance(rel, str) or "\\" in rel or "\0" in rel or PureWindowsPath(rel).drive:
        raise ValueError(f"unsafe path: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"unsafe path: {rel!r}")
    if archive and parts[0].casefold() in RESERVED:
        raise ValueError("reserved delivery path")
    path = root
    for p in parts:
        if inspect and os.name != "nt" and path.is_dir():
            mode = path.stat().st_mode
            if not mode & 0o444 or not mode & 0o111:
                raise PermissionError(f"no directory access bits: {path}")
        if os.name == "nt" and (":" in p or p.endswith((" ", ".")) or
                                (os.path.isreserved(p) if hasattr(os.path, "isreserved")
                                 else PureWindowsPath(p).is_reserved())):
            raise ValueError(f"unsafe Windows path: {rel!r}")
        path = path / p
        if inspect:
            check_link(path)
    return path


def file_info(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"not a regular file: {path}")
    return info


def hash_stream(src, dest=None):
    h = hashlib.sha256()
    for block in iter(lambda: src.read(CHUNK), b""):
        h.update(block)
        if dest is not None:
            dest.write(block)
    return h.hexdigest()


def digest(path, dest=None):
    before = file_info(path)
    if not before.st_mode & 0o444:
        raise PermissionError(f"no read bits: {path}")
    with path.open("rb") as src:
        sha = hash_stream(src, dest)
    after = path.stat()
    if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size, after.st_mtime_ns):
        raise ValueError(f"file changed during read: {path}")
    return sha


def restore_check(target, op, out):
    """Restore from the published copy, then read back the independent file."""
    with tempfile.TemporaryFile(dir=out) as restored:
        archived = digest(target, restored)
        restored.seek(0)
        sha = hash_stream(restored)
        op["restore_check"] = dict(source_sha256=op["sha256"], restored_sha256=sha, bytes=restored.tell())
        if not (op["sha256"] == archived == sha and restored.tell() == op["size"]):
            raise ValueError("restored bytes differ from source")


def atomic(path, data):
    """Only for the helper's own journal and derived index."""
    check_link(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key, preserve both records in an array")
    return obj


def parse_plan(filename):
    text = sys.stdin.buffer.read().decode("utf-8-sig") if filename == "-" else (
        Path(filename).read_text(encoding="utf-8-sig"))
    if filename.lower().endswith(".csv"):
        rows = csv.reader(io.StringIO(text, newline=""), strict=True)
        header, data = next(rows, []), []
        if not header or not all(header) or len(set(header)) != len(header):
            raise ValueError("missing or repeated CSV column name")
        for cells in rows:
            if cells:
                if len(cells) != len(header):
                    raise ValueError(f"wrong column count at line {rows.line_num}")
                data.append(dict(zip(header, cells)))
    else:
        data = json.loads(text, object_pairs_hook=unique_fields)
    if isinstance(data, dict):
        data = [data] if isinstance(data.get("source"), str) and ("target" in data or
                "action" in data) else [dict(source=k, target=v) for k, v in data.items()]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise ValueError("use a source-to-target mapping or list of records")
    if any(not isinstance(r.get(k, ""), str) for r in data for k in ("source", "target", "action")):
        raise ValueError("source, target and action must be strings")
    encode(data).encode("utf-8")
    return data


def record(row, seq):
    op = {key: row[key] for key in FACTS if key in row}
    for k in ("source", "target", "reason", "recovery"):
        op[k] = row.get(k, "")
    op.update(seq=seq, utc=datetime.now(timezone.utc).isoformat(),
              action=row.get("action") or "copy", status="pending", sha256="",
              target_sha256="", undo="none", created_dirs=[])
    op["extra"] = {k: v for k, v in row.items() if k not in FACTS and k not in
                   ("source", "target", "action", "reason", "recovery")}
    return op


def transfer(src_root, out, op, checkpoint, preview=None):
    action = op["action"]
    if action not in TRANSFERS and action != "skip":
        raise ValueError("unsupported action")
    src = safe_path(src_root, op["source"], inspect=action != "skip")
    op["type"] = src.suffix.lower().lstrip(".") or "unknown"
    if action == "skip":
        op.update(status="skipped", reason=op["reason"] or "excluded by plan",
                  recovery=op["recovery"] or "review scope and access before retry")
        return
    dst = safe_path(out, op["target"], archive=True)
    info = file_info(src)
    op.update(size=info.st_size, mode=format(stat.S_IMODE(info.st_mode), "04o"),
              mtime_ns=info.st_mtime_ns)
    op["sha256"] = digest(src)
    expected = op["extra"].get("expected_sha256")
    if expected and str(expected).lower() != op["sha256"]:
        raise ValueError("source SHA-256 differs from expected_sha256")
    virtual = preview is not None and dst in preview
    if dst.exists() or virtual:
        if not virtual and src.samefile(dst):
            raise ValueError("target linked to source")
        if virtual:
            op["planned_target_sha256"] = existing = preview[dst]
        else:
            op["target_sha256"] = existing = digest(dst)
        if existing != op["sha256"]:
            op.update(status="conflict", recovery="keep both, assign a new target and retry")
            op["reason"] = (str(op["reason"]) + " | different SHA-256 at target").strip(" |")
        else:
            op["status"] = "would_reuse" if preview is not None else "reused"
        return
    if action == "duplicate":
        raise ValueError("archive the canonical copy before linking a duplicate")
    if preview is not None:
        if any(p in preview or (p.exists() and not p.is_dir()) for p in dst.parents) or any(
                dst in p.parents for p in preview):
            raise ValueError("file/directory conflict in planned targets")
        preview[dst] = op["sha256"]
        op["status"] = "would_copy"
        return
    chain = []
    parent = dst.parent
    while parent != out and not parent.exists():
        chain.append(parent)
        parent = parent.parent
    op["planned_dirs"] = [d.relative_to(out).as_posix() for d in reversed(chain)]
    op["recovery"] = op["recovery"] or "recheck both hashes and retry the same mapping"
    if chain:
        checkpoint()
    for d in reversed(chain):
        d.mkdir(mode=0o700)
        op["created_dirs"].append(d.relative_to(out).as_posix())
    tmp, unlogged = None, False
    try:
        with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".archive-", delete=False) as f:
            tmp = Path(f.name)
            op["staging"] = tmp.relative_to(out).as_posix()
            checkpoint()
            copied = digest(src, f)
            f.flush()
            os.fsync(f.fileno())
        if copied != op["sha256"] or digest(tmp) != copied:
            raise ValueError("source or staged bytes changed")
        # Atomic create-if-absent. The hard link refers only to our temporary output.
        os.link(tmp, dst)
        unlogged = True
        op["undo"] = {"remove_if_unreferenced": op["target"], "if_sha256": copied,
                      "rmdir_if_empty": op["created_dirs"][::-1]}
        checkpoint()
        unlogged = False
        op["target_sha256"] = digest(dst)
        if op["target_sha256"] != copied:
            raise ValueError("destination SHA-256 mismatch, inspect before retry")
        op["status"] = "copied"
    finally:
        # If journaling failed just after publication, keep the staging link as proof
        # of identity for the pending operation. It consumes no second data copy.
        if tmp and not unlogged:
            tmp.unlink(missing_ok=True)
            op.pop("staging", None)


def latest(ops):
    # Preserve separate recovery paths and each alias source. Collapse identical retries.
    return {(op["source"], op["target"]): op for op in ops}


def index_bytes(ops, columns=COLUMNS):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, columns)
    writer.writeheader()
    for op in latest(ops).values():
        writer.writerow({k: encode(v) if isinstance(v, (dict, list)) else v
                         for k, v in op.items() if k in columns})
    return buf.getvalue().encode("utf-8")


def read_journal(path):
    file_info(path)
    journal = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(journal, dict) or journal.get("format") != FORMAT or not isinstance(
            journal.get("operations"), list):
        raise ValueError("unrecognized journal, preserve it and choose another output")
    history = journal.get("index_history", [])
    if not isinstance(history, list) or not all(isinstance(event, dict) for event in history):
        raise ValueError("invalid index history")
    for seq, op in enumerate(journal["operations"], 1):
        if not (isinstance(op, dict) and op.get("seq") == seq
                and all(isinstance(op.get(k), str) for k in ("source", "target", "status", "action"))
                and isinstance(op.get("extra", {}), dict)
                and (op["status"] not in OK or (op.get("sha256") and
                     op.get("sha256") == op.get("target_sha256")))):
            raise ValueError(f"invalid operation {seq}, preserve before repair")
    return journal


def existing_index(table, journal):
    """Verify a previous index can be recreated before copying or replacing anything."""
    if not table.exists():
        return {}
    prior = digest(table)
    if prior not in (journal.get("manifest_sha256"), journal.get("next_manifest_sha256")):
        raise ValueError("manifest already exists or has external edits, preserved")
    # A prior run may have published the new index just before its final log checkpoint.
    history, ops = journal.get("index_history", []), journal["operations"]
    previous = next((e for e in reversed(history) if e.get("planned_sha256") == prior), None)
    end = previous.get("through_seq") if previous else journal.get("manifest_through_seq", len(ops))
    with table.open(encoding="utf-8-sig", newline="") as f:
        columns = next(csv.reader(f), [])  # R1 column order is part of the hash.
    if not isinstance(end, int) or not 0 <= end <= len(ops) or (
            hashlib.sha256(index_bytes(ops[:end], columns)).hexdigest() != prior):
        raise ValueError("cannot reconstruct previous manifest, keep it for manual review")
    return dict(restore_through_seq=end, restore_sha256=prior, restore_columns=columns)


def publish_index(root, out, journal, save, prior, rebuild):
    """Bind a reproducible log prefix to a verified table, including on explicit rebuild."""
    ops, table = journal["operations"], out / TABLE
    data = index_bytes(ops)
    intended = hashlib.sha256(data).hexdigest()
    history = journal.setdefault("index_history", [])
    event = dict(action="rebuild" if rebuild else "update", status="pending",
                 utc=datetime.now(timezone.utc).isoformat(), through_seq=len(ops),
                 planned_sha256=intended, verified_pairs=0, undo="none")
    history.append(event)
    try:
        # Recheck even old mappings. Never certify a rebuilt index against stale bytes.
        for (src, dst), row in latest(ops).items():
            if row["status"] not in OK:
                continue
            a, b = safe_path(root, src), safe_path(out, dst, archive=True)
            if a.samefile(b) or not (digest(a) == row["sha256"] == digest(b) == row["target_sha256"]):
                raise ValueError(f"{src} -> {dst}: SHA-256 mismatch or linked source")
            event["verified_pairs"] += 1
        prior_hash = prior.get("restore_sha256")
        check_link(table)
        if (digest(table) if table.exists() else None) != prior_hash:
            raise ValueError("manifest changed during batch, preserved")
        if prior_hash != intended:
            event["undo"] = dict(prior or {"remove_if_unreferenced": TABLE}, if_sha256=intended)
            journal["next_manifest_sha256"] = intended
            save()
            atomic(table, data)
        actual = digest(table)
        if actual != intended:
            raise ValueError("manifest SHA-256 mismatch after publication")
        event.update(status="verified", manifest_sha256=actual)
        journal.update(manifest_sha256=actual, manifest_through_seq=len(ops))
        journal.pop("next_manifest_sha256", None)
    except (OSError, ValueError, csv.Error) as exc:
        event.update(status="failed", reason=str(exc),
                     recovery="check both ends, preserve external edits and retry --rebuild-index")
        save()
        raise
    save()
    return event


def archive(root, out, plan, dry_run=False, rebuild=False):
    disjoint(root, out)
    if not root.is_dir():
        raise ValueError("missing input directory")
    if out.exists() and not out.is_dir():
        raise ValueError("expected output directory")
    log, table = safe_path(out, LOG), safe_path(out, TABLE)
    journal = {"format": FORMAT, "operations": []}
    if log.exists():
        journal = read_journal(log)
    elif rebuild:
        raise ValueError("no operations log to rebuild from")
    prior_index = existing_index(table, journal)
    ops = journal["operations"]
    start = len(ops)
    if not dry_run:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
    preview = {} if dry_run else None
    journal.setdefault("manifest_through_seq", start)
    previous = latest(o for o in ops if o["status"] in OK)
    requests = latest(o for o in ops if o["action"] in TRANSFERS)

    def save():
        atomic(log, (encode(journal) + "\n").encode("utf-8"))

    for row in plan:
        op = record(row, len(ops) + 1)
        key = op["source"], op["target"]
        if op["action"] in TRANSFERS:
            # Keep intent even after failure: a short retry must not drop a recovery
            # checksum or promote a duplicate to the canonical source.
            request = requests.get(key, {})
            op["action"] = row.get("action") or request.get("action", "copy")
            expected = request.get("extra", {}).get("expected_sha256") or previous.get(key, {}).get("sha256")
            if expected and not op["extra"].get("expected_sha256"):
                op["extra"]["expected_sha256"] = expected
            requests[key] = op
        ops.append(op)
        try:
            transfer(root, out, op, save, preview)
            if op["status"] in OK:
                target = safe_path(out, key[1])
                op["target_mode"] = format(stat.S_IMODE(target.stat().st_mode), "04o")
                if op["action"] == "recover":
                    restore_check(target, op, out)
                prior = previous.get(key)
                if prior and prior["sha256"] == op["sha256"]:
                    op["prior_seq"] = prior["seq"]
                    op["extra"] = {**prior.get("extra", {}), **op["extra"]}
                    for name in FACTS + ["reason", "recovery"]:
                        if name not in row and name in prior:
                            op[name] = prior[name]
                previous[key] = op
        except (ValueError, OSError, TypeError) as exc:
            if op["created_dirs"] and op["undo"] == "none":
                op["undo"] = {"rmdir_if_empty": op["created_dirs"][::-1]}
            op.update(status="failed", reason=(str(op["reason"]) + " | " + str(exc)).strip(" |"),
                      recovery=row.get("recovery") or "check path, permissions, space and hashes, then retry")
        # Mutating transfers checkpoint before publication. Read-only rows ride
        # the next checkpoint or the final index transaction.
        if not dry_run and (op["created_dirs"] or op["undo"] != "none"):
            save()
    if not dry_run:
        event = publish_index(root, out, journal, save, prior_index, rebuild)
        if rebuild:
            return event
    return [{k: op[k] for k in ("seq", "source", "target", "action", "status", "reason", "recovery",
                                 "sha256", "target_sha256", "planned_target_sha256", "restore_check") if k in op}
            for op in ops[start:]]


def body_lines(path):
    ext = path.suffix.casefold()
    if ext == ".docx":
        import zipfile
        from inventory_library import docx_paragraphs
        with zipfile.ZipFile(path) as package:
            for number, text in docx_paragraphs(package):
                yield f"word/document.xml#p{number}", text
    elif ext in {".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".yaml", ".yml",
                 ".xml", ".html", ".htm", ".bib", ".ris"}:
        with path.open("rb") as raw:
            codec = "utf-16" if raw.read(2) in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            raw.seek(0)
            with io.TextIOWrapper(raw, encoding=codec) as body:
                for number, line in enumerate(body, 1):
                    yield f"L{number}", line.rstrip()
    else:
        raise ValueError("manifest only, inspect body separately")


def search(out, query):
    """Exact substring search with field/line locators. No model or external index."""
    import unicodedata
    if not query.strip():
        raise ValueError("nonempty search required")

    def folded(s):
        return unicodedata.normalize("NFC", s).casefold()

    def body_hits(target, expected):
        path = safe_path(out, target, archive=True)
        if digest(path) != expected:
            raise ValueError("SHA-256 changed")
        found = []
        try:
            for locator, text in body_lines(path):
                if q in folded(text):
                    found.append({"locator": f"{target}#{locator}", "text": text})
        except Exception as exc:
            # A damaged container must not hide other documents or metadata hits.
            print(f"body not fully searched: {target}: {exc}", file=sys.stderr)
        return found

    q, hits, bodies = folded(query), [], {}
    table = safe_path(out, TABLE)
    journal = read_journal(safe_path(out, LOG))
    index = existing_index(table, journal)
    history, ops = journal.get("index_history", []), journal["operations"]
    if (index.get("restore_through_seq") != len(ops)
            or index.get("restore_sha256") != journal.get("manifest_sha256")
            or (history and history[-1].get("status") != "verified")):
        raise ValueError("unverified or stale manifest, inspect log and retry --rebuild-index")
    # A failed retry cannot release a previously isolated target via another alias.
    successful = latest(op for op in ops if op["status"] in OK)
    quarantined = {Path(r["target"]) for r in successful.values() if r["action"] == "quarantine"}
    csv.field_size_limit(2**31 - 1)
    with table.open(encoding="utf-8-sig", newline="") as f:
        for n, row in enumerate(csv.DictReader(f), 1):
            target = row["target"]
            if row.get("status") not in OK or Path(target) in quarantined:
                continue
            key = target, row["sha256"]
            if key not in bodies:
                try:
                    bodies[key] = body_hits(*key)
                except (OSError, ValueError) as exc:
                    bodies[key] = None
                    print(f"not searched: {target}: {exc}", file=sys.stderr)
            if bodies[key] is None:
                continue
            matches = [{"locator": f"{TABLE}#record={n}/{field}", "text": row[field]}
                       for field in ["source", "target", "sha256", *FACTS, "extra"]
                       if q in folded(row.get(field) or "")]
            matches.extend(bodies[key])
            if matches:
                hits.append({"doc_id": row.get("doc_id") or None, "action": row["action"],
                             "source": row["source"], "target": row["target"],
                             "sha256": row["sha256"], "matches": matches})
    return hits


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path("/input"))
    p.add_argument("--out", type=Path, default=Path("/app/output"))
    group = p.add_mutually_exclusive_group()
    group.add_argument("--plan", default="-", help="JSON on stdin (default), or JSON/CSV path")
    group.add_argument("--search", help="read-only literal query of the manifest and text files")
    group.add_argument("--rebuild-index", action="store_true", help="recheck logged pairs and rebuild manifest")
    p.add_argument("--dry-run", action="store_true", help="simulate a plan without creating output")
    args = p.parse_args()
    if args.dry_run and (args.search is not None or args.rebuild_index):
        p.error("--dry-run applies only to a plan")
    try:
        check_link(args.out)
        out = args.out.resolve()
        if args.search is not None:
            result = search(out, args.search)
        else:
            check_link(args.input)
            plan = [] if args.rebuild_index else parse_plan(args.plan)
            result = archive(args.input.resolve(), out, plan, args.dry_run, args.rebuild_index)
        print(encode(result))
    except (OSError, ValueError, csv.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
