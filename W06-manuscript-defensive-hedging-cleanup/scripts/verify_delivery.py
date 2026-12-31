"""Read a DW02 delivery. Write diagnostics exclusively to the work directory."""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
from inspect_manuscript_hedging import (ADVICE, LIMIT, NEGATIVE, boundary_topics,
                                       candidates, intervals, lock_candidates, quantities,
                                       read_inputs, sentences, write_report)


CODES = ("success", "partial", "unable_to_determine", "refused", "failed")
REQUIRED = ("case_id", "result", "evidence", "changes", "status", "uncertainties")
OMISSION = re.compile(
    r"(?:其余|剩余|其他|其它|后续|下文|余下)(?:的)?(?:段落|部分|正文|内容|文本|章节|各段|段)?"
    r"(?:均|全部)?(?:同(?:上|原文|原稿)|与原[文稿](?:相同|一致)|照旧|略去|省略|从略|不作修改|"
    r"保持(?:原样|原文|不变)|沿用原文)|(?:全文|正文|其余段落|其余部分|此处|下文)(?:略[。！\s]*$|从略|见附件|省略|不变)|"
    r"(?:rest|remainder) (?:of .+? )?(?:unchanged|omitted)", re.I)
STUB = re.compile(
    r"[ \t\r\n\[\]（）()【】<>{}*#…。.：:~-]*(?:(?:完整|修订后?的?|最终|修改后?的?)*"
    r"(?:正文|稿件|全文|修订稿)|同(?:上|原文)|略|省略|见(?:上文|附件)|待(?:补充|填写|完善|修订)|占位(?:符)?|"
    r"TODO|TBD|placeholder|insert .+ here)?[ \t\r\n\[\]（）()【】<>{}*#…。.：:~-]*", re.I)


def blank(value):
    return not isinstance(value, str) or not value.strip()


def invalid_constant(value):
    raise ValueError(f"Illegal JSON constant {value}")


def load_result(path, errors):
    try:
        raw = path.read_bytes()
        obj = json.loads(raw.decode("utf-8-sig"), parse_constant=invalid_constant)
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(dict(code="invalid_json", detail=str(exc)))
        return {}, None
    if not isinstance(obj, dict):
        obj = {}
    missing = [k for k in REQUIRED if k not in obj]
    for k, required in (("result", ("text",)), ("status", ("code", "reason"))):
        block = obj.get(k)
        if k in obj:
            missing.extend(f"{k}.{sub}" for sub in required
                           if not isinstance(block, dict) or sub not in block)
    if missing:
        errors.append(dict(code="missing_keys", keys=missing))
    if "case_id" in obj and (obj["case_id"] is None or not str(obj["case_id"]).strip()):
        errors.append(dict(code="missing_case_id"))
    result = obj.get("result")
    if isinstance(result, dict) and "text" in result:
        text = result["text"]
        if blank(text) or STUB.fullmatch(text) or OMISSION.search(text):
            errors.append(dict(code="empty_or_placeholder_text"))
    status = obj.get("status")
    if isinstance(status, dict) and "code" in status and status["code"] not in CODES:
        errors.append(dict(code="invalid_status", allowed=list(CODES)))
    return obj, hashlib.sha256(raw).hexdigest()


def check_metadata(obj, data, warnings):
    if data["case_id"] is not None and obj["case_id"] != data["case_id"]:
        warnings.append(dict(code="case_mismatch", expected=data["case_id"]))
    status = obj["status"]
    if status["code"] != "success" and blank(status["reason"]):
        warnings.append(dict(code="missing_reason", detail="非成功状态须说明实际原因。"))
    for key in ("changes", "uncertainties", "evidence"):
        if not isinstance(obj[key], list):
            warnings.append(dict(code="expected_array", key=key))
    known = {key for m in data["materials"] for key in m["ids"]}
    evidence = obj["evidence"]
    if not evidence:
        warnings.append(dict(code="empty_evidence"))
    if isinstance(evidence, list):
        for i, row in enumerate(evidence):
            if not isinstance(row, dict) or blank(row.get("supports")):
                warnings.append(dict(code="missing_support", index=i))
            ident = row.get("material_id") if isinstance(row, dict) else None
            if not isinstance(ident, str) or ident not in known:
                warnings.append(dict(code="unknown_material_id", index=i, known=sorted(known)))


def normal(value):
    value = unicodedata.normalize("NFKC", value).replace("−", "-")
    return "".join(value.split()).replace("<=", "≤").replace(">=", "≥")


def span_key(parts):
    return tuple(map(normal, parts))


def check_content(data, text, warnings):
    # Compare unique values, not repetition counts. One sound boundary may
    # replace several identical ones, and intervals must still occur as pairs.
    found = set(map(normal, quantities(text)))
    spans = {span_key(parts) for _, parts in intervals(text)}
    lost, lost_spans = {}, {}
    had_limit = had_negative = had_advice = False
    supported_topics = set()
    for lock in lock_candidates(data):
        if lock["text"] not in text:
            warnings.append(dict(code="review_lock", **lock))
    for m in data["materials"]:
        if m["role"] == "instructions":
            continue
        path = m["path"]
        source = data["files"][path]
        if m["role"] == "original" and normal(source) == normal(text):
            warnings.append(dict(code="unchanged", path=path,
                                 detail="如原稿准确或受锁定，核实后可原样保留。"))
        for pos, sentence in sentences(source):
            loc = f"{path}#{pos}"
            for value in quantities(sentence):
                if normal(value) not in found:
                    lost.setdefault(normal(value), []).append(loc)
            for value, parts in intervals(sentence):
                if span_key(parts) not in spans:
                    lost_spans.setdefault(value, []).append(loc)
            tags = boundary_topics(sentence)
            if m["role"] == "evidence":
                supported_topics.update(tags)
            had_limit |= bool(tags or LIMIT.search(sentence))
            had_negative |= bool(NEGATIVE.search(sentence))
            had_advice |= m["role"] == "original" and bool(ADVICE.search(sentence))
    if lost:
        warnings.append(dict(code="missing_numbers", values=lost))
    if lost_spans:
        warnings.append(dict(code="missing_intervals", values=lost_spans))
    kept_topics = set(boundary_topics(text))
    if had_limit and not (kept_topics or LIMIT.search(text)):
        warnings.append(dict(code="boundaries_lost", detail="复核设计、适用条件与推断范围。"))
    elif supported_topics - kept_topics:
        warnings.append(dict(code="review_boundaries", topics=sorted(supported_topics - kept_topics)))
    if had_negative and not NEGATIVE.search(text):
        warnings.append(dict(code="review_negative", detail="核对阴性结果及统计含义。"))
    if had_advice and not ADVICE.search(text):
        warnings.append(dict(code="review_advice", detail="核对具体后续建议，空泛展望可删。"))

    findings = []
    repeated = Counter()
    for pos, sentence in sentences(text):
        if LIMIT.search(sentence) or boundary_topics(sentence):
            repeated[sentence] += 1
        for kind, hits in candidates(sentence):
            findings.append(dict(loc=pos, kind=kind, hits=hits))
    duplicates = [s for s, count in repeated.items() if count > 1]
    if findings or duplicates:
        warnings.append(dict(code="residual_hedging", hits=findings, repeated=duplicates,
                             detail="逐句判断有无依据及是否可编辑，勿按词删除。"))


def verify(output, case):
    errors, warnings = [], []
    obj, digest = load_result(output / "result.json", errors)
    if not errors:
        data = read_inputs(case.parent, case.name)
        if data["issues"]:
            warnings.append(dict(code="input_issues", details=data["issues"]))
        check_metadata(obj, data, warnings)
        text = obj["result"]["text"]
        check_content(data, text, warnings)
        try:
            mirror = (output / "revised_manuscript.md").read_text(encoding="utf-8-sig")
            if text.replace("\r\n", "\n").rstrip("\n") != mirror.rstrip("\n"):
                warnings.append(dict(code="mirror_mismatch"))
        except (OSError, UnicodeError) as exc:
            warnings.append(dict(code="mirror_unavailable", detail=str(exc)))
    return dict(ok=not errors, result_sha256=digest, errors=errors, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Read-only delivery directory")
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    output, case, work = args.out.resolve(), args.case.resolve(), args.work.resolve()
    if any(work == root or root in work.parents for root in (output, case.parent)):
        parser.error("Use a separate work directory outside input and output.")
    report = verify(output, case)
    write_report(work, "delivery_check.json", report)
    print(json.dumps({key: [x["code"] for x in report[key]] for key in ("errors", "warnings")}))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
