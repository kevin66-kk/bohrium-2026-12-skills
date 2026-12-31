"""Read-only delivery checks."""
import sys, hashlib, json, re, os
from pathlib import Path
from collections import Counter
sys.dont_write_bytecode = True
from inspect_docx_candidates import read_docx

fields = [s.split() for s in (
  "candidate_id id group_id candidate_no 候选编号 编号",
  "feature features observed_feature observed_features 表达特征 观察到的表达特征 命中特征 特征",
  "judgment judgement verdict decision conclusion label 结论 判断 判决 二元判断",
  "context_function contextual_function function role 语境功能 功能",
  "evidence basis source_evidence 可回查依据 原文依据 证据 依据",
  "direction handling_direction action treatment 处理方向 方向")]
errors, warnings, hashes = [], [], {}
fail, warn = errors.append, warnings.append

def unique(pairs):
  if len(dict(pairs)) != len(pairs):
    raise ValueError("重复键")
  return dict(pairs)

def read(path, issues, md=False):
  try:
    raw = path.read_bytes()
    hashes[path.name] = hashlib.sha256(raw).hexdigest()
    if md:
      return raw.decode("utf-8-sig")
    val = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=int)
    if isinstance(val, dict):
      return val
    raise ValueError("需要 JSON 对象")
  except (OSError, ValueError, RecursionError) as e:
    issues(f"{path.name}: {e}")
    return "" if md else {}

def contract(obj, spec, path="$"):
  if isinstance(spec,list):
    spec = {"required":spec}
  if not isinstance(spec, dict):
    return
  if isinstance(obj,list) and "items" in spec:
    for i,x in enumerate(obj):
      contract(x,spec["items"],f"{path}[{i}]")
  elif isinstance(obj, dict):
    for key, child in spec.items():
      if key in ("required_result_fields","result_required_fields"):
        contract(obj.get("result"), child, "$.result")
      elif "required" in key.split("_") and isinstance(child, list):
        for name in child:
          if isinstance(name, str) and obj.get(name) in (None,"TODO","待填",""):
            fail(f"缺 {path}.{name}")
      if key in ("result.json","result_json","schema","json_schema","output_schema"):
        contract(obj, child, path)
      if key in ("result","result_schema") and "result" in obj:
        contract(obj["result"], child, "$.result")
      if key in ("properties","fields") and isinstance(child, dict):
        for k, sub in child.items():
          if k not in obj and isinstance(sub,dict) and sub.get("required") is True:
            fail(f"缺 {path}.{k}")
          if k in obj:
            contract(obj[k], sub, path+"."+k)

def unpack(row):
  return [next((row[k] for k in names if k in row), None) for names in fields]

def rows(data, known):
  if isinstance(data, list):
    for row in data:
      yield row if isinstance(row, dict) else {}
  elif isinstance(data, dict):
    if unpack(data)[0] is not None:
      yield data
      return
    for k,v in data.items():
      if (k in known or re.fullmatch(r"\w+-\d+.*", k)) and isinstance(v, dict):
        if v.get("candidate_id",k)!=k:
          fail(f"ID {k}")
        yield {**v,"candidate_id":k}
      elif k not in fields[4]:
        yield from rows(v, known)

def rewrite(s, pattern=r"(?:改写?|替换|修改|重写)[成为]|(?:改写稿?|替换句|新句|改写后|修改后|建议表述)\s*[：:“「]"):
  return any(not re.search(r"(?:禁|勿|不[要能得宜应许可必]?|避免|无需|别)\s*$",s[:m.start()])
             for m in re.finditer(pattern,s))

def replacement(obj):
  if isinstance(obj,dict):
    return any(re.fullmatch(r"(?:suggested_)?(?:rewrit(?:e|ten)|replacement|revised|改写|替换句|修改后)(?:稿|_text|_sentence)?",k,re.I)
               and v or replacement(v) for k,v in obj.items())
  return isinstance(obj,list) and any(map(replacement,obj))

def review(raw, r, item):
  cid, feature, verdict, role, ev, direction = r
  if rewrite(direction) or rewrite(role) or replacement(raw):
    warn(f"[改写] {cid}")
  for text in (role, ev if isinstance(ev,str) else ""):
    if text and (text == feature or not re.sub(
      r"命中|触发|脚本|规则|使用|AI[味式感]?|明显|检测到|表达|典型|模板化?|符合|疑似|建议|应修改|应保留|清单|套话|句式|特征|形式|"
      r"排比|转折|强调|连接词?|过渡|作用|结构|学术|机械|重复|S\d+[a-z]?|[了起该句的有很是词只仅]|\W","",text,flags=re.I)):
      warn(f"[形式主义][严重误伤] {cid}")
  if verdict == "应修改":
    if item.get("locked") or item.get("lock_evidence"):
      warn(f"[高优复核][严重误伤] {cid} 锁定，请查授权")
    if rewrite(direction,r"(?:删[去除]?|削弱|取消)(?:全部|原有)?"
           r"(?:顺序|定义|步骤|(?:因果)?否定|适用条件|伦理约束|证据边界)"):
      warn(f"[严重误伤] {cid} 核对保护边界")

def citations(ev):
  if isinstance(ev,dict) and ("quote" in ev or "引文" in ev):
    yield tuple(str(ev.get(k,ev.get(a,""))) for k,a in
                (("source","来源"),("location","定位"),("quote","引文")))
  elif isinstance(ev,(dict,list)):
    for v in ev.values() if isinstance(ev,dict) else ev:
      yield from citations(v)
  elif isinstance(ev,str):
    for quote in re.findall("“([^”]+)”",ev):
      yield "",ev,quote

def check(cid, ev, item, docs, used):
  anchors = item.get("anchors",[])
  hit, found, context = set(), set(), False
  quotes = list(citations(ev))
  for src, loc, q in quotes:
    if src not in docs:
      warn(f"[定位] {cid} {src}")
    ps = docs.get(src,{})
    table = re.search(r"T\d+/R\d+/C\d+",loc)
    p = ps.get(next(iter(re.findall(r"P\d+",loc)),""),{})
    if not q.strip() or q not in p.get("text","") or table and table[0]!=p.get("table"):
      tag = "定位" if q and any(q in x["text"] for x in ps.values()) else "引文"
      warn(f"[{tag}] {cid} {loc}「{q}」")
      continue
    used.add(src)
    found.add((src,p["id"],q))
    for m in re.finditer(re.escape(q),p["text"]):
      rest = len(re.findall(r"\w",q))
      for i,a in enumerate(anchors):
        if a["source"]==src and a["paragraph_id"]==p["id"]:
          part = p["text"][max(m.start(),a["start"]):min(m.end(),a["end"])]
          n = len(re.findall(r"\w",part))
          if n:
            hit.add(i)
            rest -= n
      context |= rest >= 2
  if cid and not quotes:
    warn(f"[引文] {cid} 无可回查短引")
  if cid and found:
    if not hit or item.get("group") and len(hit)<2:
      warn(f"[上下文] {cid} 缺锚点短引")
    if len(found)<2 or not context:
      warn(f"[上下文] {cid} 缺决定性语境短引")

def sources(index, root, evidence, md):
  docs, digests = {}, {}
  expected = {f["source"]:f.get("sha256") for f in index.get("files",[])}
  for doc in index.get("documents",[]):
    src = doc["source"]
    path = (root/src).resolve()
    try:
      if root not in path.parents:
        raise ValueError(src)
      digest = hashlib.sha256(path.read_bytes()).hexdigest()
      digests[src] = digest
      if digest != expected.get(src):
        warn(f"[复现] {src} 盘点 SHA-256 不符")
      ps = doc["paragraphs"]
      if path.suffix.lower()==".docx":
        orig = read_docx(path,src,[])["paragraphs"]
        if [p["text"] for p in orig] != [p["text"] for p in ps]:
          warn(f"[复现] {src} 索引段落不符")
        ps = orig
      docs[src] = {p["id"]:p for p in ps}
    except Exception as e:
      warn(f"[引文] {src} {e}")
  declared = set()
  for e in evidence if isinstance(evidence,list) else [evidence]:
    if not isinstance(e,dict):
      continue
    src = str(e.get("source",""))
    sha = digests.get(src)
    if sha and sha==e.get("sha256"):
      declared.add(src)
    if not sha or sha!=e.get("sha256") or not any(src in l and sha in l for l in md.splitlines()):
      warn(f"[复现] {src} SHA-256")
  return docs,digests,declared

def table(md, rows):
  ids, cols = [], []
  for line in md.splitlines():
    if "|" not in line:
      count = re.search(r"总数\s*[：:]?\s*(\d+)", line)
      if count and int(count[1])!=len(rows):
        warn("[判断表] 候选数标注不符")
      if rewrite(line):
        warn("[改写] MD")
      continue
    cells = [c.strip(" *`") for c in re.split(r"(?<!\\)\|",line.strip().strip("|"))]
    header = unpack({k:i for i,k in enumerate(cells)})
    if None not in header:
      cols = header
    elif cols and len(cells)>max(cols) and not re.fullmatch("[:-]+",cells[0]):
      cid,f,j,r,e,d = [cells[i].replace("\\|","|") for i in cols]
      ids.append(cid)
      if rewrite(d) or rewrite(r):
        warn(f"[改写] MD {cid}")
      if cid in rows:
        _,ff,jj,rr,ev,dd = rows[cid]
        if [f,j,r,d]!=[ff,jj,rr,dd] or any(q not in e or l not in e for _,l,q in citations(ev)):
          warn(f"[判断表] {cid} 与 JSON 不符")
  if len(ids)!=len(rows):
    warn("[判断表] 候选数不符")
  for cid in set(ids)|set(rows):
    if ids.count(cid)!=int(cid in rows):
      warn(f"[判断表] {cid} 编号不符")
  return len(ids)

def main():
  args = dict(zip(sys.argv[1::2],sys.argv[2::2]))
  if len(sys.argv)!=7 or args.keys()!={"--work","--out","--case"}:
    return 2
  work,out,path = (Path(args["--"+k]).resolve() for k in ("work","out","case"))
  if {out,path.parent} & {work,*work.parents} or "output" in map(str.lower,work.parts):
    return 2
  def save(**counts):
    report = dict(sha256=hashes, **counts, errors=list(dict.fromkeys(errors)),
                  warnings=list(dict.fromkeys(warnings)))
    work.mkdir(parents=True,exist_ok=True)
    tmp = work/f".check-{os.getpid()}"
    with tmp.open("xb") as f:
      f.write(json.dumps(report,ensure_ascii=False,indent=2).encode())
    tmp.replace(work/"delivery_check.json")
    print(f"errors={len(report['errors'])} warnings={len(report['warnings'])}")
    return int(bool(errors))

  case = read(path,warn)
  index = read(work/"candidates_index.json",warn)
  data = read(out/"result.json",fail)
  if errors:
    return save()
  md = read(out/"context_judgment.md",warn,True)
  if replacement({k:v for k,v in data.items() if k!="result"}):
    warn("[改写] JSON")
  contract(data,case.get("output_contract",{}))
  for k in "case_id result evidence status uncertainties".split():
    if data.get(k) is None or not str(data[k]).strip():
      fail("缺 $."+k)
  if errors:
    return save()
  if not isinstance(data["result"],(list,dict)):
    fail("$.result")
  expected = case.get("case_id") or index.get("case_id")
  if expected and data.get("case_id")!=expected:
    fail("case_id")
  if md and expected and str(expected) not in md.partition("|")[0]:
    warn("[判断表] 案号")
  items = {i["id"]:i for i in index.get("candidates",[])}
  known = set(index.get("candidate_ids",[]))|set(items)
  ev = data.get("evidence")
  docs,sha,declared = sources(index,path.parent,ev,md)
  result,seen,used = {},Counter(),set()
  for raw in rows(data.get("result"),known):
    row = unpack(raw)
    cid,_,j,_,e,_ = row
    if any(not x or str(x).strip() in ("","TODO","待填") for x in row) or not all(isinstance(x,str) for x in row[:4]+row[5:]):
      fail(f"[六要素] {cid}")
      continue
    if j not in ("应修改","应保留"):
      fail(f"[二选一] {cid}")
    seen[cid]+=1
    item = items.get(cid,{})
    if index and cid not in known:
      split = any(i.get("group") and cid.startswith(k) for k,i in items.items())
      fail("[越界] "+("[拆组] " if split else "")+cid)
    result[cid] = row
    review(raw,row,item)
    check(cid,e,item,docs,used)
  for cid in known-seen.keys():
    fail(f"[遗漏] {cid}")
  for cid,n in seen.items():
    if n>1:
      fail(f"[重复] 候选或分组 {cid}")
  check("",ev,{},docs,used)
  for src in used-declared:
    warn(f"[复现] {src} SHA-256")
  return save(source_sha256=sha, expected_count=len(known),
              json_count=sum(seen.values()), markdown_count=table(md,result))


if __name__=="__main__":
  raise SystemExit(main())
