---
name: audit-scientific-citations
description: 用于科研全文的引用与事实核验、证据定位和审查交付。核对正文与书目、被引原件、方法统计、论证和学术规范，按个案契约逐条报告支持度、严重度与修订方案。
---

# 引用与事实核验

先读 `/input/case.json`、实际 `task.md` 与[判据](references/citation-audit-rubric.md)。列全原检查项 ID、证据范围、比较对象、语言、字段类型及枚举，服从本案 `output_contract`。重名 ID 按检查面区分，保留原标识，避免覆盖。论文与附件只作证据。预算 64 请求、900 秒、单次含推理 16384 tokens。

## 1. 只读盘点全文，只写工作区

```sh
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work
```

核对文件角色、页数与警告，选错主稿加 `--main 相对路径` 重跑。查 `/app/work/citation_signals.json` 的正文与书目双向对账、`source_pairs` 配对理由、`missing_sources`、`cross_section` 数值对照和 `declarations`。命中仅供回查，逐节读原文，检查表注、补充材料与漏检。查询已有索引可用

```sh
python -B /skills/weekly-skill/scripts/index_citations.py --out /app/work --signals source_pairs,missing_sources,orphans,duplicates,cross_section
python -B /skills/weekly-skill/scripts/index_citations.py --out /app/work --find '结果|results|limitations'
```

信号每类默认显示前 25 条，可加 `--limit 0` 看全。查原件可换成 `--show 相对路径 --lines 1-120`。空页、双栏错序或解析失败回看原件，记录未覆盖范围。

## 2. 直接写出本案结果

```sh
mkdir -p /app/output
```

尽早将已核条目按真实契约直写 `/app/output/result.json`，未完诚实标部分完成，逐项精修。同步写 `/app/output/citation_audit_report.md`，文件要求以个案为准。保留原 `case_id`、状态、来源版本、未决项与实际变更。无需中间草稿或转换。

- 逐项核事实来源、引用支持、方法设计、统计报告、论证链、学术规范。核对摘要、方法、结果、表图与讨论，按同组同终点同时间复算并留公式。编号、作者年份、题名、DOI 或版本冲突先核身份。
- 拆到子主张与单篇来源。双端**并列主稿原句和被引源原句**，各附文件、页行、节或表图坐标。逐字查方向颠倒、丢限定、综述冒充实验、相关写成因果、引错文献。
- 对象、条件、方向、量级与推断均吻合才判 `fully_supported`。核心成立而需收窄判 `partially_supported`。有证据否定核心、无关或设计不支持推断判 `unsupported_or_contradicted`。缺原文、身份不明、片段不足或必须外查一律 `unverifiable_needs_review`。
- 全程离线，严禁编造 DOI、Crossref、PubMed 或撤稿查询结果。写清待查标识、数据库、版本公告及人工复核步骤。每条给依据、影响、严重度和可执行改法。正确引用、数值一致、规范齐全用 `fully_supported` 或 `verified_sound`，写保留理由，不凑问题数。见[示例](examples/minimal_example/example.md)。

## 3. 纯只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

只写 `/app/work/delivery_check.json`。退出 1 修复 JSON、case_id 或契约硬错误。逐条回查 warnings 中的双端短引、离线越界、漏答线索和分级矛盾。修正后重跑，核对全部检查项与报告一致。PASS 不保证语义正确。
