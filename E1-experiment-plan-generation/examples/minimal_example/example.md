# 最小调用示例（脱敏合成微案例与示意输出）

> 以下材料、价格与预约参数、三版方案和审计输出均为脱敏合成示例，仅用于说明三步接口与调用方式，不代表真实实验室报价、审批或正式测试案例结果。

## 1. 合成输入（`/input/`）

- `/input/case.json`：声明 `case_id: "SYN-E1-001"` 及 `output_contract` 必填字段 `case_id`、`status`、`plans`、`selected_plan`、`confirmations`、`evidence`、`uncertainties`。
- `/input/resource_contract.json`：预算上限 `100` 元，读数仪机时单价 `20` 元/小时且预约上限 `2.5` 小时，温度有限参数域 `{20, 25, 30} °C`，单样品耗材 `4` 元。

## 2. 完整三步调用

```sh
mkdir -p /app/work /app/output

# 第 1 步：只读全量抽取与约束盘点（仅写入 /app/work/）
python -B /skills/weekly-skill/scripts/inspect_plan_inputs.py --input /input --out /app/work

# 第 2 步：用 Python Decimal 精算 v1→v2→v3 费用/工期/样本量/参数域，直接按 output_contract 写出 /app/output/result.json 与 /app/output/experiment_plan.md

# 第 3 步：纯只读非破坏性体检（绝不改写 /app/output/result.json）
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 3. 合成示意输出（`/app/output/result.json`）

```json
{
  "case_id": "SYN-E1-001",
  "status": "complete",
  "plans": [
    {"version": "v1", "samples": 20, "cost_cny": 120, "instrument_h": 2.0, "temp_c": 25, "feasible": false, "change": "初始科学基准版（含空白/阳性/阴性对照），总费用 120 元超出 100 元预算上限。"},
    {"version": "v2", "samples": 12, "cost_cny": 88, "instrument_h": 2.0, "temp_c": 25, "feasible": true, "change": "缩减非核心梯度重复数以满足 100 元预算与 2.5 h 机时约束，预算余 12 元。"},
    {"version": "v3", "samples": 14, "cost_cny": 96, "instrument_h": 2.0, "temp_c": 25, "feasible": true, "change": "在预算余量内补回双份阳性对照，并将样品前处理与仪器预热并行，总工期缩短 0.5 h，附污染/无信号止损预案。"}
  ],
  "selected_plan": "v3",
  "confirmations": {
    "safety": "开实验前须由实验室安全员审核试剂 SDS 与废液处置。",
    "ethics": "不涉及人/动物受试者，仍须按单位规范登记备案。",
    "equipment": "须在实际排期前向仪器管理员确认读数仪校准有效与时段可用。",
    "expert": "由课题负责人复核 v3 样本量对目标效应量的把握度。"
  },
  "evidence": [
    {"source": "resource_contract.json", "quote": "budget cap 100 CNY; booking limit 2.5 h; allowed temperature {20, 25, 30} C"}
  ],
  "uncertainties": ["本方案仅为前瞻规划设计，不代表真实实验室执行、供应商正式报价、安全伦理批准或实测未来实验响应。"],
  "changes": ["完成 v1→v2→v3 预算/工期/参数域精算并直写契约交付物"]
}
```
