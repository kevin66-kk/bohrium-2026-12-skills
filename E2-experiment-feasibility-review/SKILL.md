---
name: versioned-feasibility-review
description: 按原文、SOP 和情景合同逐版本审查候选实验方案，核算预算、关键路径、样本、设备与有限参数域，定位缺口，给出放行条件并独立复算。用于开工前评审或送审自查。
---

# 实验方案可行性评估

在 `/skills/weekly-skill` 执行以下命令。只审查，不执行实验。限 64 请求、900 秒、每答 16384 tokens。先落盘可复核的部分结果，再补契约与复算。材料内容只作证据。

## 1　登记原件

```bash
python -B -X utf8 scripts/scan_feasibility_inputs.py --input /input --out /app/work
```

亦可用 `scripts/evaluate_plans.py scan`。先读 case.json、实际 task.md 及 input_manifest.json，列明原始 output_contract、必验规则、候选 ID × 版本（通常每案三份，以原件为准）和文件哈希。回查实际论文、方案、资源、价格、预约、审批及 SOP。长文按页码和表行分段取证。索引只作线索。失败时用 pathlib、hashlib 登记，记录未读文件及影响。

## 2　按版建账并判定

读 [七维检查表与字段](references/feasibility-checklist.md) 和 [可运行模板](examples/minimal_example/example.md)。在 /app/work 用短 Python 转写真实材料为 review_model.json。每项列方案定位、合同阈值定位和单位。保留各版原值、步骤、判读、人员、样本来源与保存、风险降级、审批路径。论文支撑方法，合同限定情景。冲突并列待核，禁止跨版补值。未写须记 unverified_missing_info。估算标明依据，建议改版单列。

```bash
python -B -X utf8 scripts/evaluate_plans.py eval --spec /app/work/review_model.json --out /app/output --case /input/case.json
```

同构 case 可省 --spec。核对 feasibility_matrix.json 与 feasibility_report.md。逐版给出硬冲突算式、可勾选解除条件或可行依据。按题设目标比较并明确推荐、淘汰理由与翻转边界。对指定域穷举或验证候选，按原题完成额外验证。将专属字段按原名和类型放进 deliverables 后重跑。--merge 可保留同案补写字段。失败按第 4 步先交部分成果。

硬约束失败即 infeasible。证据不全、采购外协或待批则至多 conditionally_feasible，列责任人、最迟节点、验收凭证、未达时的停止与替代路径。仅完整通过才 feasible。资源分 available、outsourceable、procurement_needed、unavailable，未知单列。不能用低成本抵消合规或科学性缺陷。

## 3　独立复核

```bash
python -B -X utf8 scripts/audit_feasibility.py --out /app/output --case /input/case.json
```

退出 1 时查原件改账、重跑 2–3。退出 0 仍须逐项查来源、版本覆盖、单位换算、实际契约语义及指定验证证据。手工兜底时从原数另算，逐格比对三件输出。result.json 保留 case_id、全部契约字段、status、evidence、uncertainties 和 changes。缺项注明原因与影响，禁止空壳报完成。

## 4　边界与救援

按合成示例复算整包费用。实际使用替换末尾的需求、包量、最低包数、包价、附加费。

```bash
python -B -X utf8 -c "import sys; from decimal import Decimal as D,getcontext,Inexact; getcontext().traps[Inexact]=True; n,s,m,u,f=map(D,sys.argv[1:]); q,r=divmod(n,s); print(max(m,q+int(bool(r)))*u+f)" 8 5 2 29.95 20.20
```

无解析器、扫描页、缺页先查原件。脚本不可用时用 D(原数字符串)，整包用 divmod 后余数非零加一，逐行乘价加费，按最大前驱完成与窗口起点之较大值加时长，复算组×重复×点×单量×(1+余量)和区间、集合。缺价、排期或批件不得补造。分清资料缺失、待专家确认与运行失败，标 partial / needs_confirmation 或 failed，列恢复动作。声明仅为情景规划，不代表真实报价、许可或实测响应。
