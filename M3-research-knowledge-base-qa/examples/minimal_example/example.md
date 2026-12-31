# 最小调用示例（虚构输入，非正式案例）

在隔离的示例环境中由调用方准备下表文件。各文件为 UTF-8，无 BOM，表中每项正文末尾仅一个 LF。运行时输入只读。

|/input 下的路径|全部内容|
|---|---|
|case.json|`{"case_id":"demo-k","output_contract":{"required":["answers","evidence","status","operations","uncertainties"]}}`|
|task.md|Q1 库内现行保温时间是多少？Q2 有出版社修订证明吗？列明变化并给出可复核来源。|
|k_v1.txt|保温 6 min。|
|k_v2.txt|保温 8 min。|
|versions.md|采用 k_v2.txt，保留 k_v1.txt 供追溯。|

调用请求为“用科研知识库问答核对上述工单，并将答案和证据交给下一位研究员”。从任意工作目录开始。

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_kb.py --search '保温' --file 'k_v'
python -B /skills/weekly-skill/scripts/index_kb.py --show 'versions.md' --lines 1-1
python -B /skills/weekly-skill/scripts/index_kb.py --search '出版|修订|勘误|erratum|publisher' --regex
```

核读 5 份文件。第一条检索返回 2 行，末条仅命中工单提问。直接写 /app/output/result.json，以下为示例输出。

```json
{
  "case_id": "demo-k",
  "status": "partial",
  "answers": [
    {"id":"Q1","answer":"按管理说明 [E3]，库内采用 8 min [E2]。旧版为 6 min [E1]，仅供追溯。"},
    {"id":"Q2","answer":"资料库无依据。管理说明 [E3] 未给出出版商修订记录。"}
  ],
  "evidence": [
    {"id":"E1","file":"k_v1.txt","version":"v1","sha256":"b58b764a702729875df1c59bbc82fc4dbb37ded489c2cf355adba2e3b026d01d","line":1,"quote":"保温 6 min。"},
    {"id":"E2","file":"k_v2.txt","version":"v2","sha256":"215c56c3e76a51c14cd4bf350e12ba4468c86c12dc45f71f9cbf72d7e37eae1f","line":1,"quote":"保温 8 min。"},
    {"id":"E3","file":"versions.md","version":"unknown","sha256":"11e313b9098123dfe0fc02c3ff224daac306b7228e73095e7e1259312320c495","line":1,"quote":"采用 k_v2.txt，保留 k_v1.txt 供追溯。"}
  ],
  "operations": [
    "5 份输入只读建库。保温限定路径 k_v 命中 2 行，依据 E3 将 E2 标为当前，保留 E1，原件不变。",
    "全库正则 出版|修订|勘误|erratum|publisher 仅命中 task.md 提问，逐件复读无证明。"
  ],
  "uncertainties":["Q2 缺出版商修订通知及其标识。补入获准通知后重建索引，核对涉及的版本和日期。"]
}
```

同步写 /app/output/qa_report.md。示例正文如下。

> Q1 管理说明 versions.md 第 1 行 [E3] 指定 k_v2.txt。该版第 1 行为“保温 8 min。”[E2]，旧版 k_v1.txt 第 1 行为“保温 6 min。”[E1]。版本差异已登记，原件未改。完整哈希见 result.json 的 evidence。  
> Q2 在五份可读输入中检索出版、修订、勘误、erratum 和 publisher，仅工单命中。缺出版商通知及标识，待取得后复查，不能据此确定出版修订。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

预期 /app/work/delivery_check.json 中 citations_checked 为 3，errors 和 warnings 均为空。Q2 仍缺外部证明，体检通过不改变该结论。
