# 示例 · 按移交单从备份恢复温度表

这是虚构的接口演练。将 Skill 挂载到 `/skills/weekly-skill`。准备空的工作与交付目录。下面四份 UTF-8 输入由调用方预置，运行期间保持只读。三张 CSV 使用相同的换行方式并保留末行换行。

### /input/case.json

```json
{
  "case_id": "training-river",
  "output_contract": {
    "required": ["case_id","status","records","searches","uncertainties"],
    "properties": {"records":{"type":"array"},"searches":{"type":"array"}},
    "required_files": ["library/current/b.csv","library/history/b.csv","manifest.csv","operations_log.json","library_report.md"]
  },
  "order": "内部留存两份不同的表，从指定备份恢复现行件至 library/current/b.csv。完全重复的来源共用目标。按别名 RIVER-B 检索。",
  "handover": {"old":"old/b.csv","canonical_path":"backup/b.csv","alias":"RIVER-B",
               "title":"河道温度","note":"授权恢复。项目行政登记中 B 替代 A。"}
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

## 第一步 · 盘点

```sh
python -B /skills/weekly-skill/scripts/inventory_library.py --input /input --out /app/work
```

读 `/app/work/library_inventory.json`。预期两份 b.csv 异哈希，export.csv 与获授权备份同哈希。核读原表和 `case.json#/handover`，只在符合上述条件时采用下列示例映射。

## 第二步 · 实际恢复并直接写结果

可先在下方第一条命令的 `<<` 前加 `--dry-run`，预期依次为 would_copy、would_copy、would_reuse。实际执行时去掉该选项。

```sh
python -B /skills/weekly-skill/scripts/apply_library_plan.py --input /input --out /app/output <<'ROWS'
[
  {"source":"old/b.csv","target":"library/history/b.csv","doc_id":"A",
   "reason":"与现行件同名异哈希，单列历史目录","rights":"内部，case.json#/order"},
  {"source":"backup/b.csv","target":"library/current/b.csv","doc_id":"B","action":"recover",
   "reason":"移交单指定备份","rights":"内部，case.json#/order","aliases":["RIVER-B"],
   "metadata":{"title":"河道温度"},"provenance":{"title":"case.json#/handover/title"},
   "version_kind":"administrative","supersedes":"A","differences":"S1 不变，新增 S2,8",
   "evidence":["case.json#/handover","old/b.csv L1-L2","backup/b.csv L1-L3"]},
  {"source":"copies/export.csv","target":"library/current/b.csv","doc_id":"B","action":"duplicate",
   "reason":"回读完整 SHA-256 与 B 一致，保留两条来源","rights":"内部，case.json#/order"}
]
ROWS
python -B /skills/weekly-skill/scripts/apply_library_plan.py --out /app/output --search RIVER-B
```

核实命中位于 B 的 aliases。下面展示 Agent 直写的 Python 代码，可在工作区执行。示例重查一次别名，并将实际操作及查询输出写入本工单的字段。

```python
import json, subprocess, sys
from pathlib import Path

out = Path("/app/output")
case = json.loads(Path("/input/case.json").read_text(encoding="utf-8"))
journal = json.loads((out/"operations_log.json").read_text(encoding="utf-8"))
latest = {(r["source"], r["target"]): r for r in journal["operations"]}
rows = list(latest.values())
term = case["handover"]["alias"]
query = subprocess.run([sys.executable, "-B", "/skills/weekly-skill/scripts/apply_library_plan.py",
                        "--out", str(out), "--search", term], capture_output=True)
hits = json.loads(query.stdout) if query.returncode == 0 else []
ok = (journal["index_history"][-1]["status"] == "verified" and len(rows) == 3 and
      all(r["status"] in ("copied","reused") and r["sha256"] == r["target_sha256"] for r in rows)
      and not query.stderr and any(h["doc_id"] == "B" and
      h["target"] == "library/current/b.csv" for h in hits))
state = "complete" if ok else "partial"
limits = ["丢失件无独立摘要，只能验证恢复件与授权备份一致。"]
if not ok:
    limits.append("检查 operations_log.json 和检索诊断，核对失败项后重试。")
result = dict(case_id=case["case_id"], status=state, records=rows,
              searches=[dict(term=term,hits=hits)], uncertainties=limits)
(out/"result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
lines = ["# 河道交接 · 内部", state, "行政替代见 case.json#/handover，差异见两表第 2 至 3 行。"]
lines.extend(f"- {r['source']} → {r['target']} {r['status']} {r['target_sha256']}" for r in rows)
lines.extend([f"{term} 命中 {len(hits)} 条来源，定位见 result.json 的 searches。",
              "按 operations_log.json 的 undo 核对引用与哈希，保留被复用的文件。", *limits])
(out/"library_report.md").write_text("\n\n".join(lines), encoding="utf-8")
```

## 第三步 · 只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

**示意输出**　首次实跑有 2 条 copied 和 1 条 reused。清单含 3 条来源、2 个目标。B 的 supersedes 为 A，别名查询命中 B 的第 2 条清单记录。工作区 delivery_check.json 应有 verified_targets 为 2，errors 和 warnings 为空。相同映射重跑三条均复用，操作历史追加，清单仍有三条。若清单缺失，在保留日志、来源和目标的条件下按治理指南重建再复核。
