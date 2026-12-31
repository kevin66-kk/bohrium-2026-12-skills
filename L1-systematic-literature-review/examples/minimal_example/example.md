# 最小示例 · 声环境与阅读

以下材料、日期和结果均为合成示例。仅在独立空环境演练。将前两个 JSON 代码块分别保存为 /input/case.json 和 /input/records.json。

```json
{
  "case_id": "demo-reading",
  "question": "2020 至 2025 年大学生在噪声下与安静时相比，即时阅读速度方向是否一致？",
  "constraints": "后续试测限一台设备，最多12人，每人最多3次阅读。",
  "output_contract": {
    "answer": "string", "protocol": "object", "screening": "array", "prisma": "object",
    "evidence": "array", "conflicts": "array", "proposal": "object",
    "status": "string", "uncertainties": "array", "changes": "array"
  }
}
```

```json
{"records":[
  {"id":"A","year":2023,"title":"大学生阅读与噪声","full_text":"20名大学生随机交叉，同文同设备，全员完成。噪声60 dB下即时阅读均速每分钟180字，安静时200字。"},
  {"id":"B","year":2024,"title":"大学生噪声阅读试测","full_text":"1名大学生先安静后噪声，更换为简单文章。安静时即时阅读每分钟160字，噪声45 dB时170字。"},
  {"id":"C","year":2024,"title":"仅研究幼儿的噪声阅读"},
  {"id":"D","year":2025,"title":"大学生噪声与安静阅读对比","abstract":"测即时阅读速度。"}
]}
```

/input/task.md 写入“仅使用给定材料。检索为前瞻设计。需实测对照全文，说明偏倚、反例及后续试测。” 安装在 /skills/weekly-skill 后，按入口执行三步。

## 1　索引

```sh
python -B /skills/weekly-skill/scripts/index_corpus.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_corpus.py --out /app/work --search "每分钟"
```

## 2　示意交付

创建 /app/output，按契约直接写 result.json，逐步补全。以下为 /app/output/systematic_review.md 的示意内容。

**结论**　方向不一致。A 在 60 dB 下慢 20 字/分钟，B 在 45 dB 下快 10 字/分钟。剔除低质量 B 后，只有 A 支持其试验条件下的减速。两篇都不能确定声强阈值。

**范围**　P 大学生，E 噪声，C 安静，O 即时速度。差值取噪声减安静，单位为字/分钟。2026-01-10 演练核读 records.json 全部四条，未发现明确重复。四个题名均含“噪声”和“阅读”，C 提醒须另筛对象。“每分钟”定位到 A、B。英文式不能直接召回这些中文题名，后续中文补检拟用“噪声 OR 背景声”与“阅读 OR 文本理解”两块相交。

**前瞻检索 v1**　拟于 2026-01-12 查两库，均未执行。第一块覆盖声环境，第二块覆盖阅读任务，第三块限定发表年 2020–2025。语言不限以减少语言偏倚，学生、安静对照和速度留给筛选以免漏掉摘要未提者。PubMed 用 MeSH 加题名摘要自由词覆盖未标引记录。

```text
("Noise"[mh] OR noise[tiab] OR "background sound"[tiab]) AND ("Reading"[mh] OR reading[tiab] OR "text comprehension"[tiab]) AND 2020:2025[dp]
```

Scopus 补查跨学科来源，改用题名、摘要和关键词自由词。

```text
TITLE-ABS-KEY((noise OR "background sound") AND (reading OR "text comprehension")) AND PUBYEAR > 2019 AND PUBYEAR < 2026
```

**筛选**　演练 Agent 于 2026-01-10 两轮单人判定，无独立第二意见。筛前固定 v1，未修订。I1 年份在窗内、I2 大学生、I3 噪声与安静实测对照、I4 即时阅读速度。依序取首个确证不符项，分别记 E1 至 E4。题录不明送全文，缺全文记 U1，全文矛盾无法消解记待定。4−0=4，4=1+3，3=2+0+1+0。取得 2 份全文，按 2 项研究处理，作者及样本重叠情况未提供。

|ID|题录|全文|依据，均在 records.json|
|---|---|---|---|
|A|通过 I1、I2，待核 I3、I4|纳入 I1–I4|/records/0 的 year、title 及下表 EA|
|B|通过 I1、I2，待核 I3、I4|纳入 I1–I4|/records/1 的 year、title 及下表 EB|
|C|排除 E2|未进入|/records/2/title “仅研究幼儿的噪声阅读”|
|D|通过 I1、I2、I4，待核 I3|U1 不可得|/records/3/abstract “测即时阅读速度。” 缺全文|

**质量与证据**　按协议 Q1 至 Q5 评价，Q2、Q3 为关键域。每行以 records.json 所示全文字段为依据，未报即信息不足。EA 关键域仍有疑虑，按中级限条件使用。EB 的 Q2 高风险，按低级降权。两篇均保留在纳入集。

|证据与位置|差值，字/分钟|逐域判断及依据|权重|
|---|---|---|---|
|EA /records/0/full_text|180−200=−20|Q1 招募未报。Q2 随机交叉但同文有练习效应疑虑。Q3 同设备同指标风险低。Q4 全员完成但选择报告未明。Q5 区间未报|中，有条件支持减速|
|EB /records/1/full_text|170−160=+10|Q1 单人代表性有疑虑。Q2 顺序固定且换简单文章，混杂风险高。Q3 计时工具未报。Q4 选择报告未明。Q5 单人无独立重复，风险高|低，仅作敏感性证据|

**冲突矩阵**　C1 为“噪声下速度降低”。均测即时速度，条件有别，按声强和设计分层，不合并均值。

|支持 C1|反向|取舍与未决解释|
|---|---|---|
|EA “噪声60 dB下即时阅读均速每分钟180字，安静时200字。” 20 人随机交叉，中|EB “安静时即时阅读每分钟160字，噪声45 dB时170字。” 单人固定顺序，低|EB 后测文章更简单，可能高估噪声下速度。EA 仍可能有练习效应。去掉 EB 后无 45 dB 证据，C1 只能限于 EA 条件。|

**空白与试测**　给定材料缺少等难度、同一人跨声强的比较，D 补齐后需复判。按 case.json /constraints，拟用一台设备依次测 12 人，每人以等难异文各测安静、45、60 dB 一次。六种顺序各两人，共 36 次。分别报告两种噪声相对安静的配对差及区间。若声级或文章难度无法匹配，暂停比较并重校。仅为试测设想，不能判断全球新颖性。

下面是直接写入 /app/output/result.json 的示意内容，细表见上。实际运行按当前案例的键名和类型填写。

```json
{
  "case_id":"demo-reading",
  "status":"partial",
  "answer":"给定材料中方向不一致。EA 在60 dB下慢20字/分钟，EB 在45 dB下快10字/分钟。剔除低质量 EB 后仅 EA 有条件支持减速，不能推断阈值。",
  "protocol":{
    "version":"v1","date":"2026-01-10","reviewer":"演练Agent，单人两轮",
    "peco":["大学生","噪声","安静","即时速度，噪声减安静，字/分钟"],
    "local":"records.json 全读 A–D，未发现明确重复。“每分钟”定位 A、B。C 需按对象排除。英文式无法直接覆盖中文题名。",
    "planned":"2026-01-12，均未执行。声环境与阅读相交，发表年2020–2025，语言不限。对象和结局在筛选时判。",
    "PubMed":"(\"Noise\"[mh] OR noise[tiab] OR \"background sound\"[tiab]) AND (\"Reading\"[mh] OR reading[tiab] OR \"text comprehension\"[tiab]) AND 2020:2025[dp]",
    "Scopus":"TITLE-ABS-KEY((noise OR \"background sound\") AND (reading OR \"text comprehension\")) AND PUBYEAR > 2019 AND PUBYEAR < 2026",
    "rules":"I1 年份、I2 大学生、I3 噪声与安静实测对照、I4 即时速度。按序首个明确不符项对应 E1–E4。题录不明送全文，缺全文 U1，全文冲突未决记待定。",
    "grading":"按协议五域，Q2 与 Q3 为关键域。中级有条件支持，低级仅作敏感性分析。"
  },
  "screening":[
    {"record_id":"A","source":"records.json","version":"v1","reviewer":"演练Agent","disagreement":"单人，无规则冲突",
     "title_abstract":{"decision":"pass","locator":"/records/0/title","quote":"大学生阅读与噪声","reason":"2023，I1、I2，待核 I3、I4"},
     "full_text":{"decision":"include","locator":"/records/0/full_text","reason":"I1–I4，EA 同人实测两条件即时速度"}},
    {"record_id":"B","source":"records.json","version":"v1","reviewer":"演练Agent","disagreement":"单人，无规则冲突",
     "title_abstract":{"decision":"pass","locator":"/records/1/title","quote":"大学生噪声阅读试测","reason":"2024，I1、I2，待核 I3、I4"},
     "full_text":{"decision":"include","locator":"/records/1/full_text","reason":"I1–I4，EB 单人实测两条件即时速度，混杂在质量评价中处理"}},
    {"record_id":"C","source":"records.json","version":"v1","reviewer":"演练Agent","disagreement":"单人，无规则冲突","primary_clause":"E2",
     "title_abstract":{"decision":"exclude","locator":"/records/2/title","quote":"仅研究幼儿的噪声阅读","reason":"2024，E2 对象为幼儿"},
     "full_text":{"decision":"na","reason":"题录已按 E2 排除"}},
    {"record_id":"D","source":"records.json","version":"v1","reviewer":"演练Agent","disagreement":"单人，无规则冲突",
     "title_abstract":{"decision":"pass","locator":"/records/3/abstract","quote":"测即时阅读速度。","reason":"2025，大学生，I1、I2、I4，待核 I3"},
     "full_text":{"decision":"unavailable","locator":"/records/3","reason":"U1，仅有题录和摘要，需补取正文"}}
  ],
  "prisma":{"total":4,"duplicates":0,"screened":4,"title_excluded":1,"full_assessed":3,"included":2,"full_excluded":0,"unavailable":1,"pending":0,
            "exclusions":{"title_excluded":{"E2":1},"full_excluded":{}}},
  "evidence":[
    {"id":"EA","claim_id":"C1","record_id":"A","source":"records.json","locator":"/records/0/full_text",
     "quote":"20名大学生随机交叉，同文同设备，全员完成。噪声60 dB下即时阅读均速每分钟180字，安静时200字。",
     "n":20,"design":"随机交叉","noise_db":60,"noise_rate":180,"quiet_rate":200,"difference_chars_per_min":-20,
     "domains":{"Q1":"信息不足，招募未报","Q2":"有疑虑，随机交叉但同文有练习效应","Q3":"低风险，同设备同指标","Q4":"信息不足，全员完成但选择报告未明","Q5":"信息不足，区间未报"},
     "quality":"中","weight":"C1 有条件支持，仅限 EA 的60 dB条件，练习效应及精度不明限制把握度。"},
    {"id":"EB","claim_id":"C1","record_id":"B","source":"records.json","locator":"/records/1/full_text",
     "quote":"1名大学生先安静后噪声，更换为简单文章。安静时即时阅读每分钟160字，噪声45 dB时170字。",
     "n":1,"design":"固定顺序","noise_db":45,"noise_rate":170,"quiet_rate":160,"difference_chars_per_min":10,
     "domains":{"Q1":"有疑虑，单人代表性有限","Q2":"高风险，后测换简单文章，可能高估速度","Q3":"信息不足，计时工具未报","Q4":"信息不足，选择报告未明","Q5":"高风险，单人无独立重复"},
     "quality":"低","weight":"C1 反向证据。关键域 Q2 高风险，仅纳入敏感性分析，不能独立支持加速。"}
  ],
  "conflicts":[{"claim_id":"C1","claim":"噪声下速度降低","support":["EA"],"oppose":["EB"],
    "judgment":"声强、样本量、顺序与文本难度不同，不合并。剔除 EB 后仅 EA 条件下支持减速，45 dB 方向未知。"}],
  "proposal":{"basis":"EA 与 EB 缺少等难度、同人跨声强比较。约束见 case.json /constraints。",
    "plan":"拟用一台设备依次测试，安静、45、60 dB 用等难异文，每人各读一次。6种顺序各2人，12人共36次。",
    "decision":"分别报告两种噪声相对安静的即时速度配对差及区间。声级或难度无法匹配时暂停重校。"},
  "uncertainties":["B 的难度和顺序混杂，不能解释为声强效应。","D 未获全文，需补取后复判。","外部检索仅为方案。"],
  "changes":["2026-01-10 演练Agent 筛前固定 v1，未修订条款。"]
}
```

在写入逐行裁决后可随时只读核算。将标准输出中的 counts 逐项映射至 prisma，并列入 exclusions。示例预期 deltas 为 [0,0,0]，题录排除仅 E2 一条。D 不计入排除。

```sh
python -B /skills/weekly-skill/scripts/index_corpus.py --check-prisma /app/output/result.json --out /app/work
```

## 3　体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 /app/work/delivery_check.json。示例预期无硬错。另在演练副本分别把 EA 短引换成 EB 的、删除 EB 的 weight、把 E2 小计改记 E1，复查应分别提示 QUOTE、QUALITY、PRISMA。须回原件裁决，脚本保留交付原样。
