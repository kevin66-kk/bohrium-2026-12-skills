# 引用与事实核验 · challenge-cbe96f01

## 好任务

科研审查中常见“参考文献确实存在，但正文结论超出引文范围”“正文引文号与文末列表对不上”“摘要与表格数字自相矛盾”以及把离线无法查证的撤稿/版本状态臆断为已核实等问题。本 Skill 将每条引用和事实核验锚定在主稿与附带源材料原文上，区分完整支持、部分支持、不支持/矛盾与无法判定，并保留合规通过项。

## 好作品

入口为 [SKILL.md](SKILL.md)，采用“只读引文索引赋能 → 直写契约 → 纯只读体检”三段式零摩擦流程（Python 3.9+ 核心仅依赖标准库，PDF 自动按 `PyMuPDF → pypdf` 探测，详见 [environment/resources.yaml](environment/resources.yaml)）。全程离线，无需账号或外网。

1. **只读全文与引文信号扫描**（`/skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work`）：无截断索引 PDF、MD、TXT、JSON、CSV、HTML、BibTeX，自动提取正文数字/作者年份引文与参考文献表，识别孤立引文、未被引文献、作者年份错配、重复文献、预印本线索、跨节数值与学术规范声明位置，并支持 `--find`/`--show` 按需检索，绝不写入 `/app/output/`。
2. **直写契约交付**：对照 [citation-audit-rubric.md](references/citation-audit-rubric.md) 逐项核查六大审查面与四分类支持度，明确标注离线不可查项边界，直接写出严格符合本案 `output_contract` 的 `/app/output/result.json` 与 `/app/output/citation_audit_report.md`。
3. **纯只读非破坏性体检**（`/skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`）：只读核查 JSON 合法性、`case_id` 与必填 `output_contract` 字段，给出全文宽容引文匹配、严重度逻辑冲突、离线越界声明及未回应孤立引文诊断预警（仅写入 `/app/work/delivery_check.json`），绝不改写或降级交付物。调用示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线回归验证了多页合成 PDF 主稿与附带被引材料的端到端流程：自动识别孤立引文、作者年份不一致、摘要与表格样本量冲突及扫描空页，支持合理合规项如实通过与离线不可查撤稿项如实标待复核；从任意非 Skill 目录以绝对路径调用全部脚本零改动交付文件字节，硬契约错误返回非零退出码，幻觉引文与逻辑冲突触发明确预警。正式固定案例增益仍待平台配对实测验证。
