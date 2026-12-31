# 中英术语编纂与交付

## 先定落盘位置与字段

按实际 case.json 的 output_contract、本案要求和 templates 填写。下表为无额外约束时的 UTF-8 结构。左列为文件，右列用 `[]` 表示数组，`T`、`S`、`E`、`C` 表示下方的一行对象。空数组照写，勿把占位符写进产物。

| 七件 | 顶层或正文 |
|---|---|
| terms.json | `{"library_version":"…","terms":[T]}`，仅 collected |
| pending.json | `{"terms":[T]}`，仅 pending，可为 `{"terms":[]}` |
| sources.json | `{"sources":[S]}`，按入口保留定位，按独立作品统计 |
| evidence.json | `{"evidence":[E]}`，每条关联一个术语和一处原文 |
| changes.json | `{"changes":[C]}`，build 写 `{"changes":[]}` |
| run-log.json | `{"model":"","tools":[],"mode":"","network_used":false,"started_at":"","ended_at":"","material_version":"","human_edits":[],"limitations":[]}` |
| summary.md | 范围、版本、各主题覆盖、目标与实际收录和待补证数、独立文献数、关键修订及依据、逐请求结论、未完成原因与下一步 |

按顺序填这四种行。空字符串表示待填，未知值按模板留空并交代理由。

```json
{
  "S":{"source_id":"","work_id":"","title":"","language":"","url":null,"read_scope":"","excerpts":[{"excerpt_id":"","quote":"","locator":""}]},
  "E":{"evidence_id":"","term_id":"","source_id":"","excerpt_id":"","quote":"","locator":"","support_type":"","concept_note":""},
  "T":{"term_id":"","zh":"","en":"","subfield":"","definition":"","usage_boundary":"","aliases":[],"evidence_ids":[],"status":"collected","status_reason":""},
  "C":{"change_id":"","request_id":null,"action":"","term_id":null,"merged_into":null,"before":null,"after":null,"reason":"","evidence_ids":[]}
}
```

## 原文到词条

1. **分清来源。** 读本案 scope、brief 与 provenance，核对来源卡、索引和原件。保留原有作者、年份、DOI 等文献信息。按 work_id 归并，同一 source_id 的卡片与索引只列一次。不同入口可保留各自 source_id 和定位，统一 work_id。复核 work_sources 中 DOI 或题名相同的组，题名相似或 DOI 冲突不能草率合并。逐源填实际 read_scope，如关键词、摘要第几句、给定摘录或实际读过的全文。链接仅供回查。
2. **定位到句。** 从原件或明确标作原文的字段复制必要的连续片段，保留空格、标点、大小写、单位和原语言。禁拼接、翻译、纠错或插入省略号。沿用原 (source_id, excerpt_id)，对应 S 与 E 共用短句和 locator（页节、表行、摘要句序等）。情境摘要、旧证、旧笔记、题面和模板不能自证。转述仅入 concept_note 或 definition。PDF 可用本地阅读器核页，无可读文本须说明。
3. **标明支持强度。** support_type 只取 `term_usage`（仅证明用词）、`definition`（有界定或判据）、`bilingual_mapping`（原文明确对译）。两篇分别提供中英文时各留真实引文与支持类型，concept_note 互指证据 ID，说明对象、量纲、归一基准、方法和适用条件为何一致。不得将单语证据标为直接对译。关键词并列不能推出定义或对应。
4. **给写作者可用的判断。** definition 用上位概念和区分条件简述，usage_boundary 写适用情境、限制与易混反例。核对总体积与单位质量体积、表面积与比表面积、孔宽与直径的几何前提、分布的横轴与归一方式、等温线与分支或回滞特征。逐字核实阈值、单位和开闭端点，不补常识数值或机理。只在同一概念下合并单复数、连字符变体或缩写。同形异义分条，错译只留在 before。
5. **收录或补证。** 确认中英两侧、定义和边界，冲突已解才收录，status_reason 交代依据。待补证行同字段，改为 `"status":"pending"`，留可靠一侧、已核证据与原 ID，理由写清缺哪一项、影响及应补查的段落。未提供记 missing，已有未读记 unread，实际访问失败才记 access_failed，已证实概念相悖才记 concept_mismatch。无全文本身不能断言错译。

## 三种模式的交账方式

| 模式 | 逐项执行和复查 |
|---|---|
| audit | 将 old_term_ids 与旧证逐行对照。每个 ID 都有 C，含保留、修订、合并和转待补证。旧笔记无独立学术依据即转待补证。保留旧库来源、版本及继承范围，产出新版本。 |
| build | 按每个主题从语境提候选，先排重再给稳定 ID。仅见关键词的候选待补。完全无材料时可交空表并列缺件。说明实际阅读范围及未达目标的原因。 |
| maintain / update | 沿用 audit，再逐 request_ids 写 C 和摘要。核孔容所指，追溯词形合并，列明重复入口与独立计数，核孔宽数值口径，尝试新增回滞环，说明全文限制具体影响了哪些结论。按实际请求记完成、部分完成或无法执行及原因。 |

每个 C 用唯一 change_id，按需对应 request_id。before 保留旧值，after 取最终值，优先整行。修订沿用原 term_id。合并时每个被并 ID 各写一行，term_id 填旧 ID，merged_into 填仍存在的主 ID，after 指向主行内容。重连有效证据，原文或所指变了分配新证据 ID。新增用未占用 ID、before=null。来源级请求可用 term_id=null，记录涉及的来源和前后状态，未改也写理由。证据只引用本版可核的 ID。

## 同一份数据生成各表

- 先查 T 的 evidence_ids 与 E 的 term_id 双向一致，再按 (source_id, excerpt_id) 回 S 和原件。T 在两张表间唯一且互斥。逐个旧 ID 查去向，逐请求核结果。不要用整理者收录代替评审状态。
- run-log 记录实际模型及可见版本、实际工具、输入模式、材料版本、网络使用、带时区的真实起止时间和限制。不可知项明示未知。首版七个文件分别复制到本案 raw/，不递归，不覆盖。后续改动保留时间、理由、前后和依据，人工改动单列 actor=human。
- output_directory 相对 /app/output 保留全部层级，绝对目录遵契约。另写 /app/output/result.json。优先逐字段满足真实契约，未规定时写 case_id、mode、directory、files、counts、limitations。directory 为相对输出根的目录，files 将七个文件名映射到含目录的相对路径，counts.collected 与 counts.pending 取两表长度，counts.works 按独立作品计。内嵌表从同一数据生成。
- 复查报告只提示可机械检查的问题，概念对应、同义关系与证据力度仍要读原件。需要完整字段联读时见 [最小演练](../examples/minimal_example/example.md)，勿套用演练值和时间。
