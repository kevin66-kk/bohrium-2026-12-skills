# 最小示例 · 声环境与阅读

以下微型材料、日期和结果全部虚构，仅示范接口。在空的演练目录中使用，勿覆盖实际案例。下列前两个 JSON 代码块分别作为 /input/case.json 和 /input/records.json。

```json
{
  "case_id": "demo-reading",
  "question": "2020 至 2025 年大学生在噪声下与安静时相比，即时阅读速度方向是否一致？",
  "output_contract": {
    "answer": "string", "screening": "array", "prisma": "object", "evidence": "array",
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

/input/task.md 写入“仅使用给定材料。检索为前瞻设计。需实测对照全文，说明偏倚和反例。” 将本 Skill 安装到 /skills/weekly-skill 后，要求 Agent 按入口三步完成此题。

## 1　索引

```sh
python -B /skills/weekly-skill/scripts/index_corpus.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_corpus.py --out /app/work --search "每分钟"
```

## 2　示意交付

下面展示 /app/output/systematic_review.md 的内容。演练中的本地审阅日为 2026-01-10，判定者为示例单一 Agent。协议 v1 在筛选前固定，未修订。

**结论**　方向不一致。A 在 60 dB 下较慢，B 在 45 dB 下较快。剔除低质量 B 后仅剩 A 支持减速。材料不能确定声强阈值。

**范围**　P 为大学生，E 为噪声，C 为安静，O 为即时字/分钟，取噪声减安静。实查 records.json 全部四条，题名含“噪声”和“阅读”的 A、B、C、D 均保留到筛选，C 表明词块不能限定年龄。定位词“每分钟”命中 A、B。无重复。拟于 2026-01-12 查 PubMed，尚未执行，语言不限。声环境与阅读两组主题词和题名摘要自由词相交，限制发表年，暂不限定对象以防漏检。

```text
("Noise"[mh] OR noise[tiab] OR "background sound"[tiab]) AND ("Reading"[mh] OR reading[tiab] OR "text comprehension"[tiab]) AND 2020:2025[dp]
```

**筛选**　依序判 I1 年份在窗内、I2 大学生、I3 噪声与安静实测对照、I4 即时阅读速度，明确不符依次对应 E1 至 E4。题录不明进全文，欠缺全文另记 U1。各行根据下方 JSON 的原文定位判定。共 4−0=4，4=1+3，3=2+0+1。实际取得 2 份全文，2 项研究。

|ID|题录|全文|依据，均在 records.json|
|---|---|---|---|
|A|通过 I1、I2，待核 I3、I4|纳入 I1–I4|/records/0 的 year、title 及下表 EA|
|B|通过 I1、I2，待核 I3、I4|纳入 I1–I4|/records/1 的 year、title 及下表 EB|
|C|排除 E2|未进入|/records/2/title “仅研究幼儿的噪声阅读”|
|D|通过 I1、I2，待核 I3、I4|U1 不可得|/records/3/abstract “测即时阅读速度。” 缺全文|

**证据与冲突**　主张 C1 为“噪声下速度降低”。EA 支持，原句为“噪声60 dB下即时阅读均速每分钟180字，安静时200字。” EB 反向，原句为“安静时即时阅读每分钟160字，噪声45 dB时170字。” 按协议 Q1 至 Q5 评价，Q2、Q3 为关键域。下表中“未报”指检查相应全文字段后仍信息不足。

|证据与位置|差值，字/分钟|逐域判断及依据|权重|
|---|---|---|---|
|EA /records/0/full_text|180−200=−20|Q1 招募未报。Q2 随机交叉但同文有练习效应疑虑。Q3 同设备同指标风险低。Q4 全员完成但选择报告未明。Q5 区间未报|中，有条件支持减速|
|EB /records/1/full_text|170−160=+10|Q1 单人代表性有疑虑。Q2 顺序固定且换简单文章，混杂风险高。Q3 计时工具未报。Q4 选择报告未明。Q5 单人无独立重复，风险高|低，仅作敏感性证据|

**解释与空白**　EB 的练习和文章难度可能使速度偏高。两项声强也不同，不能直接合并。缺少等难文本下的跨声强对照，D 原文缺失可能改变判断。建议后续平衡顺序、匹配难度后比较两个声强。尚无此项验证结果。

下面是直接写入 /app/output/result.json 的示意内容，细表见上。实际运行按当前案例的键名和类型填写。

```json
{
  "case_id":"demo-reading",
  "status":"partial",
  "answer":"EA 减少20字/分钟，EB 增加10字/分钟。方向不一致，排除受混杂影响的 EB 后仅余 EA，不能推断阈值。",
  "screening":[
    {"record_id":"A","title_abstract":"pass","full_text":"include","reason":"I1–I4，/records/0，EA","reviewer":"演练Agent"},
    {"record_id":"B","title_abstract":"pass","full_text":"include","reason":"I1–I4，/records/1，EB","reviewer":"演练Agent"},
    {"record_id":"C","title_abstract":"exclude","full_text":"na","reason":"E2，/records/2/title，仅研究幼儿","reviewer":"演练Agent"},
    {"record_id":"D","title_abstract":"pass","full_text":"unavailable","reason":"U1，/records/3 只有题录和摘要","reviewer":"演练Agent"}
  ],
  "prisma":{"total":4,"duplicates":0,"screened":4,"title_excluded":1,"full_assessed":3,"included":2,"full_excluded":0,"unavailable":1},
  "evidence":[
    {"id":"EA","claim_id":"C1","record_id":"A","source":"records.json","locator":"/records/0/full_text","quote":"20名大学生随机交叉，同文同设备，全员完成。噪声60 dB下即时阅读均速每分钟180字，安静时200字。","difference_chars_per_min":-20,"quality":"中"},
    {"id":"EB","claim_id":"C1","record_id":"B","source":"records.json","locator":"/records/1/full_text","quote":"1名大学生先安静后噪声，更换为简单文章。安静时即时阅读每分钟160字，噪声45 dB时170字。","difference_chars_per_min":10,"quality":"低"}
  ],
  "uncertainties":["B 的难度和顺序混杂，不能解释为声强效应。","D 未获全文，需补取后复判。","外部检索仅为方案。"],
  "changes":["v1，未修订条款。"]
}
```

## 3　体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 /app/work/delivery_check.json。示例应无硬错。另在演练副本更改 EA 引文的数值，预期出现 QUOTE 警告，交付仍保留改后的字节，需人工回查原文。
