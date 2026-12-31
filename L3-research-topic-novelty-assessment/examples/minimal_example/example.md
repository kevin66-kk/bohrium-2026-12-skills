# 最小调用示例 · 全部为合成材料和示意输出

在独立空环境中将本包安装到 `/skills/weekly-skill`。按下列文件名保存原文，行号从 1 起。请 Agent 按本案契约评估提案并决定是否投入两天试点。示例仅为演示，每份研究材料只有一行摘录。

`/input/case.json`

```json
{
  "case_id": "demo-rain",
  "records": [
    {"record_id":"R1","source_id":"S1","path":"A.md"},
    {"record_id":"R2","source_id":"S2","path":"B.md"}
  ],
  "output_contract": {
    "required_fields": ["question", "screening", "matrix", "claims", "conflicts", "feasibility", "status", "evidence", "uncertainties", "changes"],
    "field_types": {"matrix": "array", "claims": "array", "feasibility": "object", "evidence": "array"}
  }
}
```

`/input/task.md`

```text
甲站城区小时雨量，固定原训练窗、输入与原留出月，720 小时等权，目标为相对原模型的 MAE 至少降低 0.2 mm。
拟首创按季回加训练集平均残差，迁至甲站，留存两臂逐时配对绝对误差，并修正乙站的恶化结论。
仅用已授权存档，一人两天，设备限 6 小时，内部计费每小时 10 元，总预算 60 元。
拟查题名或摘要 (rainfall OR precipitation) AND seasonal AND calibration。只评本批，勿声称已外检。
```

`/input/A.md`

```text
甲站城区小时雨量，原模型按月留出，未校准，测试月 MAE 为 1.4 mm，未留存逐时误差。
```

`/input/B.md`

```text
乙站山区小时雨量，同一原模型按季回加训练集平均残差，随机切分后 MAE 反升 0.1 mm，未留存逐时误差。
```

先读实际文件并执行

```sh
python -B /skills/weekly-skill/scripts/index_topic_sources.py --input /input --out /app/work --compare-table
python -B /skills/weekly-skill/scripts/index_topic_sources.py --input /input --out /app/work --search "反升"
```

对照 `/app/work/topic_corpus.json`、`/app/work/compare_table.json` 与原件，由 Agent 直接写两份输出。下例的完成状态仅指限定材料的评审。四条主张分别演示四档，实际按证据判定。

`/app/output/result.json` 示意

```json
{
  "case_id": "demo-rain",
  "status": "complete",
  "question": "Q1 甲站固定原留出月、训练窗和输入，仅改变是否按季回加训练集平均残差（实测减预测）。原模型与校准模型的逐时绝对误差之差等权平均，能否达到 0.2 mm？720 对完整且无泄漏时，原减校准≥0.2 支持当月目标，<0.2 即推翻，缺测或泄漏则未决（E1–2）。",
  "screening": "仅通读本批，字面查反升。纳入有划分和 MAE 的小时雨量记录，排除其他时间尺度。R1→S1、R2→S2 均符合（E5–6），两条记录、两来源，无重复，未核样本独立性。task 为提案与约束。拟按 E4 查题名或摘要，库与时窗待定，未执行外检。",
  "matrix": [
    {"source_id":"S1","source":"A.md","task":"小时雨量","method":"原模型未校准","data":"甲站城区按月留出","metric":"MAE，mm","result":"1.4","comparison":"E5，同站同划分，最相近基线。训练细节待核，须同窗重跑原模型"},
    {"source_id":"S2","source":"B.md","task":"小时雨量","method":"同模型按季回加训练集平均残差","data":"乙站山区随机切分","metric":"MAE 变化，mm","result":"反升 0.1","comparison":"E6，方法最接近。站点、切分及绝对量与差值不同，与 S1 不可直接比较"}
  ],
  "claims": [
    "方法创新｜完全覆盖。S1 未校准，但 S2 已用 E2 的操作（E5–6），撤回方法首创。若核实残差定义不同则重审。",
    "场景迁移｜部分覆盖。S1 有目标场景，S2 有方法和恶化风险，无法分离站点与划分影响（E1–2、E5–6）。仅提甲站月留出验证，发现同站同协议校准前作则撤回。",
    "数据或体系创新｜在给定语料范围内有明确增量。S2 可报告均值变化，但两作均明确未留存逐时误差（E5–6）。拟留存 720 对派生误差供逐时审计（E1–2），不主张新采样。发现已有等价表则改判。",
    "结论修正｜无法判定（需扩大检索）。S2 报告恶化，S1 缺校准臂（E5–6），即使甲站达标也不能推翻乙站结果。拟补查乙站 AND 随机切分 AND 校准，取得同协议复测再议。"
  ],
  "conflicts": ["S2 的相反证据 E6 提示失效风险。站点或划分均可能改变方向，先做甲站同窗配对。要区分两种解释还需两站各做两种划分，超出本案范围。"],
  "feasibility": {
    "decision": "有条件试点，先核权限和基线。",
    "facts": "材料已证实的上限为一人两天，设备时数最多 min(6,60/10)=6 小时（E3）。",
    "assumptions": ["待验证假设包括授权允许留存派生表、720 小时实测完整、能复原训练窗、人员胜任且无额外费用。"],
    "fallback": "建议首日核档，授权或完整性不满足则暂停。限 0.5 小时试跑，留 0.5 小时缓冲，两臂预计合计超过 5 小时则退回基线审计。通过才于次日配对，若另收费 10 元，两臂限额降为 4 小时。"
  },
  "evidence": [
    {"id":"E1","source":"task.md","locator":"L1","quote":"甲站城区小时雨量，固定原训练窗、输入与原留出月，720 小时等权，目标为相对原模型的 MAE 至少降低 0.2 mm。"},
    {"id":"E2","source":"task.md","locator":"L2","quote":"拟首创按季回加训练集平均残差，迁至甲站，留存两臂逐时配对绝对误差，并修正乙站的恶化结论。"},
    {"id":"E3","source":"task.md","locator":"L3","quote":"仅用已授权存档，一人两天，设备限 6 小时，内部计费每小时 10 元，总预算 60 元。"},
    {"id":"E4","source":"task.md","locator":"L4","quote":"拟查题名或摘要 (rainfall OR precipitation) AND seasonal AND calibration。"},
    {"id":"E5","source":"A.md","locator":"L1","quote":"甲站城区小时雨量，原模型按月留出，未校准，测试月 MAE 为 1.4 mm，未留存逐时误差。"},
    {"id":"E6","source":"B.md","locator":"L1","quote":"乙站山区小时雨量，同一原模型按季回加训练集平均残差，随机切分后 MAE 反升 0.1 mm，未留存逐时误差。"}
  ],
  "uncertainties": ["仅见摘录，缺训练细节、方差和耗时。单月不能推至全年。未执行试验。"],
  "changes": ["据 S2 撤回方法创新，改为迁移验证与派生误差表审计。"]
}
```

`/app/output/topic_novelty_assessment.md` 示意

> **有条件试点。** 仅保留甲站迁移验证与配对误差审计，权限或数据不足就暂停。Q1 固定甲站原训练窗、输入与留出月，按季回加训练集平均残差。720 对完整无泄漏时，MAE 降幅低于 0.2 mm 即推翻当月目标，缺测则未决（E1–2，task.md L1–2）。仅查两条小时雨量摘录，均有划分和 MAE，均纳入。E4（task.md L4）为拟检索式。
>
> S1（E5，A.md L1）为同站按月留出基线，原模型 MAE 1.4 mm。S2（E6，B.md L1）已用该方法，山区随机切分反升 0.1 mm。站点、划分与结果口径不同，不能横排。方法完全覆盖，迁移部分覆盖。两作均未留存逐时误差，拟留存的配对误差表在给定语料范围内有明确增量。能否修正乙站结论无法判定（需扩大检索）。
>
> E3（task.md L3）限一人两天、6 设备时、60 元，费率每小时 10 元。人员技能、零额外费用和可复现性待验。首日核档后建议试跑 0.5 小时并预留 0.5 小时，两臂预计超 5 小时则只审计基线，额外收费 10 元时降至 4 小时。通过才于次日配对。尚无试验结果。

最后执行

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

预期本例 errors 为空且可比对 6 条短引文。核查脚本不会自动判定研究价值或生成上述评审。
