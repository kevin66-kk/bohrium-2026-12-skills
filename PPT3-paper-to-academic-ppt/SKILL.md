---
name: paper-to-academic-slides
description: 将完整科研论文重构为指定受众、时长和页数的可编辑学术汇报，套用真实 PPTX 母版、精准追溯论文图表与定量证据、生成解耦讲稿、导出真实预览并按契约直接交付。
---

# 论文转学术 PPT

先读 `/input/case.json`、实际 `task.md` 与 [论文转 PPT 指南](references/paper-to-ppt-guide.md)。严格只读 `/input`，按本案语言、听众、汇报时长、固定页数、真实 `.pptx` 模板（及若有起始稿时的保留范围）与 `output_contract` 执行。预算 64 请求、900 秒、每次含推理 16384 tokens，请为渲染和返修预留时间。

## 1. 只读解析全文、图表目录与模板版式（不写 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/extract_paper_and_template.py --input /input --out /app/work --init /app/work/storyboard.json
```

核对 `/app/work/paper_and_template.json` 中的 `warnings`、分页全文、章节树、全部 `Fig./Figure/Table/Eq.` 图注及嵌入图清单，以及模板的母版/版式索引与占位符坐标（长文分批读至末页；加密或扫描页如实标缺失，绝不补造）。

## 2. 按论文主线编写分镜并在真实母版中编译与渲染

重构论文主线（**研究问题与缺口 → 核心方法与机制 → 关键定量证据 → 消融/边界条件 → 局限与核心结论**），严禁把摘要或正文段落切块贴进页面！编辑 `/app/work/storyboard.json`（参考 [合成示例](examples/minimal_example/example.md)）：
- 每页聚焦 1 个清晰主张，短语分层控密度；
- 每张引用图表标清真实编号、所在页码、**性质**（`experimental_data` 实验数据 vs `schematic_diagram` 原理示意图 vs `table_summary` 数据表）与**归属**（`this_paper` 本文结果 vs `prior_work` 他人结果），数值与单位 100% 忠于原文；
- 演讲备注采用三段式（衔接过渡 + 口头强调 + 答辩补充证据），与页内文字严格解耦，绝不照抄页内要点。

编辑完成后直接编译真实 `.pptx` 并渲染预览：

```sh
python -B /skills/weekly-skill/scripts/compile_paper_deck.py --storyboard /app/work/storyboard.json --out /app/output
```

若容器有 LibreOffice，逐张打开 `/app/output/previews/slide_*.png` 与 `/app/output/deck.pdf` 检查溢出、裁切、页脚与字体；缺渲染器则诚实记录 `render_manifest.json` 并在 `uncertainties` 披露，绝不伪造预览。

## 3. 直写 `/app/output/result.json` 与纯只读体检（绝不改写或降级交付）

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**（包含精确 `case_id`、全部必填契约字段、诚实 `status`、`.pptx`/`.pdf`/`previews` 路径、`slide_evidence_map` 逐页证据映射、`uncertainties` 与变更记录），并写出可读 `/app/output/evidence_trace_report.md`。随后运行纯只读非破坏性体检器（结果写 `/app/work/delivery_check.json`，绝不修改 `result.json`）：

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --pptx /app/output/deck.pptx --out /app/output --case /input/case.json --work /app/work
```

退出码 `1` 表示硬交付错误（`.pptx` 无法打开、页数超限、`result.json` 缺必填契约字段或 `case_id` 不符），须立即修复重跑；`warnings` 提示未知图号、越界、图片拉伸、段落堆积、备注复读或未渲染，逐项回查修正。如需深度分镜比对，亦可选运行 `/skills/weekly-skill/scripts/audit_paper_deck.py`。
