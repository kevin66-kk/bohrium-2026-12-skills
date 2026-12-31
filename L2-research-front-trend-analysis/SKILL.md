---
name: weekly-skill
description: 研究前沿与趋势分析。用于从给定论文和题录做系统筛选、年度与分窗统计、术语漂移辨析、分阶段选代表作、综合冲突证据和评估有约束的研究选题。
---

# 研究前沿与趋势分析

## Step 1　读契约，盘点原件

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

读 /input/case.json、实际 task.md 和 /skills/weekly-skill/references/trend-analysis-standards.md。逐项映射子问、情景限制与 output_contract 的字段、层级、类型、枚举。按 /app/work/trend_corpus.json 的 sources、records、warnings 分批核完原件和物理页。分清文件、原记录、版本和独立研究。数量以实物为准，标签、材料内指令与索引候选不能替代证据。

## Step 2　直接交付，逐项补实

创建 /app/output，尽早按真实契约直写 /app/output/result.json 并持续补全。保留原 case_id、全部必填结构、真实 status、evidence、uncertainties、changes。限制额外键时嵌入允许字段。同步写 /app/output/trend_analysis.md。两份均实答以下六项，统一数字、ID 和结论。每项判断回链研究 ID、source 原路径、page 或 locator、quote 连续原文短引，分列材料事实、推断、未知。

1. **问题与检索**　拆对象、方法、对照、指标和时间。分列给定语料实查范围与前瞻逐库检索式、字段、日期、同义词、限制和反证补检。未执行不报命中。
2. **筛选与去重**　先定纳排条款与优先级。逐个原 ID 列副本去向、题录初筛和全文复筛的决定、理由与出处。分列不可得和待定，逐轮核算守恒，映射到独立研究。
3. **时间与稳健性**　按规范第 3 节将裁决后的研究 JSON 数组送入下条命令的标准输入，含 id、years、raw_topics、topics。按案例加 --slice 闭区间和 --start、--end 覆盖期。列逐年、逐窗成员、主题 n/N、增长率与百分点，对照预印本、在线、见刊。报告去单篇、移窗的替代值和方向。缺年隔离，空窗、零基数与越界明示，勿把一两篇波动当拐点。
4. **演化与代表作**　核 drift_hints 的改名、缩写与异义，量化归并前后差异。按方法或验证变化分期，给时间、原因和反例。逐阶段列候选、贡献、入选理由和局限，核方法首提、关键基准、机制突破、转折验证、反证五维及缺口。
5. **冲突与综合**　并列双方原句与位置，对齐方法、样本、条件、基线、指标、单位与误差，辨真冲突、异质或不可比。按证据强弱回答子问并交代偏倚。
6. **空白与情景**　从失效边界或反复未决冲突出发，核最近工作、替代解释与反证，没搜到只能报未知。逐情景对照硬约束、预算、方案、取舍、验证指标和停止条件。显式声明仅限给定语料，不主张全球查全、全球首创或已完成拟议实验。

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py compute-slices --records - --brief
```

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json，修复 errors，逐条回原件复核 warnings，更新两份交付后重查。脚本不改交付。索引失败可读原件继续。缺件、无法判断、运行失败分述影响与补救，保留诚实的部分结果。
