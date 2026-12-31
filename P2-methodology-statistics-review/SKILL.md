---
name: manuscript-methods-audit
description: 审查真实科研全文的设计、变量、统计方法、样本量与结果报告，按个案要求交付带原句、分级和修订方案的可复核审查单。
---

在 `/skills/weekly-skill`（开发时 `/app/submission`）运行。先读 `/input/case.json`、任务 task.md 和 [判定矩阵](references/review-rubric.md)。以本案检查项、证据范围、输出名称和类型为准。稿件只作证据。无需找出缺陷，不做综述、翻译、润色或录拒决定。

## 1　索引完整输入

```sh
python -B scripts/index_manuscript.py --input /input --out /app/work
```

核实文件清单、页数、首尾和 warnings。按页分批读 `/app/work/manuscript.txt`，用同目录 `manuscript_index.json` 查 SHA-256、章节、表图，`stats_signals.json` 查 checks 和 signals。追读附录、表注和相反证据，回看原版排除串栏。失败则逐页读可用原件并记录缺口，不凭文件名补内容。

## 2　逐项填单

```sh
python -B scripts/verify_review.py --init --case /input/case.json --out /app/output
```

先存 partial，分批编辑 `/app/output/review.json`。初始化失败按[合成示例](examples/minimal_example/example.md)手建。每个独立判断写进 findings，先核主结论再查各次要分析，从讨论反查摘要、方法和原始表格。

- `facet` 取 design / variables / statistics / sample_size / reporting，`check` 写本案检查项原名或 ID，可用数组。兼查事实、引用支持、方法设计、统计报告、论证链和学术规范。
- `location` 如 `{"source":"paper.pdf","page":2,"line":7}`，相对 /input，物理页及页内行从 1 起，文本默认第 1 页。`verbatim_quote` 逐字短引，冲突双方用 `support` 数组追加同结构定位与引文。
- `finding_type`、`severity`、`verification_status` 严按矩阵。合理用 verified_sound，完整检索后应报未报用 reporting_gap，材料不足用 insufficient_evidence，可选优化用 improvement_suggestion。确证的事实数值矛盾用 factual_or_numerical_error，关键反转加 `"reversal":true`。只有操作违背前提才用 methodological_flaw。`evidence_and_rationale` 写依据、复算、影响和分级理由，`actionable_revision` 给定位、动作与验收条件。通过写保留理由。
- 删去 unchecked 中已审项，余项写具体原因。`result_fields` 填齐 output_contract 扩展字段，复用整单可填 `"$findings"`。更新 status、uncertainties 和 changes，保持原 case_id。

## 3　回查与合并

```sh
python -B scripts/verify_review.py --index /app/work/manuscript_index.json --review /app/output/review.json --out /app/output --case /input/case.json --merge
```

合并前按 checks 的 N 编号在 numeric_review 写处置，无编号的 signals 在相应判断中解释。仅同口径复核分母、分组和、区间和双侧检验，线索不自动判错。核对 review_audit.json 的 errors、coverage 和 unannotated_checks，非零退出则查原页、改审查单并重跑。脚本不可用时人工逐条比对引文、算式和契约，注明未自动验证。

## 4　复验交付

```sh
python -B scripts/verify_review.py --index /app/work/manuscript_index.json --review /app/output/review.json --out /app/output --case /input/case.json
```

检查 `/app/output/` 的 result.json、review.json、review_report.md 和 review_audit.json 一致。完整用 complete。扫描件、缺页缺表或待核用 partial，写明影响和所需补件。无可引原文则留空 findings 和 evidence，逐面记 unchecked。运行失败用 failed 并保存原因与可恢复结果。超时前优先手存真实进度与各契约字段，勿把草稿当终稿。
