# 最小复跑示例

以下是脱敏合成的完整微稿、任务与示意输出，所有数字均为虚构。只演示接口和判断边界。另开空目录作为工作区，从 Skill 根目录执行下列命令。可直接复制所有 sh 代码块顺序运行，正式审查须换成实际输入并独立判断。

## 合成输入与索引

```sh
D=/app/work/p2-demo
mkdir -p "$D/input" "$D/output"
cat > "$D/input/case.json" <<'EOF'
{"case_id":"demo-census","review_facets":["研究目的","温度阈值","计数单位","普查范围","表文核对"],"output_contract":{"fields":["case_id","summary","audit_items","evidence","status","uncertainties"]}}
EOF
cat > "$D/input/task.md" <<'EOF'
仅审查所列五项。summary 写限定结论，audit_items 逐项给出证据、分级、依据和修改要求。
EOF
cat > "$D/input/note.md" <<'EOF'
# 六月库房温度记录器复核
## 目的
仅描述六月末本库在用记录器中超差设备所占比例，不比较品牌或推断其他库房。
## 方法
按六月末台账普查全部20台，每台仅测一次，无剔除和缺测。
在同一恒温槽稳定后，示值与标准温度之差的绝对值大于0.5 °C记为超差。
以设备为单位，用超差台数除以实测台数，报告计数和百分比。
## 结果
共20台，超差8台，未超差12台。
表1　超差设备占比 8/20 (30%)
## 结论
本库部分设备需重新校准，结果仅适用于本次台账。
EOF
python -B scripts/index_manuscript.py --input "$D/input" --out "$D/work"
python -B scripts/verify_review.py --case "$D/input/case.json" --out "$D/output" --init
```

## 合成示意输出 · 审查单与复跑命令

从 `manuscript.txt` 定位行号，回读表头和正文。下列审查单是本微稿的合成判断。`support` 将正文与表格分开定位，`$findings` 由合并命令展开为记录数组。

```sh
cat > "$D/output/review.json" <<'EOF'
{
  "case_id":"demo-census","status":"complete","unchecked":{},
  "uncertainties":["内部矛盾可以确认，未经台账核查不能指定哪一项是真值。"],
  "changes":["对读方法与表1，复算比例并限定判断范围。"],
  "result_fields":{"summary":"本库普查设计与描述目标一致。表1有一处比例矛盾，须回查台账。","audit_items":"$findings"},
  "numeric_review":{"N1":"见 R5。分母为实测设备，原文未用权重。"},
  "findings":[
    {"facet":"design","check":"研究目的","finding_type":"verified_sound","severity":"none","verification_status":"pass",
     "location":{"source":"note.md","page":1,"line":3},"verbatim_quote":"仅描述六月末本库在用记录器中超差设备所占比例，不比较品牌或推断其他库房。",
     "evidence_and_rationale":"目标限定于本库时点比例，无组间对比，不要求随机分组。","actionable_revision":"保留该推断范围，无需修改。"},
    {"facet":"variables","check":"温度阈值","finding_type":"verified_sound","severity":"none","verification_status":"pass",
     "location":{"source":"note.md","page":1,"line":6},"verbatim_quote":"示值与标准温度之差的绝对值大于0.5 °C记为超差。",
     "evidence_and_rationale":"差值定义、单位和边界明确，恰为0.5 °C不计入。","actionable_revision":"保留定义，无需修改。"},
    {"facet":"statistics","check":"计数单位","finding_type":"verified_sound","severity":"none","verification_status":"pass",
     "location":{"source":"note.md","page":1,"line":7},"verbatim_quote":"以设备为单位，用超差台数除以实测台数，报告计数和百分比。",
     "evidence_and_rationale":"二分类设备状态用设备比例描述，符合普查目标，不要求假设检验。","actionable_revision":"保留统计口径。"},
    {"facet":"sample_size","check":"普查范围","finding_type":"verified_sound","severity":"none","verification_status":"pass",
     "location":{"source":"note.md","page":1,"line":5},"verbatim_quote":"按六月末台账普查全部20台，每台仅测一次，无剔除和缺测。",
     "evidence_and_rationale":"总体由台账界定，全部纳入，不涉及检验效能设计。","actionable_revision":"保留普查和缺测说明。"},
    {"facet":"reporting","check":"表文核对","finding_type":"factual_or_numerical_error","severity":"major","verification_status":"confirmed",
     "location":{"source":"note.md","page":1,"line":10,"table":"表1"},"verbatim_quote":"表1　超差设备占比 8/20 (30%)",
     "support":[{"location":{"source":"note.md","page":1,"line":9},"verbatim_quote":"共20台，超差8台，未超差12台。"}],
     "evidence_and_rationale":"8+12=20。按文中计数，8/20=40%，与表1相差10个百分点，无法用舍入解释，影响唯一目标比例。",
     "actionable_revision":"按原台账逐台核对状态，统一正文、表1的计数和比例。若8台和20台均正确，表1改为40%，复算至一致。"}
  ]
}
EOF
python -B scripts/verify_review.py --index "$D/work/manuscript_index.json" --review "$D/output/review.json" --out "$D/output" --case "$D/input/case.json" --merge
python -B scripts/verify_review.py --index "$D/work/manuscript_index.json" --review "$D/output/review.json" --out "$D/output" --case "$D/input/case.json"
```

## 合成示意输出 · 审计摘要

两次校验均应返回 0。`review_audit.json` 中的关键字段摘录如下。`ok` 表示交付核验通过，稿件仍有一项已确认的报告矛盾。

```json
{"ok":true,"errors":[],"unannotated_checks":[]}
```

打开 `output/review_report.md` 可按 R1 至 R5 答复。`output/result.json` 含五条 audit_items 与六处 evidence，R5 的两处证据指向同页不同原句。将 R5 的物理页改为 2 后重跑合并应非零退出。恢复第 1 页并重跑两条命令可复原。
