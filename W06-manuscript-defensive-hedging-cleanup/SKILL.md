---
name: trim-manuscript-hedging
description: 对照研究记录和编辑授权精修已有论文讨论，去除无据疑虑、虚设强主张及重复退让，保留阴性结果、定量比较和推断边界。用于 DW02 或同类整稿修订，交付全文和可追溯的改动依据。
---

## Step 1　盘点原稿与授权

```sh
python -B /skills/weekly-skill/scripts/inspect_manuscript_hedging.py --input /input --out /app/work
```

通读 /input/case.json、/input/materials/evidence.md、/input/materials/original.txt、可用的 /input/task.md 和全部附件。路径变化时以本次清单为准。对照 /app/work/hedging_inventory.json 的 files 全文、materials 编号、issues 缺口、anchors 和 candidates 逐段核实。长稿分段读到末尾。脚本只写工作区，候选不能直接当删除指令。只用本次输入，离线操作。

## Step 2　逐段精修并直写交付

先读 /skills/weekly-skill/references/hedging-cleanup-rules.md。需看完整映射时读 /skills/weekly-skill/examples/minimal_example/example.md。

1. 先圈定可改段落、锁定原句、语言和字数目标。以记录核事实，以原稿核作者意图及后续建议。逐项绑定对象、条件、对照、时间、终点、方向与证据力度。保全样本量、效应量、单位、区间、统计量和精度，勿调换比较方向。
2. 找出每个让步在防什么。删掉凭空设立的极端命题及其否认、未报告的干扰猜测、套话和多叠模糊限定。把结果直接写在主句。相同局限就近说清一次，保留不同条件和后果。保留阴性结果、真实混杂、未验证范围及非随机等设计边界。不得提升因果力度、补造解释或删掉具体建议。
3. 逐段回看删去的字有无独立信息，再连读全文修复指代、衔接和语气。保留准确段落、忠实译文与授权外原文。全文已合适可不改。
4. 创建 /app/output。用同一个正文字符串直接写 UTF-8 的 /app/output/result.json 和 /app/output/revised_manuscript.md。后者只放正文。前者按下列结构序列化为单一标准 JSON 对象，替换全部示意值。

```json
{"case_id":"实际输入编号","result":{"text":"完整修订正文"},"evidence":[{"material_id":"材料编号","supports":"对应主张"}],"changes":[],"status":{"code":"success","reason":""},"uncertainties":[]}
```

case_id 照录输入。text 包含所有段落，不放改动清单、省略标记或编者按。逐条映射核心主张、保留边界和建议。优先用输入明示的材料编号，无编号用 case.json 所列原始路径。changes 用短句写原段位置、删改或保留内容、依据与理由，无改动用空数组。

完整完成用 success。按实情选 partial、unable_to_determine、refused 或 failed 时必须填写 reason。缺件或冲突时保住可核实部分，uncertainties 只列实际影响交付的缺口，平时为空数组。不得为通过检查虚构正文、编号或成功状态。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 /app/work/delivery_check.json。核对 errors，逐条回查 warnings。特别检查数字归属、阴性结论、锁定段和授权范围。确有错误时由编辑同步更正两份文件再复核。不可为消除警告删除必要限定或降级状态。最终只给 [result.json](sandbox:/app/output/result.json) 一个交付链接。
