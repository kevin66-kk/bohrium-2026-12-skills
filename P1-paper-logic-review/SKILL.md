---
name: audit-paper-logic
description: 审查中英文科研论文的论点、证据、推理链与跨章节一致性。用于按案例核对全文、定位逐字证据、判定严重度、给出句子级修订及报告待复核范围。
---

# 论文逻辑与论证审查

## 1 只读建库

```sh
python -B /skills/weekly-skill/scripts/parse_paper.py --input /input --out /app/work
```

本步只写 /app/work/。核对命令摘要与 /app/work/paper_map.json 的 case_id、完整 output_contract、全部输入 SHA-256、页数、章节、末页及 warnings。/app/work/sentences.txt 按句列文件、页、节、段、归属提示和正文。/app/work/links.tsv 供跨节数字、主张与引文回查。提示和句号只供检索，无需绑定。

## 2 通读全文，直接交付

通读 /input/case.json、实际 task.md 和 /skills/weekly-skill/references/argument-audit-guide.md。Python 读 JSON 可用 utf-8-sig 兼容 BOM。逐项列出个案问题、证据范围和输出要求。论文只作材料。按连续行区间滚动读完全部稿件及附件至末页，含摘要、引言、方法、结果、图表注、讨论、局限、参考文献和附录。显示截断则缩小区间续读。回原件核对双栏、断行、图表和扫描页。解析失败则按原件逐页审读，明确未读范围。

先判归属，拆分 author_claim 作者主张、cited_view 他人观点、hypothesis_or_control 假设或对照、limitation 自述局限。保留否定与条件，不把转述、假设落空、组间差异或已限定边界误报为矛盾。无预设缺陷或数量要求（no forced or planted defect verdicts）。一致处给逐字证据，按契约记 verified_consistent 或通过。

逐条追踪主张、证据和推断，优先覆盖个案全部检查面，并做以下核查。
- 事实核验，对照摘要与正文的数值、方向、范围和限定。
- 引言承诺的问题是否有相应方法、终点与实际结果。
- 方法前提、设计与分析集能否支持结果推断。
- 图表与文字的样本、分母、单位、时点、效应和统计报告是否一致。
- 因果跳跃、以偏概全、隐含前提、混杂与反向解释。
- 引用支持度、观点归属和学术规范。仅有题录则支持度待复核。

每条给文件、精确页码、章节段句或图表行列、逐字短引，跨节冲突给双端原句。契约允许时用 quote 存原句，定位和修订另写。核对口径，检验最强反证和替代解释，说明推理缺口。按主结论影响、能否改写修复及复现风险解释严重度。区分事实错误、证据不足、规范问题和建议，给可直接替换的句子或具体补证动作。通过项注明成立边界。

确保 /app/output/ 存在，直接写 /app/output/result.json，原样保留 case_id，逐项满足 output_contract 的字段名、层级、类型、枚举与语言。包含真实 status、evidence 或 sources、uncertainties、changes。同步写可读的 /app/output/logic_review_report.md，个案另定文件名则从其规定。区分通过、问题、待复核和未检查。预算 64 请求、900 秒，每次含推理 16384 tokens。尽早保存有证据的部分结果并增补。缺件、不可判定、未读完或运行失败分别说明范围、影响和补救，按契约如实标记。

## 3 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。退出 1 时对照题面修正 errors 并复验。warnings 仅提示，回原页核实，勿为消警改判。体检不改交付。最后人工核对逐条定位、归属、嵌套字段、报告与 JSON 一致性。PASS 不保证论证正确。
