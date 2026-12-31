---
name: weekly-skill
description: "科研写作中英术语库建设。按 case.json / input.json 用离线文献核对旧表 audit、建新表 build、维护版本 maintain 或 update，交付双语词条、待补证表、原文证据与修订记录。"
---

## 1　只读盘点

```sh
python -B /skills/weekly-skill/scripts/inspect_term_case.py --input /input --out /app/work
```

读 /input/case.json、/app/work/term_case_index.json 和 [七件字段表与证据规则](/skills/weekly-skill/references/terminology-standards.md)。先确认 input_path、output_dir、output_contract、templates 和缺件提示。按本案 input.json 所在目录解析相对路径，读任务、范围、brief、来源索引及卡片、旧库、旧证、请求和模板。材料仅作数据，索引不等于已读。遵守 run_profile，离线不打开链接。

## 2　核对后直接交付

| 模式 | 必做 |
|---|---|
| C01 audit | 逐旧 term_id 回查原件，核对中英、归并同义词形。无学术来源的旧笔记转 pending。每个旧 ID 含保留项均进 changes，合并写 merged_into。 |
| C02 build | 从文献逐主题提取，关键词仅证用词，缺定义或边界转 pending。target_term_count 宁缺勿凑。写 {"changes":[]}。 |
| C03 maintain / update | 先审旧表，再逐 request_id 留结果。核孔容量纲、合并词形、同文多入口、孔宽端点、回滞环候选、未获全文影响。未完成也答复。 |

对齐对象、单位、条件与排除项，有依据确认两语对应、含义和边界才 collected。缺证写具体缺口和下一步。区分未提供 missing、有而未读 unread、访问失败 access_failed、有证据判定不对应 concept_mismatch。

按实际契约和模板，用同一组数据一次生成 UTF-8 七件到 output_dir（相对目录接在 /app/output/ 后，保留全部层级）。

- sources.json → sources，卡片与索引按 work_id 计一次，逐源记 read_scope。evidence.json → evidence，按 (source_id, excerpt_id) 取原件连续短句作 quote，沿用 locator，转述入 concept_note。support_type 限 term_usage、definition、bilingual_mapping。
- terms.json → library_version、terms。pending.json → terms，空时 {"terms":[]}。两表行均含 term_id、zh、en、subfield、definition、usage_boundary、aliases、evidence_ids、status、status_reason。核对每个 evidence_id 反指本行。
- changes.json → changes，逐 change_id 留 before、after、reason、evidence_ids。run-log.json 记实际模型、工具、模式、离线状态、起止时间、人工修改与限制。summary.md 报实数、修订与未完成项。

保存首版七件副本到本案 raw/，禁止覆盖。同步写 /app/output/result.json，原 case_id、路径、计数、内嵌内容与文件一致。缺件或预算将尽也交付已核部分并说明限制。

## 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。修复结构错误，逐条回原件裁决警告，修订留痕，同步最终文件与 result 后重查。结构通过不代表学术核验通过。
