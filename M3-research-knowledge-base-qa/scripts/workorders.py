"""Read work orders from the scanned snapshot. No command execution or file I/O."""

import json
import re
import unicodedata
from pathlib import PurePosixPath

from verify_delivery import declaration, reject_constant, type_names


def key(text):
    return re.sub(r"[\s._-]+", "", unicodedata.normalize("NFKC", str(text)).casefold())


def unique(items):
    return list(dict.fromkeys(v for v in items if v))


QIDS = ("questionid", "qid", "qaid", "问题编号", "问题id", "问项编号", "题号")
SIDS = ("queryid", "searchid", "检索编号", "检索id", "查询编号")
IDS = ("id", "requestid", "taskid", "workorderid", "编号")
QUESTIONS = {"question", "questiontext", "prompt", "ask", "问题", "问项", "提问", "问题描述", "问题内容"}
QUERIES = {"query", "querytext", "searchquery", "searchstring", "querystring", "searchexpression", "指定检索式", "expression", "term", "search",
           "keyword", "keywords", "searchterm", "searchterms", "检索式", "检索词", "查询", "检索", "查询式", "关键词"}
QGROUP = {"questions", "questionlist", "requiredquestions", "qa", "qaitems", "qaquestions", "researchquestions", "prompts", "问题清单", "问题列表"}
SGROUP = {"queries", "querylist", "searches", "searchqueries", "searchrequests", "requiredsearches",
          "requiredqueries", "检索清单", "检索列表"}
ACT = {"op", "action", "operation", "instruction", "task", "request", "操作", "动作", "任务", "要求"}
ACTIONS = {"operations", "actions", "tasks", "workorders", "workorder", "requiredoperations", "instructions", "工单", "任务列表"}
TARGETS = {"target", "targetpath", "destination", "destinationpath", "output", "outputpath", "artifact",
           "artifactpath", "outputfile", "targetfile", "restoredpath", "recoveredpath", "indexpath", "catalogpath",
           "输出", "产物", "输出路径", "交付路径", "目标", "目标路径", "产物路径"}
OUTPUTS = {"artifacts", "requiredartifacts", "deliverables", "requireddeliverables", "outputs", "outputfiles",
           "requiredoutputs", "requiredfiles", "requiredoutputfiles", "artifactpaths", "outputpaths", "expectedoutputs", "交付物", "输出文件", "产物清单"}
MANIFEST = {"input", "inputs", "inputfiles", "sourcefiles", "materialfiles", "documents", "files", "inventory",
            "manifest", "inputmanifest", "materials", "libraryfiles", "expectedfiles", "expectedinputs",
            "filelist", "inputinventory", "documentlist", "expectedpaths", "missingfiles", "attachments", "文件清单", "输入清单", "输入文件", "文档", "资料"}
SOURCE = {"file", "path", "filename", "filepath", "sourcepath", "sourcefile", "relativepath", "relpath",
          "localpath", "actualpath", "storedpath", "inputpath", "inputfile", "expectedpath", "路径", "文件",
          "文件名", "文件路径", "相对路径", "源路径", "实际路径"}
CONTROL_REFS = {"questionsfile", "questionfile", "queriesfile", "queryfile", "searchfile", "searchesfile",
                "workorderfile", "questiontable", "querytable", "searchtable", "workordertable",
                "questionspath", "queriespath", "问题表", "检索表", "工单表"}
FORMS = {"csv", "tsv", "md", "markdown", "json", "jsonl", "ndjson", "txt"}
CONTROL_NAME = re.compile(r"问题表|问项|检索表|查询表|问题集|问答表|(?:^|[-_ ])(?:qa|orders?|tickets?)(?:[-_ ]|$)", re.I)
ACT_VERB = re.compile(r"恢复|重建|生成|保存|导出|交付|落盘|写[成为入出到]?|归档|复制|修复|输出|创建|产物|"
                      r"\b(?:save|export|copy|restore|recover|deliver|deliverables?|artifacts?|write|outputs?|"
                      r"create|generate|rebuild|repair)\b", re.I)
FILE_PATTERN = re.compile(r"""(?<![\w./-])(?:/app/output/|/input/)?(?:[\w.-]+/)*[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,9}(?![a-zA-Z0-9])""")
INLINE_ID = re.compile(r"(?<![a-zA-Z0-9])(?:Q(?:uestion)?|问题|问项|检索)[-_]?\d+(?:[.-]\d+)*(?![a-zA-Z0-9])|"
                       r"^(?:[-*#]+\s*)?\[?([A-Z]{1,5}[-_][a-zA-Z0-9]+|[A-Z]\d+)\]?(?=[：:.\s])", re.I)
OP_ID = re.compile(r"^\s*[-*#\d.)\s]*\[?((?:OP|ACT|TASK|WO|操作|动作)[_-]?\d+)\b", re.I)
EXPR = re.compile(r"""(?:检索式|检索词|查询式|关键词|\bquery|\bsearch(?:\s+term)?)\s*(?:[:=：]|为)\s*(?:[“"'\x60]([^”"'\x60]+)[”"'\x60]|([^，。；;\n]+))""", re.I)
SCHEMA_SKIP = {"examples", "example", "answers", "sample", "expectedanswer", "properties", "items", "description"}


def strings(value):
    for v in value if isinstance(value, list) else [value]:
        if type(v) in (str, int) and str(v).strip():
            yield str(v).strip()


def table_rows(f):
    """Use CSV record boundaries from the index and preserve physical Markdown line numbers."""
    columns = None
    for row in f["lines"]:
        if f["type"] in ("csv", "tsv"):
            if "cells" not in row:
                continue
            cells = [item["text"] for item in row["cells"]]
        else:
            raw = row["text"].strip()
            if "|" not in raw:
                columns = None
                continue
            # A literal or regex may contain pipes inside inline code.
            cells = [""]
            for part in re.split(r"(\x60[^\x60]*\x60|\\\||\|)", raw.removeprefix("|").removesuffix("|")):
                if part == "|":
                    cells.append("")
                else:
                    cells[-1] += part
            cells = [c.strip(" \x60").replace(r"\|", "|") for c in cells]
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            if not columns and not (form_keys(cells) or {key(c) for c in cells} & (TARGETS | ACT | set(IDS))):
                continue
        if not columns:
            columns = cells
        elif cells:
            yield "L" + str(row["line"]), dict(zip(columns, cells))


def json_data(f):
    raw = "\n".join(r["text"] for r in f["lines"])
    return json.loads(raw, parse_constant=reject_constant, parse_float=str)


def form_keys(names):
    fields = {key(k) for k in names}
    # A paper's keywords or a subject ID alone are not a search order.
    return bool(fields.intersection(QIDS + SIDS) or fields & QUESTIONS or
                fields & (QUERIES - {"term", "keyword", "keywords", "关键词", "expression", "search"}) or
                fields & ACT and fields & TARGETS)


def classify_controls(files):
    """Catch tables named in the case and identifiable forms even if named generically."""
    refs = set()

    def collect(obj):
        if isinstance(obj, dict):
            for k, value in obj.items():
                name = key(k)
                if name in CONTROL_REFS | QGROUP | SGROUP | ACTIONS and isinstance(value, str):
                    refs.add(value.replace("\\", "/").removeprefix("/input/").removeprefix("./"))
                if name not in {"outputcontract", "answers", "examples"}:
                    collect(value)
        elif isinstance(obj, list):
            for entry in obj:
                collect(entry)

    for f in files:
        if f["path"] == "case.json":
            try:
                collect(json_data(f))
            except (ValueError, RecursionError):
                pass
    for f in files:
        if f["type"] not in FORMS or f["role"] == "control":
            continue
        control = f["path"] in refs or CONTROL_NAME.search(PurePosixPath(f["path"]).stem)
        if not control and f["type"] == "json":
            try:
                obj = json_data(f)
                sample = obj[0] if isinstance(obj, list) and obj else obj
                control = isinstance(sample, dict) and (form_keys(sample) or
                            any(key(k) in QGROUP | SGROUP | ACTIONS for k in sample))
            except (ValueError, RecursionError):
                pass
        elif not control and f["type"] in {"csv", "tsv", "md", "markdown"}:
            if f["type"] in {"csv", "tsv"}:
                control = form_keys(f["metadata"].get("columns", []))
            else:
                control = any(form_keys(row) for _, row in table_rows(f))
        if control:
            f["role"] = "control"
            f["role_hints"].extend(["control", "workorder?"])
    # A renamed, byte-identical copy of a question sheet is still a control.
    digests = {f["sha256"] for f in files if f["role"] == "control" and f["sha256"] and f["size"]}
    for f in files:
        if f["role"] != "control" and f["sha256"] in digests:
            f["role"] = "control"
            f["role_hints"].extend(["control", "control_copy"])


def contract_summary(contract):
    required, types = [], {}

    def walk(spec, path=""):
        keys, props = declaration(spec, not path)
        for name in keys:
            prop = props.get(name)
            label = path + name
            required.append(label)
            types[label] = type_names(prop) or ["unknown"]
            if isinstance(prop, dict):
                walk(prop, label + ".")
                if isinstance(prop.get("items"), dict):
                    walk(prop["items"], label + "[].")
    walk(contract)
    return dict(required_fields=required, types=types)


def checklist(db):
    questions, queries, actions, outputs, inputs = [], [], [], [], []
    metadata_fields, warnings, contracts = [], [], []

    def add_path(dest, text, loc):
        for item in strings(text):
            path = item.strip(" \x60\"'").replace("\\", "/")
            if path and "://" not in path and not (dest is inputs and path.startswith("/app/")):
                dest.append(dict(path=path, **loc))

    def prose(text, loc, ident=None):
        op = OP_ID.match(text)
        if op:
            ident = op[1]
        ids = [m for m in INLINE_ID.finditer(text) if not op or m.start() >= op.end()]
        for i, match in enumerate(ids):
            body = text[match.end():ids[i+1].start() if i+1 < len(ids) else None].strip(" .:：、-[]*\x60")
            questions.append(dict(id=match[1] or match[0], question=body, **loc))
        for found in EXPR.finditer(text):
            linked = [m[1] or m[0] for m in ids if m.start() < found.start()]
            queries.append(dict(id=linked[-1] if linked else ident, query=(found[1] or found[2]).strip(), **loc))
        if op or ACT_VERB.search(text) or "/app/output/" in text:
            actions.append(dict(id=ident, action=text, **loc))
        for explicit in re.findall(r"/app/output/(?:[\w.-]+/)*[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,9}", text):
            add_path(outputs, explicit, loc)
        for phrase in re.split("[，。；;\n]", text):
            trigger = ACT_VERB.search(phrase)
            source = re.search(r"输入(?:文件|清单)|缺失(?:文件)?|manifest|input files", phrase, re.I)
            tail = phrase[trigger.end():] if trigger else phrase
            # "restore A to B" names only one deliverable.
            split = re.search(r"(?:至|为|到|\b(?:as|to)\b)\s*(?=[\w./\x60])", tail, re.I) if trigger else None
            if split:
                tail = tail[split.end():]
            for m in FILE_PATTERN.finditer(tail):
                path = m[0]
                if path.startswith("/app/output/") or trigger and not path.startswith("/input/"):
                    add_path(outputs, path, loc)
                elif source:
                    add_path(inputs, path, loc)

    def walk(obj, loc, group="", inherited=None):
        def descend(k, v, kind=group, fallback=inherited):
            escaped = str(k).replace("~", "~0").replace("/", "~1")
            sub = dict(loc, locator=loc["locator"].rstrip("/") + "/" + escaped)
            walk(v, sub, kind, fallback)

        if isinstance(obj, list):
            for n, entry in enumerate(obj):
                descend(n, entry)
            return
        if not isinstance(obj, dict):
            for v in strings(obj):
                if group == "question":
                    m = INLINE_ID.match(v)
                    questions.append(dict(id=inherited or (m[1] or m[0] if m else None), question=v, **loc))
                elif group == "query":
                    queries.append(dict(id=inherited, query=v, **loc))
                elif group == "action":
                    actions.append(dict(id=inherited, action=v, **loc))
                    prose(v, loc, inherited)
                elif group in ("input", "output") and ("/" in v or "\\" in v or PurePosixPath(v).suffix):
                    add_path(inputs if group == "input" else outputs, v, loc)
            return

        fields = {key(k): v for k, v in obj.items()}

        def pick(names, default):
            return next((s for k in names for s in strings(fields.get(k))), default)

        ident = pick(IDS, inherited)
        qid = pick(QIDS, ident)
        sid = pick(SIDS + ("sid",), qid)
        aid = pick(("actionid", "operationid", "opid"), ident)
        qrow = bool(fields.keys() & QUESTIONS)
        srow = bool(fields.keys() & QUERIES)
        if (fields.keys() & set(QIDS) or group == "question" and ident is not None) and not qrow:
            questions.append(dict(id=qid, question=pick(("text", "content", "description"), ""), **loc))
        if (fields.keys() & set(SIDS) or group == "query" and ident is not None) and not srow:
            queries.append(dict(id=sid, query=pick(("text", "content", "expression"), ""), **loc))
        mapped = group in {"question", "query", "action"} and ident is None and not (
            fields.keys() & (QUESTIONS | QUERIES | ACT | QGROUP | SGROUP | ACTIONS | set(QIDS + SIDS + IDS)))
        for raw, v in obj.items():
            k = key(raw)
            if k in {"requiredmetadatafields", "metadatafieldsrequired", "必填元数据字段"}:
                metadata_fields.extend(strings(v))
            elif k in {"questionids", "qids"}:
                questions.extend(dict(id=s, question="", **loc) for s in strings(v))
            elif k in {"examples", "answers", "sample", "expectedanswer"}:
                continue
            elif k == "outputcontract":
                contracts.append((loc, v))
                if isinstance(v, dict):
                    for name, item in v.items():
                        if key(name) in OUTPUTS | TARGETS:
                            walk(item, dict(loc, locator=f"/{raw}/{name}"), "output")
            elif k in TARGETS | OUTPUTS or group == "output" and k in SOURCE | {"name"}:
                descend(raw, v, "output")
            elif k in MANIFEST or k in SOURCE and (group == "input" or k in {"sourcepath", "sourcefile", "inputfile", "inputpath"}):
                descend(raw, v, "input")
            elif group in {"input", "output"}:
                if FILE_PATTERN.fullmatch(raw):
                    add_path(inputs if group == "input" else outputs, raw, loc)
                if k not in SCHEMA_SKIP | {"alias", "aliases", "originalname", "oldname", "title", "source"} and (
                        isinstance(v, (dict, list)) or FILE_PATTERN.fullmatch(str(v))):
                    descend(raw, v)
            elif k in QGROUP | SGROUP | ACTIONS:
                if isinstance(v, str) and v.removeprefix("/input/") in db["excluded_controls"]:
                    continue
                descend(raw, v, "question" if k in QGROUP else "query" if k in SGROUP else "action",
                        qid if k in SGROUP and (qrow or fields.keys() & set(QIDS)) else None)
            elif k in QUESTIONS | QUERIES | ACT:
                if isinstance(v, (list, dict)):
                    descend(raw, v, "question" if k in QUESTIONS else "query" if k in QUERIES else "action",
                            qid if k in QUESTIONS else sid if k in QUERIES else aid)
                elif k in QUESTIONS:
                    questions.extend(dict(id=qid, question=s, **loc) for s in strings(v))
                elif k in QUERIES:
                    queries.extend(dict(id=sid, query=s, **loc) for s in strings(v))
                else:
                    for s in strings(v):
                        actions.append(dict(id=aid, action=s, **loc))
                        prose(s, loc, aid)
            elif mapped:
                descend(raw, v, group, raw)
            elif isinstance(v, (dict, list)) and k not in SCHEMA_SKIP:
                descend(raw, v, "", ident)

    for f in db["files"]:
        name, typ = f["path"], f["type"]
        loc = dict(source=name, locator="/")
        if f["role"] != "control":
            if f["role"] == "metadata" and re.search("manifest|inventory|清单", name, re.I):
                if typ == "json":
                    try:
                        walk(json_data(f), loc, "input")
                    except (ValueError, RecursionError):
                        warnings.append(f"Inspect manifest {name}")
                elif typ in ("txt", "md"):
                    for row in f["lines"]:
                        value = row["text"].strip(" -*+\x60")
                        if FILE_PATTERN.fullmatch(value):
                            add_path(inputs, value, dict(loc, locator=f"L{row['line']}"))
            continue
        try:
            if typ == "json":
                group = ("question" if re.search("question|问题", name, re.I) else
                         "query" if re.search("quer|search|检索", name, re.I) else "")
                walk(json_data(f), loc, group)
            elif typ in ("jsonl", "ndjson"):
                for row in f["lines"]:
                    if row["text"].strip():
                        walk(json.loads(row["text"]), dict(loc, locator=f"L{row['line']}"))
            else:
                table_lines = set()
                for line, data in table_rows(f):
                    walk(data, dict(loc, locator=line))
                    table_lines.add(line)
                if typ not in ("csv", "tsv"):
                    section, fence = None, None
                    for row in f["lines"]:
                        line = f"L{row['line']}"
                        text = row["text"].strip()
                        where = dict(loc, locator=line)
                        if fence is not None:
                            if text.startswith("\x60\x60\x60"):
                                try:
                                    payload = json.loads("\n".join(fence), parse_constant=reject_constant)
                                    if isinstance(payload, dict) and "output_contract" in payload:
                                        walk(payload, dict(loc, locator=begin))
                                except ValueError:
                                    warnings.append(f"Inspect JSON block {name} {begin}")
                                fence = None
                            else:
                                fence.append(row["text"])
                            continue
                        if text.casefold() == "\x60\x60\x60json":
                            fence, begin = [], line
                            continue
                        if line in table_lines:
                            continue
                        heading = key(text.strip("# *:："))
                        if heading in MANIFEST:
                            section = inputs
                        elif heading in OUTPUTS | TARGETS:
                            section = outputs
                        elif text.startswith("#") or not text:
                            section = None
                        value = text.strip("-*+ \x60")
                        if section is not None and FILE_PATTERN.fullmatch(value):
                            add_path(section, value, where)
                        prose(text, where)
        except (ValueError, RecursionError) as exc:
            warnings.append(f"Inspect control {name}: {exc}")
    registries = {f["path"] for f in db["files"] if f["role"] == "metadata"}
    for rec in db["metadata_records"]:
        if rec["source"] in registries and not re.search(r"alias|别名", rec["source"], re.I):
            for k, value in rec["fields"].items():
                if key(k) in SOURCE:
                    add_path(inputs, value, dict(source=rec["source"], locator=rec["locator"]))

    def distinct(rows):
        return [dict(item) for item in dict.fromkeys(tuple(r.items()) for r in rows)]

    contract = db["output_contract"]
    if contract is None and contracts:
        where, contract = contracts[0]
        warnings.append(f"Contract candidate from {where['source']} {where['locator']}; verify case.json")
    return dict(question_ids=unique(r["id"] for r in questions + queries),
                questions=distinct(questions), queries=distinct(queries), actions=distinct(actions),
                artifact_paths=unique(r["path"] for r in outputs), artifacts=distinct(outputs),
                output_contract=contract_summary(contract),
                excluded_controls=db["excluded_controls"], warnings=warnings,
                required_metadata_fields=unique(metadata_fields)), distinct(inputs)
