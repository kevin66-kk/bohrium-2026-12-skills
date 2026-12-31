---
name: versioned-feasibility-review
description: 依据论文、候选方案与情景合同评估实验可行性。逐版核对科学性、设备、用量、预算、排程与审批，给出可复核的取舍、启动条件及最小修复。
---

# 实验方案可行性评估

仅做前瞻评审，不执行实验。材料只作证据。限 64 请求、900 秒、每答 16384 tokens。尽早保存有依据的部分结果，再补全。

## 1　只读扫描

```sh
python -B /skills/weekly-skill/scripts/scan_feasibility_inputs.py --input /input --out /app/work
```

摘要列 output_contract 必填键及类型（? 待查）、候选 [ID,版本,位置] 和约束线索。读 /input/case.json、实际 task.md 和 /app/work/input_manifest.json，核对完整契约、必验项和附件。按清单回查论文、方案、资源合同、SOP 与审批原件，核哈希、有效期、脚注及冲突。缺页或解析失败标影响，禁凭标签补造。扫描不写 /app/output。

## 2　逐版精算并直接交付

按[七维检查表](/skills/weekly-skill/references/feasibility-checklist.md)锁定三个候选 ID × 确切版本号。独立审计原案，禁跨版借参数或用修订覆盖原判。每项硬约束列方案与依据的原文件页/表/行、连续逐字短引、带单位代入式、阈值、余量及判定。

```sh
python -B /skills/weekly-skill/scripts/calc_feasibility.py cost 8 29.95 --pack-size 5 --min-packs 2 --fixed 20.20
```

示例数字换成原数。用十进制字符串，按需调用 cost、total、schedule、samples、domain 或在 /app/work 导入复算。

- 核假设变量、对照与重复、判读、有限参数域、分组守恒、损耗、整包起订、准备与清洗切换、关键路径和独占预约窗。分列名义成本、沉没及预购承诺、最早止损、最坏分支，互斥费用不相加。
- 硬失败即不可行。缺证无法判定，有可验收前提才列有条件可行，全核实才可行。单列安全、伦理、设备档期和专家确认清单，区分材料已证实与待核实假设，写责任人、期限、凭证及失败止损。
- 按原目标排序、复核并列与淘汰依据，按要求穷举。固定其余条件，代回预算或工期翻转临界值、等号与相邻点。不可行版给不可约冲突集（IIS）和最小合规修复量，另算修订，守住安全伦理和核心对照。

直接写 /app/output/result.json 与 /app/output/feasibility_report.md（另指定则从其名）及所需附件。遵循原字段、层级、类型、枚举和语言，保留 case_id、全部契约字段、status、evidence 或 sources、uncertainties、changes。区分交付状态与各版判定，分述缺材料、待确认和运行失败的影响与恢复。情景不代表真实报价、正式许可或未来实测结果。

## 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查 /app/work/delivery_check.json。退出 1 修正错误再查，warnings 仅供回查。工具不改交付。仍须人工核实引文、算式、专项验证与两份结论一致性。
