"""Write a synthetic CSV, a SQL fixture and editable templates into an external folder."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from pipeline_runner import REPORT_TEMPLATE

CSV = """obs,station,reading
1,u,0
2,u,2
3,u,3
4,u,5
5,v,4
6,v,6
7,v,8
8,v,12
9,v,NA
5,v,4
"""
SQL = """CREATE TABLE stations(code TEXT PRIMARY KEY, arm TEXT NOT NULL);
INSERT INTO stations VALUES ('u', 'North'), ('v', 'South');
"""
CONFIG = {
    "title": "合成示意输出 · 站点读数",
    "question": "样本站点间的读数分布有什么差异？",
    "ingest":{"table":"readings.csv","joins":[
        {"table":"stations","left_on":"station","right_on":"code","how":"left"}]},
    "clean":{"dedup":"exact","keys":["obs"], "text":["obs"],
             "units":{"reading":{"unit":"mV"}}, "bounds":{"reading":[0,10]}},
    "analysis":{"y":"reading","group":"arm","methods":["group"],"categorical":None,
                "independent":True,"group_method":"mannwhitney","seed":1729},
    "bindings":{"mean_reading":"statistics.descriptive.reading.mean"},
    "limitations":["合成独立记录演示。站点和分组一一对应，无法分离两者的影响。"]
}
CASE = {"case_id":"synthetic-only", "output_contract":["n_clean","mean_reading","quality_checks"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('dest', type=Path, help='a new folder outside the skill')
    p.add_argument('--resume',action='store_true')
    p.add_argument('--prepare-only',action='store_true')
    a = p.parse_args()
    d = a.dest.resolve()
    if d==ROOT or ROOT in d.parents:
        p.error('choose a location outside the skill')
    data = d / 'input'
    cfg = d / 'pipeline_config.json'
    if not a.resume:
        d.mkdir(parents=True, exist_ok=False)
        data.mkdir()
        (d/'templates').mkdir()
        for file, obj in [(data/'readings.csv',CSV), (d/'schema.sql',SQL), (cfg,CONFIG),
                          (data/'case.json',CASE), (d/'templates/report_template.md',REPORT_TEMPLATE),
                          (d/'templates/pipeline_config_template.json',CONFIG)]:
            body = obj if isinstance(obj,str) else json.dumps(obj,ensure_ascii=False,indent=2)+'\n'
            file.write_bytes(body.encode('utf8'))
        conn = sqlite3.connect(data/'lookup.sqlite')
        try:
            conn.executescript(SQL)
        finally:
            conn.close()
    if not a.prepare_only:
        subprocess.check_call([sys.executable,'-B',str(ROOT/'scripts/pipeline_runner.py'),'run-all',
                               '--input',str(data),'--work',str(d/'work'),'--out',str(d/'output'),
                               '--config',str(cfg), *(['--resume'] if a.resume else [])])


if __name__=='__main__':
    main()

