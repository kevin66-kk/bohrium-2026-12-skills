---
name: trim-manuscript-hedging
description: 用于 DW02 等中英文论文讨论精修。对照记录和授权删冗余防御，保留事实与推断边界，交付全文和依据。
---

## Step 1　一次盘点

```sh
python -B -S /skills/weekly-skill/scripts/inspect_manuscript_hedging.py --input /input --out /app/work && cat /app/work/hedging_inventory.json
```

离线，仅用本案。通读 files 中的 case.json、可用的 task.md、研究记录、原稿及附件。确认 issues、材料编号、编辑授权、锁定原句、语言及字数目标。按 P段.S句 对照事实与边界锚点。候选仅作导航，必须回读原句与证据再决定。若显示截断，只补读盘点未见部分。

## Step 2　逐段精修，一次写完

可改处拆开让步与发现。删后若改变解释，留下有据限定，紧贴对应发现。检查未标记处，补顺主语、转折和指代。

- 删自设极端主张及其否认，删记录未支持的干扰猜测，叠加模糊词压为一个准确谓语，删模板化自贬与空泛退让。同一局限仅在对象和后果相同时合并。
- 保全各组样本量、时间、终点、比较方向、效应量、单位、精度、区间、IQR 和 p 值。保阴性结果和功效边界，未显著不能写成等效。保非随机、单中心、样本局限、随访窗、真实混杂和未测范围，关联不得升级为因果。忠实传达译文和作者具体建议。锁定、授权外和已准确文字原位照录。
- 疑难时查 [取舍规则](references/hedging-cleanup-rules.md) 或 [示例](examples/minimal_example/example.md)。

按 DW02 v0.6 构造对象 d，替换示意值。一次 Python 直写 UTF-8。

```json
{"case_id":"输入编号","result":{"text":"完整修订正文"},"evidence":[{"material_id":"材料编号","supports":"具体主张"}],"changes":[],"status":{"code":"success","reason":""},"uncertainties":[]}
```

```python
import json
from pathlib import Path
out = Path("/app/output")
out.mkdir(parents=True, exist_ok=True)
(out/"result.json").write_bytes(json.dumps(d, ensure_ascii=False).encode())
(out/"revised_manuscript.md").write_bytes(d["result"]["text"].encode())
```

全文无省略、清单或编者按。evidence 按来源对应结果、边界和建议，优先明示编号，否则用清单原路径。changes 每条简记原段位、删改类型、依据编号与保留项。无需改动时交原文和空数组。缺件或冲突只交可核内容，uncertainties 列实际影响，按实情用 partial、unable_to_determine、refused 或 failed 并填 reason。不得虚构正文或成功状态。

## Step 3　只读复核

```sh
python -B -S /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --work /app/work --case /input/case.json
```

warnings 快速回读。遇 errors 或确认有误，同步修正后复跑。最终仅回复 [result.json](sandbox:/app/output/result.json)
