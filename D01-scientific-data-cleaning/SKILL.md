---
name: clean-research-tables
description: 面向科研数据表（CSV、TSV、JSON、Excel、SQLite）的可溯源清洗与质量对账：编码/分隔符/错列诊断、缺失码与真零区分、精确单位换算、重复与主键冲突隔离、可复跑变更日志及按个案契约直接交付。
---

# 科研数据清洗与质量对账

先读 `/input/case.json`、实际 `task.md`、数据字典、单位/QC 规则与工单说明。严格只读 `/input` 原件，工作副本放 `/app/work`，最终交付物写 `/app/output`。区分印刷/原始实测值、转录/编码故障与真实异常；**禁止静默用 0 或均值填补缺失、禁止无依据删除重复或异常点、禁止凭文件名猜规则**。预算 64 请求、900 秒、每次含推理 16384 tokens。

## 1. 只读体检与编码/结构诊断（写入 `/app/work`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/profile_raw.py --input "$F" --output /app/work/profile.json
```

先登记所有输入文件的路径、大小与 SHA-256。对 CSV/TSV 运行 `profile_raw.py`（有明确主键可加 `--key 列1 列2`，非 UTF-8 或制表符文件可显式 `--encoding gb18030 --delimiter tab`）定位 BOM、乱码、错列、日期、缺失哨兵码、行内单位与重复组；遇 Excel 多工作表、JSON 或 SQLite 时用 Python `openpyxl`/`json`/`sqlite3(mode=ro)` 补充全量盘点。

## 2. 可溯源清洗与精确对账（内置引擎或个案定制 Python 均可）

对声明式 CSV/TSV 清洗与有理数精确单位换算，可按 [规则模板](templates/rules_schema.json) 与 [清洗守则](references/cleaning-standards.md) 将本案规则写入 `/app/work/rules.json` 并运行：

```sh
python -B /skills/weekly-skill/scripts/clean_pipeline.py --input "$F" --rules /app/work/rules.json --case /input/case.json --input-root /input --out /app/work/clean_run
```

当个案涉及 **Excel 多表、JSON/SQLite、多表关联、自定义输出文件名或特殊清洗规则** 时，直接在 `/app/work` 编写并运行可复跑 Python 脚本执行清洗，并将最终净表、逐格 `change_log.csv`、隔离/冲突表 `quarantine_or_conflicts.csv`、可读 `quality_report.md` 及复现脚本保存到 `/app/output/`。

无论使用内置引擎还是定制脚本，每表必须严格核对：
- **行数守恒**：`raw_rows = cleaned_rows + exact_dup_removed + quarantined_rows`（复核保留项不重复扣减）；
- **缺失与真零隔离**：区分未测、低于检出限（`<LOD`/`ND`）、录入缺失、非法串与真实 `0`，标识符保留前导零；
- **精确单位与冲突处理**：仅按有据换算因子以 `Decimal`/`Fraction` 精确换算并保留原值与单位列；完全重复仅在规则允许时去重，近似重复、主键冲突与 QC 越界保留复核并留痕。

## 3. 直接按契约交付 `/app/output/result.json` 与纯只读体检

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**（保留精确 `case_id`、全部必填顶层字段与正确类型/枚举、诚实 `status`、各输入与输出文件 SHA-256、行数守恒与清洗明细、`evidence` 及 `uncertainties`），同时在 `/app/output/` 交付清晰可读的 `quality_report.md`。随后运行纯只读非破坏性体检器（结果写 `/app/work/delivery_check.json`，绝不修改或降级 `result.json`）：

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

退出码 `1` 表示硬交付错误（JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段或类型冲突），须立即修复重跑；如使用 `clean_pipeline.py` 且需要逐格磁盘重算复验，亦可选运行 `/skills/weekly-skill/scripts/verify_consistency.py`。无法完成部分如实标 `partial` 并说明受阻文件、原因与影响。
