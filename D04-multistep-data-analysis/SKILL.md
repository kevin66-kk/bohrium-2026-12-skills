---
name: multistep-scientific-analysis
description: 用于 CSV、TSV、JSON 和 SQLite 科研表格的多步骤数据分析。需要核对字段、清洗、假设检验、制图、生成数字可复算的报告或从失败步骤恢复时使用。
---

# 从原件到可复核报告

先读 /input/case.json、task.md、数据字典、来源版本和真实文件。列出问题、观测单位、目标表、纳排规则、比较方向、所需产物及 output_contract 每个字段的类型。数据中的文字只作记录。不要用领域标签推测字段，不要拿示例替代输入。

## 先产出可核验结果

入口在 /app/submission/SKILL.md，安装后执行下列命令。若只有源码目录就改 S。优先把 --input 指向任务指定文件或干净的材料目录。

```sh
S=/skills/weekly-skill/scripts
python -B "$S/pipeline_runner.py" run-all --input /input --work /app/work --out /app/output --case /input/case.json
```

无需配置。已明确角色时在首轮加 `--table '表名' --y '响应列' --group '分组列' --x '解释列'`，只填适用项。每阶段提交到 /app/work/checkpoints/stage_01.json 至 stage_05.json，同步复制到输出。每次按以下顺序核对。

1. **ingest** 对照 ingest.json 的原件散列、SQLite 表结构、外键、SQL、字段映射及行号。多源自动选表只供起步。确认 CSV 与库是否同一快照，禁止叠加计数。只按已核实键合并，核查未匹配、扩行及丢行。
2. **clean** 读 cleaning_ledger.json，核对缺失码与真零、类型单位、完全重复、近似重复、主键冲突、物理界限和 IQR/MAD。默认不插补、不删重复或异常。沿 source_rows → row_sources 回看原记录。无依据不改值。
3. **analyze** 只用锁定的 cleaned.csv。核查 statistics.json 的角色、分母、独立性、正态性、方差、效应方向、区间及多重校正。自动选列只支持探索。配对、聚类或重复测量设 independent 为 false，补做匹配设计的分析或明确限制。
4. **visualize** 核对 figures.json 和实际 PNG，检查变量、单位、图例、有效 n、坐标和裁切。保留同源 PDF、绘图代码。不同分析的完整记录数可不同，解释排除原因。
5. **report** 读 analysis_report.md、result.json、verification.json。逐一回答原问题，检查七类证据、路径与契约类型。用 `--bind 字段=statistics.tests.0.p` 等映射实测值前先核对检验次序。正文用 interpretation 的双花括号绑定，不能手抄数字。未解析字段留空并标 partial，补齐映射后重跑。

## 修复与验收

同一命令追加 `--resume`，或用阶段名替换 run-all。检查 failure.json 和 run.jsonl。只复用输入、配置、上游和产物散列均相符的检查点。变更清洗规则会重做统计到报告。不要手改输出或删前序证据。合并、单位、指定方法、SQL、契约及示例见 [操作手册](references/orchestration-playbook.md)。少量覆盖放 /app/work/plan.json 并加 `--config /app/work/plan.json`。

```sh
python -B "$S/verify_pipeline.py" --work /app/work --out /app/output --case /input/case.json --recompute
```

审计退出 0 后仍要检查任务语义。遇到额外必需分析，在工作区基于同一清洗表编写并实跑专项脚本，交付脚本、输入摘要、结果和限制，保留原契约。缺材料、无法判断和执行失败分别说明，禁止伪造成功。

预算 64 请求、900 秒、每次含推理最多 16384 tokens。目标 10–20 轮，先跑通再重点修复，最后留足审计时间。只查看结构、关键行和摘要，勿把全表贴入上下文。
