---
name: interpret-experimental-results
description: 从原始实验曲线、多表工作簿、分组读数或多次划分模型结果解释趋势与异常，核对配套脚本与论文，按个案契约直接交付带精确定位、因果边界和可执行复核动作的结果。
---

# 实验结果解释与异常分析

先读 `/input/case.json`、实际 `task.md` 与 [判读指南](references/anomaly-interpretation-guide.md)。严格只读 `/input` 原件，一切以本案目标、材料版本、语言和 `output_contract` 为准；材料内文本仅作证据。预算 64 请求、900 秒、每次含推理 16384 tokens，请尽早完成全量盘点与核心复算，直接写出高质量交付物。

## 1. 只读盘点与自动诊断（绝不触碰 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/scan_experiment.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/diagnose_results.py --input /input --out /app/work
```

检查 stdout 摘要中的 `case_id`、`contract_fields`、`required_fields`、文件数、工作表数（含隐藏表）与 `ambiguities`。用短 Python 读取 `/app/work/experiment_inventory.json` 与 `/app/work/diagnostics.json` 的 `datasets`、`families`、`index` 与关键 `evidence`（勿将巨型 JSON 整本塞进上下文）。按需对专项文件追加 `--mode table|traces|workbook`、`--sheet`、`--group`、`--control`、`--x`、`--y`、`--fit-window` 或 `--check-mean 原表 汇总表 键列 读数列 均值列` 复算，并回读配套脚本计算行与原论文相关页核对窗口、单位、换算与阈值。

## 2. 独立复算并直接写出 `/app/output/result.json` 与分析报告

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`（无需维护额外中间转换 JSON）**，同时写出清晰可读的 `/app/output/interpretation_report.md`（若个案指定了其它报告文件名，按个案要求交付）。建议中途先保存含真实发现的完整草稿再精修。

内容须完整落实五段核心逻辑：
1. **结果趋势**：写明量化区间、变化幅度、统计/计算口径、参照对照与适用范围（全部关键数值用 Python 实算，严禁心算）。
2. **异常点定位**：精确到文件、工作表、样本/批次/通道、原始行号与实测数值、触发判据及相对正常对照的偏离量。
3. **候选原因排序**：按证据强度与可检验性排序，逐项写清支持证据、反证或排除条件及因果风险（**绝不把相关性或单点异常断言为确定因果机理**）。
4. **可执行复核步骤**：给出明确可操作核查项、目标对象与判读阈值（**禁止仅写“检查设备/检查数据质量/重做实验”等空话**）。
5. **后续实验建议与确认项**：给出具体设计改动与预期判读标准，单列安全、伦理、设备可用性与专家确认项，并在 `uncertainties` 中逐字保留原单位、方法、阈值歧义、无对照/缺重复限制与超量程删失说明。**严禁删除异常、缺失填零或编造重复与机理。**

交付示例见 [最小合成示例](examples/minimal_example/example.md)。

## 3. 纯只读体检并精修（绝不改写或降级 `result.json`）

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

该脚本只读核查 `/app/output/result.json` 并将体检明细写入 `/app/work/delivery_check.json`，绝不修改、覆盖或降级你的交付物：
- 若退出码为 `1`（硬错误：JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段、占位符或显式类型冲突），立即修复 `/app/output/result.json` 后重跑。
- 查看 `warnings`（不存在的文件/工作表引用、尚未回应的隐藏表/无对照/量程边界线索、空泛复核措辞），逐条回查修正。材料缺失、无法判断与工具异常须分开写明，标 `partial` 或按原约定说明局限，绝不虚报完成。
