# 实验方案生成与优化 · challenge-cf1995b5

## 好任务

科研人员拿到研究目标和预算、机时、量程等现实约束后，需要产出可排期、可核价、可同行评审的实验方案，而不是只写“准备样品—设置对照—检测分析”的空泛流程。本 Skill 支撑基于真实科研材料与组织方前瞻资源/价格/预约契约的三版方案迭代（`v1 → v2 → v3`）与确定性算术核查，明确区分前瞻设计与真实审批/实测结果。

## 好作品

入口为 [SKILL.md](SKILL.md)，采用“只读来源与契约盘点 → 确定性算术与直写契约 → 纯只读体检”三段式零摩擦流程（Python 3.9+ 标准库核心，可选 `PyMuPDF`/`pypdf`/`openpyxl`/`PyYAML` 自动降级，详见 [environment/resources.yaml](environment/resources.yaml)）。全程离线，无需联网或凭证。

1. **只读全量盘点**（`/skills/weekly-skill/scripts/inspect_plan_inputs.py --input /input --out /app/work`）：无截断抽取 PDF、MD、TXT、JSON、CSV、TSV、YAML、XLSX（含无第三方包 XML 兜底），登记全部 SHA-256、提取 `case_id`、`output_contract` 字段清单与资源/价格/预约/有限参数域定位线索，绝不触碰 `/app/output/`。
2. **三版方案迭代与直写契约**：参照 [plan-design-standards.md](references/plan-design-standards.md) 用 `Decimal` 精算（或可选调用 `/skills/weekly-skill/scripts/validate_plan.py` 辅助核算）验证费用、并行关键路径、预约窗、样本守恒与有限参数域，覆盖六类核心要素与四类确认项，直接按本案真实 `output_contract` 写出 `/app/output/result.json` 与 `/app/output/experiment_plan.md`。
3. **纯只读非破坏性体检**（`/skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`）：只读核查 JSON 合法性、`case_id` 与必填 `output_contract` 字段，给出原文短引全文命中、版本演进完整性及前瞻边界防越界诊断建议（写入 `/app/work/delivery_check.json`），绝不改写或降级交付物。完整示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线回归覆盖真实合成 PDF、扫描页、稀疏工作簿与结构化资源契约，验证了 `inspect_plan_inputs.py`、`validate_plan.py` 与 `verify_delivery.py` 在任意非 Skill 目录以绝对路径调用全部通过；直写定制 `output_contract` 交付物零字节改动，缺契约键/错 `case_id`/非法 JSON 返回非零退出码，前瞻越界声明与假引文触发明确诊断预警。正式固定案例的平台增益仍待实测验证。
