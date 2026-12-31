# 最小调用示例

以下微稿、契约与交付物全部为合成示意。演示同一个分子冲突如何影响统计解释。请在已挂载 Skill 的环境按顺序运行各段，正式案例直接使用实际输入和契约。

## 准备示例

```sh
D=$(mktemp -d)
mkdir -p "$D/input" "$D/work"

cat > "$D/input/task.md" <<'EOF'
逐项核对分组、结局、检验选择、样本来源和主结果。附原句、位置、定性、分级、影响与修订。用中文交付审查报告。
EOF

cat > "$D/input/case.json" <<'EOF'
{
  "case_id": "demo-census",
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "summary", "audit_items", "evidence", "uncertainties", "changes"],
    "properties": {
      "case_id": {"type": "string"},
      "status": {"type": "string", "enum": ["complete", "partial", "failed"]},
      "summary": {"type": "string"},
      "audit_items": {"type": "array", "minItems": 1},
      "evidence": {"type": "array"},
      "uncertainties": {"type": "array"},
      "changes": {"type": "array"}
    }
  }
}
EOF

cat > "$D/input/paper.txt" <<'EOF'
Methods
Fifty independent participants were randomized 1:1 to intervention or control.
The primary event was at least one readmission by day 28, counted once per participant.
We prespecified a two-sided Fisher exact test at alpha = 0.05.
This feasibility cohort included all 50 available participants, 25 per arm, with complete follow-up.
Results
Intervention events: 8/25 (36.0%).
Table 1. Primary events by day 28
| Outcome | n/N (%) |
|---|---|
| Intervention events | 9/25 (36.0%) |
| Control events | 2/25 (8.0%) |
EOF
```

## 1. 只读索引

```sh
python -B /skills/weekly-skill/scripts/index_manuscript.py --input "$D/input" --out "$D/work"
```

对照 `$D/work/manuscript.txt` 与 `stats_signals.json` 中的比例及跨节线索，核对第 7、11、12 行和方法节。

## 2. 复算与直接交付

先保留原稿的两种可能，固定对照组计数，按行输入事件与非事件人数。两次计算用于评估冲突的影响，不能确定哪组数字真实。

```sh
python -B /skills/weekly-skill/scripts/stat_check.py percent 8 25 36.0
python -B /skills/weekly-skill/scripts/stat_check.py table 8 17 2 23
python -B /skills/weekly-skill/scripts/stat_check.py table 9 16 2 23

mkdir -p "$D/output"
cat > "$D/output/result.json" <<'EOF'
{
  "case_id": "demo-census",
  "status": "complete",
  "summary": "合成示例已按五项审查，四项有据保留。干预组主事件计数冲突，可能改变双侧检验的显著性判断。",
  "audit_items": [
    {
      "id": "R1", "facet": "分组", "finding_type": "verified_sound", "severity": "none",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods", "line": 2},
      "verbatim_quote": "Fifty independent participants were randomized 1:1 to intervention or control.",
      "rationale": "明确了随机分组、对照与分配比，核验范围限于上述描述。",
      "actionable_revision": "保留分组描述。"
    },
    {
      "id": "R2", "facet": "结局", "finding_type": "verified_sound", "severity": "none",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods", "line": 3},
      "verbatim_quote": "The primary event was at least one readmission by day 28, counted once per participant.",
      "rationale": "主终点为28日内是否再入院，时点、二分类与每人只计一次均明确。",
      "actionable_revision": "保留定义。"
    },
    {
      "id": "R3", "facet": "检验", "finding_type": "verified_sound", "severity": "none",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods", "line": 4},
      "verbatim_quote": "We prespecified a two-sided Fisher exact test at alpha = 0.05.",
      "rationale": "结合R1和R2，两独立组的个体二分类计数可用预设双侧 Fisher 精确检验。",
      "actionable_revision": "保留检验方法。"
    },
    {
      "id": "R4", "facet": "样本来源", "finding_type": "verified_sound", "severity": "none",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods", "line": 5},
      "verbatim_quote": "This feasibility cohort included all 50 available participants, 25 per arm, with complete follow-up.",
      "rationale": "可行性研究已说明可得全样本来源，25+25=50且随访完整。未据此推断确证性效能充足。",
      "actionable_revision": "保留样本来源说明。"
    },
    {
      "id": "R5", "facet": "主结果", "finding_type": "factual_or_numerical_error", "severity": "major",
      "location": {"source": "paper.txt", "page": 1, "section": "Results", "line": 7},
      "verbatim_quote": "Intervention events: 8/25 (36.0%).",
      "rationale": "见证据E1和E2，同一终点与分母下100×8/25=32.0%，100×9/25=36.0%。固定对照组2/25，按R3复算双侧 Fisher，(8,17;2,23) 的 p≈0.07375，(9,16;2,23) 的 p≈0.03743。两种情形跨过0.05，影响主结果解释，尚不能确定正确计数。",
      "actionable_revision": "按28日内至少一次再入院从原始清单按人去重，核两组事件数和分母，统一正文与表1的 n/N (%)，用核实后的2×2表重算双侧 Fisher p，按可行性研究范围修订解释。"
    }
  ],
  "evidence": [
    {"id": "E1", "source": "paper.txt", "page": 1, "table": "Table 1", "line": 11, "quote": "| Intervention events | 9/25 (36.0%) |"},
    {"id": "E2", "source": "paper.txt", "page": 1, "table": "Table 1", "line": 12, "quote": "| Control events | 2/25 (8.0%) |"}
  ],
  "uncertainties": ["底表未提供，仅确认报告不一致，无法确定真实分子。"],
  "changes": ["已复算两种情形，未修改原稿。"]
}
EOF

cat > "$D/output/review_report.md" <<'EOF'
# demo-census 合成审查报告

完成五项核查。paper.txt 第1页方法节第2至5行支持保留 R1–R4 所列的分组、结局、检验和全样本来源描述。

R5 为主要数值矛盾。结果第7行「Intervention events: 8/25 (36.0%).」与表1第11行「| Intervention events | 9/25 (36.0%) |」分子不同。8/25 是32%，9/25 是36%。固定表1第12行对照组2/25，双侧 Fisher 的 p 分别约0.07375和0.03743，可能改变主结果解释。

请按人去重核实28日内再入院记录，统一正文与表1的计数和比例，重算并报告双侧 Fisher p。原始清单缺失，暂不能选择真值。
EOF
```

## 3. 体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out "$D/output" --case "$D/input/case.json" --work "$D/work"
```

查看 `$D/work/delivery_check.json`，体检器不会改写示例交付物。此处 complete 指已完成指定范围的审查，真实事件数仍待作者核实。
