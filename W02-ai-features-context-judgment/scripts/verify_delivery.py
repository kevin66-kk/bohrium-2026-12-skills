"""Read a delivery without repairing it. The only write is an atomic work report."""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile


OUTER = ("case_id", "result", "evidence", "status", "uncertainties")
FIELDS = {
    "候选编号": "candidate_id id candidate_no candidate group_id 候选编号 候选ID 编号",
    "表达特征": "feature features observed_feature observed_features expression_feature "
            "observed_expression_feature trigger 表达特征 观察到的表达特征 观察特征 命中特征 特征",
    "结论": "judgment judgement verdict decision conclusion label 判断 判决 结论 二元判断 处理结论",
    "语境功能": "context_function contextual_function function role context_role 语境功能 功能 语境作用",
    "依据": "evidence basis source_evidence original_evidence textual_evidence traceable_evidence "
          "依据 原文依据 可回查依据 可回查原文依据 证据",
    "处理方向": "direction handling_direction handling treatment action edit_direction "
            "processing_direction 处理方向 处理建议 处置方向 方向",
}
QUOTES = set(("quote quotes quote_text exact_quote excerpt original original_text verbatim "
              "text_quote 引文 引句 原文 短引 逐字短引 原文短引 原文摘录 原文引文").split())
QUOTED = re.compile(r'“([^”]+)”|「([^」]+)」|"([^"]+)"')
BLANK = re.compile(r"(?:(?:todo|tbd|fixme|placeholder)(?:\s*[:：].*)?|待填(?:写)?|待补(?:充)?|占位(?:符)?|"
                   r"请填写|\.{3,}|…+|\{\{[^{}]+\}\}|\$\{[^{}]+\}|"
                   r"<(?:[\w.…-]+|(?:待填|请填|占位|todo|placeholder)[^<>\n]*)>)", re.I)
REWRITE_KEY = re.compile(r"(?:(?:full_|suggested_)?(?:rewrite|rewritten|revised|replacement)"
                         r"(?:_text|_paragraph|_manuscript|_draft)?|(?:全文|整段|建议)?"
                         r"(?:改写|重写|改后|修改后|替换|润色)(?:稿|后|版|文本|段落|全文)?)", re.I)
REWRITE_TEXT = re.compile(r"(?:改写?|替换|重写|修改|换)(?:成|为)(?=\s*\S)|"
                          r"(?:改写稿?|改写后(?:的?完整段落)?|改写如下|重写稿?|修改后(?:全文)?|替换稿?|"
                          r"润色稿|新句|替换句|建议用语|建议表述)\s*[:：‘“「\"]")
NEGATED = re.compile(r"(?:(?:禁止|避免|不宜|不应|不建议|不得|不能|勿|不许|严禁|无需|不可|不必|不要|别)"
                     r"[^。！？；，,\n]{0,25}|不)$")
FORM = re.compile(r"(?:该|本|此|句式|句型|句|段|处|为|是|有|的|了|仅|表达|疑似|典型|明显|属于|符合|"
                  r"命中|触发|检测到|出现|使用|采用|脚本|程序|规则|形式|表层|特征|标签|"
                  r"AI(?:式|味|感)?|人工智能|生成式?|机器|模板化?|套话|空话|"
                  r"结构|排比|并列|递进|转折|对比|连接词?|过渡|强调|修辞|枚举|列举|序数|"
                  r"重复|冗余|衔接|自然|生硬|机械|常见|学术|S\d+[a-z]?|应修改|应保留|[\W_])", re.I)
SENSITIVE = re.compile(r"定义|界定|术语|称为|指的是|仅|只限|限于|适用|例外|排除|条件|"
                       r"否定|不可|不(?:能|是|适用|等|足|得|代表|涉及|支持|含|意味着|包括|作|允许)|"
                       r"无(?:法|权|效|证据)|未|禁止|伦理|匿名|知情|隐私|授权|同意|"
                       r"测量|互证|步骤|依次|先后|因果|相关|关联|观察性|局限|边界|不确定")
PROTECT = re.compile(r"(?<!不)(?:保留|保全|保有|保护|保住|保持|维持|维护|保真|不动|不变|"
                     r"(?:不得|不能|不可|严禁|禁止|勿|不)(?:删|动|改|损|弱|省|丢|变|调|影响|触及|改变))")
WEAKEN = re.compile(r"(?:删除|去掉|删去|取消|省略|削弱|弱化|去除|删掉)(?:全部|该|关键|原有|必要)?"
                    r"(?:否定|限制|限定|条件|定义|例外|方法步骤|伦理|适用|证据边界|因果限定|整句|整段)")


def rewrite_risk(text):
    return any(not NEGATED.search(text[:m.start()]) for m in REWRITE_TEXT.finditer(text))


def formal_only(text):
    return bool(text) and not FORM.sub("", text).strip()


def empty(value):
    return value is None or (isinstance(value, str) and not value.strip()) or value in ([], {})


def field(row, name):
    return next((row[key] for key in FIELDS[name].split() if key in row), None)


def required_names(spec):
    """Read declared requirements, never turn prose or optional properties into keys."""
    if isinstance(spec, list):
        spec = {"required": spec}
    if not isinstance(spec, dict):
        return
    for key in ("required", "required_fields", "required_keys", "required_top_level",
                "required_top_level_fields", "required_top_level_keys", "required_outer_fields",
                "top_level_required", "required_json_fields", "required_output_fields",
                "additional_required_fields", "required_result_json_fields",
                "fields", "properties"):
        items = spec.get(key)
        if isinstance(items, dict):
            for name, rule in items.items():
                if (rule is True and key != "properties") or (
                        isinstance(rule, dict) and rule.get("required") is True):
                    yield name
        if isinstance(items, list):
            for item in items:
                if isinstance(item, str) and key not in ("fields", "properties"):
                    yield item
                elif isinstance(item, dict) and item.get("required", key != "fields") is True:
                    name = item.get("name") or item.get("field") or item.get("key")
                    if isinstance(name, str):
                        yield name


def check_contract(value, spec, errors, path="$"):
    if isinstance(value, dict):
        required = list(required_names(spec))
        if path == "$":
            required.extend(OUTER)
        for name in dict.fromkeys(required):
            obj = value
            for segment in [name] if name in value else name.split("."):
                if not isinstance(obj, dict) or segment not in obj:
                    errors.append(f"缺必填字段 {path}.{name}")
                    break
                obj = obj[segment]
        if not isinstance(spec, dict):
            return
        for wrapper in ("schema", "json_schema", "output_schema", "result.json", "result_json", "result_json_schema"):
            if isinstance(spec.get(wrapper), dict):
                check_contract(value, spec[wrapper], errors, path)
        for mapping in (spec.get("properties"), spec.get("fields")):
            if isinstance(mapping, dict):
                for key in mapping.keys() & value.keys():
                    check_contract(value[key], mapping[key], errors, f"{path}.{key}")
        if path == "$" and "result" in value:
            for key in ("result", "result_schema", "required_result_fields", "result_required_fields"):
                if isinstance(spec.get(key), dict) or ("required" in key and isinstance(spec.get(key), list)):
                    check_contract(value["result"], spec[key], errors, "$.result")
    elif isinstance(value, list) and isinstance(spec, dict) and "items" in spec:
        for i, item in enumerate(value):
            check_contract(item, spec["items"], errors, f"{path}[{i}]")


def scan(value, path, errors, warnings):
    if isinstance(value, dict):
        cid = field(value, "候选编号")
        if isinstance(cid, (str, int)) and path.startswith("$.result"):
            path = f"{path}({cid})"
        for key, child in value.items():
            if REWRITE_KEY.fullmatch(key) and not empty(child):
                warnings.append(f"[改写] {path}.{key} 疑似提供替换稿")
            scan(child, f"{path}.{key}", errors, warnings)
    elif isinstance(value, list):
        for n, child in enumerate(value):
            scan(child, f"{path}[{n}]", errors, warnings)
    elif isinstance(value, str):
        if BLANK.fullmatch(value.strip()):
            errors.append(f"占位符 {path}")


def rows(obj, known, map_id=None, listed=False):
    """Accept a list, a nested judgment table, or a mapping by candidate ID."""
    if isinstance(obj, list):
        for item in obj:
            yield from rows(item, known, listed=listed)
    elif isinstance(obj, dict):
        item = {label: field(obj, label) for label in FIELDS}
        if map_id and item["候选编号"] is None:
            item["候选编号"] = map_id
        if (item["候选编号"] is not None or item["结论"] is not None
                or sum(val is not None for val in item.values()) >= 2):
            yield item
        else:
            nested = []
            for key, child in obj.items():
                if key not in FIELDS["依据"].split() and isinstance(child, (dict, list)):
                    is_id = key in known or re.fullmatch(r"[\w]+-\d+[\w.-]*", key)
                    is_table = key in {"items", "candidates", "judgments", "判断清单", "候选清单"}
                    nested.extend(rows(child, known, key if is_id else None, is_table))
            if nested:
                yield from nested
            elif listed:
                yield item
    elif listed:
        yield {key: None for key in FIELDS}


def quotations(value, explicit=False, source="", location=""):
    """Only quoted material counts. Never reinterpret filenames or locations as quotes."""
    if isinstance(value, dict):
        source = str(value.get("source", value.get("来源", source))).replace("\\", "/")
        location = str(value.get("location", value.get("paragraph_id", value.get("定位", location))))
        for key, child in value.items():
            if key not in {"source", "来源", "location", "paragraph_id", "定位"}:
                yield from quotations(child, key in QUOTES, source, location)
    elif isinstance(value, list):
        for child in value:
            yield from quotations(child, explicit, source, location)
    elif isinstance(value, str):
        if explicit:
            yield value, source, location
        else:
            for match in QUOTED.finditer(value):
                yield next(part for part in match.groups() if part is not None), source, location


def compare_table(markdown, rows_json, warnings):
    pairs = []
    columns = None
    for line in markdown.splitlines():
        if "|" not in line:
            columns = None
            if not line.lstrip().startswith(">"):
                count = re.search(r"(?:候选(?:项)?(?:总数|数|数量)|总数|共(?=\s*[:：]?\s*\d+\s*(?:项|个候选)))"
                                  r"\s*[:：]?\s*(\d+)", line.replace("*", ""))
                if count and int(count[1]) != len(rows_json):
                    warnings.append(f"[判断表] MD 标注候选数 {count[1]}，JSON {len(rows_json)} 行")
            if re.match(r"^\s*[*#>\- ]*(?:建议|整句|全文|以下为)?(?:改|重写|替换|修改|润色)", line) and rewrite_risk(line):
                warnings.append("[改写] context_judgment.md 疑似包含改写稿")
            continue
        cells = [v.strip().strip("* `") for v in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if all(re.fullmatch(r":?-+:?", s) for s in cells):
            continue
        header = {name: i for i, name in enumerate(cells)}
        keys = [field(header, k) for k in ("候选编号", "结论")]
        if None not in keys:
            columns = keys
            direction = field(header, "处理方向")
        elif columns and len(cells) > max(columns):
            cid, verdict = (cells[i] for i in columns)
            pairs.append((cid, verdict))
            if direction is not None and direction < len(cells) and rewrite_risk(cells[direction]):
                warnings.append(f"[改写] 判断表 {cid} 处理方向疑似提供替换稿")
    expected = [(str(r["候选编号"]), str(r["结论"])) for r in rows_json]
    if len(pairs) != len(expected):
        warnings.append(f"[判断表] 候选数不一致，MD 识别 {len(pairs)} 行，JSON {len(expected)} 行")
    for actual, wanted, kind in ((pairs, expected, "多出"), (expected, pairs, "缺少")):
        for (cid, verdict), count in (Counter(actual) - Counter(wanted)).items():
            warnings.append(f"[判断表] {cid} 的「{verdict}」在表中{kind} {count} 次")
    return len(pairs)


def manuscripts(index, root, warnings):
    """Reopen Word for quotations. The index supplies candidate offsets and file digests."""
    files = {f["source"]: f.get("sha256") for f in index.get("files", [])}
    docs, hashes = {}, dict(files)
    for ref in index.get("materials", []):
        if ref.get("sha256_match") is False:
            warnings.append(f"[复现] {ref.get('path')} 原件与清单 SHA-256 不符")
        if ref.get("read_status", "ok") != "ok":
            warnings.append(f"[复现] {ref.get('path')} 原件读取状态为 {ref['read_status']}，核对交付状态")
    for doc in index.get("documents", []):
        source = doc["source"]
        path = (root / source).resolve()
        digest = files.get(source)
        if not digest:
            warnings.append(f"[复现] {source} 盘点缺 SHA-256")
        try:
            if root not in path.parents:
                raise ValueError("超出输入目录")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except (OSError, ValueError) as exc:
            warnings.append(f"[复现] {source} 原件不可用，仅可按盘点快照核对 ({exc})")
        else:
            if actual != digest:
                warnings.append(f"[复现] {source} 原件 SHA-256 与盘点不一致，请重新盘点并核对编号")
                if path.suffix.lower() != ".docx":
                    doc = {}
            if path.suffix.lower() == ".docx":
                try:
                    from inspect_docx_candidates import read_docx
                    original = read_docx(path, source, warnings)
                    if [p["text"] for p in original["paragraphs"]] != [
                            p["text"] for p in doc.get("paragraphs", [])]:
                        warnings.append(f"[复现] {source} 原文与索引段落不同，按原件核引，请重新盘点")
                    doc = original
                except (OSError, ValueError, RuntimeError, LookupError, ImportError, BadZipFile) as exc:
                    warnings.append(f"[引文] {source} 无法重读原件 ({exc})")
                    doc = {}
            digest = actual
        hashes[source] = digest
        docs[source] = {p["id"]: p for p in doc.get("paragraphs", [])}
    return docs, hashes


def sources_for(source, docs):
    if source in docs:
        return [source]
    source = source.removeprefix("/input/").removeprefix("./")
    if source in docs:
        return [source]
    return [s for s in docs if s.endswith("/" + source)]


def source_digests(obj):
    if isinstance(obj, list):
        for item in obj:
            yield from source_digests(item)
    elif isinstance(obj, dict):
        source = str(obj.get("source", obj.get("来源", ""))).replace("\\", "/")
        for key, val in obj.items():
            if key.lower().replace("-", "") in {"sha256", "source_sha256"}:
                yield source, str(val).strip().lower()
            elif isinstance(val, (dict, list)):
                yield from source_digests(val)


def check_digests(data, md, hashes, used, warnings):
    declared = set()
    for source, digest in source_digests(data.get("evidence")):
        options = sources_for(source, hashes)
        if not source or len(options) != 1 or not re.fullmatch("[0-9a-f]{64}", digest):
            warnings.append(f"[复现] JSON 来源或 SHA-256 无法核实 {source}")
            continue
        name = options[0]
        declared.add((name, digest))
        if hashes[name] != digest:
            warnings.append(f"[复现] {name} JSON 来源 SHA-256 与原件不符")
    for name in sorted(used - {s for s, _ in declared}):
        warnings.append(f"[复现] JSON 外层 evidence 缺 {name} 来源 SHA-256")
    if md is None:
        return
    printed = set()
    for line in md.splitlines():
        if not re.search(r"sha[-_ ]?256|来源", line, re.I):
            continue
        for digest in re.findall(r"(?<![\da-f])[\da-f]{64}(?![\da-f])", line, re.I):
            names = [s for s in hashes if re.search(
                r"(?:^|[\s*|：:\x60])(?:/input/|\./)?" + re.escape(s) + r"(?=$|[\s*|：:\x60])", line)]
            if not names:
                names = [s for s in hashes if re.search(
                    r"(?:^|[\s*|：:\x60])" + re.escape(Path(s).name) + r"(?=$|[\s*|：:\x60])", line)]
            if len(names) == 1:
                printed.add((names[0], digest.lower()))
            else:
                warnings.append("[复现] MD 来源 SHA-256 缺唯一文件名，请逐文件单列")
    if printed != declared or (used and not printed):
        warnings.append("[复现] MD 与 JSON 的来源 SHA-256 未齐全或不一致，请按来源逐一核验")


PID = re.compile(r"(?<![A-Za-z0-9])P(\d+)(?!\d)", re.I)
TABLE = re.compile(r"T\d+/R\d+/C\d+", re.I)


def locate(paragraphs, location):
    """Return only paragraphs matching all supplied coordinates."""
    ids = {int(i) for i in PID.findall(location)}
    ids.update(int(i) for i in re.findall(r"第\s*(\d+)\s*段", location))
    interval = re.search(r"P(\d+)\s*[-–—~至]\s*P?(\d+)", location, re.I)
    cells = set(TABLE.findall(location.upper()))
    if not ids and not cells:
        return
    for pid, p in paragraphs.items():
        n = int(pid[1:])
        in_range = interval and int(interval[1]) <= n <= int(interval[2])
        if ids and n not in ids and not in_range:
            continue
        if cells and p.get("table") not in cells:
            continue
        yield p


def check_quotes(label, evidence, docs, warnings, item=None):
    """Check text verbatim at the cited place, never against comment or task text."""
    anchors = item.get("anchors", []) if item else []
    hit, context = set(), False
    quotes = list(quotations(evidence))
    for quote, source, location in quotes:
        if not quote.strip():
            warnings.append(f"[引文] {label} 引文为空")
            continue
        names = sources_for(source, docs) if source else list(docs)
        if not source or len(names) != 1:
            warnings.append(f"[定位] {label} 来源缺失、未收录或不唯一 {source}")
        if not names:
            warnings.append(f"[引文] {label} 无对应原文，无法核对「{quote}」")
            continue
        matches = [(s, p) for s in names for p in locate(docs[s], location) if quote in p["text"]]
        if not matches:
            if not any(quote in p["text"] for s in names for p in docs[s].values()):
                warnings.append(f"[引文] {label} 原件未命中「{quote}」")
            else:
                warnings.append(f"[定位] {label} 缺少可核对的位置或指定位置 {location} 未命中「{quote}」")
            continue
        for s, p in matches:
            local = [(i, a) for i, a in enumerate(anchors)
                     if a["source"] == s and a["paragraph_id"] == p["id"]]
            for m in re.finditer(re.escape(quote), p["text"]):
                covered = set()
                for i, a in local:
                    lo, hi = max(a["start"], m.start()), min(a["end"], m.end())
                    if lo < hi and re.search(r"\w", p["text"][lo:hi]):
                        hit.add(i)
                    covered.update(range(lo, hi))
                # Mere contact with a comma or one adjoining glyph is not
                # enough to identify the decisive clause. Warnings only.
                outside = "".join(ch for j, ch in enumerate(quote, m.start()) if j not in covered)
                if len(re.findall(r"\w", outside)) >= 2:
                    context = True
    if item is None:
        return
    if not quotes:
        warnings.append(f"[引文] {label} 缺逐字短引，请给出来源、位置和连续原文")
    if not anchors:
        warnings.append(f"[定位] {label} 缺确定锚点，须先回查原件")
    elif not hit:
        warnings.append(f"[上下文] {label} 未核到候选锚点的逐字短引")
    elif item.get("group") and len(hit) < min(2, len(anchors)):
        warnings.append(f"[上下文] {label} 仅见一个序数，请核对全组并引不同成员的实质内容")
    if not context:
        warnings.append(f"[上下文] {label} 请核对是否引用决定性上下文及必要的跨节证据")
    if (quotes and all(formal_only(q) for q, _, _ in quotes)) or (
            isinstance(evidence, str) and formal_only(evidence)):
        warnings.append(f"[形式主义] {label} 依据疑似只复述形式标签")


def review_risks(row, item, label, warnings):
    direction = str(row["处理方向"] or "")
    function = str(row["语境功能"] or "").strip()
    if rewrite_risk(direction):
        warnings.append(f"[改写] {label} 处理方向疑似提供替换稿")
    formal = formal_only(function) or function == str(row["表达特征"]).strip()
    if formal:
        warnings.append(f"[形式主义] {label} 语境功能疑似只复述特征，需说明具体关系和删弱后果")
    if row["结论"] == "应修改":
        nearby = [a.get("text", "") for a in item.get("anchors", [])]
        for window in item.get("contexts", []):
            nearby += [p.get("text", "") for p in
                       [*window.get("before", []), window.get("current", {}), *window.get("after", [])]]
        if item.get("locked") or item.get("lock_evidence"):
            warnings.append(f"[高优复核][严重误伤] {label} 涉及作者锁定区，请核实授权与禁改范围")
        harms = any(not NEGATED.search(direction[:m.start()]) for m in WEAKEN.finditer(direction))
        if harms or (not PROTECT.search(direction) and (item.get("group") or SENSITIVE.search(" ".join(nearby)))):
            warnings.append(f"[高优复核][严重误伤] {label} 涉及定义、次序、否定或边界，方向未明确保护信息")
    elif row["结论"] == "应保留" and formal:
        warnings.append(f"[高优复核][严重误伤] {label} 请核实保留是否有实质功能，避免放过无信息包装")


def check_rows(data, index, errors, warnings, markdown, root):
    items = {str(item["id"]): item for item in index.get("candidates", [])}
    expected = set(map(str, index.get("candidate_ids", []))) | items.keys()
    groups = {key for key, item in items.items() if item.get("group")}
    table = list(rows(data.get("result"), expected, listed=True))
    seen = Counter()
    if not expected:
        warnings.append("[清单] 缺输入候选编号，无法核对范围")
    for n, row in enumerate(table, 1):
        raw = row["候选编号"]
        cid = str(raw) if not empty(raw) else ""
        label = cid or f"第{n}项"
        if cid:
            seen[cid] += 1
        missing = [key for key, val in row.items() if empty(val)]
        if missing:
            errors.append(f"[六要素] {label} 缺少{'、'.join(missing)}")
        if row["结论"] not in ("应修改", "应保留"):
            errors.append(f"[二选一] {label} 结论只能为‘应修改’或‘应保留’")
    for cid in sorted(expected - seen.keys()):
        errors.append(f"[遗漏] 缺候选 {cid}")
    for cid, count in seen.items():
        if count > 1:
            kind = "分组" if cid in groups else "候选"
            errors.append(f"[重复] {kind} {cid} 输出 {count} 次，每个编号只判一次")
        if (expected or "candidate_ids" in index) and cid not in expected:
            errors.append(f"[越界] {cid} 不在输入候选中")
            for group in sorted(groups):
                if re.match(re.escape(group) + r"(?:[-._/（(]|[A-Za-z])", cid):
                    errors.append(f"[拆组] {cid} 疑似拆分了分组 {group}")

    md_count = compare_table(markdown, table, warnings) if markdown is not None else None
    docs, hashes = manuscripts(index, root, warnings)
    used = {a["source"] for item in items.values() for a in item.get("anchors", [])}
    for n, row in enumerate(table, 1):
        label = str(row["候选编号"] or f"第{n}项")
        item = items.get(label, {})
        review_risks(row, item, label, warnings)
        check_quotes(label, row["依据"], docs, warnings, item)
        for _, source, _ in quotations(row["依据"]):
            used.update(sources_for(source, docs))
    check_quotes("外层依据", data.get("evidence"), docs, warnings)
    check_digests(data, markdown, hashes, used or set(docs), warnings)
    return dict(expected_count=len(expected), json_count=len(table), markdown_count=md_count,
                source_sha256={s: hashes[s] for s in docs})


def reject_constant(name):
    raise ValueError(f"JSON 中含非法常量 {name}")


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"JSON 重复键 {key}，后值会掩盖前值")
        obj[key] = value
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--out", "--case", "--work"):
        parser.add_argument(arg, required=True, type=Path)
    args = parser.parse_args()
    work, out = args.work.resolve(), args.out.resolve()
    if out == work or out in work.parents:
        print("拒绝将诊断写入交付目录", file=sys.stderr)
        return 2

    errors, warnings, digests, summary = [], [], {}, {}

    def read(path, issues, markdown=False, strict_keys=False):
        try:
            raw = path.read_bytes()
            digests[path.name] = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8-sig")
            if markdown:
                return text
            obj = json.loads(text, parse_constant=reject_constant,
                             object_pairs_hook=unique_keys if strict_keys else None)
            if not isinstance(obj, dict):
                raise ValueError("顶层须为 JSON 对象")
            return obj
        except (OSError, ValueError, RecursionError) as exc:
            issues.append(f"{path.name} 无法读取或格式非法 ({exc})")
            return None

    case = read(args.case, warnings) or {}
    index = read(work / "candidates_index.json", warnings) or {}
    data = read(out / "result.json", errors, strict_keys=True)
    md = read(out / "context_judgment.md", warnings, markdown=True)
    if md is not None and not md.strip():
        warnings.append("[判断表] context_judgment.md 为空")
    if data is not None:
        check_contract(data, case.get("output_contract", {}), errors)
        scan(data, "$", errors, warnings)
        expected = case.get("case_id") or index.get("case_id")
        if "status" in data and empty(data["status"]):
            errors.append("缺必填字段值 $.status")
        if "case_id" in data and empty(data["case_id"]):
            errors.append("缺 case_id 值")
        elif expected and "case_id" in data and data["case_id"] != expected:
            warnings.append(f"[案例] case_id 与输入 {expected} 不符")
        try:
            summary = check_rows(data, index, errors, warnings, md, args.case.resolve().parent)
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            warnings.append(f"[清单] 输入索引结构异常，部分检查未完成 ({exc})")
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(), "sha256": digests, **summary,
              "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=work, delete=False, encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    Path(file.name).replace(work / "delivery_check.json")
    print(f"errors={len(report['errors'])} warnings={len(report['warnings'])}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
