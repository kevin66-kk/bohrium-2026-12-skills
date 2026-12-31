# 最小调用示例（虚构输入与示意输出）

以下是一次在独立空目录演练的例子，不是正式案例。假设已挂载这两个输入文件，任务为归档并用旧别名检索笔记。

`/input/case.json`

```json
{"case_id":"demo-marsh","output_contract":{"required":["records","status","hits","uncertainties"],"properties":{"records":{"type":"array"},"hits":{"type":"array"}}}}
```

`/input/note.md`

```text
# 芦苇样方
作者：吴禾
年份：2022
别名：南滩笔记
湿地调查在南滩记录了芦苇样方。
```

盘点并核对文本，L5 支持湿地归属，L4 提供别名。以下命令从任意目录依次运行。

```sh
python -B /skills/weekly-skill/scripts/profile_collection.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/organize_collection.py --input /input --work /app/work --out /app/output --rule '{"source":"note.md","category":"生态/调查笔记","tags":["湿地","芦苇"],"reason":"note.md L5 湿地调查记录芦苇样方","provenance":"工单所附可整理笔记"}' --query '南滩笔记'
```

在此示例中，由 Agent 直接写契约文件和报告。真实工单须逐案调整键名、状态与证据，不照搬示例结论。

```sh
python -B - <<'PY'
from pathlib import Path
import json, hashlib
out = Path("/app/output")
case = json.loads(Path("/input/case.json").read_text(encoding="utf-8"))
log = (out / "rollback_map.json").read_bytes()
ops = json.loads(log)["operations"]
hits = json.loads((out / "search_results.json").read_bytes())["queries"][0]["hits"]
ok = (len(ops) == 1 and ops[0]["action"] in ("copy", "reuse") and
      ops[0]["target_sha256"] == ops[0]["source_sha256"] and
      any(h["source"] == "note.md" and h["field"] == "aliases" for h in hits))
result = dict(case_id=case["case_id"], records=ops, hits=hits,
              status="complete" if ok else "partial",
              log_sha256=hashlib.sha256(log).hexdigest(),
              uncertainties=[] if ok else ["核查副本哈希、别名和操作记录"])
(out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
report = ["# 归档与检索", "note.md L4 载有别名，L5 支持湿地、芦苇标签。",
          f"别名检索命中 {len(hits)} 份。状态 {result['status']}。"]
for row in ops:
    report.append(f"- {row['source']} → {row['target']} {row['action']} {row['recovery']}")
(out / "classification_report.md").write_text("\n\n".join(report), encoding="utf-8")
PY
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

示意结果为 `library/生态/调查笔记/吴禾-2022-芦苇样方.md`。在 catalog.csv 中按“南滩笔记”找回 note.md。search_results.json 记录匹配字段 aliases。独立计算原件和副本的 SHA-256，与 rollback_map.json 同行两列核对。体检报告在 /app/work/delivery_check.json。需要演练恢复时运行如下命令并核对 restored/note.md。

```sh
python -B /skills/weekly-skill/scripts/organize_collection.py --out /app/output --restore
```
