# 示例 · 低功耗模式是否值得启用

以下输入、数字与输出均为虚构的接口示例。正式运行只使用当次原件和契约。

## 示例输入

假设 /input/case.json 如下。

```json
{"case_id":"demo-lamp","records":[{"id":"R1","file":"a.md"},{"id":"R2","file":"b.md"}],"output_contract":{"required_fields":["status","subquestions","plan","steps","evidence","conflicts","conclusions","uncertainties","changes"]}}
```

其余三个文件各一行。

| 输入文件 | 完整文本 |
|---|---|
| /input/task.md | 仅据两份记录，节能模式能否一律启用？若最多能复测两台，如何验证？ |
| /input/a.md | 新灯10台，同亮度，节能模式均值8 W，普通模式10 W。 |
| /input/b.md | 旧灯3台，亮度未控，节能模式均值11 W，普通模式10 W。 |

## 示例调用

读题、盘点后，先限定两份有共同基线的实测记录。Q1 估计各组差值，Q2 同时核对亮度，Q3 汇总后评估可推广性。

```sh
python -B /skills/weekly-skill/scripts/research_workspace.py index --input /input --out /app/work
python -B /skills/weekly-skill/scripts/research_workspace.py note --work /app/work --action plan --params 'R1,R2' --summary '仅纳入有普通模式均值的记录。核清两组差值与亮度条件即停止'
python -B /skills/weekly-skill/scripts/research_workspace.py search --work /app/work --query '节能模式' --subq Q1
python -B /skills/weekly-skill/scripts/research_workspace.py search --work /app/work --query '亮度' --subq Q2
python -B -c "print(8-10,11-10)"
python -B /skills/weekly-skill/scripts/research_workspace.py note --work /app/work --subq Q3 --action compute --params 'a.md L1, b.md L1; 8-10,11-10 W' --summary '新灯 -2 W，旧灯 +1 W'
```

## 示意输出

Agent 将以下结构直接写入 /app/output/result.json。为便于阅读，S1 至 S5 代指以上五条日志的实际 step_id，运行时从命令返回值取用。

```json
{
  "case_id":"demo-lamp","status":"ok",
  "subquestions":[
    {"id":"Q1","question":"节能减普通的组均功率差各是多少？","depends_on":[],"evidence_ids":["E1","E2"]},
    {"id":"Q2","question":"两组是否都控制了亮度？","depends_on":[],"evidence_ids":["E1","E2"]},
    {"id":"Q3","question":"灯龄和测量条件允许统一启用吗？在两台上限内如何复测？","depends_on":["Q1","Q2"],"conclusion_ids":["C1"]}
  ],
  "plan":["仅取有普通模式基线的两份记录，并查节能模式与亮度，核清两组后按瓦复算并停止"],
  "steps":["S1 盘点两源","S2 确定基线规则","S3 节能模式命中两源","S4 亮度命中两源","S5 按组作差"],
  "evidence":[
    {"id":"E1","subq":["Q1","Q2"],"step_ids":["S3","S4"],"record_id":"R1","file":"a.md","page":1,"paragraph":1,"line":1,"quote":"新灯10台，同亮度，节能模式均值8 W，普通模式10 W。","decision":"纳入，有普通模式基线","conclusion_ids":["C1"]},
    {"id":"E2","subq":["Q1","Q2"],"step_ids":["S3","S4"],"record_id":"R2","file":"b.md","page":1,"paragraph":1,"line":1,"quote":"旧灯3台，亮度未控，节能模式均值11 W，普通模式10 W。","decision":"纳入作边界比较，有基线但亮度未控","conclusion_ids":["C1"]}
  ],
  "conflicts":[{"evidence_ids":["E1","E2"],"analysis":"新灯差 -2 W，旧灯差 +1 W。新灯同亮度比较更直接。旧灯样本小且亮度未控，不能分离灯龄与亮度差。"}],
  "conclusions":[{"id":"C1","subq":"Q3","step_id":"S5","evidence_ids":["E1","E2"],"claim":"统一启用依据不足。同亮度新灯有节能信号，旧灯同亮度表现未知。","strength":"外推证据弱，缺同条件对照与离散度"}],
  "proposal":{"subq":"Q3","basis":"C1","constraint":"task.md 第1行，最多两台","design":"拟取新旧灯各一台，同亮度下交替测两模式。若亮度无法匹配，先校准。","decision":"任一台差值非负则暂停推广。两台均下降仅支持扩大复测。"},
  "uncertainties":["未给逐灯差值和方差，无法估计精度。旧灯同亮度资料缺失。"],
  "changes":["保留两条原始记录，按灯龄分层，新增差值计算。"]
}
```

同时直接写 /app/output/deep_research_report.md，示例正文如下。

> **暂缓统一启用。** 两源均有基线，均纳入。Q1 在新灯得 8−10 = −2 W（E1，a.md 第1页第1段），旧灯得 11−10 = +1 W（E2，b.md 第1页第1段）。Q2 仅新灯控制亮度，旧灯只有三台且亮度未控。Q3/C1 据 E1、E2 认为灯龄效应仍不可分辨，缺方差也无法判断精度。按两台上限，拟各取新旧一台，在同亮度下交替测两模式。若任一台差值非负，暂停推广。若无法匹配亮度，先校准。即使两台均下降，也只能支持扩大复测。

最后复查结果、报告与日志。使用实际步骤 ID 时，示例预期没有硬错误。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```
