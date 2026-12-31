"""Build an offline, source-addressable reading index. Never edit the input."""
import argparse
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath


def normal(text):
    text = unicodedata.normalize("NFKC", text).translate(str.maketrans("−﹣–—", "----"))
    # In inverse units the exponent is not an interval endpoint.
    return re.sub(r"([μmunpk]?(?:g|mol))\s*[·⋅ ]\s*([mμ]?L|kg|h)\s*\^?-1(?!\d)", r"\1/\2", text, flags=re.I)


def canon(token):
    try:
        n = Decimal(token)
        if not n.is_finite() or abs(n.adjusted()) > 100:
            return token
        value = format(n, "f")
        return value.rstrip("0").rstrip(".") if "." in value else value
    except InvalidOperation:
        return token


NUM = r"[+\-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+\-]?\d+)?"
UNIT = r"(?:个?百分点|[%‰]|(?:[μmunpk]?g|[μmun]?mol|[mμ]?L|kg)(?:[/·](?:[mμ]?L|kg|g|h))?|小时|分钟|天|周|个月|次|组|批|例|份|人|h\b|min\b)"
VALUE = re.compile(r"(?<![A-Za-z0-9.])(" + NUM + r")\s*(" + UNIT + ")?", re.I)
CI = r"(?:置信区间|可信区间|误差(?:范围|区间)|区间|范围|CI\b|CrI\b|interval|range)"
PAIR = re.compile(
    r"(?P<open>[\[(]|" + CI + r"\s*[:=为]?)?\s*(?P<a>" + NUM +
    r")\s*(?P<u1>" + UNIT + r")?\s*(?P<sep>至|到|~|∼|-|±|to\b|,|、)\s*(?P<b>" +
    NUM + r")\s*(?P<u2>" + UNIT + r")?", re.I)
BAND_KEY = re.compile(r"ci(?:[_ ]?\d+%?)?$|confidence|interval|range|bounds?|区间|范围|上下限", re.I)
LEVEL = re.compile(r"(?:^|[/_ ])(?:ci|confidence[_ ]interval|置信区间)[_ ]?(\d{2})%?(?!\d)|"
                   r"(\d{2})%?[_ ]?(?:ci|置信区间)(?![a-z])", re.I)
LOW = re.compile(r"(?:^|[_ .])(?:lo|lcl|low|lower|lower_bound|min)$|下限|下界", re.I)
HIGH = re.compile(r"(?:^|[_ .])(?:hi|ucl|high|upper|upper_bound|max)$|上限|上界", re.I)


def quantities(text):
    """Parse paired endpoints first so the separator in 2-4 is never a sign."""
    text = normal(text)
    numbers, pairs, units = [], [], {}

    def add(token, unit=None):
        value = canon(token)
        numbers.append(value)
        if unit:
            unit = unit.replace("个百分点", "百分点")
            units.setdefault(value, []).append(unit)
        return value

    def singles(part):
        for match in VALUE.finditer(part):
            add(*match.groups())

    pos = 0
    for found in PAIR.finditer(text):
        m = found.groupdict()
        if m["sep"] in (",", "、") and not m["open"]:
            continue
        if found.start() and text[found.start() - 1].isascii() and text[found.start() - 1].isalnum() and not m["open"] and not found[0][0].isspace():
            continue
        singles(text[pos:found.start()])
        a = add(m["a"], m["u1"] or m["u2"])
        b = add(m["b"], m["u2"] or m["u1"])
        pairs.append([a, "±" if m["sep"] == "±" else "至", b])
        pos = found.end()
    singles(text[pos:])
    return numbers, pairs, units


TAGS = {
    "设计与分组": r"设计|分[组层]|随机|盲法|配对|独立|重复|样本|对象|阶段|批|[厂组]|条件|design|sample|group|replicate|stage|plant|\bn\b",
    "比较": r"对照|参照|相比|相对|比较|差|高于|低于|增加|下降|改善|变化|control|compar|effect|estimate|delta",
    "阴性": r"阴性|未[见发检观达]|无显著|不显著|无统计|未能|negative|null\b|non.significant",
    "机制": r"机制|解释|假说|假设|通路|中介|归因|mechanism|hypothesis|explanation",
    "边界与验证": r"限制|局限|仅|范围|边界|放大|规模|外推|验证|复核|功效|效能|把握度|非随机|未测|未做|不能|power|limit|scale|validat|scope",
    "下一步": r"计划|下一步|拟|后续|未来|建议|(?<![a-z])plans?(?![a-z])|next|future|recommend",
}
UNVERIFIED = re.compile(r"待核|未核|待查|疑问|存疑|未经证实|未经核实|未确认|会不会|[?？]|unverified|unchecked|question|to.verify|pending", re.I)
PROPOSAL = re.compile(r"建议|可考虑|设想|proposal|suggest|recommend", re.I)
PLAN = re.compile(r"拟[于在将开展]|将[在于采用比较开展]|下一步|后续|计划|(?<![a-z])plans?(?![a-z])|next.step|future.work", re.I)
META = re.compile(r"^(?:.*_id|id|date|version|source|permission|timestamp|url|doi|ref|references?|citation|path|file|filename|status|编号|日期|版本|来源|出处|文献|索引|序号|标签)$", re.I)
EDITOR = {"task", "task_instruction", "instruction", "instructions", "request", "prompt", "任务", "任务说明", "写作要求"}
CONTROL = {"output_contract", "output_mode", "material_base", "network", "case_version", "metadata", "meta", "schema_version", "config", "output_requirements", "language", "style", "format", "output_format", "locale"}
FILES = {"materials", "research_materials", "files", "attachments", "resources", "documents", "材料", "附件"}
LENGTH = {"length", "word_count", "word_range", "length_target", "target_length", "字数", "篇幅", "字数要求"}
TEXT_TYPES = {".json", ".md", ".markdown", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".jsonl", ".tex", ".rst"}
FILE_REF = re.compile(r"^(?:[^\r\n<>|:*?]+)\.(?:jsonl?|md|txt|csv|tsv|ya?ml|tex|markdown|rst)$", re.I)
WORD_RANGE = re.compile(r"(\d+)\s*(?:-|~|至|到)\s*(\d+)\s*(?:个?中文)?(?:字|汉字|词|words?)", re.I)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def declared_path(name):
    return str(PurePosixPath(str(name).replace("\\", "/").removeprefix("/input/")))


def compact_status(context, outline):
    if UNVERIFIED.search(context) or (outline and "是否" in context and not PLAN.search(context)):
        return "待核"
    if PROPOSAL.search(context):
        return "建议"
    if PLAN.search(context):
        return "计划候选"
    return "提纲待对照" if outline else "记录候选"


class Index:
    def __init__(self):
        self.tasks, self.modes, self.contracts = [], [], []
        self.refs, self.inline, self.issues = set(), set(), []
        self.anchors, self.documents = [], {}
        self.readable = set()

    def anchor(self, src, loc, text, scope="", extra=()):
        text = text.strip()
        if not text or re.fullmatch(r"[-|\s:]+", text):
            return
        outline = bool(re.search(r"outline|提纲", src + loc, re.I))
        context = " ".join((loc, scope, text))
        status = compact_status(context, outline)
        tags = [label for label, p in TAGS.items() if re.search(p, context, re.I)]
        clean = re.sub(r"^\s*(?:#{1,6}\s+)?(?:\d+[.、)]\s+|[-*+]\s+)", "", text)
        numbers, pairs, units = quantities(clean)
        level = LEVEL.search(normal(loc))
        if level:
            pct = level[1] or level[2]
            numbers.append(pct)
            units.setdefault(pct, []).append("%")
        for pair in extra:
            if pair not in pairs:
                pairs.append(pair)
        if numbers:
            tags.append("数值")
        if pairs:
            tags.append("区间或误差")
        row = dict(source=src, at=loc, status=status, tags=tags, text=text)
        if scope:
            row["context"] = scope
        if numbers:
            row.update(numbers=numbers, intervals=pairs, units=units)
        self.anchors.append(row)

    def prose(self, src, loc, content, scope=""):
        heading = ""
        for n, line in enumerate(content.splitlines(), 1):
            if line.lstrip().startswith("#"):
                heading = line.strip()
            context = " ".join(filter(None, (scope, heading)))
            mixed = UNVERIFIED.search(line) or PROPOSAL.search(line) or PLAN.search(line)
            for part in re.split(r"(?<=[。；！？])", line) if mixed else [line]:
                self.anchor(src, f"{loc}:L{n}", part, context)

    def material(self, src, loc, name, content):
        name = declared_path(name)
        rel = str(PurePosixPath(src).parent / name)
        if content is None:
            self.refs.add(rel)
            return
        if not str(content).strip() or content in ([], {}):
            self.issues.append(f"空附件 {rel}")
            return
        self.inline.add(rel)
        if isinstance(content, str) and name.lower().endswith(".json"):
            try:
                content = json.loads(content)
            except ValueError:
                self.issues.append(f"内嵌 JSON 无法解析 {rel}")
        control = PurePosixPath(name).name.lower() in ("input.json", "case.json", "task.json")
        self.walk(src, loc + "/" + name, content, not control)

    def walk(self, src, loc, data, evidence=False, scope="", collection=False):
        if isinstance(data, list):
            if len(data) == 2 and BAND_KEY.search(loc.rsplit("/", 1)[-1]) and all(re.fullmatch(NUM, normal(str(x))) for x in data):
                self.anchor(src, loc, dumps(data), scope, [[canon(str(data[0])), "至", canon(str(data[1]))]])
                return
            for i, item in enumerate(data):
                self.walk(src, f"{loc}/{i}", item, evidence, scope, collection)
            return
        if not isinstance(data, dict):
            if data is None:
                return
            val = str(data).strip()
            if collection and FILE_REF.fullmatch(val):
                self.material(src, loc, val, None)
            elif val.startswith(("{", "[")):
                try:
                    nested = json.loads(val)
                except ValueError:
                    self.prose(src, loc, val, scope)
                else:
                    self.walk(src, loc, nested, evidence, scope, collection)
            elif evidence or val:
                self.prose(src, loc, val, scope)
            return

        path = next((data.get(k) for k in ("path", "filename", "file", "name") if isinstance(data.get(k), str) and FILE_REF.fullmatch(data[k])), None)
        if path and (collection or any(k in data for k in ("content", "text", "data", "body"))):
            content = next((data[k] for k in ("content", "text", "data", "body") if k in data), None)
            self.material(src, loc, path, content)
            return
        labels = [str(v) for k, v in data.items() if re.search(r"^(?:status|source|type|kind|provenance|来源|状态|性质|类型|来源状态)$", k, re.I) and isinstance(v, str)]
        scope = " ".join(filter(None, [scope] + labels))
        bounds = [next((str(v) for k, v in data.items() if p.search(k) and re.fullmatch(NUM, str(v))), "") for p in (LOW, HIGH)]
        if all(bounds):
            self.anchor(src, loc, "[" + ", ".join(bounds) + "]", scope)
        for key, value in data.items():
            tag = key.lower()
            pos = loc + "/" + key
            if tag in EDITOR and isinstance(value, str) and not evidence:
                self.tasks.append(value)
            elif tag in LENGTH and not evidence:
                if isinstance(value, dict) and {"min", "max"} <= value.keys():
                    value = [value["min"], value["max"]]
                if isinstance(value, list) and len(value) == 2:
                    value = f"{value[0]}至{value[1]}字"
                self.tasks.append(f"{key} {value}")
            elif tag == "output_mode" and not evidence:
                self.modes.append(value)
            elif tag == "output_contract" and not evidence:
                self.contracts.append(value)
                if isinstance(value, dict) and value.get("mode"):
                    self.modes.append(value["mode"])
            elif tag in CONTROL or (META.fullmatch(key) and not isinstance(value, (dict, list))) or tag in ("source", "provenance"):
                continue
            elif FILE_REF.fullmatch(key):
                self.material(src, loc, key, value)
            elif tag in FILES:
                self.walk(src, pos, value, True, scope, True)
            elif (collection or re.search("outline|evidence|提纲|研究记录", tag)) and isinstance(value, str) and FILE_REF.fullmatch(value):
                self.material(src, loc, value, None)
            else:
                is_record = evidence or bool(re.search("outline|evidence|records?|results?|data|研究|提纲|证据", tag))
                self.walk(src, pos, value, is_record, scope)

    def read(self, path, name):
        try:
            raw = path.read_bytes().decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            self.issues.append(f"{name} 无法读取 ({type(exc).__name__})")
            return
        self.documents[name] = raw
        if not raw.strip():
            self.issues.append(f"{name} 为空")
            return
        self.readable.add(name)
        base = path.name.lower()
        if path.suffix.lower() == ".json":
            try:
                data = json.loads(raw)
            except ValueError:
                self.issues.append(f"{name} JSON 无法解析，请核对原文")
                self.prose(name, "", raw)
                return
            if data in (None, [], {}, ""):
                self.issues.append(f"{name} 缺少内容")
                return
            self.walk(name, "", data, base not in ("case.json", "input.json", "task.json"))
        elif base in ("task.md", "task.txt", "task-instruction.txt", "instruction.md", "instructions.md"):
            self.tasks.append(raw)
        elif not base.startswith(("output-requirements", "output_contract")):
            self.prose(name, "", raw)

    def finish(self):
        missing = []
        for ref in sorted(self.refs - self.readable - self.inline):
            # Some wrappers key embedded files by basename in a materials object.
            base = PurePosixPath(ref).name
            if base in self.inline and sum(PurePosixPath(r).name == base for r in self.refs) == 1:
                continue
            missing.append(ref)
        targets = []
        for task in self.tasks:
            for match in WORD_RANGE.finditer(normal(task)):
                pair = list(map(int, match.groups()))
                if pair not in targets:
                    targets.append(pair)
        if len(targets) > 1:
            self.issues.append("存在多个篇幅要求，按本案指令核实")
        if not any(x["status"] == "记录候选" for x in self.anchors):
            self.issues.append("未识别独立研究记录，请核查内嵌材料及原文")
        if len(set(map(dumps, self.contracts))) > 1:
            self.issues.append("文件契约不一致，核对本案要求")
        required = set()
        intervals = set()
        for row in self.anchors:
            if row["status"] == "记录候选":
                required.update(row.get("numbers", []))
                intervals.update(map(tuple, row.get("intervals", [])))
        mode = "natural_text" if "natural_text" in self.modes or not self.modes else self.modes[0]
        return dict(tasks=self.tasks, output_mode=mode,
                    output_contract=next((x for x in self.contracts if x), None),
                    length_target=targets[0] if len(targets) == 1 else None,
                    missing_materials=missing, issues=self.issues,
                    status="review_inputs" if missing or self.issues else "indexed",
                    required_numbers=sorted(required), required_intervals=sorted(intervals),
                    files=list(self.documents), anchors=self.anchors, documents=self.documents)


def inside(child, parent):
    return child == parent or parent in child.parents


def identifier(path):
    if path.is_file() and not path.is_symlink():
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(obj, dict):
                return obj.get("case_id")
        except (OSError, ValueError):
            pass
    return None


def write_report(work, name, data, protected=()):
    """Replace only a dedicated work report, never a symlink or a source."""
    work.mkdir(parents=True, exist_ok=True)
    target = work / name
    if target.is_symlink() or target.resolve() in protected or (target.exists() and target.stat().st_nlink > 1):
        raise ValueError("工作报告路径与受保护文件重合")
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inspect(source, work):
    root = source if source.is_dir() else source.parent
    index = Index()
    if not source.exists():
        index.issues.append(f"输入不存在 {source}")
    elif inside(root, work):
        raise ValueError("请使用独立工作目录")
    else:
        paths = [p for p in root.rglob("*") if p.suffix.lower() in TEXT_TYPES and p.is_file()
                 and not p.is_symlink() and inside(p.resolve(), root) and not inside(p.resolve(), work)]
        preferred = root / "case.json"
        case_id = identifier(preferred) or (identifier(source) if source.is_file() else None)
        # A common root may contain sibling case folders. Do not pool their data.
        inputs = [p for p in paths if p.name == "input.json"]
        ids = {p: identifier(p) for p in inputs}
        if len(inputs) == 1 and case_id and ids[inputs[0]] and ids[inputs[0]] != case_id:
            index.issues.append("case.json 与 input.json 的 case_id 不一致，需核实材料归属")
            paths = [p for p in paths if p == preferred]
        elif len(inputs) > 1:
            chosen = [p for p in inputs if (case_id and (ids[p] or p.parent.name) == case_id)
                      or (not case_id and p == source)]
            if len(chosen) != 1:
                index.issues.append("存在多份 input.json，需先定位唯一案例再读取")
            excluded = [p.parent for p in inputs if p not in chosen and p.parent != root]
            paths = [p for p in paths if p == preferred or
                     (len(chosen) == 1 and inside(p, chosen[0].parent) and not any(inside(p, d) for d in excluded)) or
                     ("common" in p.parts and not any(inside(p, q.parent) for q in inputs))]
        for path in sorted(paths, key=lambda x: (x != preferred, x.name != "input.json", str(x))):
            index.read(path, path.relative_to(root).as_posix())
    write_report(work, "discussion_brief.json", index.finish())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    inspect(args.input.resolve(), args.out.resolve())
