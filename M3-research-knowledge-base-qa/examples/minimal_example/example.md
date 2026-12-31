# 示例 · 从九份虚构科研文件到可查副本

仅在一次性空白演示环境复跑。两个 Python 块按顺序分别用 `python -B -X utf8` 执行，夹在其中的命令按原顺序运行。使用自有临时目录时一并替换 `/input`、`/app` 和 `/skills/weekly-skill`。本例用登记表模拟访问限制，未变更系统权限。

## 准备示例输入

仅制备样例时写入空目录，随后将整个输入视为只读。九份科研文件含一个副本，另有三份控制文件和两份管理资料。

```python
import json
from pathlib import Path

src = Path("/input")
src.mkdir(parents=True, exist_ok=True)
assert not any(src.iterdir())
case = dict(case_id="demo-pressure", output_contract={
    "status":"string", "answers":"array", "evidence":"array",
    "operations":"array", "uncertainties":"array"})
files = {
    "case.json": json.dumps(case),
    "task.md": "逐问按表中正则查全库。写九行科研文件目录 catalog.csv，"
               "恢复 T 的现行副本到 restored/t.md。交付 result.json 和 qa_report.md。",
    "questions.tsv": "id\tquestion\tquery\n"
        "Q1\tA 组按哪版交接，旧记录有何偏差？\tA 组在\n"
        "Q2\tB 组可统一时限吗？\tms\n"
        "Q3\t登记的探头代码是什么？\tprobe\n"
        "Q4\t原始表中的电压读数？\t电压|mV|伏特|voltage\n"
        "Q5\tA 组这两版正文注明了湿度吗？\t湿度|RH|humidity|%",
    "versions.md": "A 组采用 lab/t_v2.md，lab/t_v1.md 仅供追溯。",
    "manifest.csv": "id,path,alias,status\nT,lab/t_v2.md,甲样,current\n"
                    "D,private/raw.csv,原始表,权限受限未随库提供",
    "lab/t_v1.md": "A 组在 6 kPa 下未通过。",
    "lab/t_v2.md": "A 组在 8 kPa 下通过。",
    "lab/east.csv": "组别,站点,时限\nB,东组,常温 2 ms",
    "lab/west.tsv": "组别\t站点\t时限\nB\t西组\t低温 4 ms",
    "lab/code.json": '{"probe":"M-7"}',
    "lab/unit.txt": "压力单位为 kPa。",
    "lab/log.txt": "每周备份一次。",
    "lab/period.txt": "采样间隔为 5 s。"
}
files["backup/t_v2.md"] = files["lab/t_v2.md"]
for name, text in files.items():
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write((text + "\n").encode())
```

## Step 1　建库并核读

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_kb.py --out /app/work --batch /input/questions.tsv --regex --limit 5 > /app/work/demo_hits.json
python -B /skills/weekly-skill/scripts/index_kb.py --out /app/work --diff lab/t_v1.md lab/t_v2.md
python -B /skills/weekly-skill/scripts/index_kb.py --out /app/work --show versions.md --lines 1-1
```

核读 `/app/work/kb_brief.json`、原工单和材料。此例 Q1 至 Q5 在 11 份非控制文件上的命中行数依次为 3、2、1、0、0。Q1 的三条路径只对应两种内容。Q4 缺的是受限原始表，Q5 问的两份正文均能读完。同为零命中，结论不同。

## Step 2　重建目录、恢复、重开复查并直接交付

下段仅重放上述示例的人工核读结果。其他工单须按实盘、原问题与真实契约重做。新建失败时停止，记录已有文件、失败步骤和重试条件，勿覆盖。

```python
import csv, json
from hashlib import sha256
from pathlib import Path

src, work, out = Path("/input"), Path("/app/work"), Path("/app/output")
def read(p):
    return p.read_text(encoding="utf-8")

def digest(p):
    return sha256(p.read_bytes()).hexdigest()

db = json.loads(read(work / "kb_index.json"))
docs = {f["path"]: f for f in db["files"]}
rows = [f for f in docs.values() if f["role"] == "material"]
assert len(rows) == 9 and all(digest(src / f["path"]) == f["sha256"] for f in rows)
old, new, backup = "lab/t_v1.md", "lab/t_v2.md", "backup/t_v2.md"
assert digest(src / backup) == digest(src / new)
out.mkdir(parents=True, exist_ok=True)
assert not any(out.iterdir())
copy, catalog = out / "restored/t.md", out / "catalog.csv"
copy.parent.mkdir()
with copy.open("xb") as stream:
    stream.write((src / new).read_bytes())
assert digest(copy) == digest(src / new)
with catalog.open("x", encoding="utf-8", newline="") as stream:
    table = csv.writer(stream, lineterminator="\n")
    table.writerow(["id","alias","path","type","version","mode","sha256","state","target"])
    for f in rows:
        name = f["path"]
        state = {old:"historical", new:"current", backup:"duplicate"}.get(name, "retained")
        table.writerow(["|".join(f["ids"]), "|".join(f["aliases"]), name, f["type"],
                        f["version"], f["mode"], f["sha256"], state,
                        "restored/t.md" if name == new else ""])
with catalog.open(encoding="utf-8", newline="") as stream:
    saved = list(csv.DictReader(stream))
hit = [r for r in saved if r["id"] == "T" and "甲样" in r["alias"].split("|")]
assert len(saved) == 9 and len(hit) == 1 and hit[0]["path"] == new
assert read(out / hit[0]["target"]) == "A 组在 8 kPa 下通过。\n"

def cite(number, path, line, **location):
    return dict(evidence_id=f"E{number}", file=path, version=docs[path]["version"],
                sha256=digest(src / path), line=line, quote=read(src / path).splitlines()[line-1],
                **location)

evidence = [cite(1,old,1), cite(2,new,1), cite(3,"versions.md",1),
            cite(4,"lab/east.csv",2), cite(5,"lab/west.tsv",2),
            cite(6,"lab/code.json",1, pointer="/probe"), cite(7,"manifest.csv",3),
            cite(8,"manifest.csv",2)]
texts = {
    "Q1":"依 [E3] 采用 8 kPa 下通过 [E2]。旧版 6 kPa 下未通过 [E1]，"
         "压力低 8 − 6 = 2 kPa，条件不同，不能推断结论改变的原因。",
    "Q2":"东组常温 2 ms [E4]、西组低温 4 ms [E5]。无统一规则，分列且不平均。",
    "Q3":"探头代码为 M-7 [E6]。",
    "Q4":"证据不足待核。private/raw.csv 权限受限未提供 [E7]，申请授权导出后重建索引复查电压。",
    "Q5":"资料库无依据。已通读 [E3] 所列 A 组两版全文 [E1][E2]，均未记录湿度，需补环境日志复查。"
}
with (src / "questions.tsv").open(encoding="utf-8", newline="") as stream:
    questions = list(csv.DictReader(stream, delimiter="\t"))
matches = json.loads((work / "demo_hits.json").read_bytes())["results"]
answers = []
for q in questions:
    r, = [m for m in matches if m["id"] == q["id"] and m["query"] == q["query"]]
    answers.append(dict(q, answer=texts[q["id"]], scope=f'{len(r["scope"])} 份非控制文件全文正则检索',
                        hits=r["text_hits"], paths=r["matched_files"], hashes=r["distinct_hashes"]))

def operation(action, source, target, check):
    return dict(action=action, source_path=source, source_sha256=digest(src / source),
                target=target.relative_to(out).as_posix(), target_sha256=digest(target),
                status="ok", check=check, rollback="核对哈希后仅撤销本次新建文件，保留输入。")

ops = [operation("index","manifest.csv",catalog,"从无到 9 行，各源哈希见表。T 和甲样 [E8] 唯一命中现行版。"),
       operation("copy",new,copy,"新建，重开与原件同哈希，正文命中 8 kPa 下通过。")]
ops[0]["sources"] = [dict(source_path=r["path"], source_sha256=r["sha256"]) for r in saved]
ops[0]["deduplication"] = f"重复文件 {backup} 与 {new} 同哈希，仅计一次。"
result = dict(case_id=db["case_id"], status="partial", answers=answers, evidence=evidence,
              operations=ops, uncertainties=[texts["Q2"], texts["Q4"], texts["Q5"]])
report = [
    "# 示例交接 · partial",
    "文件类型为 MD、CSV、TSV、JSON、TXT。目录层级为 lab/ 和 backup/，保留九条路径。",
    "主件的元数据字段 id、alias 来自 manifest.csv 第 2 行 [E8]。无版号用 unknown 和 SHA-256。",
    ops[0]["deduplication"] + "版本差异见 Q1。",
    "权限与来源见 catalog.csv 的 mode、path、sha256。受限缺件见 Q4，未恢复该件。",
    "检索排除 case.json、task.md、questions.tsv。证据坐标和操作双哈希见 result.json。"
]
for a in answers:
    report += [f'## {a["id"]} {a["question"]}', a["answer"],
               f'{a["scope"]}，以 `{a["query"]}` 命中 {a["hits"]} 行、'
               f'{a["paths"]} 条路径、{a["hashes"]} 份不同内容。']
report.append("## 证据回链")
report += [f'[{e["evidence_id"]}] {e["file"]} {e["version"]} L{e["line"]} “{e["quote"]}”'
           for e in evidence]
report.append("## 操作与回退")
report += [f'{op["target"]} {op["check"]} {op["rollback"]}' for op in ops]
with (out / "result.json").open("x", encoding="utf-8") as stream:
    json.dump(result, stream, ensure_ascii=False, indent=2)
with (out / "qa_report.md").open("x", encoding="utf-8") as stream:
    stream.write("\n\n".join(report) + "\n")
print(digest(copy), digest(catalog))
```

## Step 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

**示例输出**　`/app/work/delivery_check.json` 节选

```json
{"errors":[],"warnings":[],"citations_checked":8,"sources_checked":11,"artifacts_checked":2}
```

重开 `catalog.csv` 按 T 和甲样查到唯一现行版。`restored/t.md` 和 `lab/t_v2.md` 的 SHA-256 均为 `316c3aea460fcb65d92c0445496317c0aa0ec05d947e3cfeadfb2ba2eb1cfb95`。即使结构与引文复查通过，Q2、Q4、Q5 仍有边界，结果保留 `partial`。
