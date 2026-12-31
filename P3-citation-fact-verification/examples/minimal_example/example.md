# 最小离线示例

以下稿件、来源与输出均为合成示例，仅演示接口。

## 在 `/input/` 放置四个文本文件

`task.md`

```text
逐项核对引言中的引用支持。给出双端定位、短引、严重度依据及最小修改。
```

`case.json`

```json
{"case_id":"demo","manuscript":"paper.md","output_contract":{"required":["case_id","status","findings","sources","changes","uncertainties"]}}
```

`paper.md`

```text
引言
延长照明必然提高产量[1]。
参考文献
[1] 罗青. 温室照明与产量的观察记录. 2020.
```

`ref1.md`

```text
温室照明与产量的观察记录
罗青 2020
结果
照明时长与产量正相关，未控制温度差异。
```

## 调用

```sh
mkdir -p /app/work
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work
mkdir -p /app/output
```

按[判据](../../references/citation-audit-rubric.md)读双方原文，直接写出两份文件。

`/app/output/result.json` 示意

```json
{
  "case_id":"demo", "status":"completed",
  "findings":[{
    "id":"C1", "ref_id":"1", "finding_type":"claim_overstatement",
    "support_verdict":"unsupported_or_contradicted", "severity":"major",
    "manuscript_location":"paper.md#p1:L2", "manuscript_quote":"延长照明必然提高产量[1]。",
    "source_location":"ref1.md#p1:L4", "source_quote":"照明时长与产量正相关，未控制温度差异。",
    "rationale":"引言将观察关联写成必然因果。原件结果未排除温度混杂，核心推断不成立。",
    "actionable_revision":"改为“照明时长与产量呈正相关，尚未控制温度差异[1]。”"
  }],
  "sources":["paper.md#p1:L4","ref1.md#p1:L1-L4"],
  "changes":["核对所附原件并给出替换句，未改稿。"], "uncertainties":[]
}
```

`/app/output/citation_audit_report.md` 示意

### [C1] 引言因果夸大 · major

`paper.md#p1:L2` “延长照明必然提高产量[1]。” 对照结果 `ref1.md#p1:L4` “照明时长与产量正相关，未控制温度差异。” 温度混杂使核心因果推断缺乏支持。改为“照明时长与产量呈正相关，尚未控制温度差异[1]。”

## 复验

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```
