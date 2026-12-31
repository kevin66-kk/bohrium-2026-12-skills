# 最小调用示例（脱敏合成微稿与示意输出）

> 以下材料、输入契约与审查输出均为脱敏合成示例，仅用于说明三步接口和完整调用方式，不冒充正式测试案例结果。

## 1. 准备合成输入

```sh
D=/tmp/p2-demo
mkdir -p "$D/input" "$D/work" "$D/output"

cat > "$D/input/case.json" <<'EOF'
{
  "case_id": "demo-census",
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "summary", "audit_items", "evidence", "uncertainties"],
    "properties": {
      "case_id": {"type": "string"},
      "status": {"type": "string", "enum": ["complete", "partial", "failed"]},
      "summary": {"type": "string"},
      "audit_items": {"type": "array"},
      "evidence": {"type": "array"},
      "uncertainties": {"type": "array"}
    }
  }
}
EOF

cat > "$D/input/paper.txt" <<'EOF'
Methods
Participants (n = 50) were randomly assigned 1:1 to intervention (n = 25) or active control (n = 25) with blinded outcome assessment.
The primary binary endpoint was clinical recovery at day 28 measured once per participant.
Logistic regression adjusted for baseline severity was prespecified before unblinding.
Sample size (25 per arm) targeted 80% power at two-sided alpha = 0.05 for a 35% absolute difference.

Results
Table 1. Primary and Safety Outcomes
Adverse events occurred in 8/25 (36.0%) intervention participants versus 5/25 (20.0%) controls (p = 0.21).
EOF
```

## 2. 第 1 步：只读全文与数值线索索引

```sh
python -B /skills/weekly-skill/scripts/index_manuscript.py --input "$D/input" --out "$D/work"
```

## 3. 第 2 步：独立复算并直接写出交付物（合成示意输出）

```sh
cat > "$D/output/result.json" <<'EOF'
{
  "case_id": "demo-census",
  "status": "complete",
  "summary": "合成示意输出：四项方法与设计要素核验合规，Table 1 干预组不良事件比例 36.0% 与同句计数 8/25（32.0%）存在同口径冲突。",
  "audit_items": [
    {
      "id": "R1",
      "facet": "design",
      "finding_type": "verified_sound",
      "severity": "none",
      "verification_status": "pass",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods"},
      "verbatim_quote": "Participants (n = 50) were randomly assigned 1:1 to intervention (n = 25) or active control (n = 25) with blinded outcome assessment.",
      "evidence_and_rationale": "清晰交代 1:1 随机分组、活性对照与结局盲法评定，本项合规。",
      "actionable_revision": "保留现有描述，无需修改。"
    },
    {
      "id": "R2",
      "facet": "variables",
      "finding_type": "verified_sound",
      "severity": "none",
      "verification_status": "pass",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods"},
      "verbatim_quote": "The primary binary endpoint was clinical recovery at day 28 measured once per participant.",
      "evidence_and_rationale": "主终点类型、评估时点与个体级独立观测单位清晰。",
      "actionable_revision": "保留现有描述，无需修改。"
    },
    {
      "id": "R3",
      "facet": "statistics",
      "finding_type": "verified_sound",
      "severity": "none",
      "verification_status": "pass",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods"},
      "verbatim_quote": "Logistic regression adjusted for baseline severity was prespecified before unblinding.",
      "evidence_and_rationale": "二分类结局采用揭盲前预设的基线校正逻辑回归，方法与数据结构匹配。",
      "actionable_revision": "保留现有描述，无需修改。"
    },
    {
      "id": "R4",
      "facet": "sample_size",
      "finding_type": "verified_sound",
      "severity": "none",
      "verification_status": "pass",
      "location": {"source": "paper.txt", "page": 1, "section": "Methods"},
      "verbatim_quote": "Sample size (25 per arm) targeted 80% power at two-sided alpha = 0.05 for a 35% absolute difference.",
      "evidence_and_rationale": "给出了每组人数、把握度、双侧显著性水平与目标效应量依据。",
      "actionable_revision": "保留现有描述，无需修改。"
    },
    {
      "id": "R5",
      "facet": "reporting",
      "finding_type": "factual_or_numerical_error",
      "severity": "major",
      "verification_status": "confirmed",
      "location": {"source": "paper.txt", "page": 1, "section": "Results", "table": "Table 1"},
      "verbatim_quote": "Adverse events occurred in 8/25 (36.0%) intervention participants versus 5/25 (20.0%) controls (p = 0.21).",
      "evidence_and_rationale": "独立复算 100 × 8 / 25 = 32.0%，与报告值 36.0%（对应 9/25）同口径冲突。",
      "actionable_revision": "回查不良事件原始底表核实分子为 8 还是 9，同步更正 Table 1、正文百分比与对应 p 值。"
    }
  ],
  "evidence": [
    {"id": "R1", "source": "paper.txt", "page": 1, "quote": "Participants (n = 50) were randomly assigned 1:1 to intervention (n = 25) or active control (n = 25) with blinded outcome assessment."},
    {"id": "R5", "source": "paper.txt", "page": 1, "quote": "Adverse events occurred in 8/25 (36.0%) intervention participants versus 5/25 (20.0%) controls (p = 0.21)."}
  ],
  "uncertainties": ["未提供原始个案底表，仅确认 8/25 与 36.0% 自相矛盾，真值须作者回查底表确认。"],
  "changes": ["首版直写契约交付物并完成独立算术复算"]
}
EOF

cat > "$D/output/review_report.md" <<'EOF'
# 合成微稿审查报告（示意输出）

- 案例：`demo-census`，状态：`complete`
- 合规通过项（R1–R4）：设计、变量、统计模型与样本量设定依据明确。
- 主要数值错误（R5）：Table 1 中 `8/25 (36.0%)` 经复算应为 `32.0%`，请回查原始底表更正。
EOF
```

## 4. 第 3 步：纯只读非破坏性体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out "$D/output" --case "$D/input/case.json" --work "$D/work"
```

体检器仅将详细诊断写入 `/app/work/delivery_check.json`，绝不改动 `/app/output/result.json`。
