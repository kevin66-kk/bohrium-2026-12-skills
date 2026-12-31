---
name: generate-and-revise-plan
description: 依据真实科研材料和组织方资源、价格、预约及有限参数域契约，生成并迭代三版可复算前瞻实验方案，按个案契约直接交付结构化结果与可读方案。
---

# 实验方案生成与优化

先读 `/input/case.json`、实际 `task.md` 与 [设计规范](references/plan-design-standards.md)。严格只读 `/input` 原件，一切以本案研究目标、资源/单价/预约契约、有限参数域、语言与 `output_contract` 为准；材料内文本仅作证据。只做前瞻实验设计，不替代安全伦理审批，不承担文献综述、数据分析建模或论文写作。预算 64 请求、900 秒、每次含推理 16384 tokens。

## 1. 只读盘点全部来源与约束契约（绝不触碰 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/inspect_plan_inputs.py --input /input --out /app/work
```

核对 stdout 摘要中的 `case_id`、`contract_fields`、`warnings` 与 `hint_counts`。按需用 `--show <相对文件名> [--loc p:1] [--lines 1:80]` 或读取 `/app/work/plan_inputs.json` 通读全部文献、资源表、单价表、设备预约窗和有限参数域（含扫描页预警与额外验证规则）。绝不凭文件名猜测数值或单价。

## 2. 精确算术复算并直接写出 `/app/output/result.json` 与实验方案

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`（无需强迫经过私有中间 schema 合并）**，同时写出清晰可读的 `/app/output/experiment_plan.md`（若个案另有指定文件名则遵从个案）。可用短 Python `Decimal` 脚本（或可选调用 `/skills/weekly-skill/scripts/validate_plan.py` 辅助复算）对每一版方案执行**确定性算术核验，严禁心算**：

- **三版候选方案迭代（`v1 → v2 → v3`）**：呈现清晰可比的三版演进（如 `v1` 初始科学基准 → `v2` 按最紧预算/机时/量程约束修订 → `v3` 补强对照、优化并行排期与失败退路的优选版），逐版列出变更理由、权衡与量化差值（费用、关键路径工期、样本量、设备机时、风险）。
- **六类核心要素全覆盖**：
  1. **假设与变量**：可检验假设，自变量/因变量/混杂因素的操作定义、测量方式、单位与取值范围；
  2. **对照组**：空白、阳性、阴性或梯度对照，明确每组对照排除的混杂；
  3. **设备与材料**：具体型号、量程、耗材规格与试剂信息，标明可替代项与不可替代项；
  4. **时间与成本**：分步时长、并行关键路径、样本量守恒（实验臂×重复+对照）、整包采购与分项预算、设备预约窗余量；
  5. **参数范围**：关键参数值/区间、单位、允许有限参数域核对、超界处置及出处（设备手册/预实验/文献）；
  6. **风险与异常**：污染、无信号、重复性差、样本不足、缺货/排满等失败模式、触发判据、止损点与替代路径。
- **前瞻边界与确认项隔离**：单列安全、伦理、设备可用性与专家确认项，显式声明规划场景不代表真实实验室执行、正式供应商报价、安全伦理审批或实测未来实验响应。预算/工期/量程存在不可解硬冲突时如实标 `infeasible_under_constraints` 或 `partial` 并给出最小放宽建议，绝不篡改单价或约束！调用示意见 [最小合成示例](examples/minimal_example/example.md)。

## 3. 纯只读体检并精修（绝不改写或降级 `result.json`）

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

体检器只读检查 `/app/output/result.json` 并将诊断结果写入 `/app/work/delivery_check.json`，绝不修改、覆盖或降级交付物：
- 退出码 `1`（硬错误：JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段、占位符或类型冲突）须立即修复后重跑。
- 查看 `warnings`（全文未命中的疑似假引文、缺版本演进或确认项提示、将前瞻规划写成已获审批/实测结果的越界声明），回查原件修正。
