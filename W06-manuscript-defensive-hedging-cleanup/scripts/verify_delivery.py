"""Read the frozen inventory and both DW02 deliverables. Report only on stdout."""
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
from inspect_manuscript_hedging import FLAGS, VAL, blocks, facts, inventory, paths, sentences

CODES = ("success", "partial", "unable_to_determine", "refused", "failed")
KEYS = ("case_id", "result", "evidence", "changes", "status", "uncertainties")
STUB = re.compile(
    r"…|\.{3,}|(?:其余|其他|剩余|后续|下文|此处|余下)(?:段落|部分|内容|正文|段)?(?:均|全部)?"
    r"(?:同原[稿文]|与原[稿文](?:相同|一致)|保持不变|照旧|省略|从略|略|同上)|"
    r"(?im:^[#\s>*【(\[（<\-]*(?:(?:完整|最终|修订后?|修改后?)*(?:正文|稿件|全文|修订稿)|略|同原文|见附件|"
    r"占位符?|同上|省略|待(?:补充|填写|完善)|TODO|TBD|placeholder|insert .+ here)[。>*】)\]）\s.]*$)|"
    r"(?im:^[#\s>*【\[]*(?:主要)?(?:修改说明|改动说明|改动清单|修改清单|修订说明|主要改动|"
    r"主要修改|改动记录|修改记录|修订记录|修订清单|改动列表|编者按|changes|change log|editor's note)[ *】\]]*(?:[:：]|$))|"
    r"(?i:\b(?:TODO|TBD|placeholder)\b|rest of (?:the )?(?:text|manuscript) (?:unchanged|omitted))")


def invalid(s):
    raise ValueError(s)


def blank(s):
    return not isinstance(s, str) or not s.strip()


def contract(output):
    try:
        obj = json.loads((output / "result.json").read_bytes().decode("utf-8-sig"), parse_constant=invalid)
    except (OSError, ValueError, RecursionError):
        return {}, ["invalid_json"]
    if not isinstance(obj, dict):
        return {}, ["expected_json_object"]
    errors = ["missing:" + key for key in KEYS if key not in obj]
    if "case_id" in obj and blank(obj["case_id"]) and type(obj["case_id"]) is not int:
        errors.append("missing_case_id")
    status = obj.get("status")
    if not isinstance(status, dict) or status.get("code") not in CODES:
        errors.append("invalid_status")
    elif status["code"] != "success" and blank(status.get("reason")):
        errors.append("missing_reason")
    result = obj.get("result")
    text = result.get("text") if isinstance(result, dict) else None
    if blank(text) or STUB.search(text):
        errors.append("empty_placeholder_or_notes")
    else:
        try:
            if (output / "revised_manuscript.md").read_bytes() != text.encode("utf-8"):
                errors.append("mirror_mismatch")
        except (OSError, UnicodeError):
            errors.append("mirror_unavailable")
    return obj, errors


def normal(value):
    v = "".join(unicodedata.normalize("NFKC", value).split()).replace("−", "-")
    return v.replace("<=", "≤").replace(">=", "≥").replace("p", "P").lstrip("=")


def interval(value):
    m = re.search(rf"({VAL})\s*(±|\+/-|至|到|to|[,，−–—~～-])\s*({VAL})", value, re.I)
    if m:
        return (normal(m[1]), "±" if m[2] in ("±", "+/-") else ":", normal(m[3]))
    return normal(value)


def locked(data, path):
    source = data["files"][path]
    spans = data["paragraphs"][path]
    for key in data["editing"]["protected"][path]:
        if key in spans:
            yield key, source[slice(*spans[key])]
        elif key == "title":
            yield key, source.strip().splitlines()[0]
        else:
            yield key, list(sentences(source))[0 if key == "first" else -1]


def review(obj, data):
    warnings = []

    def warn(code, items):
        if items:
            warnings.append({"code": code, "items": list(dict.fromkeys(items))[:4]})

    if data["case_id"] and obj["case_id"] != data["case_id"]:
        warn("case_mismatch", [str(data["case_id"])])
    known = {i for m in data["materials"] if data["files"].get(m["path"], "").strip() for i in m["ids"]}
    rows = obj["evidence"]
    if isinstance(rows, list):
        ids = [str(row.get("material_id", "")) if isinstance(row, dict) else "" for row in rows]
        warn("unknown_material_id", [x for x in ids if x not in known])

    text = obj["result"]["text"]
    draft = data["paragraphs"]
    protect = [pair for path in draft for pair in locked(data, path)]
    parts = {p: m[0] for p, m in blocks(text)}
    warn("review_lock", [k for k, s in protect if
                         (parts.get(k) != s if k.startswith("P") else s not in text)])
    revised = [facts(s) for part in parts.values() for s in sentences(part)]
    anchors = data["fact_and_boundary_anchors"]
    source = [row for path in draft for row in anchors[path].values()]

    def values(rows, key):
        return [v for row in rows for v in row.get(key, [])]

    # Background tables need not be imported into a discussion.
    numbers = set(map(normal, values(revised, "numbers")))
    missing = [n for n in values(source, "numbers") if normal(n) not in numbers]
    if missing:
        warn("missing_numbers", missing)
    else:
        spans = set(map(interval, values(revised, "intervals")))
        warn("missing_intervals", [v for v in values(source, "intervals") if interval(v) not in spans])
        units = set(map(normal, values(revised, "units")))
        warn("missing_units", [v for v in values(source, "units")
                               if normal(v) not in units and v[-1] not in "名人例个块项次间"])

    limits = set(values(source, "boundaries"))
    record = [row for path in anchors if path not in draft for row in anchors[path].values()]
    if record:
        limits &= set(values(record, "boundaries"))
    warn("review_boundaries", sorted(limits - set(values(revised, "boundaries"))))
    if any(r.get("negative") for r in source) and not any(r.get("negative") for r in revised):
        warn("review_negative", ["核对阴性结果"])
    hits = []
    for p, part in parts.items():
        for key, phrase in protect:
            if key == p or not key.startswith("P"):
                part = part.replace(phrase, "")
        for s in sentences(part):
            if FLAGS["stacked_hedges"].search(s) or (
                    FLAGS["inflated_denial"].search(s)
                    and not re.search("外推|排除|混杂|偏倚|extrapolat|confound", s, re.I)):
                hits.append(f"{p} {s[:36]}")
    warn("residual_hedging", hits)
    return warnings


def main():
    args = paths("--out")
    obj, errors = contract(args["--out"])
    warnings = []
    if not errors:
        try:
            data = json.loads((args.get("--work", Path("/app/work")) / "hedging_inventory.json").read_bytes())
        except (OSError, ValueError):
            data = inventory(args.get("--case", Path("/input/case.json")).parent)
        warnings = review(obj, data)
    print(json.dumps(dict(errors=errors, warnings=warnings), ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
