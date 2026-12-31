# 最小调用示例 · 合成教学试验

输入和输出均为合成示例。在挂载 Skill 的同一 shell 顺序执行，正式审查遵从实际契约。

## 1. 准备输入并只读索引

```sh
D=$(mktemp -d)
mkdir -p "$D/input" "$D/work"
cat > "$D/input/task.md" <<'EOF'
核查分配与主变量、次要分析单位、样本量依据披露及主结论。仅据全文，给出逐项证据、分级、影响及可验收的修订或保留理由。
EOF
cat > "$D/input/case.json" <<'EOF'
{
  "case_id": "demo-wald",
  "output_contract": {
    "type": "object",
    "required": ["case_id","status","audit_items","uncertainties","changes"],
    "properties": {
      "status": {"type":"string","enum":["complete","partial","failed"]},
      "audit_items": {"type":"array","minItems":1},
      "uncertainties": {"type":"array"},
      "changes": {"type":"array"}
    }
  }
}
EOF
cat > "$D/input/paper.txt" <<'EOF'
方法
学生随机分配至新旧自学课程，中央系统隐藏分配，评分员设盲。
预设唯一主终点为第30天得分（满分100，越高越好），比较新减旧的均值差。
主分析用双侧 Wald z 检验及其反演区间，H₀为差值零，α=0.05。
每组入组50人，全部完成并纳入分析。
次要终点为每人两次测验的平均用时。按200个独立观测作组间 t 检验。
结果
主分析未舍入的均值差、标准误和 z 均为1。
均值差=1.00，95% CI [-0.96, 2.96]，p=0.010。
两组内同一学生两次用时的相关系数均为0.80。
结论
仅凭主检验显著，认定新课程提高得分。
EOF
python -B /skills/weekly-skill/scripts/index_manuscript.py --input "$D/input" --out "$D/work"
```

通读 `$D/work/manuscript.txt`。对照 `stats_signals.json` 的 `p_ci_conflict`，回查方法第4行和结果第8至9行。

## 2. 复算并直写示意输出

用未舍入 z 复算，取 `z_p`。区间端点已舍入，反推的 `p` 仅作交叉核对。

```sh
python -B /skills/weekly-skill/scripts/stat_check.py ci 1.00 -0.96 2.96 --p 0.010 --z 1.00
mkdir -p "$D/output"
cat > "$D/output/result.json" <<'EOF'
{
  "case_id": "demo-wald",
  "status": "complete",
  "audit_items": [
    {
      "id": "R1", "facet": "结果报告", "finding_type": "factual_or_numerical_error", "severity": "critical",
      "location": {"source":"paper.txt","page":1,"section":"结果","line":9},
      "verbatim_quote": "均值差=1.00，95% CI [-0.96, 2.96]，p=0.010。",
      "evidence": [
        {"source":"paper.txt","page":1,"section":"方法","line":4,"quote":"主分析用双侧 Wald z 检验及其反演区间，H₀为差值零，α=0.05。"},
        {"source":"paper.txt","page":1,"section":"结果","line":8,"quote":"主分析未舍入的均值差、标准误和 z 均为1。"},
        {"source":"paper.txt","page":1,"section":"结论","line":12,"quote":"仅凭主检验显著，认定新课程提高得分。"}
      ],
      "rationale": "z=(1−0)/1=1，双侧 p=2[1−Φ(1)]≈0.3173>0.05，95% CI≈1±1.96×1=[−0.96,2.96] 含零。所报 p 有误，优效断言失去唯一依据。",
      "actionable_revision": "回查模型输出。按所列原值更正 p 为0.3173，改述为未证实优效，核对 z、CI 和 p 判断一致。"
    },
    {
      "id": "R2", "facet": "统计方法", "finding_type": "methodological_flaw", "severity": "major",
      "location": {"source":"paper.txt","page":1,"section":"方法","line":6},
      "verbatim_quote": "次要终点为每人两次测验的平均用时。按200个独立观测作组间 t 检验。",
      "evidence": [{"source":"paper.txt","page":1,"section":"结果","line":10,"quote":"两组内同一学生两次用时的相关系数均为0.80。"}],
      "rationale": "独立单位为2×50=100人。两次用时正相关，将100×2=200次视作独立可能低估标准误。次要推断须重做，不影响主得分。",
      "actionable_revision": "按学生算(用时1+用时2)/2，再作组间 Welch t 检验。核每组50个均值，重报均差、95% CI、t、df 和双侧 p。"
    },
    {
      "id": "R3", "facet": "样本量与检验效能", "finding_type": "reporting_gap", "severity": "minor",
      "location": {"source":"paper.txt","page":1,"section":"方法","line":5},
      "verbatim_quote": "每组入组50人，全部完成并纳入分析。",
      "rationale": "50+50=100人均纳入。通读全文并查样本量、把握度及人数，未见计划依据。仅限制设计复核，不改变主检验复算，不能推断未估算或效能不足。",
      "actionable_revision": "方法补目标均差和方差来源、双侧α、把握度、失访预留及算法，供复算计划人数。若按可用人数入组，披露实际约束。"
    },
    {
      "id": "R4", "facet": "研究设计与变量定义", "finding_type": "verified_sound", "severity": "none",
      "location": {"source":"paper.txt","page":1,"section":"方法","line":2},
      "verbatim_quote": "学生随机分配至新旧自学课程，中央系统隐藏分配，评分员设盲。",
      "evidence": [{"source":"paper.txt","page":1,"section":"方法","line":3,"quote":"预设唯一主终点为第30天得分（满分100，越高越好），比较新减旧的均值差。"}],
      "rationale": "随机对照、分配隐藏和评分盲法降低选择与测量偏倚风险。时点、量尺及方向明确，正差表示新课程均分更高，显著性见R1。",
      "actionable_revision": "保留第2至3行，沿用第30天新减旧的定义。"
    }
  ],
  "uncertainties": ["未取得学生级数据，无法量化次要分析修正幅度。"],
  "changes": ["已按报告原值复算主检验，未修改原稿。"]
}
EOF
cat > "$D/output/review_report.md" <<'EOF'
# demo-wald 合成审查报告

已审完指定范围。以下均见 paper.txt 第1页。critical=1 major=1 minor=1 none=1

- R1 结果报告，critical。方法4、结果8–9及结论12行。「均值差、标准误和 z 均为1」得双侧 p=2[1−Φ(1)]≈0.3173，与「95% CI [-0.96, 2.96]，p=0.010」中的 p 冲突。核原输出，更正 p，撤回优效断言。
- R2 统计方法，major。方法6及结果10行。「按200个独立观测」忽略学生内「相关系数均为0.80」，标准误可能偏小。每组50人按个人均值重跑 Welch t，补均差、95% CI、t、df 和双侧 p。无个人数据，影响幅度待核。
- R3 样本量与检验效能，minor。方法5行「每组入组50人」，全文未报计划依据，仅影响设计复核。补可复算人数的参数和算法，或披露实际约束。
- R4 研究设计与变量定义，none。方法2–3行「隐藏分配」「评分员设盲」降低偏倚风险。保留随机分组及预设的「第30天得分」，沿用新减旧方向。
EOF
```

## 3. 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out "$D/output" --case "$D/input/case.json" --work "$D/work"
```

查看 `$D/work/delivery_check.json`。体检通过只表示机器核验范围内无硬错误，逐项判断仍需依原稿复核。
