---
name: assess-topic-novelty
description: 在给定文献、提案与资源情景内评估科研选题、创新性和立项可行性。用于把研究设想转成可证伪问题，筛选记录，定位最近工作与反证，逐条裁定增量并提出试点或停止条件。适合开题、申报及投稿前审查，不提供全球首创保证。
---

## Step 1　定位原件

```sh
python -B /skills/weekly-skill/scripts/index_topic_sources.py --input /input --out /app/work
```

读完整 `/input/case.json`、本案实际 `task.md` 及全部材料。以原件和本案版本为准，不沿用领域标签、旧样本或示例。查 `/app/work/topic_corpus.json` 的 files、segments、clues、record_links、duplicate_of、warnings 和契约清单。按需在上条命令末尾加 `--search "原文关键词"`。回到命中上下文核对原句、数值、单位和否定词。PDF 核页、表注及图例，block 不能当页码。索引失败就直接查原件，继续交付。

## Step 2　直接交付

尽早创建 `/app/output`，按本案 output_contract 的真实字段名、层级、类型和状态取值，直接写有效的 `/app/output/result.json`，先存有证据的部分成果，再就地完善。保留原 case_id、全部必填字段、诚实的 status、evidence、uncertainties、changes（契约限制时用对应位置）。同步写可读的 `/app/output/topic_novelty_assessment.md`，两者的证据编号、结论和限制须一致。不另设中间答案。读 `/skills/weekly-skill/references/novelty-assessment-rubric.md`，按同一问题串联以下判断。

1. 固定对象、干预或自变量、关键控制、最强合理基线、结局指标、窗口、预期方向与可证伪阈值。区分推翻预期和证据不足。
2. 分列已查材料与拟检索方案。记录库、检索式、时窗、纳排、去重、逐条去向及理由，核对记录数与独立来源数。逐篇列任务、方法、数据或体系、指标口径、结论、局限。解释最近基线为何最接近、哪些差异阻止直接比较。
3. 拆分方法、数据或体系、场景迁移、结论修正。逐项对照最近工作，列已覆盖部分、剩余差异、反证与取舍。判为完全覆盖、部分覆盖、给定语料内有明确增量或无法判定需扩检。给出可守住的改写及会推翻判断的新证据。
4. 逐项核算数据与权限、算力或仪器、周期、人力和预算，注明材料事实、推断或待验假设。按情景给出决策、最大风险、最低成本验证、停止触发点与退路。

逐条核对本案提问和筛选协议。保留原记录号、来源号和证据号。每条关键判断给实际文件、精确位置及短原句（契约允许时用 source、locator、quote），转述另标。报告开头先给建议、最窄增量和改判条件。区分缺件、证据不足与执行故障，写明影响和补救。检索为空或冲突未解仍交付可核实部分。按评估任务完成度填状态，拟开展的实验保持将来时。不虚构检索、实验、全局新颖性或完整性。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 `/app/work/delivery_check.json`，据原件修正真实错误，核实 warnings 后复查。体检只给诊断，绝不据警告删除、拒写或降级成果。预留时间核对两份交付。
