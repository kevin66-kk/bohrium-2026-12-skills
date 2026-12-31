# 最小演练 · 吸附实验记录

本例使用两句自编讲义，展示如何在同一次建库中区分可收录与待补证。以下为一次离线演练的实际输入与自动输出，JSON 仅压缩了排版。两句均为教学材料，不能引用为学术证据。

## 输入

复跑时按标题将三个文件放在 /input 下，执行 SKILL.md 三步。目录、键名和数量只适用于本例，换案以当次契约为准。

### case.json

```json
{"case_id":"DEMO","input_path":"input.json","output_contract":{"required":["case_id","directory","counts"],"properties":{"counts":{"required":["collected","pending"]}}}}
```

### input.json

```json
{"case_id":"DEMO","mode":"build","domain":"材料科学","subfield":"吸附实验记录","scope":["样品质量基准","平衡时间"],"target_term_count":2,"network_policy":"offline_materials_only","source_index":"materials/sources.json","output_directory":"outputs/DEMO","material_version":"demo-1","case_material_nature":"仅作流程演示的自编课堂讲义，不作学术文献"}
```

### materials/sources.json

```json
{"sources":[{"source_id":"S1","work_id":"W1","title":"模拟吸附实验讲义","language":"zh-en","url":null,"read_scope":"仅两段摘录","excerpts":[{"excerpt_id":"X1","quote":"本实验以脱气后、通入吸附气体前的样品质量为干基质量（dry mass）。","locator":"第1节第2句"},{"excerpt_id":"X2","quote":"表格另列平衡时间。","locator":"第2节第1句"}]}]}
```

## 七件交付物

目录为 /app/output/outputs/DEMO/。自动原始七件套同时保存在该目录 raw/ 下。复跑时使用本次运行的模型、工具及时间。

### terms.json

```json
{"library_version":"1.0.0","terms":[{"term_id":"T001","zh":"干基质量","en":"dry mass","subfield":"吸附实验记录","definition":"本实验中，样品完成脱气后、尚未通入吸附气体时的质量。","usage_boundary":"用于本讲义所述吸附实验的样品质量基准。脱气前的称量值和通入吸附气体后的质量均不在此定义内。","aliases":[],"evidence_ids":["E001"],"status":"collected","status_reason":"X1 同句给出中英文名称、称量对象及两个时间界限，可在本实验范围内收录。"}]}
```

### pending.json

```json
{"terms":[{"term_id":"T002","zh":"平衡时间","en":"","subfield":"吸附实验记录","definition":"","usage_boundary":"仅见表格列项的中文名称，尚不能判断计时起点、终点与达到平衡的判据。","aliases":[],"evidence_ids":["E002"],"status":"pending","status_reason":"X2 仅能证明中文用词。需补充原表双语表头、表注及实验方法，核对英文对应、计时区间及平衡判据。"}]}
```

### sources.json

```json
{"sources":[{"source_id":"S1","work_id":"W1","title":"模拟吸附实验讲义","language":"zh-en","url":null,"read_scope":"仅两段摘录","excerpts":[{"excerpt_id":"X1","quote":"本实验以脱气后、通入吸附气体前的样品质量为干基质量（dry mass）。","locator":"第1节第2句"},{"excerpt_id":"X2","quote":"表格另列平衡时间。","locator":"第2节第1句"}]}]}
```

### evidence.json

```json
{"evidence":[{"evidence_id":"E001","term_id":"T001","source_id":"S1","excerpt_id":"X1","quote":"本实验以脱气后、通入吸附气体前的样品质量为干基质量（dry mass）。","locator":"第1节第2句","support_type":"bilingual_mapping","concept_note":"括注直接对应干基质量与 dry mass。同句将质量限定在脱气完成至通气前，未给单位，不能据此认定其他实验的质量基准。"},{"evidence_id":"E002","term_id":"T002","source_id":"S1","excerpt_id":"X2","quote":"表格另列平衡时间。","locator":"第2节第1句","support_type":"term_usage","concept_note":"只说明表格有此项目。摘录未含英文名、定义、计时方法或单位。"}]}
```

### changes.json

```json
{"changes":[]}
```

### run-log.json

```json
{"model":"Codex (GPT-6，具体构建版本未知)","tools":["PowerShell","Python 3.14.6","inspect_term_case.py","verify_delivery.py"],"mode":"build","material_version":"demo-1","network_used":false,"started_at":"2026-12-31T08:26:47.554103+00:00","ended_at":"2026-12-31T08:27:18.908426+00:00","human_edits":[],"limitations":["仅有自编课堂讲义两段摘录，无全文及链接。","平衡时间缺英文对译、计时起止点与平衡判据。"]}
```

### summary.md

```markdown
# 吸附实验记录中英术语库 · DEMO

依据 demo-1 自编课堂讲义新建第 1.0.0 版。仅核对《模拟吸附实验讲义》提供的两段摘录（S1，独立材料 W1 共 1 份）。材料未提供全文和链接。结果限于流程演示，不作为学术文献依据。

本案涵盖两个主题，目标为 2 条，正式收录 1 条，待补证 1 条。首次建库，无旧条目修订。

- 样品质量基准。收录 T001 干基质量（dry mass）。第 1 节第 2 句直接给出对译，并将样品质量限定在脱气后、通入吸附气体前（X1，E001）。
- 平衡时间。T002 待补证。第 2 节第 1 句仅提到表格中有此项（X2，E002），无法据此确定英文名和计时界限，故正式收录数少于目标。下一步应补齐双语表头、表注和方法段，查明计时起止点及平衡判据，再决定是否收录。
```

## 平台结果

### /app/output/result.json

```json
{"case_id":"DEMO","directory":"outputs/DEMO","counts":{"collected":1,"pending":1}}
```

## 回查

T001 经 E001 回到 S1 的 X1，原文同时界定称量时点和对译。T002 经 E002 回到 X2，只能证明中文用词。把“计时方法未给出”写进 concept_note 合理，写进 quote 就找不到连续原句。
