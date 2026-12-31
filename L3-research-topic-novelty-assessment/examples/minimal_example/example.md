# 最小调用示例 · 全部为合成材料和示意输出

在独立空环境中将本包安装到 `/skills/weekly-skill`。按下列文件名保存原文，行号从 1 起。请 Agent 使用本 Skill 按本案契约评估下列提案。

`/input/case.json`

```json
{
  "case_id": "demo-rain",
  "output_contract": {
    "required_fields": ["question", "screening", "matrix", "claims", "conflicts", "feasibility", "status", "evidence", "uncertainties", "changes"],
    "field_types": {"matrix": "array", "claims": "array", "feasibility": "object", "evidence": "array"}
  }
}
```

`/input/task.md`

```text
审查城区小时雨量预测的“新方法”季节校准。限定甲站原测试月，目标为相对原模型的 MAE 至少降低 0.2 mm。
仅用已授权存档，一人两天，设备限 6 小时，内部计费每小时 10 元，总预算 60 元。
拟查题名或摘要 (rainfall OR precipitation) AND seasonal AND calibration。只评本批，勿声称已外检。
```

`/input/A.md`

```text
甲站城区小时雨量，原模型按月留出，测试月 MAE 为 1.4 mm。
未做季节校准。
```

`/input/B.md`

```text
乙站山区小时雨量，同一原模型加季节校准，随机切分后 MAE 反升 0.1 mm。
```

先读实际文件并执行

```sh
python -B /skills/weekly-skill/scripts/index_topic_sources.py --input /input --out /app/work
```

阅读 `/app/work/topic_corpus.json` 后，由 Agent 直接写两份输出。以下只示意这个小契约，正式输入须重新读字段、材料与约束。

`/app/output/result.json` 示意

```json
{
  "case_id": "demo-rain",
  "status": "partial",
  "question": "Q1 在甲站同一留出月、同一输入和训练窗，仅用训练集拟合季节校准。配对比较逐小时绝对误差均值。原模型 MAE 减校准 MAE 是否至少为 0.2 mm？若完整测试月差值小于 0.2 则当月目标失败，缺测则未决。见 E1、E2。",
  "screening": "仅通读当前 A、B，查季节校准及反升。纳入报告小时雨量 MAE 和拆分的对照，排除其他时间尺度。两条独立来源均纳入，无重复。task 为约束。按 E5 计划后续检索，库和时间窗待定，未执行。",
  "matrix": [
    {"id":"A","task":"小时雨量","method":"原模型","data":"甲站城区按月留出","metric":"MAE，mm","result":"1.4，未校准","comparison":"E2、E3，同站同月最接近的效果基线，训练细节待核"},
    {"id":"B","task":"小时雨量","method":"同模型加季节校准","data":"乙站山区随机切分","metric":"MAE 变化，mm","result":"反升 0.1","comparison":"E4，覆盖方法，站点、切分及绝对量与差值不同，不可横排"}
  ],
  "claims": [
    "方法已被 B 完全覆盖，撤回新方法表述（E4）。",
    "迁移由 A、B 部分覆盖。仅主张在甲站按月留出时检验校准，若发现同站同协议既有验证则撤回增量（E2–E4）。",
    "沿用存档，不主张数据创新。结论修正无法判定，需扩检同口径工作。"
  ],
  "conflicts": ["B 与预期方向相反。切分和站点不同，保留失效风险，不能据此断言甲站也失效（E4）。"],
  "feasibility": {
    "decision": "有条件试点，先核存档及模型可复现性。",
    "facts": "E6 限制一人两天，设备 6 小时，按预算折合 60/10=6 小时，无费用余量。",
    "assumptions": ["存档可复原同一划分，人员会校准，无其他费用，试跑和两臂合计不超 6 小时。"],
    "stop": "首日核对划分并计时。预计超限或无法复原则停止比较，只审计基线。次日满足条件才做配对评估。"
  },
  "evidence": [
    {"id":"E1","source":"task.md","locator":"L1","quote":"限定甲站原测试月，目标为相对原模型的 MAE 至少降低 0.2 mm。"},
    {"id":"E2","source":"A.md","locator":"L1","quote":"甲站城区小时雨量，原模型按月留出，测试月 MAE 为 1.4 mm。"},
    {"id":"E3","source":"A.md","locator":"L2","quote":"未做季节校准。"},
    {"id":"E4","source":"B.md","locator":"L1","quote":"乙站山区小时雨量，同一原模型加季节校准，随机切分后 MAE 反升 0.1 mm。"},
    {"id":"E5","source":"task.md","locator":"L3","quote":"拟查题名或摘要 (rainfall OR precipitation) AND seasonal AND calibration。"},
    {"id":"E6","source":"task.md","locator":"L2","quote":"仅用已授权存档，一人两天，设备限 6 小时，内部计费每小时 10 元，总预算 60 元。"}
  ],
  "uncertainties": ["材料未给训练细节和运行时长。单月不能推至全年。未执行试验。"],
  "changes": ["依据 B 将新方法收窄为甲站固定月份的迁移验证。"]
}
```

`/app/output/topic_novelty_assessment.md` 示意

> **有条件试点。** Q1 固定甲站训练窗与测试月，校准只用训练集，配对 MAE 降幅低于 0.2 mm 即未达标，缺测则未决（E1，task.md L1）。仅查两条小时雨量记录，均有划分和 MAE，均纳入。E5（task.md L3）是拟检索式。
>
> A（E2–3，A.md L1–2）为同站月留出基线，原模型 MAE 1.4 mm。B（E4，B.md L1）已用该方法，山区随机切分反升 0.1 mm。站点与协议限制外推。撤回方法创新，仅保留甲站迁移验证，不主张数据或结论创新。
>
> 依据 E6（task.md L2），一人两天，60 元按 10 元每小时最多覆盖 6 设备时。人员技能、零额外费用和可复现性待验。首日计时或核档失败则只审计基线，通过才于次日比较。尚无试验结果。

最后执行

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

预期本例 errors 为空且可比对 6 条短引文。核查脚本不会自动判定研究价值或生成上述评审。
