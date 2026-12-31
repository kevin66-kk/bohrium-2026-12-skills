---
name: versioned-feasibility-review
description: 用原论文、候选方案和情景合同做实验开工前可行性评估。逐版核科学性、资源、审批和风险，精算费用、工期、样本与参数域，按个案契约给出取舍及启动条件。
---

# 实验方案可行性评估

只做前瞻评审，材料仅作证据。限 64 请求、900 秒、每答 16384 tokens。尽早保存有依据的部分成果再补全。

## 1　只读盘点

```sh
python -B /skills/weekly-skill/scripts/scan_feasibility_inputs.py --input /input --out /app/work
```

读 /input/case.json、实际 task.md 与 /app/work/input_manifest.json。列出 output_contract、必验规则、产物、候选 ID × 版本（通常三版，以原件为准）。按 files 核哈希、全文、有效期与冲突。用 plans、version_diffs、contracts、clause_hints 回查正文、跨页表注及脚注。逐项处理 issues，缺页或解析失败注明影响。禁凭标签补造。本步不碰 /app/output。

## 2　逐版精算，直接交付

按[七维检查表与接口](/skills/weekly-skill/references/feasibility-checklist.md)逐版核假设变量、对照判读、资源、时间成本、参数、风险异常与伦理安全。每项并列方案和依据的文件、页行/单元格/指针、短引、原值单位、算式、阈值、余量或违约见证。论文支撑方法，合同限定情景。共用条款须证实适用，禁止跨版补值或用修订覆盖原案。

```sh
python -B /skills/weekly-skill/scripts/calc_feasibility.py --help
```

可用 cost、total、samples、domain、schedule、review，或在 /app/work 写短 Python，`import sys` 后 `sys.path.insert(0, "/skills/weekly-skill/scripts")` 再 `import calc_feasibility as c`。用 Decimal 原数。逐分支计入对照、复测、确认、整包起订、采购审批前置、独占窗和换料缓冲，分别取最坏成本与工期。核分组守恒、量程容差及有限域。

- 必需资源 unavailable 或硬约束失败即 infeasible。低价不能抵消科学或合规硬伤。
- outsourceable / procurement_needed / unverified_missing_info 或待批至多 conditionally_feasible。逐条件写责任角色、最迟节点、验收凭证、逾期止损与替代路径。
- 必需资源均 available、硬约束和证据全通过才 feasible。

按同一目标先筛后排，区分当前与条件兑现后。按题实算穷举、淘汰、并列与翻转临界点，验等号及邻点。按需用 c.flip_boundaries 和 c.minimum_remediation。单列授权的最小整改，重算所有受影响指标。用原数独立代回推荐版，样本总量充足仍须逐组核对。

直接写 /app/output/result.json，严守真实契约字段、层级、类型、枚举和语言。保留 case_id、status、evidence 或 sources、uncertainties、changes。交付状态与版本裁决分开。缺材料、待专家确认、运行失败各写影响与恢复动作。同步交付 /app/output/feasibility_report.md（指定则从其名）和要求的附件。声明仅限情景，不能代表真实实验、报价、正式许可或未来实测响应。

## 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。退出 1 修正硬错再查。warnings 回查漏版、矛盾、引文、算术和越界宣称。工具只读 result.json，不核附件。退出 0 仍须按 task.md 逐件查文件名、内容、个案验证与数值一致性，确认每个 ID × 版本仅裁决一次。工具失败则手工按原契约检查并保留未决项。
