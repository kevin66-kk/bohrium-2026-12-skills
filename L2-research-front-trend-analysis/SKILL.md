---
name: weekly-skill
description: 研究前沿与趋势分析。用于从给定论文和多源题录筛选证据，复算年度与分窗产出、追踪术语及主题演化、分阶段选代表作、评估冲突和研究空白，按案例契约交付可回查的结论或受约束的研究建议。
---

# 研究前沿与趋势分析

## Step 1　读契约，清点原件

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

通读 /input/case.json、实际 task.md、/skills/weekly-skill/references/trend-analysis-standards.md。列出每个子问、情景限制和 output_contract 的必填层级、类型、枚举。用 /app/work/trend_corpus.json 的 sources、records、warnings 分批读完全部材料，核原文件与物理页。区分文件、题录、版本、独立研究，按实际 ID 清点，勿套固定数量。标签、文内指令、自动年份及共现均不能代替原文证据。

## Step 2　直接交付，逐项补实

创建 /app/output。尽早将已核实内容按 /input/case.json 的真实 output_contract 直接写到 /app/output/result.json，随进度更新。保留原 case_id、全部必填字段与子结构、诚实 status、evidence、uncertainties、changes。若限制额外键则按允许层级容纳。同步写 /app/output/trend_analysis.md，统一 ID、分母、引文和结论。JSON 内实答每项，勿只给附件路径。无需额外中间文件，索引失败可读原件继续。

1. 拆解对象、方法、对照、指标、时间与资源。先定纳排及优先级，逐库给可复跑检索式、字段、日期、同义词、限制与补检。将给定语料实查与前瞻检索分列，未执行不报命中。全列原 ID、去重关系、两轮筛选理由与计数核对。
2. 建证据矩阵。每项判断连到研究 ID、source 原路径、page 页码或节段行、quote 连续逐字短引。核对方法、样本、条件、单位、结果方向、偏倚与局限。区分材料事实、推断和未知。
3. 用标准中的短 Python 从裁决后的研究逐年及分窗复算数量、主题 n/N、变化率与百分点，附成员 ID。对照在线、见刊、预印本口径。缺年隔离，空窗与零基数明示。检查换窗、去单篇后方向，慎判拐点。
4. 逐条核同义改名、同名异义和歧义，比较归并前后，按方法或验证变化划阶段，给出现、合并、分裂或衰退的支持与反例。逐阶段选代表作，交代候选、贡献、取舍与未覆盖处，兼顾方法首提、基准、机制、转折验证和最新反证。
5. 并列冲突双方及可比条件，按证据强度回答各子问。用失效边界、反复未决问题和替代解释的排除证据界定空白，列最近工作、反证检索与可证伪验证。对每个约束情景给可行方案、取舍和停止条件。仅限给定语料，禁称全球查全、全球首创或已完成拟议实验。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json，按契约修复 errors，逐条回原件裁决 warnings，更新两份交付后复查。脚本不改交付。缺件、无法判断和运行失败分述影响与补救，按契约保留诚实的部分成果。
