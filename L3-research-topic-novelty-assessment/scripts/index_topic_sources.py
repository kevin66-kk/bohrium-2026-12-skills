"""Index supplied material without clipping extracted text. Flag extraction limitations."""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import zlib


def save_work(folder, name, value, protected):
    """Replace only a named work artifact. Never follow an existing file symlink."""
    folder = folder.resolve()
    for parent in (folder, *folder.parents):
        if parent.name.casefold() == "output" and parent.parent.name.casefold() == "app":
            raise ValueError("work path inside delivery area: " + str(parent))
    for root in protected:
        root = root.resolve()
        if root == folder or root in folder.parents:
            raise ValueError("work path inside read-only area: " + str(root))
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w",
                                     encoding="utf-8", newline="\n") as tmp:
        temp = Path(tmp.name)
        try:
            json.dump(value, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.write("\n")
            tmp.close()
            temp.replace(folder / name)
        finally:
            tmp.close()
            if temp.exists():
                temp.unlink()


TYPE_NAMES = {
    "str": "string", "text": "string", "dict": "object", "map": "object",
    "list": "array", "bool": "boolean", "int": "integer", "float": "number",
    **{t: t for t in ("string", "object", "array", "boolean", "integer", "number", "null")}
}


def contract_schema(contract):
    """Interpret declared field lists/maps and JSON Schema without guessing a domain schema."""
    if isinstance(contract, str):
        type_name = contract.strip().lower()
        if type_name in TYPE_NAMES:
            return {"type": TYPE_NAMES[type_name]}
        if re.fullmatch(r"(?:list|array)\[\w+\]", type_name):
            return {"type": "array", "items": contract_schema(type_name.split("[")[1][:-1])}
        return {}
    if isinstance(contract, list):
        contract = {"required_fields": contract}
    if not isinstance(contract, dict):
        return {}
    for key in ("result.json", "/app/output/result.json", "result_json", "json_schema",
                "result_schema", "schema"):
        if isinstance(contract.get(key), (list, dict)) and not any(
                k in contract for k in ("required", "required_fields", "properties", "fields")):
            return contract_schema(contract[key])

    props, required = {}, []
    declared = ("required", "required_fields", "required_keys", "required_top_level_fields",
                "required_top_level_keys", "required_result_fields", "required_output_fields",
                "required_result_keys")
    include = contract.get("must_include")
    if isinstance(include, list) and all(isinstance(s, str) and s.isidentifier() for s in include):
        declared += ("must_include",)
    has_required = any(isinstance(contract.get(k), (dict, list)) for k in declared)
    optional = contract.get("optional_fields", [])

    def attach(entries, default_required):
        if isinstance(entries, dict):
            pairs = entries.items()
        elif isinstance(entries, list):
            pairs = []
            for entry in entries:
                if isinstance(entry, str):
                    pairs.append((entry, {}))
                elif isinstance(entry, dict):
                    name = entry.get("name") or entry.get("field") or entry.get("key")
                    if name:
                        pairs.append((name, entry))
                    elif len(entry) == 1:
                        pairs.extend(entry.items())
        else:
            return
        for field, spec in pairs:
            if not isinstance(field, str) or not field.strip():
                continue
            meta = spec if isinstance(spec, dict) else {}
            need = meta.get("required")
            if not isinstance(need, bool):
                need = default_required and (not isinstance(optional, (dict, list)) or field not in optional)
            if need and field not in required:
                required.append(field)
            child = contract_schema(spec) if not isinstance(spec, list) else {}
            props.setdefault(field, {}).update(child)

    schema = {}
    datatype = contract.get("type")
    if isinstance(datatype, str) and datatype.lower() in TYPE_NAMES:
        schema["type"] = TYPE_NAMES[datatype.lower()]
    if isinstance(datatype, list) and all(isinstance(t, str) and t in TYPE_NAMES for t in datatype):
        schema["type"] = [TYPE_NAMES[t] for t in datatype]
    if contract.get("nullable") is True and isinstance(schema.get("type"), str):
        schema["type"] = [schema["type"], "null"]
    if isinstance(contract.get("items"), (str, dict)):
        schema["items"] = contract_schema(contract["items"])
    for key in declared:
        attach(contract.get(key), True)
    if has_required:
        attach({k: v for k, v in contract.items() if k in props and k not in declared}, False)
    attach(contract.get("properties"), False)
    attach(contract.get("fields"), not has_required)
    attach(contract.get("field_types"), False)
    attach(contract.get("optional_fields"), False)
    # A compact field -> type/description map, distinct from schema annotations.
    if not has_required and not any(k in contract for k in ("fields", "properties", "field_types")):
        metadata = set("""
            title name field key description type items enum format required nullable optional
            optional_fields version instructions notes constraints additionalProperties default
            minimum maximum minLength maxLength minItems maxItems pattern examples example
            $schema $id $ref $defs oneOf anyOf allOf definitions uniqueItems
            file filename path result_path output_path files artifacts required_files outputs
            required_sections evidence_requirements output_format schema_version must_include
            rubric scoring criteria guidance output_dir contract_version allowed_status
            required_artifacts artifact_paths deliverables
        """.split())
        fields = {k: v for k, v in contract.items() if k not in metadata}
        if fields and not ("type" in schema or "items" in schema):
            attach(fields, True)
    if props:
        schema.update(properties=props, required=required)
    return schema


def folded(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split()).replace("\u00ad", "")


def strict_json(text):
    def reject(value):
        raise ValueError("non-JSON number: " + value)
    return json.loads(text, parse_constant=reject)


def _pdf_tokens(data):
    """Use bytes for PDF strings, str for operators, names and numbers."""
    lexeme = re.compile(rb"%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\(|/[^][()<>/\s%]*|[\[\]]|[^][()<>/\s%]+")
    escape = re.compile(rb"\\([0-7]{1,3}|\r\n?|.)", re.S)
    trans = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
             b"\r\n": b"", b"\r": b"", b"\n": b""}
    pos = 0
    while pos < len(data):
        match = lexeme.search(data, pos)
        if not match:
            return
        raw, pos = match.group(), match.end()
        if raw == b"(":
            buf, depth = bytearray(), 1
            while pos < len(data) and depth:
                esc = escape.match(data, pos)
                if esc:
                    code, pos = esc[1], esc.end()
                    buf.extend(bytes([int(code, 8) % 256]) if code.isdigit() and code[0] < 56
                               else trans.get(code, code))
                else:
                    c = data[pos]
                    pos += 1
                    depth += (c == 40) - (c == 41)
                    if depth:
                        buf.append(c)
            if not depth:
                yield bytes(buf)
        elif raw.startswith(b"<") and raw != b"<<":
            digits = b"".join(raw[1:-1].split())
            yield bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
        elif not raw.startswith(b"%"):
            yield raw.decode("latin1")


def _pdf_cmap(data):
    cmap = {}
    for kind, block in re.findall(rb"beginbf(char|range)\b(.*?)endbf\1", data, re.S):
        tokens = iter(_pdf_tokens(block))
        for start in tokens:
            stop = next(tokens) if kind == b"range" else start
            dst = next(tokens)
            array = dst == "["
            count = int.from_bytes(stop, "big") - int.from_bytes(start, "big") + 1
            if count > 65536:
                raise ValueError("unsupported ToUnicode range")
            for i in range(count):
                code = (int.from_bytes(start, "big") + i).to_bytes(len(start), "big")
                value = next(tokens) if array else (int.from_bytes(dst, "big") + i).to_bytes(len(dst), "big")
                cmap[code] = value.decode("utf-16-be", "replace")
            if array:
                next(tokens)  # ]
    return cmap, sorted({len(k) for k in cmap if k}, reverse=True)


def _pdf_decode(raw, font):
    if font and font[1]:
        cmap, widths = font
        out, i = [], 0
        while i < len(raw):
            for n in widths:
                code = raw[i:i + n]
                if code in cmap:
                    out.append(cmap[code])
                    i += n
                    break
            else:
                out.append("\ufffd")
                i += min(widths)
        return "".join(out)
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", "replace")
    if raw.startswith(b"\x00") and len(raw) % 2 == 0:
        return raw.decode("utf-16-be", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _pdf_text(data, fonts, warnings):
    parts, args, inside, font = [], [], False, None
    for t in _pdf_tokens(data):
        if t == "BT":
            inside = True
        elif t == "Do":
            warnings.add("PDF external objects may contain images or additional text")
        elif not inside:
            continue
        elif isinstance(t, bytes) or t.startswith("/") or t in ("[", "]") or re.fullmatch(r"[+\-.\d]+", t):
            args.append(t)
            continue
        elif t == "Tf" and len(args) >= 2:
            font = fonts.get(args[-2])
        elif t in ("Tj", "TJ", "'", '"'):
            if t in ("'", '"'):
                parts.append("\n")
            for v in (args if t == "TJ" else args[-1:]):
                if isinstance(v, bytes):
                    parts.append(_pdf_decode(v, font))
                elif re.fullmatch(r"-\d+\.?\d*", v) and float(v) <= -120:
                    parts.append(" ")
        elif t in ("ET", "T*", "Tm", "TD", "Td"):
            if parts and parts[-1] != "\n":
                parts.append("\n")
            if t == "ET":
                inside = False
        args.clear()
    return "".join(parts).strip()


def pdf_fallback(data: bytes):
    """Best effort only. A missing page tree gives unverified block order."""
    warnings = {"PDF fallback: verify layout, font decoding and figure/table content against original"}
    if re.search(rb"/Encrypt\b", data):
        return [], ["Encrypted PDF: text unavailable"]
    objects, streams, fonts = {}, {}, {}
    for n, body in re.findall(rb"\b(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.S):
        pair = re.split(rb"\bstream[ \t]*(?:\r\n?|\n)", body, maxsplit=1)
        objects[n] = pair[0]
        if len(pair) == 2:
            streams[n] = pair[1].rsplit(b"endstream", 1)[0]
    if not objects:
        for i, (head, raw) in enumerate(re.findall(rb"(<<[^>]*>>\s*)?\bstream\r?\n(.*?)endstream", data, re.S)):
            key = str(i).encode()
            objects[key], streams[key] = head, raw

    def unpack(n):
        raw = streams.get(n, b"")
        filters = re.search(rb"/Filter\s*(\[[^]]*\]|/\w+)", objects.get(n, b""))
        try:
            for kind in re.findall(rb"/(\w+)", filters[1] if filters else b""):
                if kind in (b"FlateDecode", b"Fl"):
                    raw = zlib.decompress(raw)
                elif kind in (b"ASCII85Decode", b"A85"):
                    raw = base64.a85decode(raw.strip(), adobe=True)
                elif kind in (b"ASCIIHexDecode", b"AHx"):
                    raw = bytes.fromhex(raw.strip().rstrip(b">").decode())
                else:
                    raise ValueError("unsupported filter " + kind.decode())
            return raw
        except (ValueError, zlib.error) as exc:
            warnings.add("PDF stream decode failed: " + str(exc))
            return b""

    for n, head in list(objects.items()):
        first = re.search(rb"/First\s+(\d+)", head)
        if first and re.search(rb"/Type\s*/ObjStm\b", head):
            try:
                raw, start = unpack(n), int(first[1])
                ids = raw[:start].split()
                offsets = [start + int(i) for i in ids[1::2]] + [len(raw)]
            except ValueError:
                warnings.add("PDF object stream has invalid offsets")
                continue
            for key, left, right in zip(ids[::2], offsets, offsets[1:]):
                objects.setdefault(key, raw[left:right])

    ref = rb"(\d+)\s+\d+\s+R\b"

    def one(head, name):
        m = re.search(b"/" + name + rb"\s+" + ref, head)
        return m[1] if m else None

    def many(head, name):
        key = one(head, name)
        if key:
            array = objects.get(key, b"").strip()
            return re.findall(ref, array) if array.startswith(b"[") else [key]
        m = re.search(b"/" + name + rb"\s*\[([^]]*)\]", head)
        return re.findall(ref, m[1]) if m else []

    def font_table(resources):
        table = {}
        sources = objects.get(one(resources, b"Font"), resources)
        for alias, n in re.findall(rb"(/[^\s/<>]+)\s+" + ref, sources):
            cmap_id = one(objects.get(n, b""), b"ToUnicode")
            if cmap_id:
                if cmap_id not in fonts:
                    try:
                        fonts[cmap_id] = _pdf_cmap(unpack(cmap_id))
                    except (StopIteration, TypeError, ValueError, AttributeError, OverflowError):
                        fonts[cmap_id] = None
                        warnings.add("PDF ToUnicode decoding incomplete")
                table[alias.decode("latin1")] = fonts[cmap_id]
        return table

    pages, seen = [], set()

    def visit(n, resources=b""):
        if n in seen or n not in objects:
            warnings.add("unverified-page-order: broken page reference")
            return
        seen.add(n)
        head = objects[n]
        if b"/Resources" in head:
            resources = objects.get(one(head, b"Resources"), head)
        if re.search(rb"/Type\s*/Pages\b", head):
            before = len(pages)
            for child in many(head, b"Kids"):
                visit(child, resources)
            count = re.search(rb"/Count\s+(\d+)", head)
            if count and str(len(pages) - before).encode() != count[1]:
                warnings.add("unverified-page-order: page count mismatch")
        elif re.search(rb"/Type\s*/Page\b", head):
            ids = many(head, b"Contents")
            if any(i not in streams for i in ids):
                warnings.add("PDF page has missing content streams")
            raw = b"\n".join(unpack(i) for i in ids)
            pages.append(_pdf_text(raw, font_table(resources), warnings))

    root = next((one(h, b"Pages") for h in objects.values() if re.search(rb"/Type\s*/Catalog\b", h)), None)
    if root:
        try:
            visit(root)
        except RecursionError:
            warnings.add("unverified-page-order: excessive page nesting")
    if not pages:
        warnings.add("unverified-page-order: PDF page tree unavailable, use block numbers only")
        for n, head in objects.items():
            if re.search(rb"/Type\s*/Page\b", head):
                visit(n)
    if not pages:
        for n in streams:
            if re.search(rb"/(?:Image|Metadata|ObjStm|XRef|FontFile\w*)\b", objects[n]):
                continue
            raw = unpack(n)
            if re.search(rb"\bBT\b", raw):
                text = _pdf_text(raw, {}, warnings)
                if text:
                    pages.append(text)
    if not pages or any(not page for page in pages):
        warnings.add("PDF missing text on one or more pages: inspect original or obtain OCR")
    if any("\ufffd" in page for page in pages):
        warnings.add("PDF has unmapped glyphs")
    return pages, sorted(warnings)


def pdf_text(path, data):
    issues = []
    tool = shutil.which("pdftotext")
    if tool:
        try:
            proc = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                  capture_output=True, timeout=35, check=True)
            pages = proc.stdout.decode("utf-8").split("\f")
            if pages and not pages[-1].strip():
                pages.pop()
            if proc.stderr.strip():
                issues.append(proc.stderr.decode("utf-8", errors="replace").strip())
            if any(page.strip() for page in pages):
                return pages, "pdftotext", issues
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            issues.append("pdftotext: " + str(exc))
    pages, warnings = pdf_fallback(data)
    issues.extend(warnings)
    return pages, "stdlib-pdf", issues


def decode(data, issues):
    for mark, codec in [(b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                        (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")]:
        if data.startswith(mark):
            return data.decode(codec), codec
    if b"\x00" in data:
        raise ValueError("unrecognized binary input")
    for codec in ("utf-8-sig", "gb18030", "cp1252", "latin1"):
        try:
            text = data.decode(codec)
        except UnicodeError:
            continue
        if codec != "utf-8-sig":
            issues.append("inferred encoding " + codec + ": check against original")
        return text, codec


def segment(locator, text):
    return {"locator": locator, "text": text}


def json_units(obj, pointer="#"):
    if isinstance(obj, (dict, list)) and obj:
        for key, value in (obj.items() if isinstance(obj, dict) else enumerate(obj)):
            part = str(key).replace("~", "~0").replace("/", "~1")
            yield from json_units(value, pointer + "/" + part)
    else:
        yield segment(pointer, obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False))


def lines(text):
    return [segment("L%d" % i, line) for i, line in enumerate(text.splitlines(keepends=True), 1)]


def text_units(text, suffix, item):
    if suffix in (".json", ".jsonl", ".ndjson"):
        item["raw"] = text
        if suffix == ".json":
            return list(json_units(json.loads(text, parse_float=str, parse_int=str)))
        return [unit for i, line in enumerate(text.splitlines(), 1) if line.strip()
                for unit in json_units(json.loads(line, parse_float=str, parse_int=str), "L%d#" % i)]
    if suffix in (".csv", ".tsv"):
        stream = io.StringIO(text, newline="")
        csv.field_size_limit(2 ** 31 - 1)
        reader = csv.reader(stream, delimiter="\t" if suffix == ".tsv" else ",", strict=True)
        rows, offset, start = [], 0, 1
        for i, values in enumerate(reader, 1):
            end = stream.tell()
            loc = "row %d L%d" % (i, start)
            if reader.line_num > start:
                loc += "-%d" % reader.line_num
            rows.append(dict(segment(loc, text[offset:end]), cells=values))
            offset, start = end, reader.line_num + 1
        return rows
    if suffix in (".bib", ".bibtex"):
        result, key = [], ""
        for unit in lines(text):
            hit = re.match(r"\s*@[\w-]+\s*[{(]\s*([^,\s]+),", unit["text"])
            if hit:
                key = "@" + hit.group(1) + " "
            unit["locator"] = key + unit["locator"]
            result.append(unit)
        return result
    return lines(text)


# Location cues, never extracted facts. Keep context and signs for manual reading.
PATTERNS = {
    "tasks": r"task|object(?:ive)?|goal|problem|target|predict|detect|estimat|classif|diagnos|forecast|monitor|任务|研究对象|目标|问题|探究|考察|考量|预测|检测|识别|预报|估计|评价|测量|诊断|评估|筛查",
    "methods": r"method|approach|algorithm|procedure|model|baseline|protocol|cohort|control|compar[ae]|calibrat|treatment|intervention|technique|strateg|pipeline|ablation|方法|算法|模型|干预|策略|对照|基线|流程|处理组|设计|留出|分层|切分|校准|校正|消融",
    "data": r"data|sample|subjects?|participants?|population|cohort|system|split|train|validation|held[- ]out|holdout|test[_ -]?set|benchmark|corpus|specimen|observations?|material|数据|样本|语料|体系|系统|受试|队列|人群|对象|场景|材料|病例|记录数|测站|站点|样品|样本量|划分|切分|训练|评估集|测试|验证集|外推|留出",
    "metrics": r"metric|accuracy|precision|recall|sensitivity|specificity|rate\b|p\s*[=<>]|\b(?:f1|auc|auroc|auprc|rmse|mse|mae|mape|ci|hr|r2|effect size)\b|[%‰]|指标|误差|效率|精度|显著|区间|误报率|召回率|准确率|百分点|灵敏度|效应量|特异度|均值|中位数|方差|置信|比率|产率|通量|分母",
    "findings": r"result|conclusion|finding|outcome|achiev|improv|increase|decrease|conclud|observed|reached|结论|结果|发现|表明|显示|提升|提高|下降|变化|改善|降低|超过|达到|优于|劣于",
    "limitations": r"limit|bias|fail|contradict|conflict|negative|however|uncertain|\bnot? (?:statistically )?(?:significant|improv|gain|better|effect|evidence|advantage|benefit|replicat|superior|robust|generaliz)|non[- ]?significant|null (?:result|effect)|worse|inferior|degrad|deterior|declin|drop|fell|decreas|underperform|inconsistent|only (?:when|at|in)|breaks? down|局限|限制|偏倚|偏差(?!校正|校准|补偿)|冲突|矛盾|未见|无效|相反|反证|不显著|不一致|不稳定|失败|失效|退化|恶化|劣于|[未无不](?:能|有|获|达|能显著|显著|观察到|统计学)?(?:发现|复现|泛化|外推|改善|提高|降低|增加|增益|优势|优于|提升|显著|差异|效果|获益|支持|证据)|反升|反降|下降|阴性|负向|仅在|仅适用",
    "constraints": r"constraint|resource|budget|cost|access|approv|licen[sc]|pending|gpu|cpu|memory|compute|hardware|storage|equipment|instrument|personnel|staff|hours?|days?|weeks?|months?|deadline|capacity|sample size|sample[_ -]?(?:cap|limit)|\bn\s*[=≤<>]|available|quota|funding|约束|算力|预算|设备|仪器|机时|显存|存储|人力|人员|工程师|权限|周期|成本|小时|月份|个月|工时|待批|排期|许可|授权|经费|上限|不足|最多|仅限|样本量|例数|样本数|样本[不受限]|限额|采购|审批|元[/／]|截止|试剂|[0-9]\s*(?:元|万元|例|台|个样本|份样本|人|GB|TB)|[$¥￥€]",
    "screening": r"query|search|screen|inclus|exclus|eligible|duplicate|检索|筛选|纳入|排除|去重",
    "identity": r"\b10\.\d{4,9}/|doi|pmid|source[_ -]?id|record[_ -]?id|citation|文献编号|来源编号",
}
NUMBER = re.compile(r"(?<![A-Za-z0-9])(?:[≤≥<>≈=~]\s*)?[+−-]?(?:\d+(?:[.,]\d+)*|\.\d+)"
                    r"(?:[eE][+-]?\d+)?(?:\s*(?:±|[–-])\s*\d+(?:\.\d+)?)?"
                    r"(?:[ \t]*(?:百分点|百分比|万元|小时|个月|个样本|例|人|天|周|元|分钟|秒|[%‰℃°]|"
                    r"[A-Za-zμµ]+(?:[./·^-][a-zA-Z0-9μµ]+)*))?")
PATTERNS["methods"] += r"|regression|transformer|neural|simulation|synthesis|optimization|回归|神经网络|模拟|合成|优化|工艺|流程|对比组|参考组"
PATTERNS["limitations"] += (r"|did not|could not|no (?:measurable|statistically significant|significant) "
                            r"|no difference|adverse|inconclusive|no effect|neutral result|saturat|restricted to"
                            r"|未达到显著|未能|无法复现|未检出|负效应|无统计学意义|不及|失去优势|失灵|反而|反转|未通过")
RESOURCES = {
    "数据与样本": r"样本|病例数|标注|数据量|受试|例数|独立重复|可用数据|sample|cohort|label(?:led|s)|\bn\s*[=≤<>]",
    "权限": r"权限|授权|许可|审批|待批|伦理|保密|合规|隐私|access|licen[sc]|consent|approv|privacy",
    "算力": r"[gct]pu|显存|算力|核时|存储|内存|并行|计算资源|memory|hardware|storage|compute|\d\s*(?:gb|tb)",
    "仪器": r"设备|仪器|校准周期|机时|实验室|试剂|耗材|instrument|equipment|microscope|apparatus|lab time",
    "经费": r"经费|费用|资金|预算|单价|成本|报销|[0-9]\s*万?元|[$￥¥€]|budget|cost|funding|price|\b(?:usd|cny|rmb)\b",
    "人员与周期": r"工时|工程师|研究员|人员|人力|排期|待岗|周期|截至|截止|小时|期限|工作日|人天|工期|"
              r"(?:\d+|[一二三四五六七八九十两]+)\s*(?:名|人|个?月|天|周)|hours?|days?|weeks?|months?|deadline|personnel|staff",
}
RULES = {key: re.compile(expr, re.I) for key, expr in PATTERNS.items()}
RULES["values"] = NUMBER

# Split names are cues, not a claim that a protocol was actually applied.
SPLITS = {
    "随机划分": r"随机(?:分[配组层])?(?:切分|划分|拆分|分割|分组|留出|抽样|切割)|random(?:ly)?[- _]+(?:train|test|split|partition|hold|sampl|divid|assign)",
    "时间外推": r"时间(?:外推|留出|切分|划分|拆分|顺序|分割|隔离)|按(?:时间|年|月|周|日|季度)(?:外推|留出|拆分|切分|划分)|跨年|未来(?:时段|月份|年份)|滚动(?:验证|窗口)|temporal|chronological|time[- _](?:based|split|hold|out|extrapol)|out[- ]of[- ]time|forward[- ](?:split|validation|chaining)|future[- ](?:test|hold)",
    "分组留出": r"(?:按|跨)(?:机构|站点|相机|批次|医院|中心|布卷|区域|设备|患者|个体|组).{0,6}(?:留出|切分|划分|验证|拆分)|group(?:ed)?[-_ ](?:k[- ]?fold|split|hold)|leave[- ]one[- ]\w+[- ]out|by (?:subject|patient|site|group|fabric roll)|held[- ]out (?:site|camera|group|subject|patient)",
    "外部验证": r"外部(?:验证|测试)|独立外部|external (?:test|validat)",
}
AXES = {
    "分母或分析单位": r"分母|分析单位|(?:全|有效|日照|白天|夜间|观测|工作|峰值)时段|按(?:人|样本|图像|窗口|事件|病例|记录|像素|设备|帧|次|小时)(?:次|数|统计|计|汇总|平均)?|每(?:位|个|例|人|帧|日|小时)|denominator|unit of analysis|per[- _](?:patient|subject|sample|case|event|image|record|hour|frame)|micro[- ]averag|macro[- ]averag|宏平均|微平均",
    "评估集": r"评估集|评价集|测试集|测试月|验证集|外部队列|测试队列|留出集|数据集|(?:test|eval(?:uation)?|valid(?:ation)?|held.out)[_ -]?(?:data|set|cohort|sample)|dataset",
    "测试条件": r"测试条件|试验条件|实验条件|测量条件|工况|温度|湿度|压力|剂量|随访|时间窗|阈值|采样率|负载|浓度|(?:test|operating|experimental|measurement)[_ -]?conditions?|temperature|humidity|pressure|dose|threshold|follow[- ]?up|window|°[CF]|℃",
}
METRICS = {
    "recall": r"recall|召回率", "precision": r"precision|查准率|精确率", "accuracy": r"accuracy|准确率",
    "F1": r"(?<![a-z])f[-_ ]?1(?!\d)", "MAE": r"(?<![a-z])mae|平均绝对误差", "RMSE": r"rmse|均方根误差",
    "AUC": r"au(?:roc|c)|曲线下面积", "FPR": r"误报率|假阳性率|\bfpr\b", "MAPE": r"mape|平均绝对百分比误差",
}


def table_units(units, suffix, pdf=False):
    """Expose line-anchored table candidates without changing page or raw text."""
    if not pdf and suffix not in (".md", ".markdown", ".txt"):
        return
    columns = []
    for unit in units:
        if pdf:
            columns = []
        for i, line in enumerate(unit["text"].splitlines(), 1):
            line_text = line.strip()
            if line_text.count("|") >= 2:
                cells = [v.strip() for v in line_text.strip("|").split("|")]
            elif re.search(r"\t| {2,}", line_text):
                cells = re.split(r"\t+| {2,}", line_text)
            elif pdf and re.search(r"^(?:table\s*\d|表\s*\d)", line_text, re.I):
                cells = [line_text]
            else:
                columns = []
                continue
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            locator = unit["locator"] + (" L%d" % i if pdf else "")
            row = dict(segment(locator, line), cells=cells)
            if columns and len(columns) == len(cells):
                row["possible_header"] = columns
            else:
                columns = cells
            yield row


def clue_lines(item):
    """Yield (location, raw text, structured context) without dropping unmatched source text."""
    tables = {t["locator"]: t for t in item.get("tables", [])}
    headers = []
    for unit in item["segments"]:
        loc, raw = unit["locator"], unit["text"]
        if loc.startswith(("p.", "block")):
            for i, text in enumerate(raw.splitlines(), 1):
                key = loc + " L%d" % i
                table = tables.get(key, {})
                yield key, text, " ".join(table.get("possible_header", []))
        elif "cells" in unit:
            if not headers:
                headers = unit["cells"]
                # Header labels classify the following cells. They are not findings.
            else:
                for i, cell in enumerate(unit["cells"]):
                    yield loc, cell, headers[i] if i < len(headers) else ""
        else:
            header = tables.get(loc, {}).get("possible_header", [])
            yield loc, raw, loc if "#/" in loc else " ".join(header)


def field_hits(item):
    for loc, text, field in clue_lines(item):
        if not text.strip():
            continue
        value = field + " " + text
        tags = [key for key, regex in RULES.items() if regex.search(text if key == "values" else value)]
        split = [k for k, p in SPLITS.items() if re.search(p, value, re.I)]
        if not split and re.search(r"split|划分|切分|partition|protocol", field, re.I):
            kind = {"random": "随机划分", "随机": "随机划分", "time": "时间外推", "按时间": "时间外推",
                    "时间": "时间外推", "group": "分组留出"}.get(text.lower().strip())
            if kind:
                split = [kind]
        axes = [k for k, p in AXES.items() if re.search(p, value, re.I)]
        metrics = [k for k, p in METRICS.items() if re.search(p, value, re.I)]
        resources = [k for k, p in RESOURCES.items() if re.search(p, value, re.I)]
        if resources and "constraints" not in tags:
            tags.append("constraints")
        if metrics and "metrics" not in tags:
            tags.append("metrics")
        if split or axes:
            tags.append("protocol")
        if tags:
            hit = {"locator": loc, "text": text, "tags": tags}
            if field:
                hit["field"] = field
            if split:
                hit["split"] = split
            if axes:
                hit["axes"] = axes
            if metrics:
                hit["metric_names"] = metrics
            if resources:
                hit["resource_types"] = resources
            if "values" in tags:
                hit["values"] = NUMBER.findall(text)
            yield hit


def extract(path, data, item):
    warnings = item["warnings"]
    if path.suffix.lower() == ".pdf" or data.startswith(b"%PDF-"):
        pages, item["reader"], issues = pdf_text(path, data)
        warnings.extend(issues)
        loc = "block" if any(x.startswith("unverified-page-order") for x in issues) else "p."
        units = [segment(loc + str(i), page) for i, page in enumerate(pages, 1)]
        for unit in units:
            if not unit["text"].strip() or "\ufffd" in unit["text"]:
                warnings.append(unit["locator"] + ": blank or uncertain text layer; inspect original")
    else:
        text, item["reader"] = decode(data, warnings)
        try:
            units = text_units(text, path.suffix.lower(), item)
        except (ValueError, csv.Error, RecursionError) as exc:
            warnings.append("structured parse failed; retained full text: " + str(exc))
            units = lines(text)
    item["segments"] = units
    if not any(unit["text"].strip() for unit in units):
        warnings.append("no readable text; recover original before drawing conclusions")
    item["tables"] = list(table_units(units, path.suffix.lower(), item["reader"] in ("stdlib-pdf", "pdftotext")))
    item["_hits"] = list(field_hits(item))
    for key in (*RULES, "protocol"):
        item["clues"][key] = list(dict.fromkeys(h["locator"] for h in item["_hits"] if key in h["tags"]))


LINK_KEYS = {
    "record_id": ("record_id", "recordid", "record_no", "记录号", "记录编号"),
    "source_id": ("source_id", "sourceid", "study_id", "paper_id", "来源号", "来源编号", "文献编号"),
    "doi": ("doi",),
    "path": ("path", "source_path", "file_path", "fulltext_path", "pdf_path", "filename",
             "file", "source_file", "material_path", "文件路径", "文件"),
}


def record_links(files):
    """Preserve every manifest entry. An ID relates records, not necessarily independent studies."""
    for item in files:
        groups, header = {}, []
        for part in item["segments"]:
            loc = part["locator"]
            if "cells" in part:
                if not header:
                    header = [v.strip().lower().replace("-", "_") for v in part["cells"]]
                    continue
                fields = dict(zip(header, part["cells"]))
            elif "#/" in loc and not loc.startswith("@"):
                loc, key = loc.rsplit("/", 1)
                if loc.startswith("#/output_contract"):
                    continue
                fields = {key.lower().replace("-", "_"): part["text"]}
                if "id" in fields:
                    if re.search(r"/(?:records?|citations?)/\d+$", loc, re.I):
                        fields["record_id"] = fields["id"]
                    elif re.search(r"/(?:sources?|studies|papers)/\d+$", loc, re.I):
                        fields["source_id"] = fields["id"]
            else:
                continue
            for key, names in LINK_KEYS.items():
                for name in names:
                    if fields.get(name, "").strip() and fields[name] != "null":
                        groups.setdefault(loc, {})[key] = fields[name].strip()
                        break
        for loc, row in groups.items():
            if "record_id" in row or "source_id" in row:
                yield {"manifest": item["path"], "locator": loc, **row}


CONTEXT = re.compile(r"proposal|proposed|idea|question|constraint|budget|resource|scenario|protocol|"
                     r"screening|instructions?|readme|limits?|costs?|提案|设想|拟议|约束|预算|资源|方案|协议|场景|情景|说明", re.I)
FOCUS = re.compile(r"proposal|proposed|idea|question|hypoth|objective|project|claim|task|goal|topic|"
                   r"研究问题|研究目标|提案|设想|拟议|选题|假说|主张", re.I)
BIB = re.compile(r"@([^\s]+) L\d+$")


def source_groups(corpus):
    """Keep multi-record mappings and inline evidence scopes separate from file hashes."""
    files = {f["path"]: f for f in corpus["files"]}
    groups, assigned, manifests = {}, set(), set()
    links = corpus["record_links"]
    by_record = {}
    for link in links:
        if link.get("record_id") and link.get("source_id"):
            by_record.setdefault(link["record_id"], set()).add(link["source_id"])

    def add(key, sid="", rid="", path="", scope="", bibkey=""):
        row = groups.setdefault(key, dict(row_id=key[1], source_id=sid, record_ids=[], paths=[],
                                          scopes=[], missing_paths=[], bibkey=bibkey))
        if rid and rid not in row["record_ids"]:
            row["record_ids"].append(rid)
        if path:
            target = "paths" if path in files else "missing_paths"
            if path not in row[target]:
                row[target].append(path)
            if path in files:
                actual = files[path]["duplicate_of"] or path
                assigned.add(actual)
                ref = (actual, scope)
                if ref not in row["scopes"]:
                    row["scopes"].append(ref)
        return row

    for link in links:
        manifest, loc = link["manifest"], link["locator"]
        manifests.add(manifest)
        rid, sid = link.get("record_id", ""), link.get("source_id", "")
        if not sid and len(by_record.get(rid, ())) == 1:
            sid = next(iter(by_record[rid]))
        name = re.sub(r"^(?:/input/|\./)", "", link.get("path", "").replace("\\", "/"))
        if name and name not in files:
            relative = (Path(manifest).parent / name).as_posix()
            if relative in files:
                name = relative
        if sid:
            key = ("source", sid)
        elif name in files and name != manifest:
            key = ("file", files[name]["duplicate_of"] or name)
        else:
            key = ("record", rid)
        row = add(key, sid, rid)
        row.setdefault("record_locations", []).append([manifest, loc])
        if name:
            add(key, path=name)
        # A manifest may contain substantive findings even when a full-text file exists.
        add(key, path=manifest, scope=loc)

    for name, item in files.items():
        actual = item["duplicate_of"] or name
        if name in ("case.json", "task.md") or name in manifests or actual in assigned:
            continue
        keys = dict.fromkeys(m[1] for u in files[actual]["segments"] if (m := BIB.fullmatch(u["locator"])))
        if len(keys) > 1:
            for bibkey in keys:
                add(("bib", actual + "@" + bibkey), path=name, scope="@" + bibkey + " ", bibkey=bibkey)
        else:
            add(("file", actual), path=name, bibkey=next(iter(keys), ""))
    for row in groups.values():
        # Keep physical paths separate from a shared manifest. Preserve inline-only rows.
        paths = [p for p in row["paths"] if p not in manifests]
        if paths:
            row["paths"] = paths
        yield row


def terms(text):
    """Literal overlaps for reading order only, with no inferred translations."""
    words = re.findall(r"[a-z][a-z0-9-]+|[\u3400-\u9fff]+", text.casefold())
    result = set()
    for w in words:
        if w[0] >= "\u3400":
            result.update(w[i:i+2] for i in range(len(w)-1))
        elif len(w) > 2:
            result.add(w)
    return result.difference("the and for was from with are this that using compare study method model task test data results 研究 结果 评估 是否 方法 模型 数据 指标 测试 目标 设想 方案 原文 选择 本案 评价 预测 任务 检测".split())


def fingerprint(row, documents, focus=None):
    # Include the full text in lexical overlap, even when it had no rule hit.
    words = set()
    evidence = []
    for path, scope in row.pop("scopes"):
        item = documents[path]

        def includes(loc):
            if not scope:
                return not (path == "case.json" and not FOCUS.search(loc.split("/")[1] if "/" in loc else ""))
            if scope.startswith("@"):
                return loc.startswith(scope)
            return loc == scope or loc.startswith(scope + "/")

        for unit in item["segments"]:
            if includes(unit["locator"]) and (focus is None or focus):
                tokens = terms(unit["text"])
                words.update(tokens if focus is None else tokens & focus)
        for hit in item.get("_hits", []):
            if includes(hit["locator"]):
                # IDs, DOIs and paths link to the study but are not measured values.
                field = hit.get("field", "").rsplit("/", 1)[-1].lower()
                if (field in ("id", "case_id") or any(field in names for names in LINK_KEYS.values())):
                    continue
                evidence.append(dict(hit, source=path))
    fields = {key: [] for key in (*RULES, "protocol")}
    for i, clue in enumerate(evidence):
        for key in clue["tags"]:
            fields[key].append(i)
    row.update(fields=fields, evidence=evidence)
    for name in ("split", "metric_names"):
        row[name] = sorted({v for e in evidence for v in e.get(name, [])})
    return words


def comparability(rows):
    """Group contrasts by axis and attach the exact local evidence indices."""
    axes = {"划分": "随机划分与时间外推等验证协议不能混排，核对泄漏和留出单位。",
            "指标": "方向、定义、绝对值与变化量不同，不可直接排名。",
            "分母或分析单位": "先统一分母、聚合单位及加权方式。",
            "评估集": "先核样本重合、版本、划分和评估集身份。",
            "测试条件": "先核环境、阈值、测量窗口和测试条件。"}
    for axis, reason in axes.items():
        members, values = [], set()
        for row in rows:
            groups = {}
            for i, hit in enumerate(row["evidence"]):
                if axis in ("划分", "指标"):
                    labels = hit.get("split" if axis == "划分" else "metric_names", [])
                elif axis in hit.get("axes", []):
                    labels = [hit["text"].strip()]
                else:
                    labels = []
                for label in labels:
                    groups.setdefault(label, []).append(i)
                    values.add(folded(label))
            if groups:
                members.append({"row_id": row["row_id"], "signals": groups})
        if members and (len(values) > 1 or len(members) < len(rows)):
            yield {"axis": axis, "warning": "口径线索不同或缺失，不能直接比较。" + reason, "members": members,
                   "missing": [r["row_id"] for r in rows if not any(m["row_id"] == r["row_id"] for m in members)]}


def comparison(corpus):
    files = {f["path"]: f for f in corpus["files"]}
    scopes = [(p, "") for p in files if p in ("task.md", "case.json") or FOCUS.search(Path(p).stem)]
    proposal = {"row_id": "[提案线索]", "scopes": scopes, "paths": [p for p, _ in scopes]}
    focus = fingerprint(proposal, files)
    rows, candidates = list(source_groups(corpus)), []
    for row in rows:
        shared = fingerprint(row, files, focus)
        fields = row["fields"]
        row["role_hint"] = "candidate"
        if row["paths"] and all(CONTEXT.search(Path(p).stem) for p in row["paths"]):
            row["role_hint"] = "context"
        if not row["paths"] or (row["missing_paths"] and not row["evidence"]):
            row["role_hint"] = "unresolved"
        elif all(p.lower().endswith((".bib", ".bibtex")) for p in row["paths"]) and not any(
                fields[k] for k in ("metrics", "findings", "limitations")):
            row["role_hint"] = "bibliography"
        if row["role_hint"] == "candidate" and any(fields[k] for k in
                ("tasks", "methods", "metrics", "findings", "limitations")):
            by_field = {}
            for key in ("tasks", "methods", "data"):
                overlap = set()
                for index in fields[key]:
                    overlap.update(terms(row["evidence"][index]["text"]) & shared)
                by_field[key] = len(overlap)
            candidates.append(dict(row_id=row["row_id"], shared_term_count=len(shared),
                                   metric_names=row["metric_names"], split=row["split"],
                                   shared_metrics=sorted(set(row["metric_names"]) & set(proposal["metric_names"])),
                                   shared_split=sorted(set(row["split"]) & set(proposal["split"])),
                                   overlaps=by_field,
                                   check_limitations=fields["limitations"]))
    # Ordering is advisory. A prior method may disprove novelty despite an incomparable endpoint.
    candidates.sort(key=lambda c: (not bool(c["overlaps"]["tasks"]), not bool(c["shared_metrics"]),
                                   not bool(c["shared_split"]), -c["shared_term_count"]))
    review = [r for r in rows if r["role_hint"] != "context"]
    if proposal["evidence"]:
        review.append(proposal)
    return {
        "guide": "逐行核原件。fields 和 signals 内数字是本行 evidence 的零起下标。空值仅为未识别。"
                 "候选按任务行与提案共词、同指标、同划分、共词数依次提示阅读顺序。"
                 "overlaps 为各类线索与提案的共词数（中文双字、英文词），shared 为共同项。"
                 "role_hint 只供分流，身份、去留、数值归属及可比性均须人工复核。",
        "proposal": proposal, "rows": rows, "baseline_candidates": candidates,
        "comparability_warnings": list(comparability(review)),
        "cross_check": {key: {p: f["clues"][key] for p, f in files.items() if f["clues"].get(key)}
                        for key in ("limitations", "constraints")},
    }


def build_index(root, cached=None):
    files, seen, case, issues = [], {}, {}, []
    reusable = {(f["path"], f["sha256"]): f for f in (cached or {}).get("files", [])
                if f.get("segments") and not f.get("duplicate_of")}
    for directory, dirs, names in os.walk(root, onerror=lambda e: issues.append(str(e))):
        for name in sorted(dirs):
            if (Path(directory) / name).is_symlink():
                dirs.remove(name)
                issues.append("skipped directory link: " + str(Path(directory) / name))
        dirs.sort()
        for name in sorted(names):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            item = dict(path=rel, sha256=None, duplicate_of=None, warnings=[], clues={}, segments=[])
            files.append(item)
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("not a regular input file")
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                item.update(sha256=digest, bytes=len(data))
                if rel == "case.json":
                    try:
                        raw = strict_json(data.decode("utf-8-sig"))
                        if isinstance(raw, dict):
                            case = raw
                        else:
                            issues.append("case.json must be an object")
                    except (ValueError, RecursionError) as exc:
                        issues.append("case.json: " + str(exc))
                if digest in seen:
                    item["duplicate_of"] = seen[digest]
                    continue
                previous = reusable.get((rel, digest))
                if previous:
                    item.update(previous)
                else:
                    extract(path, data, item)
                seen[digest] = rel
            except Exception as exc:
                # Keep scanning independent documents even if a single parser fails.
                item["warnings"].append(type(exc).__name__ + ": " + str(exc))
    if "case_id" not in case or "output_contract" not in case:
        issues.append("check original case_id/output_contract in case.json")
    contract = case.get("output_contract")
    if (cached and files == cached["files"] and issues == cached.get("warnings")
            and case.get("case_id") == cached.get("case_id") and contract == cached.get("output_contract")):
        return cached
    for item in files:
        if (item["path"], item["sha256"]) in reusable:
            item["_hits"] = list(field_hits(item))
    schema = contract_schema(contract)
    corpus = dict(index_version=2, case_id=case.get("case_id"), output_contract=contract,
                  contract_fields=list(schema.get("properties", {})),
                  required_fields=schema.get("required", []), record_links=list(record_links(files)),
                  files=files, warnings=issues)
    corpus["comparison"] = comparison(corpus)
    for item in files:
        item.pop("_hits", None)
    return corpus


def search(corpus, query):
    key = folded(query)
    for item in corpus["files"]:
        if item["duplicate_of"]:
            continue
        for part in item["segments"]:
            if key in folded(part["text"]) or key in folded(part["locator"]) or any(
                    key in folded(cell) for cell in part.get("cells", [])):
                yield {"path": item["path"], **part}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="work directory")
    parser.add_argument("--search", help="literal segment/locator search across unique files")
    parser.add_argument("--compare-table", action="store_true",
                        help="save source-level clues and comparability warnings in compare_table.json")
    args = parser.parse_args()
    root = args.input.resolve()
    cached = {}
    if args.search:
        try:
            old = strict_json((args.out / "topic_corpus.json").read_text(encoding="utf-8"))
            if (old.get("index_version") == 2 and isinstance(old.get("comparison"), dict)
                    and all("sha256" in f and "path" in f and "clues" in f and "duplicate_of" in f
                            and all("text" in u and "locator" in u for u in f["segments"])
                            for f in old["files"])):
                cached = old
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
            pass  # Cold search and corrupt caches both fall back to the original files.
    corpus = build_index(root, cached)
    table = corpus["comparison"]
    protected = [root, Path("/app/output")]
    hits = list(search(corpus, args.search)) if args.search else []
    try:
        if corpus is not cached:
            save_work(args.out, "topic_corpus.json", corpus, protected)
        if args.compare_table or (corpus is not cached and (args.out / "compare_table.json").exists()):
            save_work(args.out, "compare_table.json", table, protected)
        if args.search:
            save_work(args.out, "search_hits.json", {"query": args.search, "hits": hits}, protected)
    except (OSError, ValueError) as exc:
        print("Index not saved; inspect original files directly:", exc, file=sys.stderr)
    if args.search:
        for hit in hits:
            print(json.dumps(hit, ensure_ascii=False))
        print(json.dumps({"matching_segments": len(hits), "duplicates_omitted": True}))
    else:
        summary = {k: v for k, v in corpus.items() if k not in ("files", "comparison")}
        summary["comparison_rows"] = [r["row_id"] for r in table["rows"]]
        summary["baseline_candidates"] = [c["row_id"] for c in table["baseline_candidates"]]
        summary["comparability_warnings"] = [w["axis"] + " - " + w["warning"]
                                             for w in table["comparability_warnings"]]
        summary["files"] = [
            dict(path=f["path"], duplicate_of=f["duplicate_of"], segments=len(f["segments"]),
                 table_lines=len(f.get("tables", [])),
                 clues={k: len(v) for k, v in f["clues"].items() if v}, warnings=f["warnings"])
            for f in corpus["files"]]
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
