# 离线最小示例

以下微稿、来源和契约均为虚构的接口示例。每个文件从代码块第一行开始保存，定位以此为准。平台个案使用自己的字段与枚举。

## 输入

`/input/task.md`

```text
逐句核对引文，检查样本量与利益冲突声明。列出原句、位置、支持度、依据、严重度和修订方案。说明出版状态的证据边界。
```

`/input/case.json`

```json
{
  "case_id": "demo-mirror",
  "manuscript": "paper.md",
  "output_contract": {
    "required": ["case_id", "status", "findings", "uncertainties", "changes"],
    "properties": {"findings": {"type": "array"}, "uncertainties": {"type": "array"}}
  }
}
```

`/input/paper.md`

```text
# Abstract
Enrolled mirrors: n=20.
At 20 C, drift fell by 3% [1].
# Results
Table 1. Enrolled mirrors: n=20.
# Discussion
Drift fell by 3% across temperatures [1].
At 20 C, drift increased [1].
Outdoor stability was replicated [2].
# Declarations
The authors declare no competing interests.
# References
[1] Li A. (2022). Mirror drift in one chamber. Bench Reports.
[2] Yu B. (2024). Outdoor stability of mirrors. Research Square.
```

`/input/li_excerpt.txt`

```text
Li A. (2022). Mirror drift in one chamber. Bench Reports.
Results
At 20 C, drift fell by 3%. No other temperature was tested.
```

## 三步调用

先读输入说明和契约。第一步在任意目录运行

```sh
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_citations.py --out /app/work --show li_excerpt.txt --lines 1-3
```

在 `citation_signals.json` 中查到第 1 条的候选摘录，第 2 条缺原件。回看首页和结果段，核对表题、样本口径与声明。第二步创建交付目录

```sh
mkdir -p /app/output
```

直接写 `/app/output/result.json`。下面是示意输出，字段仅适用于本例。

```json
{
  "case_id": "demo-mirror",
  "status": "partial",
  "findings": [
    {
      "id": "C1", "ref_id": "1", "severity": "none",
      "support_verdict": "fully_supported",
      "manuscript_location": "paper.md#p1:L3", "manuscript_quote": "At 20 C, drift fell by 3% [1].",
      "source_location": "li_excerpt.txt#p1:L3", "source_quote": "At 20 C, drift fell by 3%.",
      "rationale": "摘要与所附 Results 摘录的温度、指标、方向及幅度一致。",
      "actionable_revision": "保留原句与 20 C 限定。"
    },
    {
      "id": "C2", "ref_id": "1", "severity": "moderate",
      "support_verdict": "partially_supported",
      "manuscript_location": "paper.md#p1:L7", "manuscript_quote": "Drift fell by 3% across temperatures [1].",
      "source_location": "li_excerpt.txt#p1:L3", "source_quote": "At 20 C, drift fell by 3%. No other temperature was tested.",
      "rationale": "讨论所述降幅有依据，但 Results 明示仅测 20 C，外推范围过大。",
      "actionable_revision": "将 across temperatures 改为 at 20 C。"
    },
    {
      "id": "C3", "ref_id": "1", "severity": "major",
      "support_verdict": "unsupported_or_contradicted",
      "manuscript_location": "paper.md#p1:L8", "manuscript_quote": "At 20 C, drift increased [1].",
      "source_location": "li_excerpt.txt#p1:L3", "source_quote": "At 20 C, drift fell by 3%.",
      "rationale": "讨论与 Results 同一温度下的方向相反，直接改变该处解释。",
      "actionable_revision": "删除该反向陈述，与修订后的上一句合并为 At 20 C, drift fell by 3% [1]."
    },
    {
      "id": "C4", "ref_id": "2", "severity": "none",
      "support_verdict": "unverifiable_needs_review",
      "manuscript_location": "paper.md#p1:L9", "manuscript_quote": "Outdoor stability was replicated [2].",
      "rationale": "讨论仅可追至书目 L14。未附 Yu 的结果原文，平台名称不足以确认重复性与当前版本。",
      "actionable_revision": "按 Yu、2024 和题名查 Research Square 版本历史，取得户外复测结果页后核对指标和条件，再决定是否保留。"
    },
    {
      "id": "S1", "finding_type": "verified_sound", "severity": "none",
      "manuscript_location": "paper.md#p1:L2", "manuscript_quote": "Enrolled mirrors: n=20.",
      "source_location": "paper.md#p1:L5", "source_quote": "Table 1. Enrolled mirrors: n=20.",
      "rationale": "摘要和表 1 均指纳入的镜片数，20 − 20 = 0。",
      "actionable_revision": "保留两处 20 和纳入口径。"
    },
    {
      "id": "D1", "finding_type": "verified_sound", "severity": "none",
      "manuscript_location": "paper.md#p1:L11", "manuscript_quote": "The authors declare no competing interests.",
      "rationale": "Declarations 明确披露无竞争性利益，核验范围限于声明存在。",
      "actionable_revision": "保留完整披露。"
    }
  ],
  "uncertainties": ["第 2 条缺结果原文。两篇的当前出版与撤稿状态均待人工按题名和作者核 Crossref 记录、出版社公告与相应版本，保存查询日期和快照。"],
  "changes": ["逐句比对所附摘录，记录温度限定与方向修订建议，未改动主稿。"]
}
```

同步在 `/app/output/citation_audit_report.md` 中按上述 ID 列证据、依据与修订，概述三项保留、两项问题和一项引文待核，另记版本边界。第三步运行

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 `/app/work/delivery_check.json`，修复结构错误并逐项回查警告。通过体检仍保留本例 partial 状态。
