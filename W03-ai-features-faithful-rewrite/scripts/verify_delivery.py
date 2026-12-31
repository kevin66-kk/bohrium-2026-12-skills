"""Read-only delivery checks. JSON diagnostics go to stdout."""
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from inspect_docx_rewrite import PLAN, DEMO, CITE, STOP, clean, anchors

COLUMNS = "id strategy facts evidence removed risk".split()
FILL = re.compile(r"(?i)^(?:[<【\[]?(?:TODO|TBD|FIXME|PLACEHOLDER|待填写?|待补充|占位符?|请填写|略|\.{3,}|…+)[>】\]]?|(?:TODO|FIXME)[:：].*|\{\{.+\}\})$")
CLICHE = r"值得注意的是|综上所述|从宏观视角来看|具有(?:极其|非常|十分)?深远意义|it is (?:worth noting|important to note) that|plays? a pivotal role|delve into the multifaceted|underscores the multifaceted"
KEEP = r"(?:原样保留|保留原[文句段]|原文保留|(?:kept|retain\w*|keep) (?:the original|unchanged|verbatim)|unchanged)\W*.{5}"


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


def refs(s, info):
    by_key = {}
    for name,a,b in info["citations"]:
        k = re.sub(r"[\s()（）]","",name).lower().replace("，",",")
        if name[0].isalpha():
            k = k.replace(",","")
        by_key.setdefault(k,[]).append((name,words(s[a:b])))
    return by_key


def risks(src,dst,info,reason):
    new = anchors(dst)
    def numbers(row):
        return [re.sub(r"\s+","",v).replace("％","%").replace("−","-") for v in row["values"]]
    old,now = numbers(info),numbers(new)
    lost = set(old)-set(now)
    if re.search(r"未测|缺测|无记录|not measured|missing data",dst,re.I):
        lost.update(x for x in old if old.count(x)>now.count(x))
    if lost:
        yield "数字或单位缺失 "+", ".join(sorted(lost))
    before, after = refs(src,info), refs(dst,new)
    for k, group in before.items():
        name, claim = group[0]
        if k not in after:
            yield "引文缺失 "+name
        elif len(group)==len(after[k])==1:
            # A new sentence number alone is never evidence of a transfer.
            attached = after[k][0][1]
            common = len(claim & attached)
            rivals = [words(s) for s in STOP.split(dst) if name not in s]
            best = max((len(claim & r) for r in rivals),default=0)
            other = max((len(words(s)&attached) for s in STOP.split(src) if name not in s),default=0)
            if best>=2 and (common==0 or min(best,other)>common) and attached:
                yield "引文疑似移位 "+name
    done = r"已(?:经)?(?:完成|开展|测得|证实|验证|实施|收集)|(?:测得|完成|验证|实施)了|\b(?:we (?:have )?(?:conducted|tested|collected)|was conducted)\b"
    for label,pat in (("计划",PLAN),("构造示例",DEMO)):
        if re.search(pat,src,re.I):
            if not re.search(pat,dst,re.I):
                yield label+"状态缺失"
            elif re.search(done,dst,re.I) and not re.search(done,src,re.I):
                yield label+"疑似改为完成态"
    if (info["lang"] and new["lang"] and info["lang"]!=new["lang"]
            and (new["lang"]=="zh" or len(re.findall("[一-鿿]",dst))<3)):
        yield "语种不符"
    keep = re.search(KEEP,reason,re.I)
    if keep and src==dst:
        return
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
    if not keep and max(len(a),len(b))-i-j<=min(3,len(a)//35):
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
        items = result.get(key)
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

    texts, checks = rows("replacements"),rows("fidelity_checks")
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
    state = re.search(r"(?im)^(?:状态(?:为)?|status)[ ：:*]*(success|partial|failed|undetermined)\b",md)
    if (not md.strip() or list(sections)!=list(texts) or list(table)!=list(checks)
            or str(obj.get("case_id","")) not in md or state and state[1].lower()!=obj.get("status")):
        warnings.append("MD 与 JSON 编号或表格不一致")
    for k in texts:
        if k not in targets:
            continue
        row, info = texts[k], targets[k]
        dst = row.get("text")
        if not isinstance(dst,str) or not dst.strip():
            errors.append(k+" 缺编号正文")
            continue
        src = clean(idx["paragraphs"][info["paragraph_id"]])
        entry = checks.get(k,{})
        if ((k in sections and sections[k]!=dst.strip()) or
                (k in table and table[k]!=[entry.get(c) for c in COLUMNS])):
            warnings.append(k+" MD 与 JSON 正文或核对行不一致")
        warnings.extend(k+" "+w for w in risks(src,dst,info,str(entry.get("strategy",""))))
    return dict(errors=errors,warnings=warnings,compared=len(texts.keys() & targets.keys()))


def invalid(s):
    raise ValueError(s)


def main():
    opts = dict(zip(sys.argv[1::2],sys.argv[2::2]))
    out = Path(opts.get("--out","/app/output"))
    work = Path(opts.get("--work","/app/work"))
    try:
        idx = json.loads((work/"rewrite_index.json").read_text(encoding="utf-8-sig"))
        if not isinstance(idx,dict):
            raise ValueError("invalid index")
        obj = json.loads((out/"result.json").read_text(encoding="utf-8-sig"),parse_constant=invalid)
        if not isinstance(obj,dict):
            raise ValueError("missing top-level fields")
    except (OSError,ValueError,RecursionError) as e:
        return dict(errors=["JSON "+str(e)],warnings=[])
    try:
        md = (out/"faithful_rewrite.md").read_text(encoding="utf-8-sig")
    except (OSError,ValueError):
        md = ""
    return check(obj,idx,md)


if __name__=="__main__":
    report = main()
    print(json.dumps(report,ensure_ascii=False))
    sys.exit(int(bool(report["errors"])))
