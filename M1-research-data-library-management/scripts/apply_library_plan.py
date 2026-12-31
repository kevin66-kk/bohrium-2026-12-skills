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
import unicodedata
from datetime import datetime, timezone


LOG, TABLE = "operations_log.json", "manifest.csv"
RESERVED = {LOG, TABLE, "result.json", "library_report.md"}
FORMAT = "library-log-v1"
CHUNK = 1024 * 1024
OK = {"copied", "reused"}
COLUMNS = ("source target action status sha256 target_sha256 type size mode mtime_ns target_mode doc_id aliases "
           "metadata provenance supersedes differences evidence rights reason recovery "
           "undo created_dirs seq utc extra").split()
FACTS = "doc_id aliases metadata provenance supersedes differences evidence rights".split()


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


def digest(path, dest=None):
    before = file_info(path)
    h = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(CHUNK), b""):
            h.update(block)
            if dest is not None:
                dest.write(block)
    after = path.stat()
    if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size, after.st_mtime_ns):
        raise ValueError(f"file changed during read: {path}")
    return h.hexdigest()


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


def parse_plan(filename):
    text = sys.stdin.buffer.read().decode("utf-8-sig") if filename == "-" else (
        Path(filename).read_text(encoding="utf-8-sig"))
    if filename.lower().endswith(".csv"):
        data = list(csv.DictReader(io.StringIO(text)))
    else:
        data = json.loads(text)
    if isinstance(data, dict):
        data = [data] if isinstance(data.get("source"), str) and ("target" in data or
                "action" in data) else [dict(source=k, target=v) for k, v in data.items()]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise ValueError("use a source-to-target mapping or list of records")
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


def transfer(src_root, out, op, checkpoint):
    action = op["action"]
    if action not in ("copy", "duplicate", "recover", "quarantine", "skip"):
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
    if os.name != "nt" and not info.st_mode & 0o444:
        raise PermissionError("no source read bits")
    op["sha256"] = digest(src)
    expected = op["extra"].get("expected_sha256")
    if expected and expected != op["sha256"]:
        raise ValueError("source SHA-256 differs from expected_sha256")
    if dst.exists():
        if src.samefile(dst):
            raise ValueError("target linked to source")
        op["target_sha256"] = digest(dst)
        if op["target_sha256"] != op["sha256"]:
            op.update(status="conflict", recovery="keep both, assign a new target and retry")
            op["reason"] = (str(op["reason"]) + " | different SHA-256 at target").strip(" |")
        else:
            op["status"] = "reused"
        return
    if action == "duplicate":
        raise ValueError("archive the canonical copy before linking a duplicate")
    chain = []
    parent = dst.parent
    while parent != out and not parent.exists():
        chain.append(parent)
        parent = parent.parent
    op["planned_dirs"] = [d.relative_to(out).as_posix() for d in reversed(chain)]
    op["recovery"] = op["recovery"] or "recheck both hashes and retry the same mapping"
    checkpoint()
    for d in reversed(chain):
        d.mkdir(mode=0o700)
        op["created_dirs"].append(d.relative_to(out).as_posix())
    with tempfile.NamedTemporaryFile(dir=dst.parent, prefix=".archive-", delete=False) as f:
        tmp = Path(f.name)
    try:
        op["staging"] = tmp.relative_to(out).as_posix()
        checkpoint()
        with tmp.open("wb") as f:
            copied = digest(src, f)
            f.flush()
            os.fsync(f.fileno())
        if copied != op["sha256"] or digest(tmp) != copied:
            raise ValueError("source or staged bytes changed")
        # Atomic create-if-absent. The hard link refers only to our temporary output.
        os.link(tmp, dst)
        op["undo"] = {"remove_if_unreferenced": op["target"], "if_sha256": copied,
                      "rmdir_if_empty": op["created_dirs"][::-1]}
        op["target_sha256"] = digest(dst)
        if op["target_sha256"] != copied:
            raise ValueError("destination SHA-256 mismatch, inspect before retry")
        op["status"] = "copied"
    finally:
        tmp.unlink(missing_ok=True)
        op.pop("staging", None)


def index_bytes(ops):
    # Preserve separate recovery paths and each alias source. Collapse identical retries.
    rows = {}
    for op in ops:
        key = (str(op["source"]), str(op["target"]))
        rows[key] = op
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, COLUMNS)
    writer.writeheader()
    for op in rows.values():
        writer.writerow({k: encode(v) if isinstance(v, (dict, list)) else v
                         for k, v in op.items() if k in COLUMNS})
    return buf.getvalue().encode("utf-8")


def archive(root, out, plan):
    disjoint(root, out)
    if not root.is_dir():
        raise ValueError("missing input directory")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    log, table = safe_path(out, LOG), safe_path(out, TABLE)
    journal = {"format": FORMAT, "operations": []}
    if log.exists():
        file_info(log)
        journal = json.loads(log.read_text(encoding="utf-8"))
        if not isinstance(journal, dict) or journal.get("format") != FORMAT or not isinstance(
                journal.get("operations"), list):
            raise ValueError("unrecognized journal, preserve it and choose another output")
    if table.exists() and digest(table) not in (
            journal.get("manifest_sha256"), journal.get("next_manifest_sha256")):
        raise ValueError("manifest already exists or has external edits, preserved")
    ops = journal["operations"]
    start = len(ops)
    previous = {(o["source"], o["target"]): o for o in ops if o["status"] in OK}

    def save():
        atomic(log, (encode(journal) + "\n").encode("utf-8"))

    for row in plan:
        op = record(row, len(ops) + 1)
        ops.append(op)
        try:
            transfer(root, out, op, save)
            if op["status"] in OK:
                key = (op["source"], op["target"])
                op["target_mode"] = format(stat.S_IMODE(safe_path(out, key[1]).stat().st_mode), "04o")
                prior = previous.get(key)
                if prior and prior["sha256"] == op["sha256"]:
                    op["prior_seq"] = prior["seq"]
                    for name in FACTS + ["action", "reason", "recovery"]:
                        if name not in row and name in prior:
                            op[name] = prior[name]
                previous[key] = op
        except (ValueError, OSError, TypeError) as exc:
            if op["created_dirs"] and op["undo"] == "none":
                op["undo"] = {"rmdir_if_empty": op["created_dirs"][::-1]}
            op.update(status="failed", reason=(str(op["reason"]) + " | " + str(exc)).strip(" |"),
                      recovery=row.get("recovery") or "check path, permissions, space and hashes, then retry")
        save()
    data = index_bytes(ops)
    journal["next_manifest_sha256"] = hashlib.sha256(data).hexdigest()
    save()
    atomic(table, data)
    journal["manifest_sha256"] = journal.pop("next_manifest_sha256")
    save()
    return [{k: op[k] for k in ("seq", "source", "target", "status", "reason")}
            for op in ops[start:]]


def search(out, query):
    """Exact substring search with field/line locators. No model or external index."""
    if not query.strip():
        raise ValueError("nonempty search required")

    def folded(s):
        return unicodedata.normalize("NFC", s).casefold()

    q, hits = folded(query), []
    table = safe_path(out, TABLE)
    file_info(table)
    csv.field_size_limit(2**31 - 1)
    with table.open(encoding="utf-8-sig", newline="") as f:
        for n, row in enumerate(csv.DictReader(f), 1):
            if row.get("status") not in OK or row.get("action") == "quarantine":
                continue
            matches = [{"locator": f"{TABLE}#record={n}/{key}", "text": row[key]}
                       for key in ["source", "target", "sha256", *FACTS, "extra"]
                       if q in folded(row.get(key) or "")]
            try:
                path = safe_path(out, row["target"], archive=True)
                if digest(path) != row["sha256"]:
                    raise ValueError("index stale, SHA-256 changed")
            except (OSError, ValueError) as exc:
                print(f"not searched: {row['target']}: {exc}", file=sys.stderr)
                continue
            if path.suffix.lower() in {".txt", ".md", ".csv", ".tsv", ".json", ".jsonl",
                                       ".xml", ".html", ".bib", ".ris"}:
                try:
                    with path.open(encoding="utf-8-sig") as body:
                        for i, line in enumerate(body, 1):
                            if q in folded(line):
                                matches.append({"locator": f"{row['target']}#L{i}", "text": line.rstrip()})
                except (UnicodeDecodeError, OSError) as exc:
                    print(f"body not fully searched: {row['target']}: {exc}", file=sys.stderr)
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
    args = p.parse_args()
    try:
        check_link(args.out)
        out = args.out.resolve()
        if args.search is not None:
            result = search(out, args.search)
        else:
            check_link(args.input)
            result = archive(args.input.resolve(), out, parse_plan(args.plan))
        print(encode(result))
    except (OSError, ValueError, csv.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
