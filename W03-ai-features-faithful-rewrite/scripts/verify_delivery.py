"""Read-only delivery checks. JSON diagnostics go to stdout."""
import json
import re
import sys
from os.path import join

sys.dont_write_bytecode = True
from inspect_docx_rewrite import PLAN, DEMO, CITE, STOP, LABEL, clean, anchors

COLUMNS = "id strategy facts evidence removed risk".split()
FILL = re.compile(r"(?i)^(?:[<【\[]?(?:TODO|TBD|FIXME|PLACEHOLDER|待填写?|待补充|占位符?|请填写|略|\.{3,}|…+)[>】\]]?|(?:TODO|FIXME)[:：].*|\{\{.+\}\})$")
CLICHE = r"值得注意的是|综上所述|从宏观视角来看|这一结果深刻揭示|具有(?:极其|非常|十分)?深远意义|it is (?:worth noting|important to note) that|plays? a pivotal role|delve[sd]? into|underscores the multifaceted"
KEEP = re.compile(r"原样保留|保留原[文句段]|原文保留|照录|不作改动|无需改写|(?:kept|retain\w*|keep) (?:the original|unchanged|verbatim)|unchanged",re.I)
MARK = re.compile(r"…|⋯|\.{3}|~~|<!--|(?:^|[【\[（(])\s*(?:编者按|编[者辑]注|批注|改写[稿后]|修改[稿后]|修改建议|编辑说明|保真核对|原样保留|待核实|建议删|此处删|editor['’]?s? note|(?:revised text|rewrite|comment|edit|编辑|改写|注)\s*[:：]|TODO)|\n\s*\n",re.I)
CLAUSE = re.compile(STOP.pattern+r"|[；;]|(?<=[)）\]】])[，,]|\b(?:whereas|while|but)\b",re.I)


def strings(obj):
    if isinstance(obj,str):
        yield obj
    elif isinstance(obj,(list,dict)):
        for x in obj.values() if isinstance(obj,dict) else obj:
            yield from strings(x)


def words(s):
    s = CITE.sub("",s).lower()
    return set(re.findall(r"\b[a-z]{3,}\b",s)+re.findall(r"(?=([一-鿿]{2}))",s))-set(
        "the and that this with for was are were from may can have 结果 表明 研究".split())


def refs(s):
    keys, clauses = {}, []
    for part in CLAUSE.split(s):
        claim = words(part)
        clauses.append(claim)
        for match in CITE.finditer(part):
            name = match[0]
            k = re.sub(r"[\s()（）]","",name).lower().replace("，",",")
            if name[0].isalpha():
                k = k.replace(",","")
            keys.setdefault(k,[]).append((name,claim))
    return keys, clauses


def risks(src,dst,info,reason):
    keep = KEEP.search(reason) and re.search(r"\w{2}",KEEP.sub("",reason))
    if keep and src==dst:
        return
    new = anchors(dst)
    def numbers(row):
        return [re.sub(r"\s+","",v).replace("％","%").replace("−","-") for v in row["values"]]
    old,now = numbers(info),numbers(new)
    lost = set(old)-set(now)
    if re.search(r"未测|缺测|无记录|not measured|missing data",dst,re.I):
        lost.update(x for x in old if old.count(x)>now.count(x))
    if lost:
        yield "数字或单位缺失 "+", ".join(sorted(lost))
    before, left = refs(src)
    after, right = refs(dst)
    for k, group in before.items():
        name, claim = group[0]
        if k not in after:
            yield "引文缺失 "+name
        elif len(group)==len(after[k])==1:
            # A new sentence number alone is never evidence of a transfer.
            attached = after[k][0][1]
            common = len(claim & attached)
            best = max(len(claim & r) for r in right)
            other = max(len(r & attached) for r in left)
            if best>=2 and (common==0 or min(best,other)>common) and attached:
                yield "引文疑似移位 "+name
    done = r"已(?:经)?(?:完成|开展|测得|证实|验证|实施|收集|冻结)|(?:测得|完成|验证|实施)了|\b(?:we (?:have )?|(?:was|were) )(?:conducted|tested|collected|observed|recorded|found|interviewed)\b"
    for label,pat in (("计划",PLAN),("构造示例",DEMO)):
        if re.search(pat,src,re.I):
            if not re.search(pat,dst,re.I):
                yield label+"状态缺失"
            elif any(re.search(done,s,re.I) and not re.search(r"\bno\b",s,re.I)
                     for s in CLAUSE.split(dst)) and not re.search(done,src,re.I):
                yield label+"疑似改为完成态"
    if (info["lang"] and new["lang"] and info["lang"]!=new["lang"]
            and (new["lang"]=="zh" or len(re.findall("[一-鿿]",dst))<3)):
        yield "语种不符"
    for label,pat in (("零模型",r"零模型|零分布|null[- ](?:model|distribution)"),("种子质量",r"种子质量|seed mass")):
        if re.search(pat,src,re.I) and not re.search(pat,dst,re.I):
            yield label+"未定位"
    if re.search(r"self[- ‐‑]report|自述",src,re.I) and re.search(r"interaction\w* sequence|互动序列",src,re.I):
        for label,pat in (("自述","自述|访谈|report|account|interview|say|said|perceiv|describ"),
                          ("互动序列","互动|序列|轮次|回应|sequence|turn|respon|recording")):
            if not re.search(pat,dst,re.I):
                yield label+"证据未定位"
    phrase = re.search(CLICHE,dst,re.I)
    if phrase:
        yield "残留套话 "+phrase[0]
    def norm(s):
        return re.sub(r"[\W_]","",s).lower()
    a,b = norm(src),norm(dst)
    def shared(x,y):
        return next((i for i,(c,d) in enumerate(zip(x,y)) if c!=d),min(len(a),len(b)))
    i = shared(a,b)
    j = min(shared(reversed(a),reversed(b)),min(len(a),len(b))-i)
    if max(len(a),len(b))-i-j<=min(3,len(a)//35):
        yield "近乎照录，核对原样保留理由"


def check(obj,idx,md):
    errors, warnings = [], []
    required = set("case_id result evidence status uncertainties".split())
    contract = idx.get("contract") or {}
    if isinstance(contract,list):
        contract = {"required":contract}
    if isinstance(contract,dict):
        for k in ("required","required_fields","required_top_level_fields","required_top_level"):
            if isinstance(contract.get(k),list):
                required.update(x for x in contract[k] if isinstance(x,str) and "." not in x)
    missing = required-obj.keys()
    if not str(obj.get("status") or "").strip():
        missing.add("status")
    if not str(obj.get("case_id") or "").strip() or idx.get("case_id") and obj.get("case_id")!=idx["case_id"]:
        missing.add("case_id")
    if missing:
        errors.append("缺当前案例必填字段 "+", ".join(sorted(missing)))
    if any(FILL.match(s.strip()) for s in strings(obj)) or any(FILL.match(s.strip()) for s in md.splitlines()):
        errors.append("占位文本")
    targets = idx.get("targets",{})
    wanted = set(targets)
    if obj.get("status")=="success":
        wanted.update(idx.get("expected",[]))
        if not wanted:
            errors.append("缺可定位的目标编号")
    result = obj.get("result")
    if not isinstance(result,dict):
        result = {}
    def rows(key):
        items = (obj if key=="evidence" else result).get(key)
        found = {}
        for row in items if isinstance(items,list) else []:
            if not isinstance(row,dict):
                row = {}
            k = str(row.get("id",""))
            if k in found:
                errors.append(k+" 重复 "+key)
            if k not in targets:
                errors.append(k+" 越界或无编号 "+key)
            elif row.get("paragraph_id",targets[k]["paragraph_id"])!=targets[k]["paragraph_id"]:
                errors.append(k+" 目标段号越界")
            found[k] = row
        if wanted-found.keys():
            errors.append(key+" 缺编号 "+", ".join(sorted(wanted-found.keys())))
        return found

    texts, checks, sources = map(rows,("replacements","fidelity_checks","evidence"))
    for items in (obj.get("changes"),result.get("changes"),result.get("edits")):
        for row in items if isinstance(items,list) else []:
            if isinstance(row,dict) and ("paragraph_id" in row or "id" in row):
                k = str(row.get("id",""))
                p = targets.get(k,{}).get("paragraph_id")
                if not p or row.get("paragraph_id",p)!=p:
                    errors.append(k+" 改动越界")
    sections, table = {}, {}
    for block in re.split(r"(?m)^#{1,6}[ \t]+",md)[1:]:
        heading,_,body = block.partition("\n")
        m = re.match(r"(E\d+|P\d+)\b",heading)
        if not m or heading.startswith(str(obj.get("case_id",""))+" "):
            continue
        key = m[1]
        pid = re.search(r"P\d+",heading)
        if key not in targets or pid and pid[0]!=targets[key]["paragraph_id"]:
            errors.append(key+" Markdown 越界")
        if key in sections:
            errors.append(key+" Markdown 重号")
        sections[key] = body.strip()
    for line in md.splitlines():
        if re.match(r"^\s*\|\s*E\d+\s*\|",line):
            cells = [s.strip().replace(r"\|","|") for s in re.split(r"(?<!\\)\|",line.strip().strip("|"))]
            if cells[0] in table:
                errors.append(cells[0]+" Markdown 核对表重号")
            table[cells[0]] = cells
    digest = idx.get("files",{}).get(idx.get("source"))
    reported = re.search(r"(?i)SHA-?256\W*([0-9a-f]{64})\b",md)
    if digest and reported and reported[1].lower()!=digest:
        warnings.append("MD 原稿 SHA-256 不符")
    state = re.search(r"(?im)^(?:交付)?(?:状态(?:为)?|status)[ ：:*]*(success|partial|failed|undetermined)\b",md)
    if (not md.strip() or list(sections)!=list(texts) or list(table)!=list(checks)
            or str(obj.get("case_id","")) not in md or state and state[1].lower()!=obj.get("status")):
        warnings.append("MD 与 JSON 编号或表格不一致 "+" ".join(sorted((sections.keys()^texts.keys())|(table.keys()^checks.keys()))))
    for k in texts:
        if k not in targets:
            continue
        row, info = texts[k], targets[k]
        dst = row.get("text")
        if not isinstance(dst,str) or not dst.strip():
            errors.append(k+" 缺编号正文")
            continue
        pid = info["paragraph_id"]
        src = clean(idx["paragraphs"][pid])
        entry = checks.get(k,{})
        if entry and not all(isinstance(entry.get(c),str) and entry[c].strip() for c in COLUMNS):
            errors.append(k+" 核对表缺栏")
        e = sources.get(k,{})
        quote = e.get("anchor")
        if e and (e.get("source")!=idx.get("source") or e.get("paragraph_id")!=pid or
                  not isinstance(quote,str) or not quote.strip() or quote not in idx["paragraphs"][pid]):
            warnings.append(k+" 原文依据不符")
        if not row.get("paragraph_id"):
            errors.append(k+" 缺原段号")
        for text in {dst,sections.get(k,"")}:
            if LABEL.match(text) or any(m[0] not in src for m in MARK.finditer(text)):
                warnings.append(k+" 正文夹有编辑标记、批注或省略号")
                break
        if ((k in sections and sections[k]!=dst.strip()) or
                (k in table and table[k]!=[entry.get(c) for c in COLUMNS])):
            warnings.append(k+" MD 与 JSON 正文或核对行不一致")
        warnings.extend(k+" "+w for w in risks(src,dst,info,str(entry.get("strategy",""))))
    return dict(errors=errors,warnings=warnings,compared=len(texts.keys() & targets.keys()))


def invalid(s):
    raise ValueError(s)


def main():
    opts = dict(zip(sys.argv[1::2],sys.argv[2::2]))
    out = opts.get("--out","/app/output")
    def read(name,folder=out):
        with open(join(folder,name),encoding="utf-8-sig") as f:
            return f.read()
    try:
        idx = json.loads(read("rewrite_index.json",opts.get("--work","/app/work")))
        if not isinstance(idx,dict):
            raise ValueError("invalid index")
        obj = json.loads(read("result.json"),parse_constant=invalid)
        if not isinstance(obj,dict):
            raise ValueError("missing top-level fields")
    except (OSError,ValueError,RecursionError) as e:
        return dict(errors=["JSON "+str(e)],warnings=[])
    try:
        md = read("faithful_rewrite.md")
    except (OSError,ValueError):
        md = ""
    return check(obj,idx,md)


if __name__=="__main__":
    report = main()
    print(json.dumps(report,ensure_ascii=False))
    sys.exit(int(bool(report["errors"])))
