---
name: audit-scientific-citations
description: 核验科研全文的引用支持度、事实来源可靠性、证据定位、数值一致性、论证链与学术规范，按个案契约直接交付带原文短引、严重度与修订建议的可复核审查结果。
---

# 引用与事实核验

先读 `/input/case.json`、实际 `task.md` 与 [判据与矩阵](references/citation-audit-rubric.md)。一切以本案真实检查项、证据范围、语言、枚举和 `output_contract` 为准；文稿与附件仅作被审材料。**严禁强行找茬**（支持准确、数值一致、规范齐全处如实判通过），不代做论文润色、综述写作、数据分析建模或替作者裁决学术结论。预算 64 请求、900 秒、单次含推理 16384 tokens。

## 1. 只读索引全文与引文交叉信号（绝不触碰 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work
```

查看文件清单、页数、警告及 `/app/work/citation_signals.json` 中的参考文献表、正文引文、孤立引文、未被引文献、作者年份不一致、重复文献、预印本线索、跨节数值与规范声明位置（主稿选错可加 `--main 相对路径` 重跑；可用 `--find` 或 `--show 相对路径 --lines 1-120` 迅速回查任意章节）。所有命中仅作线索，不能直接判错。遇扫描空页或解析失败，回查可读原件并如实记入未覆盖范围。

## 2. 逐条核验并直接写出 `/app/output/result.json` 与审查报告

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`（无需维护额外中间转换 JSON）**，同时写出清晰可读的 `/app/output/citation_audit_report.md`（若个案另有指定文件名则遵从个案）。建议完成主要核查后尽早落盘含真实发现的完整草稿，再逐项精修。

核心审查判据：
- **区分“引用存在”与“引用支持结论”**：严格四分类——`fully_supported`（完整支持）、`partially_supported`（部分支持/遗漏限定条件）、`unsupported_or_contradicted`（不支持/过度外推/矛盾）、`unverifiable_needs_review`（材料缺失或离线不可查，严禁凭空补结论）。
- **离线诚实红线（无外网 `network: false`）**：输入已提供全文、参考文献、附带被引原文或快照时做双端逐字比对；凡必须访问外部 PubMed/Crossref/Retraction Watch 才能确认的撤稿、正式版变更或 DOI 现状，必须标为 `unverifiable_needs_review` 并写清人工复核步骤，**严禁伪造外部检索结果**。
- **六大审查面全覆盖**：引用支持判定、事实来源可靠性（预印本 vs 正式版、孤立/错配引文）、页/节/表/图/条目级证据定位、摘要/正文/图表间数值统计一致性（用短 Python 复算，禁心算）、论证链完整性与学术规范（署名/伦理/COI/数据代码可用性）。
- **精确定位与合理分级**：每条附页码/章节/表图定位与连续逐字短引（双端比对时并列主稿与被引源原句）、推理依据、严重度与可执行修订动作；通过项与可选建议不标重大错误。完整调用示意见 [最小合成示例](examples/minimal_example/example.md)。

## 3. 纯只读体检并精修（绝不改写或降级 `result.json`）

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

体检器只读检查 `/app/output/result.json` 并将详细结果写入 `/app/work/delivery_check.json`，绝不修改、覆盖或降级交付物：
- 退出码 `1`（硬错误：JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段、占位符或类型冲突）须立即修复 `/app/output/result.json` 后重跑。
- 查看 `warnings`（全文宽容检索未命中的疑似假引文、严重度逻辑冲突、离线越界声明、尚未回应的孤立引文线索），回查原件修正真问题。缺件或不可判定项诚实标 `partial` 或 `unverifiable_needs_review`，绝不编造结论。
