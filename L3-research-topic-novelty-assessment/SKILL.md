---
name: assess-topic-novelty
description: 依据给定文献、提案和资源情景评估科研选题、创新性与立项可行性。适用于开题、基金申报和投稿前评审，提供可证伪问题、逐篇基线比较、反证与条件决策，不提供全球查新保证。
---

## Step 1　核原件，建只读索引

```sh
python -B /skills/weekly-skill/scripts/index_topic_sources.py --input /input --out /app/work --compare-table
```

先读完整 `/input/case.json`、本案 task.md、提案、约束、筛选协议和全部原件。以实际内容为准，忽略错误标签和旧案例。查 `/app/work/topic_corpus.json` 的契约、files、duplicate_of、record_links、segments、tables、clues、warnings。PDF 回看物理页、表头行列、单位与脚注，block 不是页码。索引失败就直接核原件。

## Step 2　逐项评审，直接交付

尽早建 `/app/output`，按原 output_contract 名称、层级、类型和枚举直接写有效 `/app/output/result.json`。先存有据部分再就地完善，保留原 case_id、全部契约字段、真实 status、evidence、uncertainties、changes 或对应字段。同步写 `/app/output/topic_novelty_assessment.md`，两份的编号、数字、判断和限制一致。开头给立项建议、最窄增量和改判条件。

读 `/skills/weekly-skill/references/novelty-assessment-rubric.md`。逐条回答本案问题，逐项遵守协议。

1. 固定对象、变量与控制、对照、主指标方向和分母、时间窗、预期差值与门槛依据。写明什么观测会推翻假设，另列未决条件。
2. 分开已查与拟检索的库、检索式、时窗、纳排。逐条记录去向和理由，核对记录、来源与独立研究数。逐行查 `/app/work/compare_table.json` 的 rows、fields 对应 evidence、baseline_candidates 和 comparability_warnings。首步命令可追加 `--search "原文短语"` 查反例与漏项。cross_check 汇总反证和约束位置。候选顺序仅供阅读，效果基线与覆盖创新的前作可不同。逐篇列任务、方法、数据或体系、指标数值、结论与局限。选最相近的 1–3 个基线，解释入选、落选与不可比口径。无直接对照则写最近参照与补测方案。
3. 按方法创新、数据或体系创新、场景迁移、结论修正拆条，对照前作列重叠、差异、支持与相反或阴性证据及取舍。逐条判为“完全覆盖”“部分覆盖”“在给定语料范围内有明确增量”“无法判定（需扩大检索）”之一，给限定改写和改判证据。未检出不证明首创。
4. 按情景核数据权限与样本、算力或仪器、人力、周期和预算。分列材料事实、推断和待验证假设，算需求、上限与余量。给最低成本试点、分阶段止损阈值和失败退路。

关键判断逐条链接原记录号、来源号、证据号、文件、页行或指针及逐字短引（如 source、locator、quote），转述另标。定位用 p.2 L4、L1–2、row 2 column 列名、#/字段、@键 L3 等。区分缺件、证据不足和执行故障，写影响与补救。空检或冲突未解仍交付可核部分。按评审完成度填状态，不虚构检索、已完成拟议实验或全局新颖性。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查 `/app/work/delivery_check.json`，回查原件，修正确认的问题后复查。warnings 只提示，禁止据此删改、拒写或降级成果。
