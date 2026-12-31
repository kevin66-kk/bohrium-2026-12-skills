# 阅读批注与知识沉淀 · challenge-c050aaed

## 好任务

科研人员在 PDF、Markdown、网页剪藏与版本笔记中留下的高亮、下划线、便签与手写批注，一旦离开原文件就容易丢失页码、坐标、颜色语义与版本归属，退化为无法回溯的零散摘抄。本 Skill 实现多载体批注保真抽取、结构化笔记、有据知识关联、跨版本防串味与可检索沉淀，并诚实登记加密、损坏和扫描空页的恢复路径。

## 好作品

入口为 [SKILL.md](SKILL.md)，采用“只读保真抽取 → 直写契约 → 纯只读体检”三段式零摩擦流程，全部命令使用绝对路径 `/skills/weekly-skill/scripts/...`（依赖见 [environment/resources.yaml](environment/resources.yaml)），离线运行：

1. **多载体只读盘点与批注保真抽取**（`extract_annotations.py`）：全量登记目录权限与 SHA-256、识别完全重复副本、别名与新旧版本差异；使用 PyMuPDF（无则降级 pypdf）精确提取 PDF 的 Highlight/Underline/StrikeOut/Text/FreeText/Ink 批注的物理页码、矩形坐标、RGB 颜色、作者/时间、评语与底层逐字原文，并同步提取 Markdown/HTML/JSON/CSV 批注及提供 `--search` 过滤检索，绝不写入 `/app/output/`。
2. **结构化笔记、有据关联与直写契约**：参照 [annotation-curation-guide.md](references/annotation-curation-guide.md) 归并跨版本批注、建立有证据支撑的笔记与关联，直接按本案 `output_contract` 写出 `/app/output/result.json` 与 `/app/output/knowledge_notes.md`。
3. **纯只读非破坏性体检**（`verify_delivery.py`）：只读核查 JSON 合法性、`case_id` 与必填 `output_contract` 字段，给出未知文件、全文未命中引文、页码错位及未交代重复/加密/损坏/扫描文件预警（仅写 `/app/work/delivery_check.json`），绝不改写交付物。示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线集成测试在合成多载体资料库（含多色高亮/下划线/删除线/便签/自由文本/手写笔迹 PDF、完全重复副本、v1/v2 行政版本演进、Markdown/HTML/JSON/CSV 批注、扫描空页、加密与损坏 PDF）上全面通过，验证了坐标/颜色/底层文字精度、过滤检索、零改动交付文件、硬契约错误拦截及软预警诊断。正式案例表现仍待平台实测验证。
