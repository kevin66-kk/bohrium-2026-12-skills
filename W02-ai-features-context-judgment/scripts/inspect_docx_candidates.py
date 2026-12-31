"""Read Word anchors without judging."""
import os, hashlib, json, re, sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

def span(p,a,b):
  return dict(paragraph_id=p['id'],start=a,end=b,text=p['text'][a:b])

def level(e):
  if e is not None:
    for prop in e.iter('outlineLvl'):
      return int(prop.get('val'))+1

def read_docx(path,source,warn):
  ps,hs,cs,tables,styles,notes=[],[],{},[],{},{}
  def load(name):
    try:
      root=ET.fromstring(z.read('word/'+name+'.xml'))
      for e in root.iter():
        e.tag=e.tag.split('}')[-1]
        e.attrib={k.split('}')[-1]:v for k,v in e.items()}
      return root
    except (ET.ParseError,KeyError,BadZipFile) as ex:
      warn.append(f'{source} {name} {ex}')
      return []

  def heading(s):
    m=re.fullmatch(r'(?:heading|标题)\s*(\d?)',s,re.I)
    return int(m[1] or 1) if m else None

  def visit(e,p=None,t=0,n='',color=''):
    k,i=e.tag,e.get('id')
    if k in ('del','moveFrom','rPr','pPr'):
      return
    if k=='tbl':
      tables.append(dict(rows=[]))
      t=len(tables)
    if t:
      rows=tables[t-1]['rows']
      if k=='tr':
        rows.append([])
      if k=='tc':
        rows[-1].append([])
    if k in ('footnote','endnote'):
      n=k+':'+i
    if k=='p':
      pid='P'+str(len(ps)+1)
      p=dict(id=pid,text='',part=part)
      ps.append(p)
      style=next((x.get('val','') for x in e.findall('pPr/pStyle')),'')
      l=level(e.find('pPr')) or styles.get(style) or heading(style)
      if l and l<10:
        p['level']=l
      if n:
        p['note']=n
        notes.setdefault(n,[]).append(pid)
      if t:
        p['table']=f'T{t}/R{len(rows)}/C{len(rows[-1])}'
        rows[-1][-1].append(pid)
    if k=='r':
      h=e.find('rPr/highlight')
      color=h.get('val') if h is not None else ''
    a=len(p['text']) if p else 0
    if k.startswith('comment'):
      c=cs.setdefault(i,dict(id=i,text='',ranges=[]))
      loc=(int(p['id'][1:])-1,a) if p else (len(ps),0)
      if k=='commentRangeStart':
        active[i]=loc
      elif k=='commentRangeEnd' and i in active:
        j,b=active.pop(i)
        end=loc[0]
        ss=[span(q,b if u==j else 0,a if u==end else len(q['text']))
          for u,q in enumerate(ps[j:end+1],j)]
        c['ranges'].extend(ss)
      elif p and not c['ranges']:
        c['point']=span(p,a,a)
    if p:
      if k in ('footnoteReference','endnoteReference'):
        p.setdefault('note_refs',[]).append(dict(note=k[:-9]+':'+i,offset=a))
      val=(e.text or '') if k=='t' else dict(tab='\t',ptab='\t',br='\n',cr='\n',noBreakHyphen='‑',softHyphen='\xad').get(k)
      if val:
        p['text']+=val
        if color and color!='none':
          if hs and (hs[-1]['paragraph_id'],hs[-1]['end'],hs[-1]['color'])==(p['id'],a,color):
            a=hs.pop()['start']
          hs.append(dict(span(p,a,len(p['text'])),color=color))
    for child in (e[:1] if k=='AlternateContent' else e):
      visit(child,p,t,n,color)

  with ZipFile(path) as z:
    parts=[x[5:-4] for x in z.namelist() if x.startswith('word/') and x.endswith('.xml')]
    if 'styles' in parts:
      for e in load('styles'):
        name=e.find('name')
        if name is not None:
          styles[e.get('styleId')]=level(e) or heading(name.get('val',''))
    if 'comments' in parts:
      for c in load('comments'):
        i=c.get('id')
        cs[i]=dict(id=i,author=c.get('author',''),ranges=[],
              text=''.join(x.text or '' for x in c.iter('t')))
    for part in ['document']+sorted(x for x in parts if re.fullmatch(r'(footnotes|endnotes|header\d+|footer\d+)',x)):
      active={}
      for e in load(part):
        visit(e)
      if active:
        warn.append(f'{source} 批注未闭合')
  for p in ps:
    for ref in p.get('note_refs',[]):
      ref['paragraph_ids']=notes.get(ref['note'],[])
  for c in cs.values():
    c['quote']='\n'.join(a['text'] for a in c['ranges'])
  return dict(source=source,paragraphs=ps,tables=tables,comments=list(cs.values()),highlights=hs)


def load_case(root,warn):
  files,docs,meta,mats=[],[],{},[]
  paths=sorted(p for p in root.rglob('*') if p.is_file() and not p.is_symlink()
         and p.suffix.lower() in ('.json','.docx','.txt','.md') and not p.name.startswith('~$'))
  data,scopes={},{}
  for f in paths:
    if f.suffix.lower()!='.json':
      continue
    try:
      o=json.loads(f.read_bytes())
      if isinstance(o,list):
        o=dict(candidates=o)
      if isinstance(o,dict):
        data[f]=o
        if f.name=='input.json' and o.get('case_id'):
          scopes[f.parent]=o['case_id']
    except (OSError,ValueError):
      pass
  ids=set(scopes.values())
  case=data.get(root/'case.json',{}).get('case_id')
  if not case and len(ids)>1:
    sys.exit('请逐案盘点')
  case=case or next(iter(ids),'')
  revision=''
  for f in paths:
    o=data.get(f,{})
    if o.get('case_id',next((scopes[d] for d in f.parents if d in scopes),case))!=case:
      continue
    s=f.relative_to(root).as_posix()
    rec=dict(source=s,read_status='ok')
    files.append(rec)
    try:
      raw=f.read_bytes()
      rec['sha256']=hashlib.sha256(raw).hexdigest()
      ext=f.suffix.lower()
      if ext=='.docx':
        before=len(warn)
        docs.append(read_docx(f,s,warn))
        if len(warn)>before:
          rec['read_status']='partial'
        continue
      if f.name in ('task-instruction.txt','output-requirements.md'):
        continue
      if ext=='.json':
        if f not in data:
          raise ValueError('JSON')
        meta[s]=o
        revision=o.get('case_revision',revision)
        m=o.get('material',{})
        if isinstance(m,dict) and (key:=m.get('path') or m.get('filename')):
          mats.append(dict(manifest=s,path=key,expected_sha256=m.get('sha256')))
        lines=o.get('paragraphs',o.get('text','') if not m and f.name!='case.json' else '')
      else:
        lines=raw.decode('utf-8-sig')
      if lines:
        if isinstance(lines,str):
          lines=lines.splitlines()
        ps=[dict(id=f'P{i}',text=str(t)) for i,t in enumerate(lines,1)]
        docs.append(dict(source=s,paragraphs=ps,comments=[],highlights=[]))
    except (ValueError,OSError,BadZipFile,RuntimeError,LookupError,TypeError) as ex:
      rec.update(read_status='failed')
      warn.append(f'{s} {ex}')
  for m in mats:
    path=Path(m['path'])
    found=[f for f in files if Path(f['source'])==Path(m['manifest']).parent/path] or [
      f for f in files if Path(f['source']).name==path.name]
    if len(found)!=1:
      m.update(read_status='ambiguous' if found else 'missing',sha256=None)
      warn.append(f'{path} {m["read_status"]}')
    else:
      m.update(found[0])
      if m['expected_sha256']:
        m['sha256_match']=m['expected_sha256'].lower()==m.get('sha256')
        if not m['sha256_match']:
          warn.append(f'{path} SHA-256 不符')
  return dict(case_id=case,case_revision=revision,files=files,materials=mats,documents=docs),meta

def overlap(a,b):
  return a['paragraph_id']==b['paragraph_id'] and a['start']<b['end'] and b['start']<a['end']

def story(p):
  return p.get('note',p.get('part'))

LOCK=r'(?<!未)(?<!不)锁定|禁改|勿改|保护区|只读|原样保留|逐字保留|(?:不可|不得|禁止|请勿|严禁)[更修删动改]|须保留'
SCOPE=LOCK+r'|作者(?:要求|说明|范围)|编辑范围|仅复核|只允许'
TITLE=r'摘要|引言|背景|理论框架|概念界定|(?:研究|材料与|研究对象与)?(?:命题|假设|设计|方法|内容|价值|意义|结果|局限性?|伦理\w*|结论)|讨论|管理建议|参考文献|methods|results|discussion|limitations|ethics'

def row(p):
  return p.get('table','').rsplit('/',1)[0]

def navigate(doc,out,cues,rule):
  s=doc['source']
  prev=object()
  rows={}
  ps=doc['paragraphs']
  for p in ps:
    rows.setdefault(row(p),[]).append(p)
  for c in doc['comments']:
    if re.search(SCOPE,c['text']) or '作者' in c.get('author',''):
      rule(s,'comment:'+c['id'],c['text'],c['ranges'])
  for p in ps:
    now=story(p)
    t,i=p['text'].strip(),p['id']
    label=re.sub(r'^[#\s\d.、（）一二三四五六七八九十]+','',t).split('：')[0]
    title=label if 'table' not in p and ('level' in p or re.fullmatch(TITLE,label,re.I)) else ''
    if now!=prev:
      stack=[]
      zone=None
    if title:
      l=p.get('level',1+t.split(' ')[0].strip('.').count('.'))
      stack=[v for v in stack if v[0]<l]+[(l,title)]
    if title or now!=prev:
      out.append(dict(source=s,title=title or now or '正文',start=i))
    prev=now
    out[-1]['end']=i
    p['section']=out[-1]['title']
    if len(stack)>1:
      p['parent_sections']=[x[1] for x in stack[:-1]]
    for m in re.finditer(r'[^。！？\n]+[。！？]*',p['text']):
      if re.search('观察|对照|样本|抽样|测量|访谈|干预|关联|相关|一致|因果|必须|混杂|限于|仅|未|不能|无法|伦理|同意|授权|匿名|不得|命题|定义|界定|假设',m[0]):
        cues.append(dict(span(p,*m.span()),source=s))
    if re.search(r'(锁定区?|保护区|禁改区).?结束',t):
      zone=None
      continue
    if zone is not None:
      zone.append(span(p,0,len(p['text'])))
    if re.search(SCOPE,t):
      if key:=row(p):
        if key in rows:
          rule(s,key,' | '.join(q['text'] for q in rows.pop(key)))
      elif re.search(r'(锁定区|保护区|禁改区)(开始|】?$)',t):
        zone=[]
        rule(s,i,t,zone)
      else:
        rule(s,i,t,[span(p,0,len(p['text']))] if re.match('【(锁定|禁改|只读)】',t) else [])

def locks(rules,items,docs):
  for r in rules:
    src,t=r['source'],r['text']
    spec=r.pop('spec') or {}
    if not spec:
      t='，'.join(x for x in re.split('[，,。；]',t) if re.search(LOCK,x) and not re.search('解除锁定|无锁定|锁定区：无',x))
      if not t:
        continue
    ss=r['segments']
    refs=re.findall(r'(?<!\w)P(\d+)(?:\s*[-–至到]\s*P?(\d+))?',t,re.A)
    if not ss:
      for s,d in docs.items():
        if (src in docs and src!=s) or spec.get('source',s)!=s:
          continue
        for p in d['paragraphs']:
          pid=p['id']
          if refs and not any(int(a)<=int(pid[1:])<=int(b or a) for a,b in refs):
            continue
          quotes=[spec['quote']] if spec.get('quote') else re.findall('“([^”]+)”',t)
          if quotes and pid!=r['location']:
            for q in quotes:
              ss.extend(dict(span(p,*m.span()),source=s) for m in re.finditer(re.escape(q),p['text']))
          elif refs or any(name in (t.split('：')[-1].strip('。 '),spec.get('section')) or re.search(re.escape(name)+'(?:一?节|部分|锁定|不得|禁改)',t)
            for name in [p['section']]+p.get('parent_sections',[])):
            ss.append(dict(span(p,spec.get('start',0),spec.get('end',len(p['text']))),source=s))
    r['candidate_ids']=[]
    for cid,v in items.items():
      if re.search(r'(?<![\w-])'+re.escape(cid)+r'(?![\d-])',t,re.A) or any(
        a['source']==b.get('source',src) and overlap(a,b) for a in v['anchors'] for b in ss):
        v.update(locked=True)
        v.setdefault('lock_evidence',[]).append(dict(source=src,location=r['location']))
        r['candidate_ids'].append(cid)

def assemble(index,meta,warn):
  items,refs,decl={},{},{}
  outline,cues,rules=[],[],[]
  docs={d['source']:d for d in index['documents']}
  def item(cid):
    return items.setdefault(cid,dict(id=cid,labels=[],anchors=[],contexts=[],locked=False))
  def rule(s,i,t,ss=None,spec=None):
    rules.append(dict(source=s,location=i,text=t,segments=[] if ss is None else ss,spec=spec))
  for s,o in meta.items():
    for k,v in o.items():
      if re.match('locked|author_|edit.*scope|锁定|作者要求',k):
        for x in v if isinstance(v,list) else [v]:
          rule(s,k,str(x),spec=(x if isinstance(x,dict) else dict(lock=True)) if k.startswith(('locked','锁定')) else None)
      if k not in ('candidate_ids','candidate_groups','candidates','candidate_list','script_candidates','候选清单'):
        continue
      if isinstance(v,dict):
        v=[dict(x,id=i) if isinstance(x,dict) else dict(id=i,quote=x) for i,x in v.items()]
      for x in v:
        if not isinstance(x,dict):
          x=dict(id=x)
        cid=str(x.get('candidate_id') or x.get('id') or x.get('候选编号') or '')
        if not cid:
          continue
        item(cid)
        if k=='candidate_groups':
          items[cid]['group']=x
        else:
          decl[cid]=x
        if 'comment_id' in x:
          refs[str(x['comment_id'])]=cid
  prefix=re.escape(index['case_id']) or '[A-Za-z]+[0-9]*'
  pat=re.compile(r'(?<![\w-])(?:'+'|'.join([*map(re.escape,items),prefix+r'-\d+'])+r')(?![\w-])',re.A)
  def labels(s,t,ss=None,ref=None):
    ids=[m for m in pat.finditer(t) if not re.search(r'(示例|见|参考|参照|同|对照|例如)[：: ]*(候选(编号)?)?[ ：:【\[]*$',t[:m.start()])]
    if ref in refs:
      ids=[None]
    if ss is not None and len(ids)>1:
      warn.append(f'批注 {ref} 多个编号')
      return
    for m in ids:
      cid=m[0] if m else refs[ref]
      if decl and cid not in items:
        warn.append(cid+' 不在清单')
        continue
      a=item(cid)
      for loc in ss if ss is not None else [span(p,*m.span())]:
        a['labels'].append(dict(loc,source=s,comment_id=ref))

  for s,d in docs.items():
    navigate(d,outline,cues,rule)
    for c in d['comments']:
      labels(s,c['text'],c['ranges'] or ([c['point']] if 'point' in c else []),c['id'])
    marked={h['paragraph_id'] for h in d['highlights']}
    for p in d['paragraphs']:
      if p['id'] in marked or not re.search(SCOPE,p['text']):
        labels(s,p['text'])

  for cid,v in items.items():
    opts=[]
    group=v.get('group')
    x=group or decl.get(cid,{})
    q=x.get('quote') or x.get('text') or x.get('expression')
    for s,d in docs.items():
      ps=d['paragraphs']
      for p in ps:
        pid,t=p['id'],p['text']
        hs=[h for h in d['highlights'] if h['paragraph_id']==pid]
        ls=[b for b in v['labels'] if b['source']==s and b['paragraph_id']==pid]
        if x.get('paragraph_anchor','') not in t or x.get('paragraph_id',pid)!=pid:
          continue
        if group:
          spans=[]
          pos=t.index(x.get('paragraph_anchor',''))
          for word in x.get('members') or ['']:
            if isinstance(word,dict):
              word=word.get('text') or word.get('quote')
            if not word:
              break
            a=next((h['start'] for h in hs if h['text']==word and h['start']>=pos),t.find(word,pos))
            if a<0:
              break
            pos=a+len(word)
            spans.append(span(p,a,pos))
          else:
            opts.append((100*bool(ls)+sum(overlap(h,b) for b in spans for h in hs),s,spans))
          continue
        if q:
          for m in re.finditer(re.escape(q),t):
            b=span(p,*m.span())
            opts.append((3+any(overlap(b,h) for h in hs),s,[b]))
        for b in ls:
          if b['comment_id'] and b['text']:
            marks=[h for h in hs if overlap(b,h)]
            opts.append((6,s,marks if len(marks)==1 else [b]))
          else:
            for h in hs:
              gap=t[min(h['end'],b['end']):max(h['start'],b['start'])]
              if not re.search(r'\w',gap):
                opts.append((5,s,[h]))
          if 'table' in p:
            for h in d['highlights']:
              if row(ps[int(h['paragraph_id'][1:])-1])==row(p):
                opts.append((2,s,[h]))
    score=max((a[0] for a in opts),default=0)
    top=[o for o in opts if o[0]==score]
    if score==6 and len({(b['source'],b['comment_id']) for b in v['labels']})==1:
      top=[(6,top[0][1],[a for _,_,ss in top for a in ss])]
    if len(top)!=1:
      warn.append(cid+' 无法唯一定位')
      continue
    _,s,spans=top[0]
    ps=docs[s]['paragraphs']
    for b in spans:
      colors=[h['color'] for h in docs[s]['highlights'] if overlap(h,b)]
      v['anchors'].append(dict(b,source=s,colors=colors))
    for pid in dict.fromkeys(b['paragraph_id'] for b in spans):
      i=int(pid[1:])-1
      p=ps[i]
      def window(rows):
        return [q['id'] for q in rows if story(q)==story(p)]
      v['contexts'].append(dict(source=s,current=pid,section=p['section'],
        before=window(ps[max(i-2,0):i]),after=window(ps[i+1:i+3])))
  locks(rules,items,docs)
  free=[]
  for s,d in docs.items():
    for h in d['highlights']:
      h['candidate_ids']=[i for i,v in items.items() if any(
        a['source']==s and overlap(a,h) for a in v['anchors'])]
      if not h['candidate_ids']:
        free.append(dict(h,source=s))
  if not items:
    warn.append('无候选编号')
  if any(h['color']=='yellow' for h in free):
    warn.append('黄标未绑定')
  ids=sorted(items,key=lambda i:re.sub(r'\d+',lambda m:m[0].zfill(10),i))
  index.update(candidate_ids=ids,candidates=[items[i] for i in ids],author_requirements=rules,
    locked_ranges=[i for i,r in enumerate(rules) if 'candidate_ids' in r],section_outline=outline,
    design_and_boundary_cues=cues,unassigned_highlights=free,warnings=warn,version='3.0',python=sys.version.split()[0])

if __name__=='__main__':
  args=dict(zip(sys.argv[1::2],sys.argv[2::2]))
  if len(sys.argv)!=5 or args.keys()!={'--input','--out'}:
    sys.exit(2)
  root,work=(Path(args[k]).resolve() for k in ('--input','--out'))
  if not root.is_dir() or root in (work,*work.parents) or work in root.parents or 'output' in map(str.lower,work.parts):
    sys.exit(2)
  warn=[]
  index,meta=load_case(root,warn)
  assemble(index,meta,warn)
  work.mkdir(parents=True,exist_ok=True)
  temp=work/f'.index-{os.getpid()}'
  with temp.open('xb') as f:
    f.write(json.dumps(index,ensure_ascii=False,separators=(',',':')).replace('},{"','},\n{"').encode())
  temp.replace(work/'candidates_index.json')
  print(index['case_id'],len(index['candidate_ids']),'warnings',len(warn))
