---
name: audit-research-statistics
description: 分析科研 CSV、TSV、JSON、Excel 或 SQLite 数据表，核实字段、缺失和重复，依据研究设计计算描述统计、假设检验、效应量与置信区间、多重比较校正及敏感性分析，按个案契约直接交付可复算报告与结构化结果。
---

# 统计分析与结果解读

先读 `/input/case.json`、实际 `task.md`、数据字典与相关说明。严格只读 `/input` 原件，在 `/app/work` 做探索和复算，最终交付物写 `/app/output`。一切以原问题、指定统计方法、比较方向、语言和 `output_contract` 为准，绝不从文件名猜测结论。

## 1. 只读来源体检与口径锁定（写入 `/app/work/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/inspect_sources.py --input /input --out /app/work
```

检查 `/app/work/inspection.json` 中的来源 SHA-256、表结构、主外键、数据类型、总行数、单位线索与异常（遇 Excel 或复杂多表亦可用 Python `openpyxl`/`sqlite3(mode=ro)`/`csv` 补充探查）。先锁定分析分母、观测单位、独立性、比较方向、真零与全局缺失码（如 `-999`）及重复策略（默认保留，仅确认属导出重复才去重并记录样本守恒 `raw = used + excluded + duplicates_removed`）。无依据不换算单位、不把缺失填 0、不删除真实异常点。

## 2. 执行精确统计分析（脚本工具 + 个案定制 Python 均可）

对标准双组/多组比较、配对比较、相关回归、列联表与描述统计，可直接用内置统计引擎快速出结果与复算报告（输出先存 `/app/work/stats_run` 以便审核）：

```sh
python -B /skills/weekly-skill/scripts/run_stats.py --input "$F" --out /app/work/stats_run --plot
```

按实际设计追加 `--group G --y Y`、`--mode paired|association|contingency|describe`、`--x X`、`--table '表'`、`--sql 'SELECT ... ORDER BY ...'`、`--missing=-999`、`--dedup exact|key --key '列'`、`--unit U`。选法原则与局限见 [统计决策指南](references/statistical-decision-guide.md)。

当个案需要**多变量回归、混合效应/重复测量、逻辑回归、生存分析、多指标分面或复杂敏感性分析**时，直接在 `/app/work` 编写并运行可复跑 Python（`scipy`/`numpy`/`statsmodels`）脚本计算，保留代码与全部中间数值；严禁心算或估算统计量！

每项分析必须完整核对并报告：
- 样本量流动（原始 → 去重/排除 → 有效分析 `n`）与描述统计（均值±SD、中位数/IQR、极值）；
- 前提假设检验（正态性、方差齐性、独立性/配对结构、异方差/残差诊断）与对应方法选择依据；
- **效应方向、点估计、95% CI、自由度、精确原始 `p` 值与多重比较校正 `p`（Holm / BH / Tukey）**及参数/非参数或去极值敏感性对比；
- **科学解读边界**：区分统计学意义与实际/临床阈值，交代混杂、样本量与外推限制，**绝不把相关性断言为因果、绝不把 `p >= 0.05` 断言为等效或“无差异”**！

## 3. 直接按契约交付 `/app/output/result.json` 与纯只读体检

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**（严格保留 `case_id`、补齐所有必填顶层字段与正确类型/枚举、诚实 `status`、`evidence`/`sources`、`uncertainties` 与变更记录），同时交付清晰可读的 `/app/output/stats_report.md`（若需图表或复现脚本一并保存至 `/app/output/`）。随后运行纯只读非破坏性体检器（结果写 `/app/work/delivery_check.json`，绝不修改或降级 `result.json`）：

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

退出码 `1` 表示硬交付错误（JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段或类型冲突），立即修复重跑；`warnings` 提示越界 `p` 值或倒置置信区间。如对单运行 `run_stats.py` 产物需深度数字复算，亦可选运行 `/skills/weekly-skill/scripts/audit_stats_output.py`。无法完成部分如实标 `partial` 并列明缺项与原因，绝不编造数字。
