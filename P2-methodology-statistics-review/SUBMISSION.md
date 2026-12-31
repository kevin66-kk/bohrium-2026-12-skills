# 研究方法与统计审查 · challenge-9e7302fd

## 好任务

作者收到“统计方法不当”时，首先要知道哪一项分析、哪一个前提出了问题，并分清“确实把相关观测当独立样本”与“稿件仅漏写了处理方法”。本 Skill 帮助审查者将每条判断锚定在真实原文与可复算证据上，合理合规做法如实通过，无法判断的材料明确列出所需补件。

## 好作品

入口为 [SKILL.md](SKILL.md)，采用“只读索引赋能 → 直写契约 → 纯只读体检”三段式零摩擦流程（Python 3.9+，文本处理仅用标准库；PDF 自动按 `PyMuPDF → pypdf` 探测，依赖见 [environment/resources.yaml](environment/resources.yaml)）。离线运行，无需账号或外网。

1. **只读全文与数值信号索引**（`/skills/weekly-skill/scripts/index_manuscript.py --input /input --out /app/work`）：递归读取 `/input` 中的 PDF、TXT、MD、JSON、JSONL、CSV、TSV、TeX，输出带页头与页内行号的 `/app/work/manuscript.txt`、含 SHA-256 与章节/表图定位的 `manuscript_index.json`、统计表达式与复算线索 `stats_signals.json`，并打印 `case_id` 及 `output_contract` 字段清单，绝不触碰 `/app/output/`。
2. **独立复算并直写最终交付**：参照 [review-rubric.md](references/review-rubric.md) 覆盖五大审查面与六类定性边界，用短 Python 复算关键百分比、分组和、CI 与 `p` 值关系，直接写出符合本案 `output_contract` 的 `/app/output/result.json` 与 `/app/output/review_report.md`，避免私有中间 schema 转换损耗。
3. **纯只读非破坏性体检**（`/skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`）：只读核查 `result.json` 的 JSON 合法性、`case_id`、必填 `output_contract` 字段与类型，并给出全文宽容引文匹配、严重度逻辑冲突及未提及数值线索的诊断建议（写入 `/app/work/delivery_check.json`），绝不改写、覆盖或降级交付物。完整调用示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

### 适用边界

无 OCR，遇到扫描页、图像表格、加密或损坏 PDF、双栏串行时需回查原件并在 `uncertainties` 中诚实说明受限范围与补件需求，绝不凭文件名臆测。自动统计线索仅辅助定位，是否构错须对齐人群、口径与模型后人工确认；本 Skill 不负责外部文献检索、语言润色或录拒裁决。

## 好效果

离线合成回归测试验证了从任意非 Skill 工作目录以绝对路径调用完整三步链路：合成多页真实 PDF 索引零写入 `/app/output/`，直写定制 `output_contract` 的 `/app/output/result.json`（含合理合规通过项与真实表格比例冲突项）通过 `verify_delivery.py` 且原始交付文件字节零改动；缺契约键、错 `case_id`、非法 JSON 与占位符触发硬错误（exit 1），幻觉编造原句、严重度错配与扫描空页均产出清晰预警。正式固定案例上的相对增益仍待平台配对实测确认。
