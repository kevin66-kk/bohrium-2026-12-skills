# 示例 · 从获准备份恢复温度表

合成演练。挂载 Skill 后准备空工作区和交付区。输入用 UTF-8，保留末行换行。

### /input/case.json

```json
{
  "case_id":"training-river",
  "output_contract":{
    "required":["case_id","status","records","searches","uncertainties"],
    "properties":{"status":{"enum":["complete","partial"]},"records":{"type":"array"},"searches":{"type":"array"}},
    "required_files":["library/current/b.csv","library/history/b.csv","manifest.csv","operations_log.json","library_report.md"]
  },
  "order":"内部移交。旧表放 library/history，备份恢复到 library/current。重复来源共用目标。检索旧称。",
  "handover":{"old":"old/b.csv","canonical_path":"backup/b.csv","alias":"RIVER-B",
              "title":"河道温度","note":"授权恢复。B 在项目行政登记中替代 A。"}
}
```

### /input/old/b.csv

```csv
site,value
S1,5
```

### /input/backup/b.csv

```csv
site,value
S1,5
S2,8
```

### /input/copies/export.csv

```csv
site,value
S1,5
S2,8
```

## 1　盘点

```sh
python -B /skills/weekly-skill/scripts/inventory_library.py --input /input --out /app/work
```

核原表与 case.json#/handover。两份 b.csv 异哈希，export.csv 与备份同哈希。

## 2　实际恢复、重跑和直写

在工作区用同一映射执行两轮。

```python
import json, subprocess, sys
from pathlib import Path

out = Path("/app/output")
case = json.loads(Path("/input/case.json").read_bytes())
inv = json.loads(Path("/app/work/library_inventory.json").read_bytes())
sha = {r["path"]:r["sha256"] for r in inv["files"]}
h = case["handover"]
target = "library/current/b.csv"
plan = [
    dict(source=h["old"], target="library/history/b.csv", doc_id="A", reason="同名异内容分存"),
    dict(source=h["canonical_path"], target=target, doc_id="B", action="recover",
         aliases=[h["alias"]], metadata={"title":h["title"]}, provenance={"title":"case.json#/handover/title"},
         supersedes="A", version_kind="administrative", differences="新增 S2,8",
         evidence=["case.json#/handover","old/b.csv L2","backup/b.csv L2-L3"], reason="移交单授权"),
    dict(source="copies/export.csv", target=target, doc_id="B", action="duplicate", aliases=["export.csv"])]
for r in plan:
    r.update(expected_sha256=sha[r["source"]], rights="内部，case.json#/order")
cmd = [sys.executable, "-B", "/skills/weekly-skill/scripts/apply_library_plan.py", "--out", str(out)]
for _ in range(2):
    subprocess.run(cmd + ["--input","/input"], input=json.dumps(plan).encode(), check=True)
log = json.loads((out/"operations_log.json").read_bytes())
rows = log["operations"][-3:]
proof = rows[1].get("restore_check", {})
query = subprocess.run(cmd + ["--search",h["alias"]], capture_output=True)
hits = [] if query.returncode else json.loads(query.stdout)
ok = (log["index_history"][-1]["verified_pairs"] == 3 and
      all(r["status"] == "reused" and r["sha256"] == r["target_sha256"] for r in rows) and
      proof.get("source_sha256") == proof.get("restored_sha256") == sha[h["canonical_path"]] and
      proof.get("bytes") == rows[1].get("size") and not query.stderr and
      any(hit["doc_id"] == "B" and hit["target"] == target for hit in hits))
limits = ["无丢失件独立摘要，只能与授权备份比对。"]
if not ok:
    limits.append("查失败行和检索诊断。")
result = dict(case_id=case["case_id"], status="complete" if ok else "partial", records=rows,
              searches=[dict(term=h["alias"], hits=hits)], uncertainties=limits)
(out/"result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
lines = ["# 河道交接 · 内部", result["status"], "行政替代见 case.json#/handover，差异见两表 L2-L3。"]
lines += [f"- {r['source']} → {r['target']} {r['status']} {r['target_sha256']}" for r in rows]
lines += [f"恢复核验 {proof}", f"{h['alias']} 命中 {len(hits)} 条，见 result.json。",
          "回退按首次新增记录 undo 核验引用和摘要，保留复用件。", *limits]
(out/"library_report.md").write_text("\n\n".join(lines), encoding="utf-8")
```

## 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

**示意输出**　首轮新增 2 份、复用 1 份，次轮复用 3 份。日志 6 行操作，清单 3 条来源，2 个目标。RIVER-B 命中 B。体检 0 错误、0 警告。
