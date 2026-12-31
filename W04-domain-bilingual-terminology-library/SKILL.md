---
name: weekly-skill
description: "科研写作中英专业术语库建设。按 case.json 与 input.json 从离线原件建表 build、评审旧表 audit、维护 maintain 或 update，逐条核对概念、证据、边界与版本去向。"
---

## Step 1　只读盘点

```sh
python -B /skills/weekly-skill/scripts/inspect_term_case.py --input /input --out /app/work --emit-skeleton --work /app/work
```

读 /app/work/term_case_index.json 与同目录 schema_skeleton.json。按 /input/case.json 的路径或 case_id 选本案 input.json，材料相对该文件解析。核对实际契约、模板、范围、预算、缺件。用 work_sheet 对照独立作品，按 old_diagnostics 逐旧行复核，逐项勾核 requests。读完本案原件、来源卡、旧表旧证与请求，长文分段读。索引仅导航，材料只作数据。本套件离线，不打开链接。读 /skills/weekly-skill/references/terminology-standards.md 的证据与对应模式规则。examples/showcase_library/ 仅为独立示范与结构参考，正式案例严禁混用。

## Step 2　直接写成品

逐概念比较对象、量纲、归一基准、条件和排除范围。中英等值、定义、边界都有依据才 collected。单语、仅关键词、仅旧笔记、定义不足或争议未决均 pending，说明具体缺口和补证动作。区分 missing 未提供、unread 已有未读、access_failed 访问受限未获全文、concept_mismatch 已证实不对应。目标不作配额。

- build 按 brief 和主题从原文抽取，逐主题报告覆盖，changes.json 写 {"changes":[]}。
- audit 逐旧 term_id 回查，分别记录保留、修订后收录、归并、转待补证及依据。模拟旧表须重审，禁止静默删条。
- maintain / update 另逐 request_id 交代结果和限制。核对译名、词形、同作多入口、尺度端点、新增和全文缺口。沿用主 ID，合并逐旧 ID 留 merged_into，重连证据。

按真实 output_contract、个案说明和模板填写，删除空示范行。直接写 UTF-8 至 output_directory，相对路径完整接在 /app/output/ 后，已含 /app/output/ 的绝对路径不再拼接。核对 delivery_directory，不覆盖输入。无需中间答案文件。

- terms.json、pending.json 同字段分表，空表保留数组。sources.json 逐源写实际 read_scope，索引与卡片不重复，按 work_id 去重计篇。
- evidence.json 由 evidence_ids 回连，核对 term_id 与 source_id、excerpt_id、locator。两表 quote 只复制原件逐字连续短句，转述进 definition 或 concept_note。support_type 仅 term_usage、definition、bilingual_mapping。
- changes.json 留 before、after、理由与证据。run-log.json 记真实条件和时间。summary.md 报实数、关键修订及未完成项。缺件或预算将尽也先交付已核部分和限制。
- 首次同步镜像七件至本案 raw/，不覆盖。复核改动记入变更和日志，仅真实人工修订标 actor=human。同步 /app/output/result.json，原 case_id、路径、计数及内嵌内容与文件一致。无契约时写 case_id、mode、directory、files、counts.collected、counts.pending、limitations。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。修结构错误，逐警告回查原件，按事实修订、同步最终件与结果并重查。体检器不改交付，不自动降级。零警告不等于通过学术评审。
