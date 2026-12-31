"""Read one manuscript. Offsets refer to raw paragraphs, [start,end)."""
import sys
import json
import re
from pathlib import Path

FIXED = {"C01": 8, "C02": 8, "C03": 8, "P01": 9}
LABEL = re.compile(r"^\s*[#*【\[（(〔「\s]*[EeＥｅ]\s*(\d{1,3})(?![a-zA-Z\d])[\]】）)〕」*:：、．\s]*(?:\.(?!\d)\s*)?")
PLAN = r"(?<![模构])拟(?!合)|计划|尚未|有待|待验证|待冻结|待定|未开展|未实施|尚待|暂未|将(?:在|用|于|对|验证)|\b(?:plan(?:s|ned|ning)?|propos\w*|intend\w*|will|would|pending|not yet|yet to|prospective|aims? to|set out to)\b"
DEMO = r"构造(?:的)?(?:示例|例子|对话|片段)|构拟|虚构|假想|示意对话|\b(?:constructed|hypothetical|illustrative|invented|fictional|fabricated)\b"
STATE = re.compile(PLAN+"|"+DEMO+r"|概念方案|零模型|例外|除外|实测|观测|可能|自述|互动序列|未冻结|待[^，。]{0,7}冻结|待验收|概念设计|候选验收值|\b(?:null model|self[- ]reports?|interaction\w* sequences?|observed|may|might|suggest\w*)\b", re.I)
U = r"(?:[%％‰]|(?:°[CF]|[°℃]|[µμnumckMG]?(?:mol|Hz|Pa|[mgLsVWAJKlN])|min|h|rpm|ppm|days?|weeks?|years?|hours?|seconds?|ms|株|种|毫秒|分钟|小时|天|周|年|次|例|名|人|组|个|倍|毫米|厘米|千米|米|千克|克|毫升)(?![A-Za-z]))"
EXP = r"(?:[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^?[−-]\d+|\^\d+)"
UNIT = U+EXP+"?"
VALUE = re.compile(r"[+−-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+|\s*×\s*10"+EXP+r")?(?:\s*"+UNIT+r"(?:\s*[·/]\s*"+UNIT+r"|\s+"+U+EXP+r")*)?")
NAME = r"(?<![a-zA-Z])[A-ZÀ-Þ][A-Za-zÀ-ÿ’'-]+(?: (?:&|and) [A-ZÀ-Þ][A-Za-zÀ-ÿ’'-]+| et al\.?)?|[\u4e00-\u9fff]{2,4}等?"
CITE = re.compile(r"[\[［【]\s*\d+(?:[\s,，;；、–—-]+\d+)*\s*[\]］】]|(?:"+NAME+r")\s*(?:[,，]\s*(?:19|20)\d\d[a-z]?(?![年\d])|[（(]\s*(?:19|20)\d\d[a-z]?\s*[）)])")
STOP = re.compile(r"[。！？!?]|(?<!\bal)(?<!\bet)(?<!\be\.g)\.(?=\s|$)")


def clean(text):
    return LABEL.sub("", text, 1)


def language(text):
    zh = len(re.findall("[一-鿿]", text))
    en = len(re.findall("[a-zA-Z]{2,}", VALUE.sub(" ",text)))
    return "zh" if zh and zh >= en else "en" if en else ""


def anchors(text):
    refs = []
    a = 0
    for b in [m.end() for m in STOP.finditer(text)] + [len(text)]:
        refs.extend([m[0], a, b] for m in CITE.finditer(text, a, b))
        a = b
    plain = CITE.sub(" ", text)
    return dict(lang=language(text), values=VALUE.findall(plain),
                symbols=re.findall(r"[±≤≥≈≠<>=×−∓→↑↓αβχρΔ²³]", plain),
                citations=refs, states=list(dict.fromkeys(STATE.findall(text))))


def attr(node, key):
    return next((v for k, v in node.items() if k.split("}")[-1] == key), "")


def word(path, data, add):
    import zipfile
    from xml.etree import ElementTree as ET
    ps, notes = data["paragraphs"], data["comments"]
    yellow, cells = data["yellow"], data["cells"]
    marks, points, lists, opened = {}, {}, {}, {}
    chars = dict(tab="\t", br="\n", cr="\n", noBreakHyphen="‑", softHyphen="\xad")

    def walk(x, p=None, cell=None, shade=False):
        tag = x.tag.split("}")[-1]
        if tag in ("del", "moveFrom", "pPr", "rPr", "tblPr", "tcPr"):
            return
        if tag == "tbl":
            parent = counts[:]
            counts[:] = [next(tables), 0, 0]
        if tag == "tr":
            counts[1] += 1
            counts[2] = 0
        if tag == "tc":
            counts[2] += 1
            cell = "T%dR%dC%d" % tuple(counts)
            cells[cell] = []
        if tag == "p":
            p = add("", cell)
            n = x.find("./{*}pPr/{*}numPr/{*}numId")
            if n is not None and attr(n, "val") in lists and not cell:
                key = attr(n, "val")
                marks[p] = lists[key]
                lists[key] += 1
        if tag == "r":
            h = x.find("./{*}rPr/{*}highlight")
            fill = x.find("./{*}rPr/{*}shd")
            shade = (h is not None and attr(h,"val")=="yellow" or
                     fill is not None and attr(fill,"fill").upper()=="FFFF00")
        if tag.startswith("comment"):
            k = attr(x, "id")
            note = notes.setdefault(k, {"text": ""})
            here = p or next(reversed(ps), None)
            pos = [here, len(ps.get(here, ""))]
            if tag == "commentRangeStart":
                opened[k] = pos if p else ["P%04d" % (len(ps)+1), 0]
            if tag == "commentRangeEnd":
                note["range"] = opened.pop(k, pos) + pos
            if tag == "commentReference":
                points[k] = pos
        if p:
            s = (x.text or "") if tag == "t" else chars.get(tag, "")
            if tag=="sym" and re.fullmatch("[0-9A-Fa-f]{1,5}", attr(x,"char")):
                s = chr(int(attr(x,"char"),16))
            a = len(ps[p])
            ps[p] += s
            if s and shade:
                spans = yellow.setdefault(p, [])
                if spans and spans[-1][1] == a:
                    a = spans.pop()[0]
                spans.append([a, len(ps[p]), ps[p][a:]])
        for child in (x[:1] if tag == "AlternateContent" else x):
            walk(child, p, cell, shade)
        if tag=="tbl" and parent[0] and cell:
            counts[:] = parent

    counts = [0, 0, 0]
    tables = iter(range(1,10**9))
    with zipfile.ZipFile(path) as z:
        def read(name):
            return ET.fromstring(z.read("word/"+name+".xml"))
        for name in ("comments", "numbering"):
            if "word/"+name+".xml" not in z.namelist():
                continue
            try:
                root = read(name)
                if name == "comments":
                    for c in root:
                        lines = ["".join(t.text or "" if t.tag.endswith("}t") else
                                         chars.get(t.tag.split("}")[-1],"") for t in p.iter())
                                 for p in c.findall(".//{*}p")]
                        notes[attr(c, "id")] = dict(author=attr(c, "author"), text="\n".join(lines))
                else:
                    defs = {}
                    for d in root.findall("{*}abstractNum"):
                        t = d.find("./{*}lvl/{*}lvlText")
                        if t is not None and re.search(r"E0?%1", attr(t, "val")):
                            start = d.find("./{*}lvl/{*}start")
                            defs[attr(d, "abstractNumId")] = int(attr(start, "val")) if start is not None else 1
                    for n in root.findall("{*}num"):
                        key = attr(n.find("{*}abstractNumId"), "val")
                        if key in defs:
                            v = n.find("./{*}lvlOverride/{*}startOverride")
                            lists[attr(n, "numId")] = defs[key] if v is None else int(attr(v,"val"))
            except (ValueError, ET.ParseError, AttributeError) as e:
                data["issues"].append(name+" "+str(e))
        walk(read("document"))
    for k, pos in {**points, **opened}.items():
        notes[k].setdefault("range", pos+pos)
    return marks


def inspect(src):
    import hashlib, os
    import zipfile
    from xml.etree import ElementTree as ET
    ps, body, issues, notes = {}, [], [], {}
    files, inputs, targets = {}, {}, {}
    data = dict(files=files, inputs=inputs, issues=issues, paragraphs=ps, cells={},
                comments=notes, yellow={}, targets=targets)
    base = src if src.is_dir() else src.parent
    paths = sorted(src.rglob("*") if src.is_dir() else base.glob("*") if src.suffix==".json" else [src],
                   key=lambda p: (len(p.parts), p.name != "case.json", str(p)))
    meta, docs, plain, origin = {}, [], [], {}
    for f in paths:
        ext = f.suffix.lower()
        if ext not in (".docx", ".json", ".md", ".txt") or f.name.startswith("~$") or not f.is_file():
            continue
        name = Path(os.path.relpath(f, base)).as_posix()
        try:
            raw = f.read_bytes()
            files[name] = hashlib.sha256(raw).hexdigest()
            if ext == ".docx":
                docs.append(name)
                continue
            text = raw.decode("utf-8-sig")
            if ext != ".json":
                inputs[name] = text
                if f.name not in ("task.md","task-instruction.txt","output-requirements.md"):
                    plain.append(name)
                continue
            obj = inputs[name] = json.loads(text)
            if not isinstance(obj, dict):
                continue
            obj = {**obj.get("input", {}), **obj} if isinstance(obj.get("input"), dict) else obj
            if meta.get("case_id") and obj.get("case_id", meta["case_id"]) != meta["case_id"]:
                if not ("case.json" in inputs or "input.json" in inputs):
                    issues.append("多案未分离")
                del inputs[name]
                continue
            for field in obj:
                origin.setdefault(field, f)
            meta = {**obj, **meta}
            if src.is_file() and src.suffix==".json" and f.parent==base:
                for k in ("material","common_task","common_output"):
                    value = obj.get(k, "")
                    p = (base / str(value.get("path") if isinstance(value, dict) else value)).resolve()
                    if p.is_file() and p not in paths and (base in p.parents or p.parent.name=="common"):
                        paths.append(p)
        except (ValueError, OSError) as e:
            issues.append(name+" "+str(e))
    case = data["case_id"] = meta.get("case_id","")
    data["contract"] = meta.get("output_contract",{})
    rule = data["special"] = meta.get("case_specific_instruction","")
    count = FIXED.get(case,0)
    item = meta.get("material") or {}
    if isinstance(item,str):
        item = {"path":item}
    sha = str(item.get("sha256","")).lower()
    fn = item.get("filename") or Path(item.get("path","")).name
    pool = docs or plain
    select = [n for n in pool if files[n]==sha] or [n for n in pool if Path(n).name==fn]
    if item.get("path"):
        rel = origin["material"].parent/item["path"]
        if rel.is_file() and rel.is_relative_to(base) and rel.relative_to(base).as_posix() in select:
            select = [rel.relative_to(base).as_posix()]
    if not fn and not sha:
        select = pool
    field = "paragraphs" if "paragraphs" in meta else "targets"
    if not pool and not fn and isinstance(meta.get(field),list):
        select = [origin[field].relative_to(base).as_posix()]
    if len(select)!=1 or "多案未分离" in issues:
        issues.append("缺稿或原稿不唯一 "+fn)
    else:
        name = data["source"] = select[0]
        if sha and sha != files[name]:
            issues.append("SHA-256 不符 "+name)

        def add(text, cell=None):
            p = "P%04d" % (len(ps)+1)
            ps[p] = text
            (body if not cell else data["cells"][cell]).append(p)
            return p

        marks = {}
        try:
            if name in docs:
                marks = word(base/name, data, add)
            elif name.endswith(".json"):
                for row in meta[field]:
                    if isinstance(row,str):
                        add(row)
                    elif isinstance(row,dict):
                        p = add(row.get("text") or row.get("original",""))
                        m = LABEL.fullmatch(str(row.get("target_id") or row.get("id","")))
                        if row.get("read_only") or row.get("editable")==False:
                            body.pop()
                        elif m:
                            marks[p] = int(m[1])
            else:
                for line in inputs.pop(name).splitlines():
                    if line.strip():
                        add(line)
        except (KeyError, OSError, ET.ParseError, zipfile.BadZipFile, RuntimeError) as e:
            issues.append(name+" "+str(e))
        data["directives"] = [p for p,s in ps.items() if re.search(
            r"只读|锁定|不改|逐字|不得|保留|委托|verbatim|unchanged|retain|locked|do not",s,re.I)]
        prose = [p for p in body if clean(ps[p]).strip()]
        prior, seen = None, set()
        for p in body:
            s = ps[p]
            if not s.strip():
                continue
            m = LABEL.match(s)
            if m and not clean(s).strip():
                prior = int(m[1])
                continue
            ids = [k for k,n in notes.items() if n.get("range",[None])[0] and n["range"][0]<=p<=n["range"][2]]
            hinted = {int(h[1]) for k in ids for h in [LABEL.match(notes[k]["text"])]
                      if h and notes[k]["range"][0]==notes[k]["range"][2]}
            key = int(m[1]) if m else marks.get(p,prior)
            prior = None
            if not key and len(hinted)==1 and p in data["yellow"]:
                key = hinted.pop()
            if any(re.search("本段只读|整段锁定|本段不改|do not edit this paragraph",notes[k]["text"],re.I)
                   and notes[k]["range"][0]==notes[k]["range"][2] for k in ids):
                continue
            if not key or count and key>count or re.match(
                    r"[-—–至、，,~]|[Ee]0?\d\b|只读|本段只读|若原句|编辑委托|read.only",clean(s),re.I):
                continue
            label = "E%02d"%key
            if label in seen:
                issues.append(label+" 重号 "+p)
                targets.pop(label,None)
                continue
            seen.add(label)
            i = prose.index(p)
            targets[label] = dict(paragraph_id=p, context=[prose[i-1] if i else None,
                prose[i+1] if i+1<len(prose) else None], comments=ids, **anchors(clean(s)))
            if label in str(rule):
                targets[label]["special"] = True
    expected = ["E%02d"%i for i in range(1,count+1)] or list(targets)
    data["expected"] = expected
    missing = sorted(set(expected)-targets.keys())
    if missing or not targets:
        issues.append("未定位 "+",".join(missing))
    return data


if __name__ == "__main__":
    opts = dict(zip(sys.argv[1::2],sys.argv[2::2]))
    if set(opts) != {"--input","--out"}:
        sys.exit("usage: --input /input --out /app/work")
    src, out = (Path(opts[k]).resolve() for k in ("--input","--out"))
    dest = out/"rewrite_index.json"
    protected = any(p.name.lower()=="output" and p.parent.name.lower()=="app" for p in [out,*out.parents])
    if protected or out.is_relative_to(src) or (
            dest.is_symlink() or dest.exists() and dest.stat().st_nlink>1):
        sys.exit("unsafe work path")
    s = json.dumps(inspect(src), ensure_ascii=False, separators=(",",":"))
    out.mkdir(exist_ok=True, parents=True)
    dest.write_text(s, encoding="utf-8")
    print(s)
