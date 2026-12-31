# 合成示例 · 传感器漂移方向

以下稿件、数值和输出均为虚构示例。在独立的空白练习环境中按所示路径保存 UTF-8 文件，Skill 挂载于 `/skills/weekly-skill`。正式运行时只使用当次材料。

## 输入

`/input/case.json`

```json
{
  "case_id": "synthetic-drift",
  "output_contract": {
    "required": ["case_id", "status", "findings", "scope_note", "sources", "uncertainties", "changes"],
    "properties": {
      "case_id": {"type": "string"},
      "status": {"type": "string", "enum": ["complete", "partial", "needs_review"]},
      "findings": {"type": "array"},
      "scope_note": {"type": "object"},
      "sources": {"type": "array"},
      "uncertainties": {"type": "array"},
      "changes": {"type": "array"}
    }
  }
}
```

`/input/task.md`

```text
用中文核查 paper.txt 的变化方向与比较范围。给原句、定位、依据、严重度和处置。
scope_note 分别概述摘要与正文、引言承诺与交付、方法与结果、图表与文字、因果与外推、引用支持与学术规范。
方向真值无法判定时将整案标记为 needs_review。
```

`/input/paper.txt`

```text
Abstract
At week 6, mean drift in 80 sensors rose by 12% from day 1.
Introduction
We asked how mean drift changed between day 1 and week 6.
We hypothesized an increase.
Methods
We measured the same 80 sensors on day 1 and at week 6.
Results
At week 6, mean drift in these 80 sensors fell by 12% from day 1.
Table 1. Mean drift change from day 1 to week 6: -12% (n = 80).
Discussion
Our comparison concerns only these 80 sensors at the two visits.
```

## 建库并通读

```sh
python -B /skills/weekly-skill/scripts/parse_paper.py --input /input --out /app/work
```

核对 `/app/work/sentences.txt` 与 `/app/work/paper_map.json`。引言预期上升，摘要声称实测上升，两者承担的证据责任不同。核对结果和表 1 后，直接写以下两份文件。

## 示意输出

`/app/output/result.json`

```json
{
  "case_id": "synthetic-drift",
  "status": "needs_review",
  "findings": [
    {
      "type": "cross_section_mismatch",
      "claim": "摘要与结果报告相反的实测方向。",
      "evidence": [
        {"page": 1, "section": "Abstract", "quote": "At week 6, mean drift in 80 sensors rose by 12% from day 1."},
        {"page": 1, "section": "Results", "quote": "At week 6, mean drift in these 80 sensors fell by 12% from day 1."},
        {"page": 1, "section": "Table 1", "quote": "Mean drift change from day 1 to week 6: -12% (n = 80)."}
      ],
      "reasoning": "两处均是作者实测断言，组别和参照时点相同，不能用组别不同或基准倒置解释。表 1 与结果同向，二者可能沿用同一记录，无法独立裁定真值。",
      "severity": "high",
      "revision": "方向决定主结论。核对两次均值和计算记录。若确认下降，把摘要的 rose by 12% 改成 fell by 12%。若确认上升，同步更正结果句和表 1 的符号。"
    },
    {
      "type": "verified_consistent",
      "claim": "同批设备、两个时点的限定贯穿研究。",
      "evidence": [
        {"page": 1, "section": "Introduction", "quote": "We asked how mean drift changed between day 1 and week 6."},
        {"page": 1, "section": "Introduction", "quote": "We hypothesized an increase."},
        {"page": 1, "section": "Methods", "quote": "We measured the same 80 sensors on day 1 and at week 6."},
        {"page": 1, "section": "Discussion", "quote": "Our comparison concerns only these 80 sensors at the two visits."}
      ],
      "reasoning": "方法与结果均覆盖引言所问的时点，讨论保留样本边界。上升仅是引言假设，即使实测下降也能回答原问题。",
      "severity": "none",
      "revision": "保留讨论首句对设备和时点的限定。"
    }
  ],
  "scope_note": {
    "摘要与正文": "实测方向冲突。",
    "引言承诺与交付": "结果报告了两时点变化。",
    "方法与结果": "同一批 80 个传感器，测量时点相符。",
    "图表与文字": "表 1 与结果均报告下降 12%。",
    "因果与外推": "仅报告样本内变化，未推断成因或其他设备。",
    "引用支持与学术规范": "无外部引文，假设与观测归属清晰。"
  },
  "sources": ["paper.txt 第 1 页全文，含表 1"],
  "uncertainties": ["未附两次测量记录，方向冲突可确认，实际方向待核。"],
  "changes": ["已交叉核对摘要、结果和表 1，并单独评估范围。未修改稿件。"]
}
```

`/app/output/logic_review_report.md`

```markdown
# 传感器漂移审查 · 合成示意

核查 paper.txt 第 1 页全文及表 1。实测变化方向冲突，需调阅两次均值记录。

## 高优先级 · 方向

摘要写“rose by 12%”，结果写“fell by 12%”。同一批 80 个传感器，均以第 1 天为基准比较第 6 周。表 1 写“-12% (n = 80)”，与结果一致，但可能来自同一次计算。核对均值和符号。若确认下降，摘要将 rose 改为 fell。若确认上升，更正结果句和表 1。

## 通过 · 比较范围

引言问“between day 1 and week 6”，方法测量“the same 80 sensors”，结果覆盖两时点。引言“We hypothesized an increase.”是预期，未构成另一处冲突。保留讨论“only these 80 sensors at the two visits”的边界。未作因果外推，未引用外部研究。
```

## 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

预期退出码为 0，原文短引均可定位。查看 `/app/work/delivery_check.json`。体检通过与科学判断待核可以同时成立。可在练习副本中把一处引文的 12% 改为 37% 再验，应有引文告警，文件内容仍由审读者决定。
