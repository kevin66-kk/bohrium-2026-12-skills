# 只改一个英文标签

假设任务要求英文不变，只改左侧节点中的 "MAPs" 为 "MMPs"。下面的坐标、字号和复核记录来自合成示意，使用时逐项替换。每个命令都可从任意工作目录调用。

```sh
python -B /skills/weekly-skill/scripts/inspect_text_case.py --input /input --out /app/work
```

核对原图、蓝图、语言和字体规则。若选择局部修补，将下列内容放入 `/app/work/patch_ops.json`。按 inventory.fonts 指定符合实际要求的 font 路径与 font_index，也可用自动探测后检查命中的字体。

```json
[{"id":"left","action":"replace","bbox":[74,116,222,175],"old_text":"MAPs","text":"MMPs","font_size":36,"min_size":24}]
```

```sh
python -B /skills/weekly-skill/scripts/patch_image_labels.py --base /input/original.png --ops /app/work/patch_ops.json --out /app/output/figure.png --work /app/work
```

在终图放大确认文字为 M、M、P、小写 s，箭头无变动。下例用于已完成上述目检的情形。按实际复核情况写 rows，不要复制示例结论。没有使用修补脚本时同样直接写交付。这里直接从原图与终图计数。公开合同中两个必填键都给出 value。新合同如有其他必填字段，按其实际类型和值填写。

```sh
python -B - <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, "/skills/weekly-skill/scripts")
from verify_delivery import compare
root, out = Path("/input"), Path("/app/output")
case = json.loads((root/"case.json").read_text(encoding="utf-8-sig"))
out.mkdir(parents=True, exist_ok=True)
result = {"case_id":case["case_id"]}
for key, spec in case["output_contract"].items():
    if spec.get("required", True):
        result[key] = spec["value"]
(out/"result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
rules = json.loads((root/"font_rules.json").read_text(encoding="utf-8-sig"))
rows = [dict(id="left", bbox=[74,116,222,175], action="replace",
             old_text="MAPs", expected_text="MMPs", observed_text="MMPs",
             language="en", symbols_units_ok=True, no_qualifier_dropped=True,
             verification_method="放大目检字母与相邻箭头", status="verified")]
notes = []
try:
    stats = compare(root/"original.png", out/"figure.png", rows, Path("/app/work"), notes.append)
except OSError as exc:
    notes.append(str(exc))
    stats = {"outside_changed_pixels": None}
ledger = dict(case_id=case["case_id"], target_language="en", font_rules=rules,
              labels=rows, non_target_fidelity=stats, notes=notes)
(out/"labels_check.json").write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
PY
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

若已有原图直补统计，亦可直接写入台账。体检报告只写 `/app/work/delivery_check.json`。软警告需复核，不能用失败标记覆盖完整的 result.json。
