#!/usr/bin/env python3
"""Ground a human/agent review in the source, render it, then audit the delivery."""
import argparse
import bisect
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from index_manuscript import (build_index, collect_signals, contract_fields, digest,
                              load_json, save)

FACETS = dict(design="研究设计", variables="变量定义", statistics="统计方法",
              sample_size="样本量与效能", reporting="结果报告")
RULES = {
    "factual_or_numerical_error": ({"critical", "major", "minor"}, {"confirmed"}),
    "methodological_flaw": ({"critical", "major", "minor"}, {"confirmed"}),
    "reporting_gap": ({"major", "minor"}, {"confirmed"}),
    "insufficient_evidence": ({"none"}, {"needs_review", "not_applicable"}),
    "improvement_suggestion": ({"minor", "none"}, {"confirmed"}),
    "verified_sound": ({"none"}, {"pass"}),
}
STANDARD = {"case_id", "status", "uncertainties", "changes", "findings", "evidence",
            "unchecked", "sources", "numeric_review", "source_review"}


def filled(x):
    return isinstance(x, str) and bool(x.strip())


def requested(case):
    keys = []
    for field in ("review_facets", "required_facets"):
        value = case.get(field, [])
        if isinstance(value, dict):
            value = list(value)
        if isinstance(value, list):
            for v in value:
                if isinstance(v, dict):
                    v = v.get("id") or v.get("name") or v.get("facet")
                if filled(v) and v not in keys:
                    keys.append(v)
    return keys


def initialize(out, case):
    path = out / "review.json"
    fields = contract_fields(case.get("output_contract", {}))
    if not path.exists():
        draft = dict(case_id=case["case_id"], status="partial", findings=[],
                     unchecked={f: "尚未审查" for f in [*FACETS, *requested(case)]},
                     uncertainties=["尚未完成原文审查"], changes=["建立审查清单"],
                     numeric_review={}, result_fields={k: None for k in fields if k not in STANDARD})
        save(path, draft)
        if not (out / "result.json").exists():
            # A recoverable, explicitly incomplete checkpoint, never a successful audit.
            save(out / "result.json", {**{k: None for k in fields}, **draft, "evidence": []})
    print(json.dumps(dict(draft=str(path), fields=list(fields), checks=requested(case)),
                     ensure_ascii=False))


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def check_field(value, spec, key, errors):
    """Validate explicit schema constraints only, never infer prose requirements."""
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    kind = spec.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    types = dict(string=(str,), number=(int, float), integer=(int,), boolean=(bool,),
                 array=(list,), object=(dict,), null=(type(None),))
    if kinds and all(isinstance(k, str) and k in types for k in kinds):
        if not any(type(value) in types[k] for k in kinds):
            errors.append(f"{key} 类型应为 {kind}")
    if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
        errors.append(f"{key} 不在约定枚举内")
    if isinstance(value, dict):
        for sub in spec.get("required", []) if isinstance(spec.get("required"), list) else []:
            if isinstance(sub, str) and sub not in value:
                errors.append(f"缺字段 {key}.{sub}")
        props = spec.get("properties")
        if isinstance(props, dict):
            for sub in props.keys() & value.keys():
                check_field(value[sub], props[sub], f"{key}.{sub}", errors)
    elif isinstance(value, list):
        if isinstance(spec.get("minItems"), int) and len(value) < spec["minItems"]:
            errors.append(f"{key} 长度不足")
        for i, item in enumerate(value):
            check_field(item, spec.get("items"), f"{key}[{i}]", errors)


def check_contract(result, case, errors):
    if not isinstance(result, dict):
        errors.append("result.json 须为对象")
        return
    if canonical(result.get("case_id")) != canonical(case["case_id"]):
        errors.append("result.json 的 case_id 不符")
    fields = contract_fields(case.get("output_contract", {}))
    for key in sorted(set(fields) | {"status", "evidence", "uncertainties"}):
        if key not in result or result[key] is None or (isinstance(result[key], str)
                                                       and not result[key].strip()):
            errors.append(f"output_contract 缺字段或空值 {key}")
        else:
            check_field(result[key], fields.get(key), key, errors)


def normalized(text, join=False):
    """Keep original offsets. Never drop numeric signs, change case or round figures."""
    chars, offsets = [], []
    for m in re.finditer(r"(?<=[A-Za-z])[-‐‑][ \t]*\n\s*(?=[A-Za-z])|\s+|.", text):
        s = m[0]
        if len(s) > 1 and s[0] in "-‐‑":
            s = "" if join else "-"
        elif s.isspace():
            left = text[m.start()-1:m.start()]
            right = text[m.end():m.end()+1]
            if left and right and (left in "=<>≤≥" or right in "=<>≤≥%％"
                                   or ("\u4e00" <= left <= "\u9fff" and "\u4e00" <= right <= "\u9fff")):
                continue
            s = " "
        elif s == "\u00ad":
            continue
        elif s in "‐‑":
            s = "-"
        if s:
            chars.append(s)
            offsets.append(m.start())
    offsets.append(len(text))
    return "".join(chars), offsets


def locate(page, loc, quote):
    text = page["text"]
    breaks = [m.start() for m in re.finditer("\n", text)]
    for mode in ("exact", "whitespace_hyphen", "dehyphenated"):
        if mode == "exact":
            body, offsets, needle = text, range(len(text)+1), quote
        else:
            body, offsets = normalized(text, mode == "dehyphenated")
            needle = normalized(quote, mode == "dehyphenated")[0]
        if not needle.strip():
            break
        matches = {}
        pos = body.find(needle)
        while pos >= 0:
            a, b = offsets[pos], offsets[pos + len(needle)]
            if (needle[0].isdigit() and a and text[a-1] in "0123456789.−-"
                    or needle[-1].isdigit() and re.match(r"\d|\.\d|[eE][+-]?\d", text[b:b+3])):
                pos = body.find(needle, pos+1)
                continue
            first = bisect.bisect_right(breaks, a) + 1
            last = bisect.bisect_right(breaks, b-1) + 1
            if loc.get("line", first) == first and loc.get("end_line", last) == last:
                matches[first] = (first, last, mode, text[a:b])
                if len(matches) > 1:
                    raise ValueError("引文跨行重复，须指定起始 line")
            pos = body.find(needle, pos+1)
        if matches:
            return next(iter(matches.values()))
    raise ValueError("引文在所标页/行未命中，请核查逐字引文、文件、页码和行号")


def ground(anchor, pages):
    if not isinstance(anchor, dict) or not isinstance(anchor.get("location"), dict):
        raise ValueError("location 应含 source 和 page")
    loc, quote = anchor["location"], anchor.get("verbatim_quote")
    if not filled(quote):
        raise ValueError("缺 verbatim_quote")
    source, num = loc.get("source"), loc.get("page")
    if not filled(source) or type(num) is not int or (source, num) not in pages:
        raise ValueError(f"无此文件或物理页 {source} p{num}")
    if any(type(loc[k]) is not int for k in ("line", "end_line") if k in loc):
        raise ValueError("行号须为整数")
    page = pages[source, num]
    first, last, mode, raw = locate(page, loc, quote.strip())
    section = page["start_section"]
    for h in page["sections"]:
        if h["line"] <= first:
            section = h["title"]
    if "section" in loc and (not filled(loc["section"]) or loc["section"] != section):
        raise ValueError(f"节名不符，索引节名为 {section!r}")
    for key, pattern in (("table", r"表|tab"), ("figure", r"图|fig")):
        labels = [ref["label"] for ref in page["refs"] if re.search(pattern, ref["label"], re.I)]
        if key in loc and loc[key] not in labels:
            raise ValueError(f"{key} 在本页未检出，核对表图标签")
    return dict(location=dict(loc, line=first, end_line=last), verbatim_quote=quote,
                match=mode, source_text=raw)


def verify_rows(review, pages, errors):
    findings, unchecked = review.get("findings"), review.get("unchecked", {})
    if not isinstance(findings, list) or not isinstance(unchecked, dict):
        raise ValueError("findings 须为数组，unchecked 须为检查项到原因的对象")
    evidence, ids, covered = [], set(), set()
    for i, row in enumerate(findings, 1):
        if not isinstance(row, dict):
            errors.append(f"第 {i} 条须为对象")
            continue
        rid = row.get("id", f"R{i}")
        if not filled(rid) or rid in ids:
            errors.append(f"第 {i} 条编号缺失或重复")
            continue
        ids.add(rid)
        row["id"] = rid
        for key in ("facet", "finding_type", "severity", "evidence_and_rationale",
                    "actionable_revision", "verification_status"):
            if not filled(row.get(key)):
                errors.append(f"{rid} 缺字段 {key}")
        facet = row.get("facet")
        if not filled(facet) or facet not in FACETS:
            errors.append(f"{rid} 未使用五面内码 facet")
        else:
            covered.update([facet, FACETS[facet]])
        check = row.get("check", [])
        if filled(check):
            check = [check]
        if isinstance(check, list) and all(map(filled, check)):
            covered.update(check)
        else:
            errors.append(f"{rid} check 须为原检查项名或其数组")
        kind, severity = row.get("finding_type"), row.get("severity")
        status = row.get("verification_status")
        if filled(kind) and filled(severity) and filled(status):
            levels, states = RULES.get(kind, (set(), set()))
            if severity not in levels or status not in states:
                errors.append(f"{rid} finding_type、severity、verification_status 冲突")
            if kind == "factual_or_numerical_error" and severity == "minor" and (
                    row.get("reversal") or re.search(r"(?:事实|结论|方向|效应|正负)(?:完全)?(?:反转|颠倒)|"
                                                     r"\brevers(?:al|es|ed)\b",
                                                     str(row.get("evidence_and_rationale")), re.I)):
                errors.append(f"{rid} 事实反转不应标 minor")
        support = row.get("support", [])
        if not isinstance(support, list):
            errors.append(f"{rid} support 应为证据数组")
            support = []
        for j, anchor in enumerate([row, *support]):
            try:
                evidence.append(dict(id=rid, anchor=j, **ground(anchor, pages)))
            except ValueError as exc:
                errors.append(f"{rid} 证据 {j} {exc}")
    return evidence, covered


def verify_inputs(index, case_path, index_dir):
    """Re-extract to detect edits to either raw files or the indexed text."""
    root = case_path.resolve().parent
    current = build_index(root, index_dir.resolve())
    if current != index or digest(case_path.read_bytes()) != current["case_sha256"]:
        raise ValueError("输入清单、case.json、task.md、原文、解析方式或索引已变动，需重建索引")
    pages, sources = {}, []
    for doc in index["documents"]:
        source = doc["source"]
        sources.append({k: v for k, v in doc.items() if k != "pages"})
        for page in doc["pages"]:
            pages[source, page["page"]] = page
    return pages, sources


def build_result(review, case, index, pages, sources, audit):
    errors = audit["errors"]
    if not isinstance(review, dict) or canonical(review.get("case_id")) != canonical(case["case_id"]):
        raise ValueError("review.json 缺少或错用 case_id")
    status = review.get("status")
    limits = review.get("uncertainties")
    if not isinstance(limits, list) or not all(map(filled, limits)):
        raise ValueError("uncertainties 须为说明字符串数组")
    changes = review.get("changes", [])
    if not isinstance(changes, list) or not all(map(filled, changes)):
        raise ValueError("changes 须为修改说明数组")
    if status not in ("complete", "partial", "failed"):
        errors.append("status 应为 complete、partial 或 failed")
    evidence, covered = verify_rows(review, pages, errors)
    audit["evidence"] = evidence
    rows = review["findings"]
    unchecked = review.get("unchecked", {})
    if not all(filled(k) and filled(v) for k, v in unchecked.items()):
        errors.append("未检查项须说明原因")
    facets = {row["facet"] for row in rows if isinstance(row, dict) and filled(row.get("facet"))}
    audit["coverage"] = {}
    for key in [*FACETS, *requested(case)]:
        present = key in (facets if key in FACETS else covered)
        audit["coverage"][key] = ("reviewed" if present else
                                  "unchecked" if key in unchecked else "missing")
    for key, state in audit["coverage"].items():
        if state == "missing":
            errors.append(f"漏审 {key}，补证据或注明未检查原因")
        if state == "reviewed" and key in unchecked:
            errors.append(f"{key} 既已审查又列为未检查")
    waiting = any(isinstance(r, dict) and r.get("verification_status") == "needs_review"
                  for r in rows)
    explanation = review.get("source_review", "")
    if (not rows or waiting or unchecked or (index["warnings"] and not filled(explanation))
            or any(w["code"] in {"no_documents", "pdf_unreadable", "no_text", "unreadable"}
                   for w in index["warnings"])):
        if status == "complete":
            errors.append("存在材料限制、待复核或未检查项，须标 partial 并说明限制")
    if status != "complete" and not limits:
        errors.append("非完整交付须在 uncertainties 说明缺失、影响及恢复办法")
    notes = review.get("numeric_review", {})
    checks = audit["numeric_checks"]
    keys = {v["id"] for v in checks}
    if not isinstance(notes, dict) or not all(k in keys and filled(v) for k, v in notes.items()):
        errors.append("numeric_review 须用现有 N 编号对应处置说明")
        notes = {}
    audit["unannotated_checks"] = [v["id"] for v in checks if v["id"] not in notes]
    extras = review.get("result_fields", {})
    if not isinstance(extras, dict) or STANDARD.intersection(extras):
        raise ValueError("result_fields 应只含个案扩展字段，不能覆盖标准证据或状态")
    result = dict(case_id=case["case_id"], status=status, findings=rows, evidence=evidence,
                  sources=sources, uncertainties=limits, unchecked=unchecked, changes=changes,
                  source_review=explanation, numeric_review=notes)
    for name, value in extras.items():
        # Explicit reuse in contracts that use different names for the same array.
        if isinstance(value, str) and value in ("$findings", "$evidence"):
            value = result[value[1:]]
        result[name] = value
    check_contract(result, case, errors)
    return result


def render(result, audit):
    def display(x):
        return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    rows, refs = result["findings"], result["evidence"]
    lines = [f"# 方法与统计审查单 · {display(result['case_id'])}", "",
             f"**{result['status']}** · {len(rows)} 项审查 · {len(refs)} 次引文核验", ""]
    if filled(result.get("summary")):
        lines.extend([display(result["summary"]), ""])
    lines.extend(["## 检查范围", ""])
    for facet, state in audit["coverage"].items():
        lines.append(f"- {display(FACETS.get(facet, facet))} · {state}")
    lines.extend(["", "## 逐项答复", ""])
    for row in rows:
        rid = row["id"]
        check = row.get("check", "")
        label = "、".join(check) if isinstance(check, list) else check
        lines.extend([f"### {display(rid)} · {FACETS[row['facet']]} {display(label)}", "",
                      f"**{row['severity']}** · {row['finding_type']} · {row['verification_status']}", ""])
        for ev in refs:
            if ev["id"] != rid:
                continue
            loc = ev["location"]
            where = f"{loc['source']} · p{loc['page']} L{loc['line']}–{loc['end_line']}"
            for key in ("section", "table", "figure"):
                if key in loc:
                    where += " · " + loc[key]
            lines.extend([display(where) + " · " + ev["match"], "",
                          "> " + display(ev["source_text"]).replace("\n", "\n> "), ""])
        lines.extend(["**判断与影响**　" + display(row["evidence_and_rationale"]), "",
                      "**修订与验收**　" + display(row["actionable_revision"]), ""])
    lines.extend(["## 限制与未检查项", ""])
    for x in result["uncertainties"]:
        lines.append("- " + display(x))
    for key, reason in result["unchecked"].items():
        lines.append(f"- {display(key)} · {display(reason)}")
    for w in audit["warnings"]:
        lines.append(f"- {display(w['source'])} p{w.get('page') or '—'} · {display(w['detail'])}")
    if result["source_review"]:
        lines.append(display(result["source_review"]))
    elif not (result["uncertainties"] or audit["warnings"] or result["unchecked"]):
        lines.append("本次范围内无未决项。")
    lines.extend(["", "## 数值复算线索（须核对口径）", ""])
    if not audit["numeric_checks"]:
        lines.append("自动规则未提示数值冲突。人工核对范围见逐项答复与限制。")
    for flag in audit["numeric_checks"]:
        decision = result["numeric_review"].get(flag["id"], "未记录人工处置，不能据此判错")
        lines.extend([f"- {flag['id']} · {display(flag['source'])} p{flag['page']} L{flag['line']} · "
                      f"{display(flag['reason'])} {display(decision)}"])
    lines.extend(["", "## 来源 SHA-256 与变更", ""])
    for src in result["sources"]:
        lines.append(f"- {display(src['source'])} · {src.get('sha256', '无法读取')}")
    for x in result["changes"]:
        lines.append("- " + display(x))
    return "\n".join(lines) + "\n"


def run(args, audit):
    out, review_path = args.out, args.review
    case = load_json(args.case)
    if not isinstance(case, dict) or case.get("case_id") in (None, ""):
        raise ValueError("case.json 缺 case_id")
    if args.init:
        initialize(out, case)
        return
    index = load_json(args.index)
    review = load_json(review_path)
    errors = audit["errors"]
    pages, sources = verify_inputs(index, args.case, args.index.parent)
    checks = collect_signals(index["documents"])["checks"]
    audit.update(case_id=case["case_id"], warnings=index["warnings"], numeric_checks=checks,
                 contract_fields=list(contract_fields(case.get("output_contract", {}))),
                 sha256={p.name: digest(p.read_bytes()) for p in (args.case, args.index, review_path)})
    result = build_result(review, case, index, pages, sources, audit)
    result_path, report_path = out / "result.json", out / "review_report.md"
    if errors:
        return
    report = render(result, audit)
    if args.merge:
        save(result_path, result)
        save(report_path, report)
    else:
        actual = load_json(result_path)
        check_contract(actual, case, errors)
        if canonical(result) != canonical(actual):
            errors.append("result.json 与审查单或原始证据不一致")
        if report_path.read_bytes() != report.encode("utf-8"):
            errors.append("review_report.md 与复算版本不一致")
    for p in (result_path, report_path):
        audit["sha256"][p.name] = digest(p.read_bytes())
    previous_path = out / "review_audit.json"
    if not args.merge:
        previous = load_json(previous_path)
        if canonical(previous) != canonical(dict(audit, ok=True)):
            errors.append("与上次成功审计存档不一致，查明改动后重跑 --merge")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--review", type=Path)
    ap.add_argument("--case", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--merge", action="store_true", help="validate, build result and report")
    mode.add_argument("--init", action="store_true", help="start an incomplete review if absent")
    args = ap.parse_args()
    if not args.init and not args.index:
        ap.error("审计需要 --index")
    args.out.mkdir(parents=True, exist_ok=True)
    args.review = args.review or (args.out / "review.json")
    audit = dict(errors=[], ok=False)
    try:
        run(args, audit)
        if args.init:
            return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        audit["errors"].append(f"{type(exc).__name__} · {exc}")
    audit["ok"] = not audit["errors"]
    save(args.out / "review_audit.json", audit)
    print(json.dumps({key: audit[key] for key in ("ok", "errors", "unannotated_checks")
                      if key in audit}, ensure_ascii=False))
    return 0 if audit["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
