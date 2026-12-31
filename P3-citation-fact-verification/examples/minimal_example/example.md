# 最小调用示例（脱敏合成微稿与示意输出）

> 以下微论文、附带被引材料、契约及审查单均为脱敏合成示例，仅用于说明三步调用接口与结构，不冒充正式案例结果。

## 1. 合成输入（`/input/`）

- `/input/case.json`：声明 `case_id: "SYN-P3-001"` 及 `output_contract` 必填键 `case_id`、`status`、`findings`、`evidence`、`uncertainties`。
- `/input/manuscript.txt`：含一条与附带文献 `[1]` 完全一致的陈述、一条超出 `[1]` 样本范围的过度外推陈述、一处孤立引文 `[99]`，以及一段规范的伦理与利益冲突声明。
- `/input/ref1_excerpt.txt`：附带被引文献 `[1]` 摘录（仅在小鼠模型观察到响应，未进行人体临床试验）。

## 2. 完整三步调用

```sh
mkdir -p /app/work /app/output

# 第 1 步：只读全文索引与引文/数值交叉信号扫描（仅写 /app/work/）
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work

# 第 2 步：对照原文逐条核验，直接按 case.json 的 output_contract 写出 /app/output/result.json 与 /app/output/citation_audit_report.md

# 第 3 步：纯只读非破坏性体检（绝不改写 /app/output/result.json）
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 3. 合成示意输出（`/app/output/result.json`）

```json
{
  "case_id": "SYN-P3-001",
  "status": "partial",
  "findings": [
    {
      "id": "C1",
      "facet": "citation_support",
      "support_verdict": "unsupported_or_contradicted",
      "finding_type": "overclaiming",
      "severity": "major",
      "manuscript_location": "manuscript.txt p1 Discussion",
      "manuscript_quote": "Prior work [1] proved long-term clinical efficacy in elderly patients.",
      "ref_id": "1",
      "source_location": "ref1_excerpt.txt p1 Results",
      "source_quote": "All experiments were limited to acute 14-day mouse cohorts; no human trials were conducted.",
      "rationale": "引文 [1] 存在但仅报告 14 天小鼠实验，不支持文中关于老年患者长期临床疗效的论断。",
      "actionable_revision": "将该句限定为“前期 14 天小鼠研究[1]提示潜在活性”，并删除“证实老年患者长期临床疗效”表述。"
    },
    {
      "id": "C2",
      "facet": "source_reliability",
      "support_verdict": "unverifiable_needs_review",
      "finding_type": "source_reliability_or_version",
      "severity": "minor",
      "manuscript_location": "manuscript.txt p1 Introduction",
      "manuscript_quote": "Recent benchmark [99] confirmed this threshold.",
      "ref_id": "99",
      "rationale": "正文引用 [99] 在文末参考文献表中缺失（孤立引文），无法核验其来源与支持度。",
      "actionable_revision": "补全 [99] 完整文献条目并提供对应页段核验，或修正错误标号。"
    },
    {
      "id": "C3",
      "facet": "academic_compliance",
      "support_verdict": "fully_supported",
      "finding_type": "verified_sound",
      "severity": "none",
      "manuscript_location": "manuscript.txt p1 Declarations",
      "manuscript_quote": "Ethics approval IRB-2025-04 and conflict-of-interest disclosures are stated.",
      "rationale": "伦理审批编号与利益冲突声明均已明确披露，本项合规。",
      "actionable_revision": "保留现有声明。"
    }
  ],
  "evidence": [
    {"id": "C1", "source": "manuscript.txt", "quote": "Prior work [1] proved long-term clinical efficacy in elderly patients."},
    {"id": "C1_ref", "source": "ref1_excerpt.txt", "quote": "All experiments were limited to acute 14-day mouse cohorts; no human trials were conducted."}
  ],
  "uncertainties": ["离线运行环境无法联网核验外部 PubMed/Crossref/Retraction Watch 的最新撤稿或正式版更新状态，相关文献状态标记为待人工在线复核。"],
  "changes": ["完成首版引文支持与事实核验并直写契约交付物"]
}
```
