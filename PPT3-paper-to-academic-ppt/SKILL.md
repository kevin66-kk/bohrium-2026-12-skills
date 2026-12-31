---
name: paper-to-academic-slides
description: 将完整科研论文重构为指定受众、时长和页数的学术汇报。用真实 PPTX 母版生成可编辑幻灯片或改编起始稿，逐页追溯图表与定量证据，写演讲备注，导出并审计预览。适用于论文转 PPT、组会、答辩和会议报告。
---

# 论文转学术 PPT

在 `/skills/weekly-skill` 执行。先读 `/input/case.json`、实际 `task.md`、`references/paper-to-ppt-guide.md`。以原始材料与案例要求为准，核定语言、听众、时间、页数、模板、起始稿保留范围、全文与不确定性规则。仅在工作区修改，尽早交存可核实部分。64 请求、900 秒，每次回复含推理 16384 tokens，给渲染和返修留时间。

## 1 全文盘点

```sh
cd /skills/weekly-skill
python -B scripts/extract_paper_and_template.py --input /input --out /app/work --init /app/work/storyboard.json
```

读 `paper_and_template.json` 的 warnings、errors、每份来源的分页全文与 references，长文分批读至末页。比对实际图注、面板、公式和补充材料。核对模板、版式及原稿对象。加密、扫描或漏抽时查可读原件与页面图，不能查证的内容标缺失，禁止补造。

## 2 重写并预检分镜

填 `/app/work/storyboard.json`，格式见指南和 `examples/minimal_example/example.md`。先定核心贡献及适用边界，按问题缺口 → 机制 → 定量对照 → 消融或边界 → 结论分配秒数。每页一个判断，短语分层。图注写性质和归属，逐字锚定来源、页码、方法、条件、数值和单位。核对每个值对应的组别、指标方向、误差范围。备注写过渡、强调、追问依据。填 changes、uncertainties 和案例专属 contract_values。

```sh
python -B scripts/audit_paper_deck.py --plan --storyboard /app/work/storyboard.json --context /app/work/paper_and_template.json --case /input/case.json --out /app/work
```

按 plan_audit.json 回原文纠正。证据冲突则缩小主张并列出异议，不删约束或改原文凑通过。

## 3 编译与实看

```sh
python -B scripts/compile_paper_deck.py --storyboard /app/work/storyboard.json --out /app/output
```

逐张打开 previews/slide_XX.png 对照 deck.pdf、原图和模板，看轴标、页脚、裁切、换行与字体。失败查 render_manifest.json，换版式、缩短正文或手选裁框重跑。无 LibreOffice 可用现有兼容 Office 实际导出并如实记录，仍无法渲染就交可编辑稿和几何检查，标 partial，严禁模拟预览。

## 4 回读与交付

```sh
python -B scripts/audit_paper_deck.py --pptx /app/output/deck.pptx --storyboard /app/work/storyboard.json --context /app/work/paper_and_template.json --out /app/output --case /input/case.json --merge
```

复核 paper_deck_audit.json、evidence_trace_report.md 和 result.json。逐字段对齐 output_contract 的语义、类型、路径，保留 case_id、status、evidence、uncertainties、slide_evidence_map。修分镜后重做 3–4。脚本故障则按指南逐项手验、手写契约并说明缺件和原因。仅把真实产物交到 /app/output。程序通过仍须核实科学解释、讲述节奏与实际放映效果。
