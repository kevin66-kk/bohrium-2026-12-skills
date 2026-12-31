# 示例 · 从备份恢复一份记录

以下为虚构的接口演练。使用空的工作区和交付目录，Skill 挂载于 `/skills/weekly-skill`。预先提供下列三份 UTF-8 输入，运行期间不写入输入目录。

### /input/case.json

```json
{
  "case_id": "training-river",
  "output_contract": {
    "required": ["case_id","status","records","searches","uncertainties"],
    "properties": {"records":{"type":"array"},"searches":{"type":"array"}},
    "required_files": ["library/current/b.csv","manifest.csv","operations_log.json","library_report.md"]
  },
  "order": "保留旧件，恢复备份到 library/current/b.csv，查询别名 RIVER-B。",
  "handover": {"old":"old/a.csv","new":"backup/b.csv","alias":"RIVER-B",
               "title":"河道记录","note":"授权恢复，登记 B 行政替代 A"}
}
```

### /input/old/a.csv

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

### 调用

按顺序运行。核读盘点及两张表，确认 S1 保持不变，备份新增 S2。以下映射仅适合上面的示例数据。

```sh
python -B /skills/weekly-skill/scripts/inventory_library.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/apply_library_plan.py --input /input --out /app/output <<'ROWS'
[
  {"source":"old/a.csv","target":"library/history/a.csv","doc_id":"A"},
  {"source":"backup/b.csv","target":"library/current/b.csv","doc_id":"B","action":"recover",
   "reason":"工单授权从备份恢复","aliases":["RIVER-B"],"metadata":{"title":"河道记录"},
   "provenance":{"title":"case.json#/handover/title"},"supersedes":"A",
   "differences":"S1 不变，新增 S2,8","evidence":["case.json#/handover","old/a.csv L1-L2","backup/b.csv L1-L3"]}
]
ROWS
python -B /skills/weekly-skill/scripts/apply_library_plan.py --out /app/output --search RIVER-B
```

检查动作状态和实际命中。示例直接把日志记录和重新执行的查询写入契约字段，不需要额外的中间文件。

```sh
python -B - <<'PY'
import json, subprocess, sys
from pathlib import Path
out = Path("/app/output")
case = json.loads(Path("/input/case.json").read_text(encoding="utf-8"))
rows = json.loads((out/"operations_log.json").read_text(encoding="utf-8"))["operations"]
term = case["handover"]["alias"]
query = subprocess.run([sys.executable, "-B", "/skills/weekly-skill/scripts/apply_library_plan.py",
                        "--out", str(out), "--search", term], capture_output=True)
hits = json.loads(query.stdout) if query.returncode == 0 else []
ok = (len(rows) == 2 and all(r["status"] in ("copied","reused") and
      r["sha256"] == r["target_sha256"] for r in rows) and not query.stderr and
      any(h["doc_id"] == "B" and h["target"] == "library/current/b.csv" for h in hits))
state = "complete" if ok else "partial"
limits = ["无丢失原件摘要，只能证明恢复件与授权备份一致。"]
if not ok:
    limits.append("查 operations_log.json 和检索输出，复核失败项后重试。")
result = dict(case_id=case["case_id"], status=state, records=rows,
              searches=[dict(term=term,hits=hits)], uncertainties=limits)
(out/"result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
lines = ["# 河道交接", state, "行政替代见 case.json#/handover，差异见两表第 2 到 3 行。"]
lines.extend(f"- {r['doc_id']} {r['target']} {r['status']} {r['target_sha256']}" for r in rows)
lines.extend([f"{term} 命中 {len(hits)} 条来源，定位见 result.json 的 searches。", *limits])
(out/"library_report.md").write_text("\n\n".join(lines), encoding="utf-8")
PY
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

### 示意输出

在上述完整输入和空目录下，预期两个独立目标分别为 `library/history/a.csv` 和 `library/current/b.csv`，两个 copied 操作。清单中 B 的 supersedes 为 A，RIVER-B 在第二条记录的 aliases 字段命中 B。工作区的 delivery_check.json 应显示 verified_targets 为 2，errors 和 warnings 均为空。具体摘要、时间与权限由本次文件生成。其他工单按实际契约和证据组织字段。
