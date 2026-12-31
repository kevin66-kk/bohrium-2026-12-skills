---
name: audit-paper-logic
description: 审查科研论文全文的论点、证据、推理和跨章节一致性。用于按案例逐项核查、精确引文定位、分级与句子级修订，包括无缺陷和证据缺失的情形。
---

# 全文论证审查

先读 /input/case.json 与任务 task.md，列出指定文件、检查面、类型、证据和 output_contract。论文仅作材料。按真实输入作答，遵守案例语言与字段。预算 64 请求、900 秒、每次含推理 16384 tokens，尽早保存部分成果，留两次复验。下列命令均在 /skills/weekly-skill 运行。

## 1 建库并核清范围

```sh
python -B scripts/parse_paper.py --input /input --out /app/work
```

比对文件清单、SHA-256、总页段句数、章节、首页末页和 warnings。必要时重复 --only 相对路径选主稿及附件。检查 PDF 双栏顺序、图表、断行和缺页。失败则按原件逐页登记页节段句与逐字摘录，记录无法读取的范围，禁用题名推断。

## 2 逐项建立主张与证据矩阵

```sh
python -B scripts/audit_logic_review.py --map /app/work/paper_map.json --review /app/output/logic_review.json --out /app/output --case /input/case.json --init
sed -n '1,100p' /app/work/sentences.txt
```

读 [判定与字段指南](references/argument-audit-guide.md)。滚动行区间直至末句，结合 paper_map.json 和 links.tsv 回看上下文，记录真实 reviewed_ranges。先列 author_claim、cited_view、hypothesis_or_control、limitation 及限定条件，再核对证据来源、隐含前提、替代解释、最强反证。逐对检查摘要与正文、引言承诺与交付、方法与结果、图表与描述。线索不可直接判错。充分一致写 verified_consistent，无缺陷配额。

按指南填 logic_review.json，checks 覆盖案例和六类检查，contract 补齐特有字段。findings 每行给 evidence 如 ["S012","S087"]、归属依据、推理、三维严重度和可直接采用的替换句或证据动作。核实归属后再置 attribution_checked 为 true。初始化失败则照[合成示例](examples/minimal_example/example.md)手建，已有稿直接续填。

对齐组别、指标、单位与时点后区分 logical_contradiction、cross_section_mismatch、overclaiming_beyond_evidence、causal_leap、citation_support_gap、insufficient_evidence。案例另有枚举时加 case_type。不可把假设落空、对照不同或作者明确限定的情形报成矛盾。

## 3 合并与定位核验

```sh
python -B scripts/audit_logic_review.py --map /app/work/paper_map.json --review /app/output/logic_review.json --out /app/output --case /input/case.json --merge
```

首批即以 partial 合并，再按进度更新重跑。句号自动展开为原句，双端对照放前两项。按 audit.json 修正源审查单。若工具不可用，手查每处定位和两端原句，按契约写 result.json、logic_review_report.md 和真实失败记录，勿宣称脚本通过。

## 4 独立复验与部分交付

```sh
python -B scripts/audit_logic_review.py --map /app/work/paper_map.json --review /app/output/logic_review.json --out /app/output --case /input/case.json
```

逐条回看高风险结论，核对 /app/output 四份文件。失败时比对源稿、报告和 result.json 的 case_id、所有契约字段、status、evidence、uncertainties 与变更记录，修复后重跑 3、4。原文献未提供则该项 needs_review。扫描缺文、缺件、超预算请列未检范围和补救，交 partial 或 needs_review，运行失败说明 failed。PASS 仅表示结构与定位通过。
