# 最小调用示例

以下数据和输出均为虚构示例，只演示接口和计算。方法名、时窗和契约仅在此例适用。

## 示例输入

`/input/case.json`

```json
{"case_id":"demo-slice","output_contract":{"status":"string","analysis":"object","evidence":"array","uncertainties":"array","changes":"array"}}
```

`/input/task.md`

```text
以所附短记录为证据。2021 至 2024 年，校准方法的发展能否支持跨湿度推广？按两年分窗，计入预印本，提出后续检索和最多两组的验证计划。
```

`/input/slice.csv`

```csv
id,title,online,print,preprint,keywords,statement
A,斜率校准的提出,,2021,,斜率校准;湿度,提出斜率校准，未测干燥条件。
B,潮湿验证,2022,2023,,增益修正;湿度,增益修正即斜率校准，潮湿时较基线误差降低。
C,偏置校准,,2023,,偏置校准;湿度,偏置校准只减常量。
D,干燥验证,,,2024,增益修正;湿度,干燥时增益修正未优于基线。
```

## 示例调用与直接交付

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

逐行核对末列。四条均研究湿度下的校准方法，保留独立方法和验证记录，排除非校准与重复导出。按 B 的定义合并旧称与新称，C 的运算不同。根据实际材料在内存编码，执行短 Python。

```sh
python -B - <<'PY'
import runpy
tabulate = runpy.run_path("/skills/weekly-skill/scripts/profile_trends.py")["tabulate"]
rows = [dict(id=i, year=y, topics=[t]) for i,y,t in
        [("A",2021,"斜率"), ("B",2022,"斜率"), ("C",2023,"偏置"), ("D",2024,"斜率")]]
for b in (2022, 2023):
    rows[1]["year"] = b
    print(tabulate(rows, windows=[(2021,2022),(2023,2024)], start=2021, end=2024))
PY
```

Agent 创建 /app/output，直接写入 `/app/output/result.json` 的示例内容如下。

```json
{
  "case_id": "demo-slice",
  "status": "complete",
  "analysis": {
    "answer": "仅限给定语料。不能据潮湿验证推断干燥条件的优势，需同基线复测。",
    "scope": "本地逐行读完湿度校准记录，4 条无重复，初筛和全文短记录复筛均纳入 A–D。按方法或验证记录计。",
    "annual": ["2021 A 斜率1/1","2022 B 斜率1/1","2023 C 斜率0/1","2024 D 斜率1/1"],
    "windows": ["2021–2022 AB 斜率2/2","2023–2024 CD 斜率1/2，偏置1/2，总量增长0%，斜率降50个百分点"],
    "sensitivity": "B 按见刊年移入后窗，斜率从1/1至2/3。剔除D后后窗仅C，样本不足以判断持续衰退。",
    "evolution": "A 代表提出阶段，B 明示改名，C 只减常量应分支编码，D 是后期边界反证。增益修正的首次出现不能算新方法。",
    "conflict": "B 与 D 条件不同，基线定义未列，不能判定同条件矛盾。",
    "gap": "A 未测干燥，D 未显示优势，B 仅测潮湿。尚缺同一设计下直接比较两种湿度的证据。",
    "search": "拟用 Scopus 检索 TITLE-ABS-KEY((\"斜率校准\" OR \"增益修正\") AND (湿度 OR 干燥 OR 潮湿)) AND PUBYEAR > 2020 AND PUBYEAR < 2025，不限语种，补查阴性结果与追引。未执行。",
    "proposal": "拟设潮湿和干燥两组，用同一仪器配对比较校准前后绝对误差。先锁定湿度范围，干燥组无改善则停止推广。"
  },
  "evidence": [
    {"id":"A","source":"slice.csv","locator":"L2 statement","quote":"提出斜率校准，未测干燥条件。"},
    {"id":"B","source":"slice.csv","locator":"L3 statement","quote":"增益修正即斜率校准，潮湿时较基线误差降低。"},
    {"id":"C","source":"slice.csv","locator":"L4 statement","quote":"偏置校准只减常量。"},
    {"id":"D","source":"slice.csv","locator":"L5 statement","quote":"干燥时增益修正未优于基线。"}
  ],
  "uncertainties": ["仅有短记录，无样本量和误差区间，D 为预印本。不能推断全球完备性。"],
  "changes": ["据 B 合并方法名，主表采用在线年，另算见刊年。"]
}
```

`/app/output/trend_analysis.md` 示例正文

```markdown
# 校准的跨湿度适用性

给定语料不足以支持推广。筛选限定为湿度校准研究，无副本，四行初筛、复筛均保留。

| 年与入选理由 | 斜率 n/N | 证据位置 | 逐字依据 |
|---|---|---|---|
| 2021 A 方法提出 | 1/1 | slice.csv L2 | 提出斜率校准，未测干燥条件。 |
| 2022 B 改名与验证 | 1/1 | slice.csv L3 | 增益修正即斜率校准，潮湿时较基线误差降低。 |
| 2023 C 分支对照 | 0/1 | slice.csv L4 | 偏置校准只减常量。 |
| 2024 D 边界检验 | 1/1 | slice.csv L5 | 干燥时增益修正未优于基线。 |

前窗 AB 和后窗 CD 各两条，总量增长 0%。按原词查斜率校准会漏 D。归并后份额由 2/2 到 1/2。B 改用 2023 见刊年则为 1/1 到 2/3，不计预印本 D 则后窗只剩 C。离散变化不足以认定拐点。

冲突可能源于湿度差异，样本和基线未报告。拟按 JSON 中的两种方法名称补检阴性证据，在潮湿和干燥两组内按同基线比较绝对误差，干燥组无改善则停止推广。检索和实验均未执行。
```

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 `/app/work/delivery_check.json` 的 errors、warnings 与 quotes_checked。此例应能定位四条引文。正式任务逐文件重新取证，按实际契约改写。
