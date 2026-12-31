# 最小示例 · 校准方法能否跨湿度推广

以下均为虚构短记录与示例交付。计数和体检结果可离线复现，外库检索和验证实验未执行。正式案例须重读契约与原件。

## 输入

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

## 1　只读盘点

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

核对四个原 ID，逐行读 statement。B 给出等义依据。按关键词列保留原词，按操作定义编码规范主题。四条短报各计一次，真实队列独立性未知。

## 2　复算与直接交付

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py compute-slices --records - --slice 2021-2022,2023-2024 --brief <<'JSON'
[{"id":"A","print":2021,"topics":["斜率"],"raw_topics":["斜率校准"]},
 {"id":"B","online":2022,"print":2023,"topics":["斜率"],"raw_topics":["增益修正"]},
 {"id":"C","print":2023,"topics":["偏置"],"raw_topics":["偏置校准"]},
 {"id":"D","preprint":2024,"topics":["斜率"],"raw_topics":["增益修正"]}]
JSON
```

在标准输出中核对 windows、before_merge、date_scenarios 与 robustness。Agent 创建 /app/output，按契约直接写 `/app/output/result.json`。以下为示例。

```json
{
  "case_id":"demo-slice",
  "status":"complete",
  "analysis":{
    "answer":"本组不支持直接推广。仅限给定语料，不主张全球查全、全球首创或已完成拟议实验。",
    "question":"斜率相对基线的误差优势能否从潮湿迁移到干燥？偏置另列。",
    "local":"逐行核 slice.csv L2–L5 的题名、日期、关键词和陈述。I1 为期内湿度校准，I2 为给出方法或验证。先按 E1 排无关，再按 E2 排无操作与验证信息者。4 原记录 = 0 副本 + 4 初筛，4 = 0 排除 + 4 复筛，4 = 4 纳入 + 0 排除 + 0 不可得 + 0 待定。",
    "ledger":[
      ["A","R0001","独立条目","初筛 I1","短报复筛 I2 纳入，提出斜率法，证据 A"],
      ["B","R0002","同一条目有双日期","初筛 I1","短报复筛 I2 纳入，潮湿验证，证据 B"],
      ["C","R0003","不同运算","初筛 I1","短报复筛 I2 纳入，减常量，证据 C"],
      ["D","R0004","不同验证条件","初筛 I1","短报复筛 I2 纳入，干燥反证，证据 D"]
    ],
    "prospective_search":"拟用 Scopus 检索 TITLE-ABS-KEY((校准 OR 增益修正 OR calibration OR \"gain correction\") AND (湿度 OR 潮湿 OR 干燥 OR humidity OR dry)) AND PUBYEAR > 2020 AND PUBYEAR < 2025，覆盖 2021 至 2024 全年。不限语言和类型以防漏掉异名，追引并补查阴性结果，新增轮无新候选时停止。未执行。",
    "time":{
      "included_ids":["A","B","C","D"],
      "included_count":4,
      "annual":[
        {"year":2021,"ids":["A"],"n":1,"topics":{"斜率":"1/1","偏置":"0/1"}},
        {"year":2022,"ids":["B"],"n":1,"topics":{"斜率":"1/1","偏置":"0/1"}},
        {"year":2023,"ids":["C"],"n":1,"topics":{"斜率":"0/1","偏置":"1/1"}},
        {"year":2024,"ids":["D"],"n":1,"topics":{"斜率":"1/1","偏置":"0/1"}}
      ],
      "windows":[
        {"start":2021,"end":2022,"ids":["A","B"],"n":2,"topics":{"斜率":"2/2","偏置":"0/2"}},
        {"start":2023,"end":2024,"ids":["C","D"],"n":2,"growth_pct":0,"topics":{"斜率":"1/2","偏置":"1/2"}}
      ]
    },
    "sensitivity":"在线优先，其次见刊，再取预印本。斜率降50个百分点。见刊优先保留无见刊年的 D，B 移后，A 对 BCD 为 1/1 至 2/3。仅正式发表则 AB 对 C 为 2/2 至 0/1。仅预印本只余 D，不能跨窗、不能配对。去 C 持平，去 D 降100个百分点，去 A 或 B 仍降50。整体平移越界。内界提前一年 A 对 BCD 降33.33个百分点，推迟一年 ABC 对 D 升33.33个百分点，方向不稳。",
    "evolution":"按关键词，斜率校准 1/2 至 0/2，增益修正 1/2 至 1/2。B 的等义定义支持合并，后窗仍有 D。C 只减常量，另编码。验证条件从潮湿扩至干燥。",
    "stages":[
      {"stage":"2021–2022 提出与潮湿验证","representatives":[{"id":"A","reason":"本组最早提出，未测干燥"},{"id":"B","reason":"定义关联和潮湿对照，基线未详"}]},
      {"stage":"2023–2024 分支与边界","representatives":[{"id":"C","reason":"区分偏置分支，无效果量"},{"id":"D","reason":"转折验证及反证，预印本"}]}
    ],
    "synthesis":{"材料事实":"B 报潮湿误差降低，D 报干燥未优于基线。","推断":"条件异质，不能判定同条件冲突。D 的阴性表述不证明等效。","未知":"样本、基线、误差单位与区间未报，未见可核的公共基准或机制突破。"},
    "gap":"A 未测干燥，B 的潮湿优势在 D 的条件下未获支持，C 改的是不同量。尚缺同基线的湿度对照。若两组均有稳定收益则重评推广。",
    "proposal":"拟设潮湿和干燥两组，不加偏置组以守两组上限。先校准湿度范围及最小有用差，锁定同一仪器和基线，配对比较绝对误差。干燥组未达门槛则停止推广，改查基线与重复性。"
  },
  "evidence":[
    {"id":"A","source":"slice.csv","locator":"L2 statement","quote":"提出斜率校准，未测干燥条件。"},
    {"id":"B","source":"slice.csv","locator":"L3 statement","quote":"增益修正即斜率校准，潮湿时较基线误差降低。"},
    {"id":"C","source":"slice.csv","locator":"L4 statement","quote":"偏置校准只减常量。"},
    {"id":"D","source":"slice.csv","locator":"L5 statement","quote":"干燥时增益修正未优于基线。"}
  ],
  "uncertainties":["短报未交代队列独立性。每窗仅两条，不能识别领域拐点。"],
  "changes":["据 B 归并名称，另算见刊优先和正式发表口径。"]
}
```

`/app/output/trend_analysis.md` 示例正文

```markdown
# 校准能否从潮湿推广到干燥

**暂不推广。** 仅限给定语料，不主张全球查全、全球首创或已完成拟议实验。

## 问题与检索

实读 slice.csv L2–L5，比较两种湿度下斜率法相对基线的误差。拟在 Scopus 检索 TITLE-ABS-KEY((校准 OR 增益修正 OR calibration OR "gain correction") AND (湿度 OR 潮湿 OR 干燥 OR humidity OR dry)) AND PUBYEAR > 2020 AND PUBYEAR < 2025。不限语言和类型，追引并补检阴性结果至无新候选。未执行。

## 筛选和证据

4 条无副本，均通过 I1 期内湿度校准和 I2 有方法或验证。先排无关再排无信息。4 初筛、4 短报复筛、4 纳入，排除、待定和不可得各 0。各条计一次，队列独立性未知。

|原 ID / 年 / slice.csv|初筛与复筛入选理由|statement 原句|斜率 / 偏置|
|---|---|---|---|
|A 2021 L2|I1、I2 方法提出|提出斜率校准，未测干燥条件。|1/1、0/1|
|B 2022 L3|I1、I2 潮湿验证|增益修正即斜率校准，潮湿时较基线误差降低。|1/1、0/1|
|C 2023 L4|I1、I2 不同运算|偏置校准只减常量。|0/1、1/1|
|D 2024 L5|I1、I2 干燥验证|干燥时增益修正未优于基线。|1/1、0/1|

## 时间与稳健性

在线优先，再取见刊或预印本。2021–2022 的 AB 和 2023–2024 的 CD 各两条，总量增长 0%。斜率从 2/2 降至 1/2，降 50 个百分点。偏置从 0/2 到 1/2。B 改按见刊移入后窗，斜率为 1/1 至 2/3。正式发表口径去 D，后窗只余 C，斜率 0/1。预印本仅 D，无法配对。去 C 则持平，去 D 降 100 个百分点。整体移窗越界，内界提前一年降 33.33 个百分点，推迟一年升 33.33 个百分点。小样本方向不稳，不能定拐点。

## 演化与代表作

原关键词斜率校准 1/2 到 0/2，增益修正 1/2 到 1/2。据 B 合并，方法仍在后窗。前期选 A 代表本组最早提出、B 代表改名与潮湿验证。后期按运算差异选 C 代表偏置分支，D 的预印本提供转折验证和反证。关键公共基准、机制突破无可核材料。

## 冲突与综合

材料事实见 B、D。推断为验证条件异质，无法认定同条件冲突。样本、基线、单位与区间未知，未优于基线不能证明等效。

## 空白与方案

A 未测干燥，D 对 B 的跨湿度外推构成限制，C 不能填补斜率的对照缺口。拟设潮湿和干燥两组，舍弃偏置组。先校准条件及最小有用差，再以同仪器同基线比较配对绝对误差。干燥组未达门槛则停止推广并复核重复性，两组均有稳定收益才重评。
```

## 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

离线重放以上输入和示例交付，/app/work/delivery_check.json 中 quotes_checked 为 4，errors、warnings 均为空。仍须回查短引上下文及结论边界。
