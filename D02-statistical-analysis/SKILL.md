---
name: audit-research-statistics
description: 分析科研 CSV、TSV、JSON 或 SQLite 表，核实字段、缺失和重复，依据设计计算描述统计、假设检验、效应与区间，生成可复算报告并核查输出契约。用于组间或配对比较、相关、回归和列联分析。
---

# 从原表到可核查的科研结论

先读 /input/case.json、实际 task.md、字典和材料。按原问题、指定方法、输出语言和 output_contract 逐项交付。脚本默认值只供探索。只读原件，在 /app/work 工作，尽早写 /app/output。不要从文件名推断结论。

## 1 登记来源

```sh
S=/skills/weekly-skill/scripts
W=/app/work
O=/app/output
C=/input/case.json
mkdir -p "$W" "$O"
python -B "$S/inspect_sources.py" --input /input --out "$O"
```

读 inspection.json 的来源、SHA、表结构、主外键、类型、总数、单位线索和异常。比对快照和库，重复来源不相加。SQLite 用 `--table '表'` 或 `--sql 'SELECT … ORDER BY …'` 固定列、筛选与方向，记录连接前后计数。失败用 Python csv/json 或 sqlite3 的 mode=ro、sqlite_master、PRAGMA table_info 和 COUNT(*) 定位，保留失败查询与原因。

## 2 锁定分母和假设

将 F 设为实际数据路径。核实观测单位、独立性、比较方向、结局、单位与字典位置，用 `--note` 记录依据。需要时对选定文件重跑步骤 1，加可重复的 `--missing=-999` 等经证实的全局缺失码。真零保留。默认保留重复，确认导出重复用 `--dedup exact`，一键一记录用 `--dedup key --key '列'`，冲突和缺键单列。1.5 IQR 只标记。混合单位、疑似录错或规则不适用时，在工作区用 Python 逐行记录原值、规则、派生值和行号，比较处理前后结果。无依据不换算。

## 3 运行并保存

```sh
python -B "$S/run_stats.py" --input "$F" --out "$O" --plot --case "$C" --merge
```

在同一命令加步骤 2 的参数、库表、`--unit` 和实际设计。仅自动选列时要复核。
- `--group G --y Y` 独立组，首现组减次组。三组起先总体再校正两两。
- `--mode paired --x X --y Y` 同一对象一行，差 X−Y。
- `--mode association --x X --y Y --x-unit U` 相关与 Y 对 X 回归。
- `--mode contingency --x X --y Y` 行×列，首列事件。一行一观察。
- `--mode describe` 全部数值，按需指定组和 Y。

核对 stats_results.json 内 flow、cleaning、descriptive、diagnostics、tests。选法、局限及可选模板见 [决策指南](references/statistical-decision-guide.md)。多问题分目录跑，主结果留在 O，其余经步骤 5 索引。同族跨运行重校正。失败先以 csv.DictReader、statistics.mean/stdev 逐列统计非缺失 n 与缺失数，未知推断写 null 并说明。

## 4 解读与图

读 stats_report.md、cleaned.csv、verification.svg。按任务说明方向、单位、估计、95% CI、自由度、原始与校正 p、假设及敏感性。区间针对参数。解释实际阈值、混杂与外推限制，不能断言因果或等效。图失败给轴与图型依据，要求实图时另绘。保留自动报告正文块不修改，可在 stats_report.md 末尾追加独立科研解读章节，并将契约扩展字段写入 extra.json。

## 5 回读契约

```sh
python -B "$S/audit_stats_output.py" --out "$O" --case "$C"
```

步骤 3 已合并 result.json。检查 audit.json。未知字段用工作区补充 JSON，例如 `{"主效应":{"$stats":"/tests/0/estimate"}}`，在上条命令追加 `--merge --extra "$W/extra.json"` 后再只读核查。按错误路径修复并重跑，交付代码、查询与证据定位。退出 0 仅代表一致性。失败手工用 json.load 逐项比对 case_id、契约键、status、evidence、uncertainties、样本守恒与报告数字。无法完成保留 partial、缺项及原因，勿编造。
