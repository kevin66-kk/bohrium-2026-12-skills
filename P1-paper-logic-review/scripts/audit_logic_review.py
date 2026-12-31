#!/usr/bin/env python3
"""Bind an agent's logic review to the source, then render or independently verify it."""
import argparse
import hashlib
import html
import json
import re
import sys
from collections import Counter
from pathlib import Path


FACETS = ("事实核验", "引用支持", "方法设计", "统计报告", "论证链", "学术规范")
ROLES = {"author_claim", "cited_view", "hypothesis_or_control", "limitation"}
ISSUES = {"logical_contradiction", "overclaiming_beyond_evidence", "causal_leap",
          "cross_section_mismatch", "citation_support_gap", "insufficient_evidence"}
TYPES = ISSUES | {"verified_consistent", "needs_review"}
PAIRS = {"cross_section_mismatch", "logical_contradiction", "citation_support_gap"}
AXES = ("affects_main_claim", "fixable_by_rewriting", "affects_reproducibility")
STATUSES = {"complete", "partial", "needs_review", "failed"}
STATUS_ALIASES = {"complete": ("completed", "ok", "success"),
                  "partial": ("incomplete", "needs_review"),
                  "needs_review": ("partial", "incomplete"), "failed": ("error",)}
RESULT = "result.json"
REPORT = "logic_review_report.md"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def substantive(value, size=1):
    return (isinstance(value, str) and len(re.sub(r"[\W_]", "", value)) >= size
            and value.strip().lower() not in {"todo", "tbd", "n/a", "null", "待填", "略"})


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 存在重复键")
    return obj


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=lambda v: require(False, f"非法 JSON 数值 {v}"))
    require(isinstance(data, dict), f"{path.name} 顶层须为对象")
    return data


def encode(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf8")


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def facets(case):
    names = dict.fromkeys(FACETS)
    for part in (case, case.get("task"), case.get("requirements")):
        if not isinstance(part, dict):
            continue
        for key in ("review_facets", "required_facets", "check_items", "facets"):
            items = part.get(key)
            if isinstance(items, (list, dict)):
                for item in items:
                    if isinstance(item, dict):
                        item = next((item[k] for k in ("id", "facet_id", "name", "facet")
                                     if substantive(item.get(k))), None)
                    if substantive(item):
                        names[item] = None
    return list(names)


def field_specs(contract):
    """Extract required keys from field lists, name maps and object schemas."""
    if isinstance(contract, str):
        if contract.strip().startswith(("{", "[")):
            return field_specs(json.loads(contract, object_pairs_hook=unique))
        contract = [x.strip() for x in re.split(r"[,，\n]", contract) if x.strip()]
    if isinstance(contract, list):
        fields = {}
        for item in contract:
            if isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if not name:
                    fields.update(field_specs(item))
                    continue
            else:
                name = item
            require(substantive(name), "output_contract 字段名无效")
            fields[name] = item if isinstance(item, dict) else {}
        return fields
    require(isinstance(contract, dict), "无法识别 output_contract，逐项核对原任务")
    fields = {}
    for k in ("required", "required_fields", "fields", "output_fields"):
        if isinstance(contract.get(k), (dict, list)):
            fields.update(field_specs(contract[k]))
    props = contract.get("properties")
    if isinstance(props, dict):
        keys = contract.get("required", props)
        fields.update({k: props.get(k, {}) for k in keys})
    if fields or isinstance(props, dict):
        return fields
    return contract


def validate_field(value, spec, name):
    require(value is not None and (not isinstance(value, str) or substantive(value)),
            f"{name} 为空或占位")
    if not isinstance(spec, dict):
        return
    expected = spec.get("type")
    kinds = {"array": list, "object": dict, "integer": int, "number": (int, float),
             "boolean": bool, "string": str}
    if isinstance(expected, str) and expected in kinds:
        require(isinstance(value, kinds[expected]) and
                (expected == "boolean" or not isinstance(value, bool)), f"{name} 应为 {expected}")
    if isinstance(spec.get("enum"), list):
        require(value in spec["enum"], f"{name} 不在允许枚举内")
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        for i, item in enumerate(value):
            validate_field(item, spec["items"], f"{name}[{i}]")
    if isinstance(value, dict) and ("properties" in spec or "required" in spec):
        validate_contract(value, field_specs(spec), name + ".")


def validate_contract(result, specs, prefix=""):
    missing = [prefix + k for k in specs if k not in result]
    require(not missing, "output_contract 缺 " + ", ".join(missing) + "，用 review.contract 补齐")
    for key, spec in specs.items():
        validate_field(result[key], spec, prefix + key)


def index_map(paper, work):
    """Re-read the selected files. A map is not itself evidence of their contents."""
    sys.dont_write_bytecode = True
    from parse_paper import build_map

    root = Path(paper["input_root"]).resolve()
    paths = [s["file"] for s in paper["sources"]]
    fresh = build_map(root, paths, work)
    for key in ("sources", "pages", "sentences", "coverage", "status", "warnings"):
        require(fresh[key] == paper[key], f"原文件、读取环境或索引 {key} 改变，重新建库并复核句号")
    return {s["sentence_id"]: s for s in fresh["sentences"]}


def review_scope(paper, index, review):
    ids = list(index)
    seen = set()
    ranges = review["reviewed_ranges"]
    require(isinstance(ranges, list), "reviewed_ranges 必须是闭区间列表")
    for pair in ranges:
        require(isinstance(pair, list) and len(pair) == 2 and all(x in index for x in pair),
                f"未知句号区间 {pair}")
        lo, hi = (int(x[1:]) for x in pair)
        require(lo <= hi, f"反向区间 {pair}")
        seen.update(ids[lo - 1:hi])
    gaps = list(paper["coverage"]["unchecked"])
    if paper["status"] != "ok" and not gaps:
        gaps.extend(paper["warnings"] or ["源文提取待复核"])
    if not ids and not gaps:
        gaps.append("无可读原句")
    start = None
    for i, sid in enumerate(ids + [None]):
        if sid is not None and sid not in seen:
            if start is None:
                start = sid
        elif start:
            gaps.append(f"未审读 {start}–{ids[i - 1]}")
            start = None
    scope = dict(paper["coverage"], reviewed_ranges=ranges, reviewed_sentences=len(seen),
                 reviewed_sections=dict(Counter(index[s]["section"] for s in ids if s in seen)),
                 unchecked=gaps, warnings=paper["warnings"])
    return seen, scope


def anchor(item, index, seen, expand):
    if isinstance(item, str) and expand and item in index:
        source = index[item]
        item = dict(sentence_id=item, section=source["section"], page=source["page"],
                    quote=source["text"])
    require(isinstance(item, dict), "须给完整定位，或在 --merge 时提供有效句号")
    sid = item.get("sentence_id")
    require(sid in seen, f"句号不存在或不在已读范围 {sid}")
    src = index[sid]
    require(type(item.get("page")) is int and item["page"] == src["page"]
            and item.get("section") == src["section"], f"{sid} page/section 错误")
    for key in ("file", "paragraph"):
        if key in item:
            require(type(item[key]) is type(src[key]) and item[key] == src[key], f"{sid} {key} 错误")
    q = item.get("quote")
    require(isinstance(q, str) and q.strip() and q in src["text"]
            and (q == src["text"] or substantive(q, 4)), f"{sid} quote 非原句连续摘录或过短")
    return dict(item, file=src["file"], paragraph=src["paragraph"])


ACTION = re.compile(r"改为|改写|替换|删去|删除|限于|限定|降为|补[充列报入上引]|增[补加列]|"
                    r"提供|标明|核[实查对验]|调取|索取|查阅|更正|报告|列出|注明|修正|更改|"
                    r"replace|revise|rewrite|restrict|limit|remove|delete|report|add|"
                    r"request|obtain|compare|check|verify|specify|change|clarify|state", re.I)


def check_revision(row, sids):
    text = row.get("revision")
    require(substantive(text, 7), "revision 过短，需定位并写出具体动作")
    targets = set(re.findall(r"(?<![A-Za-z0-9])S\d{3,}(?![A-Za-z0-9])", text))
    require(targets and targets <= set(sids), "revision 须指向本行证据中的句号")
    if row["type"] == "verified_consistent":
        require(re.search(r"保留|维持|无需|不改|retain|keep|no change", text, re.I),
                "一致项应说明保留哪项限定")
        return
    action = ACTION.search(text)
    remainder = re.sub(r"S\d+|建议|加强|完善|补充|相关|更多|相应|论证|逻辑|证据|说明|内容|论述|表述|数据|"
                       r"\b(?:please|more|evidence|support|details?|the|argument|logic|data)\b",
                       "", ACTION.sub("", text), flags=re.I)
    require(action and substantive(remainder, 4), "revision 空泛，给替换句或指出具体证据、指标与动作")


def validate_row(row, index, seen, expand):
    kind = row["type"]
    role = row["role"]
    require(kind in TYPES and role in ROLES, "type 或 role 不在词表内")
    require(row.get("attribution_checked") is True and substantive(row.get("attribution"), 4),
            "须完成 attribution_checked 并解释 attribution")
    require(substantive(row.get("claim"), 3) and substantive(row.get("reasoning"), 6),
            "缺少具体主张或推理依据")
    evidence = row.get("evidence")
    require(isinstance(evidence, list) and evidence, "缺原文 evidence")
    refs = [anchor(e, index, seen, expand) for e in evidence]
    sids = [a["sentence_id"] for a in refs]
    for key in ("quote", "sentence_id", "page", "section", "file", "paragraph"):
        if key in row:
            require(type(row[key]) is type(refs[0][key]) and row[key] == refs[0][key],
                    f"额外字段 {key} 须与第一端相同")
    require(row.get("logic_type", kind) == kind, "logic_type 与 type 不一致")
    if "case_type" in row:
        label = row["case_type"]
        require(substantive(label) and (label not in TYPES or label == kind),
                "case_type 不能替换为另一种内置判定")
    if kind in PAIRS:
        require(len(set(sids)) >= 2 and sids[0] != sids[1], "前两端须为两个不同句号")
        if kind != "citation_support_gap" and refs[0]["file"] != refs[1]["file"]:
            require(substantive(row.get("comparison_basis"), 10),
                    "跨文件矛盾须用 comparison_basis 说明同一研究、版本及口径")
    if kind == "cross_section_mismatch":
        require(refs[0]["section"] != refs[1]["section"], "跨节核对须给不同章节的两端")
    if kind == "citation_support_gap":
        require(refs[0]["file"] != refs[1]["file"] or substantive(row.get("source_note"), 8),
                "引用缺口须给原文献第二端或说明随稿附录的原文来源，否则标 needs_review")
        require(refs[1]["section"] != "References", "参考文献条目不能证明原文内容")
    if kind in ISSUES:
        require(role == "author_claim", "仅作者承担的断言可判缺陷，重查角色")
        n = 2 if kind in {"logical_contradiction", "cross_section_mismatch"} else 1
        for sid in sids[:n]:
            hint = index[sid]["role_hint"]
            if hint != role:
                note = row.get("role_override", {}).get(sid)
                require(substantive(note, 8), f"{sid} 提示 {hint}，确认归属后逐句解释 role_override")
    bits = [row.get(k) for k in AXES]
    require(all(type(v) is bool for v in bits), "三维严重度判据均须为布尔值")
    require(kind in ISSUES or not any(bits), "通过与待核行不分级，三维均填 false")
    score = int(bits[0]) + int(not bits[1]) + int(bits[2])
    expected = {"verified_consistent": "none", "needs_review": "pending"}.get(
        kind, ("low", "medium", "high", "high")[score])
    require(row.get("severity") == expected, f"判据对应 severity={expected}")
    check_revision(row, sids)
    return dict(row, evidence=refs)


def build_result(case, paper, index, review, expand):
    require(type(review.get("case_id")) is type(case["case_id"]) and
            review["case_id"] == case["case_id"], "case_id 与 case.json 不同")
    status = review["status"]
    require(status in STATUSES, "无效 status")
    for key in ("changes", "uncertainties"):
        require(isinstance(review[key], list) and all(substantive(s) for s in review[key]),
                f"{key} 应为非空说明的列表")
    require(review["changes"], "须给实际变更记录 changes")
    if status != "complete":
        require(review["uncertainties"], "部分交付须列具体未核范围、原因和所需材料")
    seen, scope = review_scope(paper, index, review)
    require(isinstance(review["findings"], list), "findings 应为数组")
    rows, errors = {}, []
    for i, row in enumerate(review["findings"], 1):
        fid = row.get("id") if isinstance(row, dict) else None
        try:
            require(substantive(fid) and fid not in rows, "id 缺失或重复")
            rows[fid] = validate_row(row, index, seen, expand)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            errors.append(f"{fid or i} · {exc}")
    require(not errors, "\n".join(errors))
    checks = review["checks"]
    require(isinstance(checks, dict), "checks 应为检查面到行号的字典")
    missing = [name for name in facets(case) if name not in checks]
    require(not missing, f"checks 缺检查面 {missing}")
    linked = set()
    pending = [k for k, v in rows.items() if v["type"] == "needs_review"]
    for name, value in checks.items():
        if isinstance(value, list):
            require(value and all(k in rows for k in value), f"{name} 未关联有效 finding id")
            linked.update(value)
        else:
            require(isinstance(value, dict) and substantive(value.get("reason"), 4)
                    and value.get("status") in {"unchecked", "not_applicable", "needs_review"},
                    f"{name} 须关联行号或说明未核原因")
            if value["status"] != "not_applicable":
                pending.append(name)
    require(linked == rows.keys(), f"checks 未关联审查行 {sorted(rows.keys() - linked)}")
    if status == "complete":
        require(rows and not pending and not scope["unchecked"],
                f"不可标 complete，待复核 {pending}，未读 {scope['unchecked']}")

    findings, evidence = [], []
    for fid, row in rows.items():
        item = dict(row)
        if "case_type" in item:
            item["logic_type"], item["type"] = row["type"], row["case_type"]
        findings.append(item)
        evidence.extend(dict(a, finding_id=fid) for a in row["evidence"])
    result = dict(case_id=case["case_id"], status=status, checks=checks, findings=findings,
                  evidence=evidence, coverage=scope, sources=paper["sources"],
                  changes=review["changes"], uncertainties=review["uncertainties"])
    extra = review.get("contract", {})
    require(isinstance(extra, dict), "contract 应为字段值对象")
    require(not result.keys() & extra.keys(), f"contract 重复内置字段 {sorted(result.keys() & extra.keys())}")
    result.update(extra)
    review["findings"] = list(rows.values())
    return result


def export(result, specs):
    """Translate common schema variants without weakening the internal verdict."""
    data = dict(result)
    status = result["status"]
    spec = specs.get("status")
    if isinstance(spec, dict) and isinstance(spec.get("enum"), list) and status not in spec["enum"]:
        alias = next((s for s in STATUS_ALIASES[status] if s in spec["enum"]), None)
        require(alias, f"契约 status 枚举与 {status} 不兼容，不能虚报完成")
        data.update(status=alias, review_status=status)
    spec = specs.get("checks")
    if spec == "array" or (isinstance(spec, dict) and spec.get("type") == "array"):
        data["checks"] = [dict(facet=k, **(dict(finding_ids=v) if isinstance(v, list) else v))
                          for k, v in result["checks"].items()]
    spec = specs.get("findings")
    if isinstance(spec, dict) and isinstance(spec.get("items"), dict):
        item = spec["items"]
        required = item.get("required", item.get("properties", {}))
        for row in data["findings"]:
            for name in ("quote", "sentence_id", "section", "file", "page", "paragraph"):
                if name in required:
                    row[name] = row["evidence"][0][name]
    validate_contract(data, specs)
    return data


def md(value):
    return html.escape(str(value), quote=False).replace("|", "&#124;").replace("\n", "<br>")


def render(result):
    c = result["coverage"]
    lines = [f"# 论文论证审查 · {md(result['case_id'])}", "",
             f"**{result['status']}**　提取 {c['total_pages']} 页、{c['total_paragraphs']} 段、"
             f"{c['total_sentences']} 句，申报已读 {c['reviewed_sentences']} 句。"
             "PDF 用文件页序，文本用逻辑页。", ""]
    for src in result["sources"]:
        lines.append(f"- {md(src['file'])} · {src['pages'] or '未知'} 页 · SHA-256 {src['sha256'] or '不可读'}")
    for name, key in (("提取章节", "sections"), ("已读章节", "reviewed_sections")):
        lines.append(f"- {name}　" + "，".join(f"{md(k)} {n}" for k, n in c[key].items()))
    lines.append("- 已读区间　" + "，".join(f"{a}–{b}" for a, b in c["reviewed_ranges"]))
    for label, items in (("未检", c["unchecked"]), ("提取提示", c["warnings"]),
                         ("待确认", result["uncertainties"])):
        lines.extend(f"- {label}　{md(s)}" for s in items if label != "提取提示" or s not in c["unchecked"])
    lines.extend(["", "## 检查面", ""])
    for name, val in result["checks"].items():
        desc = "、".join(val) if isinstance(val, list) else f"{val['status']} · {val['reason']}"
        lines.append(f"- {md(name)}　{md(desc)}")
    rank = {s: i for i, s in enumerate(("high", "medium", "low", "pending", "none"))}
    ordered = sorted(result["findings"], key=lambda r: rank[r["severity"]])
    lines.extend(["", "## 主张与证据矩阵", "",
                  "|行号|角色|主张及范围|证据句号|判定|严重度|", "|---|---|---|---|---|---|"])
    for r in ordered:
        refs = " → ".join(e["sentence_id"] for e in r["evidence"])
        values = (r["id"], r["role"], r["claim"], refs, r["type"], r["severity"])
        lines.append("|" + "|".join(md(v) for v in values) + "|")
    if not ordered:
        lines += ["", "暂无可下结论的审查项，见未检范围。"]
    for r in ordered:
        lines.extend(["", f"### {md(r['id'])} · {md(r.get('logic_type', r['type']))} · {r['severity']}",
                      "", f"**归属**　{md(r['attribution'])}", ""])
        for key, label in (("category", "类别"), ("role_override", "角色复核"),
                           ("comparison_basis", "比较依据"), ("source_note", "来源说明")):
            if key in r:
                lines += [f"**{label}**　{md(r[key])}", ""]
        for a in r["evidence"]:
            loc = f"{a['file']} · p.{a['page']} · {a['section']} · ¶{a['paragraph']} · {a['sentence_id']}"
            quote = html.escape(a["quote"], quote=False).replace("\r\n", "\n").replace("\n", "<br>")
            lines += [f"- {md(loc)}　「{quote}」"]
        lines += ["", f"**依据**　{md(r['reasoning'])}", ""]
        if r.get("logic_type", r["type"]) in ISSUES:
            dims = zip(("影响主结论", "仅改写可修正", "影响复现"), AXES)
            lines += ["**分级**　" + "，".join(f"{k} {'是' if r[v] else '否'}" for k, v in dims), ""]
        lines += [f"**处置**　{md(r['revision'])}"]
    lines.extend(["", "## 变更记录", ""] + [f"- {md(s)}" for s in result["changes"]])
    return ("\n".join(lines) + "\n").encode("utf8")


def run(args, audit):
    case, paper = read(args.case), read(args.map)
    require(type(case.get("case_id")) in (str, int) and str(case["case_id"]).strip(),
            "缺有效 case_id")
    specs = field_specs(case.get("output_contract", {}))
    audit["contract_fields"] = list(specs)
    if args.init:
        require(not args.review.exists(), "--init 不覆盖已有审查单")
        draft = dict(case_id=case["case_id"], status="partial", reviewed_ranges=[],
                     uncertainties=paper["coverage"]["unchecked"] or ["尚未完成逐句审读"],
                     changes=["建立全文索引，尚未核验主张"], findings=[], contract={},
                     checks={k: {"status": "unchecked", "reason": "尚未完成此项核验"} for k in facets(case)})
        save(args.review, encode(draft))
        print(json.dumps(dict(draft=str(args.review), contract_fields=list(specs),
                              checks=list(draft["checks"])), ensure_ascii=False))
        return
    index = index_map(paper, args.map.resolve().parent)
    review = read(args.review)
    result = build_result(case, paper, index, review, args.merge)
    artifacts = {RESULT: encode(export(result, specs)), REPORT: render(result)}
    if args.merge:
        if review != read(args.review):
            save(args.review, encode(review))
        for name, data in artifacts.items():
            save(args.out / name, data)
    else:
        actual = read(args.out / RESULT)
        validate_contract(actual, specs)
        require(encode(actual) == artifacts[RESULT], f"{RESULT} 与审查单重建值不符")
        require((args.out / REPORT).read_bytes() == artifacts[REPORT], f"{REPORT} 已更改或与审查单不符")
    audit.update(status="PASS", review_status=result["status"], findings=len(result["findings"]),
                 verified_quotes=len(result["evidence"]), coverage=result["coverage"],
                 types=dict(Counter(r["type"] for r in review["findings"])),
                 sha256={p.name: digest(p.read_bytes()) for p in
                         (args.case, args.map, args.review, args.out / RESULT, args.out / REPORT)})


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("map", "review", "out", "case"):
        ap.add_argument("--" + name, type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--init", action="store_true", help="Create a draft only, never overwrite")
    mode.add_argument("--merge", action="store_true", help="Resolve IDs, validate and publish. Default verifies only.")
    args = ap.parse_args()
    audit = dict(status="FAIL", errors=[])
    try:
        run(args, audit)
        if args.init:
            return 0
    except (ValueError, OSError, TypeError, KeyError, AttributeError, IndexError, ImportError) as exc:
        audit["errors"] = str(exc).splitlines() or [type(exc).__name__]
        if args.init:
            print(str(exc), file=sys.stderr)
            return 1
    try:
        save(args.out / "audit.json", encode(audit))
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps({k: v for k, v in audit.items() if k not in ("coverage", "sha256")}, ensure_ascii=False))
    return int(audit["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
