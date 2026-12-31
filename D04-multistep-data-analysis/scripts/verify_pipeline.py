#!/usr/bin/env python3
"""Audit a delivery in place. Never execute code from the data or delivery directory."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sys
sys.dont_write_bytecode = True

import numpy as np
from PIL import Image, ImageChops

import pipeline_runner as runner


def digest(path):
    with path.open('rb') as stream:
        sha = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1048576), b''):
            sha.update(chunk)
    return sha.hexdigest()


def read(path):
    def invalid(x):
        raise ValueError('Nonfinite JSON ' + x)
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError('duplicate JSON key')
        return obj
    return json.loads(path.read_text('utf-8-sig'), object_pairs_hook=unique, parse_constant=invalid)


def read_csv(path):
    with path.open('r', encoding='utf8', newline='') as stream:
        r = csv.DictReader(stream, strict=True)
        return list(r), r.fieldnames


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def confined(out, name):
    path = (out/name).resolve()
    require(out in path.parents, 'invalid artifact path ' + name)
    return path


def check_chain(out, work, expected):
    prev, cps, files = None, [], {}
    for i in range(1,6):
        rel = 'checkpoints/stage_%02d.json' % i
        p = out/rel
        cp = read(p)
        require(cp['stage']==i and cp['step']==runner.STAGES[i-1], rel+' identity')
        require(cp['parent_sha256']==prev, rel+' parent SHA-256 mismatch')
        require(cp['status'] in ('ok','degraded'), rel+' failed')
        prev = digest(p)
        if work:
            require(digest(work/rel)==prev, rel+' differs from work')
        for name,h in cp['files'].items():
            require(name not in files, 'conflicting owner '+name)
            require(digest(confined(out,name))==h, name+' SHA-256 mismatch at '+rel)
            files[name] = i
        cps.append(cp)
    for i, names in enumerate([['ingest.json','aligned.csv'],['cleaned.csv','cleaning_ledger.json'],
                               ['statistics.json'],['figures.json','code/replot.py'],
                               ['analysis_report.md','report_template.md','result.json','case.json',
                                'reproduction.json','pipeline_config.json','code/replay.py']], 1):
        require(all(files.get(name)==i for name in names), 'missing checkpoint artifact stage %d'%i)
    manifest = read(out/'ingest.json')
    raw = manifest['raw_files']
    require(raw, 'no sources')
    for item in raw:
        snap = confined(out,item['snapshot'])
        require(files[item['snapshot']]==1 and digest(snap)==item['sha256'] and
                item['bytes']==snap.stat().st_size, 'source snapshot drift')
        original = Path(item['path'])
        if work and original.is_file():
            require(digest(original)==item['sha256'], 'original input SHA-256 drift: '+item['path'])
    rep = read(out/'reproduction.json')
    code = rep['script_sha256']
    for name in runner.CODE:
        require(files['code/'+name]==5 and digest(out/'code'/name)==code[name], name+' code version drift')
    cfg, case = read(out/'pipeline_config.json'), read(out/'case.json')
    if expected is not None:
        require(case==expected, 'case.json differs from provided contract')
    require(rep['case_sha256']==runner._digest(case), 'case version mismatch')
    for i, cp in enumerate(cps,1):
        signature = runner._dependencies(i,cfg,raw,code,rep['versions'],case)
        require(cp['signature']==signature, 'stage %d config/code mismatch'%i)
    v = read(out/'figures.json')
    for f in v['figures']:
        require(files[f['png']]==files[f['pdf']]==4,'figure provenance')
    log = [json.loads(line) for line in (out/'run.jsonl').read_text('utf8').splitlines()]
    for cp in cps:
        require(any(e['stage']==cp['stage'] and e.get('sha256')==digest(out/runner._checkpoint(cp['stage']))
                    for e in log), 'run log missing stage %s'%cp['stage'])


def check_table(out):
    a, l = read(out/'ingest.json'), read(out/'cleaning_ledger.json')
    rows, fields = read_csv(out/'aligned.csv')
    clean, cols = read_csv(out/'cleaned.csv')
    require(a['aligned_sha256']==l['aligned_sha256']==digest(out/'aligned.csv'), 'aligned SHA-256 drift')
    require(l['clean_sha256']==digest(out/'cleaned.csv'), 'cleaned.csv SHA-256 drift')
    require(a['fields']==fields==cols and len(set(cols))==len(cols)>0, 'field mapping mismatch')
    require(len(rows)==a['n_rows']==l['n_before']==len(a['row_sources']), 'alignment row count')
    require(len(clean)==l['n_after']==len(l['source_rows'])>0, 'clean row count')
    source_n = {s['id']:s['n_rows'] for s in a['sources']}
    n = source_n[a['selected']]
    for j in a['joins']:
        require(n==j['n_before'] and n-j['dropped']+j['expanded']==j['n_after'], 'join conservation')
        n = j['n_after']
    require(n==len(rows), 'selected table row count')
    sizes = [source_n[a['selected']]]+[source_n[j['table']] for j in a['joins']]
    for ids in a['row_sources']:
        require(len(ids)==len(sizes) and ids[0] is not None and all(
            x is None or 1<=x<=m for x,m in zip(ids,sizes)), 'invalid source locator')
    original = [tuple(r[k] for k in fields) for r in rows]
    require(n-len(set(original))==l['duplicate_count'],'duplicate count')
    remaining = set(range(1,n+1))
    for step in l['steps']:
        require(step['n_before']==len(remaining),'ledger start count')
        removed = set(step['removed'])
        require(removed<=remaining and len(removed)==len(step['removed']),'duplicate or absent removal')
        remaining -= removed
        require(step['n_after']==len(remaining),'ledger end count')
    require(sorted(remaining)==l['source_rows'],'ledger row conservation')
    for edit in l['changes']:
        row = rows[edit['row']-1]
        require(row[edit['field']]==edit['before'], 'original cell mismatch')
        row[edit['field']] = edit['after']
    require([rows[i-1] for i in sorted(remaining)]==clean,'cleaned.csv differs from ledger reconstruction')
    missing = {k:sum(r[k]=='' for r in clean) for k in fields}
    require(missing==l['missing_by_field'] and sum(missing.values())==l['missing_count'],'missing count')
    require(len(l['outliers']['flags'])==l['outlier_count'],'outlier count')
    for flag in l['outliers']['flags']:
        require(flag['row'] in remaining and float(rows[flag['row']-1][flag['field']])==flag['value'],
                'flagged value drift')
    for i in range(1,6):
        require(read(out/runner._checkpoint(i))['n_rows']==(n if i==1 else len(clean)), 'checkpoint row count')


def check_statistics(out, recompute):
    s, l = read(out/'statistics.json'), read(out/'cleaning_ledger.json')
    rows, fields = read_csv(out/'cleaned.csv')
    require(s['clean_sha256']==digest(out/'cleaned.csv'), 'statistics clean SHA-256 mismatch')
    require(s['n_rows']==s['n']==len(rows),'analysis n')
    require(set(l['numeric'])==set(s['descriptive']), 'missing numeric summary')
    for k,d in s['descriptive'].items():
        vals = [float(r[k]) for r in rows if r[k]]
        require(d['n']==len(vals) and d['missing']==len(rows)-len(vals), 'descriptive n '+k)
        if vals:
            require(math.isclose(math.fsum(x/len(vals) for x in vals), d['mean'],
                                 rel_tol=1e-11,abs_tol=1e-14*max(1,max(map(abs,vals)))), 'mean '+k)
            q = np.percentile(vals,[0,25,50,75,100])
            require(np.allclose(q,[d[name] for name in ('min','q1','median','q3','max')],
                                rtol=1e-12, atol=1e-14), 'quantiles '+k)
            if len(vals)>1:
                require(math.isclose(float(np.std(vals,ddof=1)),d['sd'],rel_tol=1e-12,abs_tol=1e-14),'sd '+k)
    for k,d in s['frequencies'].items():
        freq = Counter(r[k] for r in rows if r[k])
        require(d['n']==sum(freq.values()) and d['distinct']==len(freq) and
                all(freq[v]==n for v,n in d['top'].items()),'frequency '+k)
    for t in s['tests']:
        names = t['variables']
        complete = [r for r in rows if all(r[k] for k in names)]
        if t['kind']=='pairwise':
            complete = [r for r in complete if r[names[0]] in t['contrast']]
        require(t['n']==len(complete)==len(rows)-t['excluded'],'complete-case n for '+t['method'])
        for k in ('p','p_adjusted'):
            require(t.get(k) is None or 0<=t[k]<=1, 'p outside [0,1]')
        ci = t['ci95']
        require('effect' in t and 'effect_name' in t and (ci is None or len(ci)==2 and (
                None in ci or ci[0]<=ci[1])), 'effect/CI invalid')
    if recompute:
        from science import analyze
        cfg = read(out/'pipeline_config.json').get('analysis',{})
        computed = analyze(rows,fields,dict(cfg,numeric=l['numeric']))
        require(all(s[k]==v for k,v in computed.items()),'statistical recomputation differs; check versions')


def check_figures(out):
    v = read(out/'figures.json')
    s = read(out/'statistics.json')
    rows, _ = read_csv(out/'cleaned.csv')
    require(v['clean_sha256']==digest(out/'cleaned.csv') and
            v['statistics_sha256']==digest(out/'statistics.json'), 'plot input SHA-256 mismatch')
    require(v['figures'] and v['n_rows']==len(rows),'missing plot or n')
    for f in v['figures']:
        kind, cols = f['kind'], f['columns']
        def used(r):
            if kind=='completeness':
                return True
            return all(r[k] and (k not in f['numeric'] or math.isfinite(float(r[k]))) for k in cols)
        ids = [i for i,r in enumerate(rows,1) if used(r)]
        mask = hashlib.sha256(','.join(map(str,ids)).encode('ascii')).hexdigest()
        require(f['n']==len(ids)==len(rows)-f['excluded'] and f['row_sha256']==mask,kind+' sample drift')
        data = [rows[i-1] for i in ids]
        if kind=='histogram':
            x = [float(r[cols[0]]) for r in data]
            require(np.histogram(x,bins=f['edges'])[0].tolist()==f['counts'] and
                    np.percentile(x,50)==f['median']==s['descriptive'][cols[0]]['median'],'histogram bin drift')
        if kind=='group':
            require(set(f['groups'])=={r[cols[0]] for r in data},'missing group')
            for key, d in f['groups'].items():
                x = [float(r[cols[1]]) for r in data if r[cols[0]]==key]
                require(d['n']==len(x) and np.percentile(x,[25,50,75]).tolist()==
                        [d['q1'],d['median'],d['q3']], 'plotted group summary')
                if key in s['group_summary']:
                    require(all(s['group_summary'][key][k]==val for k,val in d.items()),'group statistics drift')
        if kind=='contingency':
            freq = Counter((r[cols[0]],r[cols[1]]) for r in data)
            a,b = f['levels']
            require([[freq[i,j] for j in b] for i in a]==f['counts'], 'plotted frequencies')
        if kind=='counts':
            require(Counter(r[cols[0]] for r in data)==f['counts'], 'category chart drift')
        if kind=='completeness':
            require({k:sum(bool(r[k]) for r in data) for k in cols}==f['counts'], 'coverage chart drift')
        with Image.open(confined(out,f['png'])) as im:
            require(im.format=='PNG' and min(im.size)>=900 and min(im.info.get('dpi',(0,0)))>=299.9,
                    'PNG size or dpi '+kind)
            rgb = im.convert('RGB')
            box = ImageChops.difference(rgb,Image.new('RGB',im.size,'white')).getbbox()
            require(box and min(box[0],box[1],im.width-box[2],im.height-box[3])>=10,
                    'PNG blank or clipped/nonwhite margin '+kind)
        pdf = confined(out,f['pdf']).read_bytes()
        require(pdf.startswith(b'%PDF-') and pdf.rstrip().endswith(b'%%EOF') and b'/FontFile2' in pdf
                and not re.search(rb'/Subtype\s*/Type3\b',pdf), 'PDF invalid or TrueType absent '+kind)


def check_result(out, expected):
    result = read(out/'result.json')
    case, cfg = read(out/'case.json'), read(out/'pipeline_config.json')
    a,l,s,v = [read(out/n) for n in ('ingest.json','cleaning_ledger.json','statistics.json','figures.json')]
    require(result['case_id']==case.get('case_id',cfg.get('case_id','local')),'case_id mismatch')
    if expected is not None:
        require(case==expected, 'case differs')
    require(result['case_id'] is not None and str(result['case_id']).strip(),'case_id missing')
    specs = runner.contract_fields(case.get('output_contract'))
    incomplete = [k for k,spec in specs.items() if k not in result or not runner._fits(result[k],spec)]
    require(not incomplete and not result['unresolved_fields'], 'unresolved output_contract '+
            str(incomplete or result['unresolved_fields']))
    cps = [read(out/runner._checkpoint(i)) for i in range(1,5)]
    regenerated = runner.build_result(case,cfg,runner._proof(out,cps),a,l,s,v)
    require(result==regenerated,'result.json differs from disk evidence or binding')
    require(result['checkpoints']['stage_05']['status']==read(out/runner._checkpoint(5))['status'],
            'report checkpoint status')
    require(result['status'] in ('completed','completed_with_warnings'),'partial result')


def check_report(out):
    a,l,s,v = [read(out/n) for n in ('ingest.json','cleaning_ledger.json','statistics.json','figures.json')]
    result, cfg = read(out/'result.json'), read(out/'pipeline_config.json')
    report = (out/'analysis_report.md').read_text('utf8')
    require((out/'report_template.md').read_text('utf8')==runner.REPORT_TEMPLATE,'report template drift')
    require(report==runner.render_report(a,l,s,v,result,cfg),'analysis_report.md numeric or text mismatch')
    lines = [line.strip('| ').split(' | ') for line in report.splitlines() if line.startswith('| ')]
    m = {'n_raw':a['n_rows'], 'n_clean':l['n_after'], 'n_removed':l['n_before']-l['n_after'],
         'missing_count':l['missing_count'],'duplicate_count':l['duplicate_count'],
         'outlier_count':l['outlier_count'],'tests':len(s['tests'])}
    require(m==result['metrics'] and all([k,str(n)] in lines for k,n in m.items()),'report count discrepancy')
    def compare(records, first, keys):
        if not records:
            return
        head = next(i for i,row in enumerate(lines) if row[0]==first and set(keys)<=set(row))
        for i,record in enumerate(records,head+2):
            for k in keys:
                text = lines[i][lines[head].index(k)]
                expected = record.get(k)
                require(text=='—' if expected is None else json.loads(text)==expected,
                        'report numeric mismatch '+k)
    for group,label in [('descriptive','字段'),('group_summary','组别')]:
        compare(s[group].values(),label,['n','missing','mean','sd','median','q1','q3','min','max','ci95'])
    compare(s['tests'],'method',['n','statistic','p','p_adjusted','effect','ci95'])
    for f in v['figures']:
        require('('+f['png']+')' in report and '('+f['pdf']+') · n='+str(f['n'])+' ·' in report,
                'report figure n or link')


def verify(out, work=None, case=None, recompute=False):
    out = Path(out).resolve()
    errors, passed = [], []
    for label, check, args in [
            ('lineage',check_chain,(out,work,case)),('ledger',check_table,(out,)),
            ('statistics',check_statistics,(out,recompute)),('figures',check_figures,(out,)),
            ('contract',check_result,(out,case)),('report',check_report,(out,))]:
        try:
            check(*args)
            passed.append(label)
        except Exception as e:
            errors.append(label+' '+type(e).__name__+': '+str(e))
    return dict(status='FAIL' if errors else 'PASS', passed=passed, errors=errors, recomputed=recompute)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,default=Path('/app/output'))
    p.add_argument('--work',type=Path)
    p.add_argument('--case',type=Path)
    p.add_argument('--recompute',action='store_true')
    args = p.parse_args()
    try:
        audit = verify(args.out,args.work,read(args.case) if args.case else None,args.recompute)
    except Exception as exc:
        audit = dict(status='FAIL', errors=[str(exc)])
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    sys.exit(0 if audit['status']=='PASS' else 1)

