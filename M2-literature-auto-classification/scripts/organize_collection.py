"""Copy a library without mutating inputs. Optional rules are inline, never a gate."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unicodedata as ud
from collections import Counter
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def key(value):
    return ud.normalize("NFKC", str(value)).casefold()


def clean(value, limit=64):
    """Portable component, byte budget after normalization, no cut code point."""
    s = ud.normalize("NFKC", str(value or ""))
    s = "".join(" " if ud.category(c).startswith("C") else c for c in s)
    s = re.sub(r'[\s/\\:*?"<>|]+', "_", s).strip(" ._-")
    s = s.encode("utf-8")[:limit].decode("utf-8", "ignore").rstrip(" ._-")
    if re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", s):
        return "_" + s
    return s


def values(value):
    items = value if isinstance(value, list) else [value]
    return [str(v).strip() for v in items if v and str(v).strip()]


def tags_of(items):
    synonyms = {"machine learning": "机器学习", "机器学习": "机器学习",
                "deep learning": "深度学习", "深度学习": "深度学习",
                "remote sensing": "遥感", "遥感": "遥感"}
    chosen = {}
    for s in values(items):
        term = " ".join(ud.normalize("NFKC", s).split())
        term = synonyms.get(key(term), term)
        chosen.setdefault(key(term), term)
    return list(chosen.values())


def safe(root, relative):
    """Reject traversal and links, including links pointing back into the tree."""
    p = Path(relative)
    if p.anchor or ".." in p.parts or not p.parts:
        raise ValueError("unsafe relative path")
    cur = root
    for part in p.parts:
        if os.name == "nt" and ":" in part:
            raise ValueError("alternate data stream")
        cur = cur / part
        if cur.is_symlink() or getattr(cur, "is_junction", lambda: False)():
            raise ValueError("linked path")
    if root not in cur.resolve().parents:
        raise ValueError("outside root")
    return cur


def install(src, dest, expected):
    """Only publish verified bytes, never replace an existing library file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.is_file() and digest(dest) == expected:
            return "reuse"
        raise FileExistsError(str(dest))
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        shutil.copyfile(src, temp)
        if digest(temp) != expected:
            raise ValueError("source SHA-256 changed during copy")
        try:
            os.link(temp, dest)
        except FileExistsError:
            raise
        except OSError:
            # Some shared mounts do not support hard links.
            with dest.open("xb") as out, temp.open("rb") as data:
                shutil.copyfileobj(data, out)
        if digest(dest) != expected:
            raise ValueError("target SHA-256 mismatch")
        return "copy"
    finally:
        temp.unlink(missing_ok=True)


def publish(out, name, obj):
    """Retain distinct earlier manifests and atomically refresh the current one."""
    dest = safe(out, name)
    if not isinstance(obj, str):
        obj = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    data = obj.encode("utf-8")
    if dest.exists():
        if not dest.is_file():
            raise ValueError(f"not a regular file: {dest}")
        previous = digest(dest)
        if previous == hashlib.sha256(data).hexdigest():
            return
        install(dest, safe(out, f"history/{previous}/{name}"), previous)
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(data)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def stable_log(out, name, obj):
    """Keep the initial action on a byte-identical replay of the same mapping."""
    counts = Counter(o["action"] for o in obj["operations"])
    try:
        previous = json.loads(safe(out, name).read_text(encoding="utf-8"))
        before = {o["source"]: o for o in previous["operations"]}
    except (OSError, ValueError, KeyError, TypeError):
        before = {}
    for op in obj["operations"]:
        if op["action"] == "reuse" and before.get(op["source"]) == dict(op, action="copy"):
            op["action"] = "copy"
    publish(out, name, obj)
    return counts


def default_kind(m, fmt):
    version = key(m.get("version") or "")
    for pattern, kind in [
        ("admin|行政", "管理说明"), ("supplement|补充", "补充材料"),
        ("preprint|预印", "预印本"), ("revis|修订", "修订待核"),
        ("version of record|^published$|期刊正式版|^正式版$", "正式版"),
        ("accepted manuscript|录用稿", "录用稿"), ("arxiv", "arXiv待核")]:
        if re.search(pattern, version):
            return kind
    return {"bib": "题录", "bibtex": "题录", "json": "结构化记录",
            "csv": "表格", "md": "文稿", "txt": "文本"}.get(fmt, "类型待核")


def describe(item, rule, duplicate):
    m = item.get("metadata") or {}
    source = item["path"]
    fmt = item.get("format", "")
    issues = item.get("issues") or []
    fields = ("title", "authors", "year", "doi", "journal", "arxiv", "version", "aliases")
    meta = {k: rule.get(k, m.get(k, "")) for k in fields}
    for field in ("authors", "aliases"):
        meta[field] = values(meta[field])
    tags = tags_of(rule.get("tags", []))
    kind = default_kind(meta, fmt)
    category = str(rule.get("category") or f"待核主题/{kind}")
    parts = list(filter(None, (clean(s, 54) for s in category.split("/"))))
    parts = parts or ["待核"]
    if issues or rule.get("skip"):
        parts = ["跳过"] if rule.get("skip") else ["隔离", clean(issues[0]) or "待核"]
        tags = []
        # Do not export inferred metadata for restricted or unreadable material.
        meta = {k: [] if k in ("authors", "aliases") else "" for k in fields}
    if duplicate:
        parts = ["副本归档", *parts]
    reason = rule.get("reason") or rule.get("skip") or (
        "有异常，待恢复核读" if issues else f"仅按格式 {fmt} 与版本线索分组，主题待核")
    evidence = {} if rule.get("skip") or issues else item.get("evidence", {})
    return dict(source=source, target="", source_sha256=item.get("sha256") or "",
                target_sha256="", action="skip", category="/".join(parts),
                tags=tags, **meta, format=fmt, size=item.get("size"),
                permissions=item.get("mode"), provenance=rule.get("provenance", source),
                relation=rule.get("relation", ""), duplicate_of=duplicate,
                reason=reason, evidence=rule.get("evidence", evidence),
                issues=list(issues), empty_pages=item.get("empty_pages", []),
                recovery=item.get("recovery") or "", conflict="")


def candidates(row, rule):
    original = Path(row["source"])
    title = clean(row["title"], 88) or clean(original.stem, 88) or "file"
    surname = clean((row["authors"] or [""])[0].split(",")[0], 36)
    parts = [surname, clean(row["year"], 12), title]
    stem = clean(rule.get("stem"), 136) or "-".join(s for s in parts if s)
    suffix = clean(original.suffix.lower(), 16)
    suffix = "." + suffix if suffix else ""
    base = "library/" + row["category"] + "/" + stem
    yield base + suffix
    path_hash = hashlib.sha256(row["source"].encode()).hexdigest()[:8]
    base += "--" + row["source_sha256"][:10] + "-" + path_hash
    yield base + suffix
    n = 2
    while True:
        yield f"{base}-{n}{suffix}"
        n += 1


def archive(root, out, row, rule, used):
    expected = row["source_sha256"]
    if rule.get("skip") or not expected:
        row["recovery"] = str(rule.get("skip") or row["recovery"] or "核实权限并重新盘点")
        return
    src = safe(root, row["source"])
    if not src.is_file() or digest(src) != expected:
        raise ValueError("source SHA-256 no longer matches inventory")
    for name in candidates(row, rule):
        if key(name) not in used:
            dest = safe(out, name)
            try:
                action = install(src, dest, expected)
            except FileExistsError as exc:
                if not dest.parent.is_dir():
                    raise NotADirectoryError(str(dest.parent)) from exc
            else:
                used.add(key(name))
                row.update(target=name, target_sha256=expected, action=action)
                return
        row["conflict"] = row["conflict"] or name


def write_catalog(out, rows):
    buf = io.StringIO(newline="")
    columns = list(rows[0]) if rows else ["source", "target", "action"]
    writer = csv.DictWriter(buf, fieldnames=columns)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list))
                         else v for k, v in row.items()})
    publish(out, "catalog.csv", buf.getvalue())


def text_match(text, term):
    for p, page in enumerate(text.split("\f"), 1):
        for n, line in enumerate(page.splitlines(), 1):
            if term in key(line):
                return dict(page=p, line=n, value=line)


def search(out, rows, files, queries):
    """Keep body evidence even on metadata hits. Collapse exact copies for alias lookup."""
    stored = {r["source"]: r for r in rows if r["target"]}
    aliases = {}
    for row in stored.values():
        primary = stored[row["duplicate_of"] or row["source"]]
        for alias in row["aliases"]:
            links = aliases.setdefault(key(alias), {})
            ref = links.setdefault(primary["source"], dict(target=primary["target"],
                                     sha256=primary["target_sha256"], asserted_by=[]))
            ref["asserted_by"].append(row["source"])
    results = []
    for q in queries:
        term = key(q).strip()
        hits = []
        for source, row in stored.items():
            if not term:
                continue
            body = text_match(files[source].get("text", ""), term)
            fields = ("aliases", "source", "title", "authors", "year", "doi", "journal",
                      "arxiv", "version", "tags", "category", "relation", "target")
            hit = dict(source=source, primary=row["duplicate_of"] or source)
            for name in fields:
                content = " ".join(values(row[name]))
                if term in key(content):
                    hits.append(dict(hit, field=name, value=content, text_match=body))
                    break
            else:
                if body:
                    hits.append(dict(hit, field="text", **body))
        results.append(dict(query=q, hits=hits))
    publish(out, "search_results.json", dict(queries=results, alias_index=aliases,
            ambiguous_aliases=[k for k, links in aliases.items() if len(links) > 1],
            catalog_sha256=digest(out / "catalog.csv")))


def organize(root, work, out, rules, queries):
    root, work, out = (Path(x).resolve() for x in (root, work, out))
    if out == root or root in out.parents or out in root.parents:
        raise ValueError("input and output trees must be separate")
    out.mkdir(parents=True, exist_ok=True)
    profile = work / "collection_profile.json"
    try:
        data = json.loads(safe(work, profile.name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if (not isinstance(data, dict) or not isinstance(data.get("files"), list)
            or data.get("input_root") != str(root)):
        from profile_collection import scan
        data = scan(root)
    files = {f["path"]: f for f in data["files"] if f.get("role") != "control"}
    by_source = {r["source"]: r for r in rules}
    order = sorted(files, key=lambda s: (bool(by_source.get(s, {}).get("skip")),
                                         not by_source.get(s, {}).get("keep"), s))
    rows, used, keepers = [], set(), {}
    for source in order:
        item = files[source]
        rule = by_source.get(source, {})
        row = describe(item, rule, keepers.get(item.get("sha256"), ""))
        try:
            archive(root, out, row, rule, used)
        except (OSError, ValueError, RuntimeError) as e:
            row.update(action="error", recovery=f"{e} | 核对源文件、权限与目标后重新盘点续跑")
            row["issues"].append("copy_failed")
        if row["target"]:
            keepers.setdefault(row["source_sha256"], source)
        rows.append(row)
    warnings = ["unknown rule source: " + s for s in sorted(by_source.keys() - files.keys())]
    if len(by_source) != len(rules):
        warnings.append("repeated source rule: last wins")
    log = dict(case_id=data.get("case_id"), operations=rows, warnings=warnings,
               rollback="Sources unchanged. Restore copies under restored/ with --restore.")
    counts = stable_log(out, "rollback_map.json", log)
    write_catalog(out, rows)
    if queries:
        search(out, rows, files, queries)
    return dict(counts=counts, warnings=warnings,
                log_sha256=digest(out / "rollback_map.json"), catalog_sha256=digest(out / "catalog.csv"))


def restore(out):
    """Reconstruct original relative paths in a separate tree. Never write into input."""
    log = json.loads(safe(out, "rollback_map.json").read_text(encoding="utf-8"))
    ops = []
    for r in log["operations"]:
        op = dict(source=r["source"], archive=r["target"], target="", action="skip",
                  sha256=r["source_sha256"])
        ops.append(op)
        if not r["target"]:
            op["recovery"] = r["recovery"]
            continue
        try:
            src = safe(out, r["target"])
            original = safe(out, r["source"]).relative_to(out)
            dest = safe(out, Path("restored") / original)
            if not src.is_file() or digest(src) != op["sha256"]:
                raise ValueError("archive SHA-256 mismatch")
            op.update(action=install(src, dest, op["sha256"]), target=dest.relative_to(out).as_posix())
        except (OSError, ValueError, RuntimeError) as e:
            op.update(action="error", recovery=str(e))
    log = dict(case_id=log.get("case_id"), log_sha256=digest(out / "rollback_map.json"),
               operations=ops)
    return dict(counts=stable_log(out, "recovery_log.json", log))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path("/input"))
    p.add_argument("--work", type=Path, default=Path("/app/work"))
    p.add_argument("--out", type=Path, default=Path("/app/output"))
    p.add_argument("--rule", type=json.loads, action="append", default=[], help="inline JSON per source")
    p.add_argument("--query", action="append", default=[], help="literal substring, repeatable")
    p.add_argument("--restore", action="store_true", help="restore only, using rollback_map.json")
    args = p.parse_args()
    root, work, out = (x.resolve() for x in (args.input, args.work, args.out))
    if out == root or root in out.parents or out in root.parents:
        p.error("input and output trees must be separate")
    out.mkdir(parents=True, exist_ok=True)
    summary = restore(out) if args.restore else organize(root, work, out, args.rule, args.query)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
