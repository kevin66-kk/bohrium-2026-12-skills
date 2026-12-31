---
name: curate-reading-annotations
description: 从 PDF、Markdown、HTML、JSON、CSV 多载体科研资料库中保真抽取高亮、划线、便签与手写批注（含页码、坐标、RGB 颜色与原文片段），整理为结构化笔记、有据知识关联与可检索目录，并按个案契约直接交付。
---

# 阅读批注与知识沉淀

先读 `/input/case.json`、实际 `task.md` 与 [批注沉淀指南](references/annotation-curation-guide.md)。严格只读 `/input` 原件，工作索引与诊断写 `/app/work`，最终交付物写 `/app/output`。一切以本案真实资料库工单、文件别名、行政版本说明、语言与 `output_contract` 为准，绝不凭空补造原 PDF、私人 Zotero 账号或外部出版商版本。预算 64 请求、900 秒、单次含推理 16384 tokens。

## 1. 只读盘点资料库并保真抽取全部批注（绝不触碰 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/extract_annotations.py --input /input --out /app/work
```

核对 stdout 摘要及 `/app/work/annotations_index.json`：
- **全量盘点与去重版本**：检查所有文件 SHA-256、权限、`duplicates`（完全重复副本）、`alias_candidates`、`version_candidates`、`version_diffs` 以及 `issues`（加密 `encrypted`、损坏 `damaged`、扫描无文本页 `no_text`、不可读文件，绝不静默跳过！）。
- **多载体批注保真**：保留每条 PDF 批注的物理页码、`rect` 矩形坐标、`color`（RGB 区分不同颜色语义）、批注类型（Highlight / Underline / StrikeOut / Text / FreeText / Ink）、作者/时间、评语与底层原文片段，以及 Markdown/HTML/JSON/CSV 批注。
- **随时只读检索**：可用 `--search <关键词> [--source 路径] [--tag 标签] [--notes /app/output/result.json]` 按主题、标签、实体、来源快速核查召回与误召回。

## 2. 笔记结构化、跨版本归并、有据关联并直写 `/app/output/result.json`

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**，并同步写出清晰可读的 `/app/output/knowledge_notes.md`（若工单要求恢复/复制文档或生成索引清单，按要求落盘至 `/app/output/` 并保留源/目标 SHA-256 核对记录）：
- **结构化笔记（杜绝无结构摘抄）**：每条笔记归入明确类型（问题 / 方法 / 结论 / 可复用要点 / 待验证疑点），显式绑定源批注 `annotation_id`、文件相对路径、页码/坐标、原文短引、主题、标签、实体与时间；
- **跨版本归并防串味**：结合 SHA-256 重复组与行政版本说明归并同一文献的多版本批注，保留版本 diff 与来源映射；
- **有据知识关联（控过度连接）**：每条关联写明关联类型与具体批注/原文依据，禁止仅因共享单个泛词把笔记连成一片；
- **诚实记录跳过与恢复**：在操作日志与 `uncertainties` 中逐一交代加密、损坏、扫描无文本页与重复副本的处理及恢复方式，绝不把未完成写成完成。示意见 [最小合成示例](examples/minimal_example/example.md)。

## 3. 纯只读体检并精修（绝不改写或降级 `result.json`）

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

体检结果写入 `/app/work/delivery_check.json`，绝不修改交付目录任何字节：退出码 `1` 表示硬交付错误（JSON 非法、`case_id` 不符、缺必填 `output_contract` 字段/占位符/类型冲突），须立即修复重跑；`warnings` 提示未知文件、全文未命中引文、页码错位及未交代重复副本或损坏/加密/扫描文件，逐条回查原件修正。
