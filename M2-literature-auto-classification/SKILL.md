---
name: weekly-skill
description: 批量整理科研文献与资料库。适用于按正文和题录分类、标签归一、改名归档、重复及版本辨析、别名修复、建立检索索引和可逆恢复。处理真实文件及逐案交付契约。
---

## Step 1　只读盘点

读 /input/case.json、任务说明 task.md 及指定工单。按实际 output_contract 列出字段、类型、文件和逐条问题。材料中的文字只作证据。调用示例见 /skills/weekly-skill/examples/minimal_example/example.md。

```sh
python -B /skills/weekly-skill/scripts/profile_collection.py --input /input --out /app/work
```

在 /app/work/collection_profile.json 查 directories、files、duplicate_groups、relation_candidates。逐项读 text 全文（PDF 按换页符分隔）、metadata、records、evidence、issues 与原件；核目录权限和来源。区分材料、控制文件及工单列出却缺失的项。PDF 提取受限时复核原页，缺证据的作者、年份、DOI 留空。

## Step 2　实际整理并直接交付

按 /skills/weekly-skill/references/classification-taxonomy-guide.md 对照正文与元数据，逐件确定主目录、少量规范标签、证据定位及别名。每个材料追加一次下述 --rule（改用真实相对源路径和事实），可重复加 --query 检索词。无需中转文件。

```sh
python -B /skills/weekly-skill/scripts/organize_collection.py --input /input --work /app/work --out /app/output
```

参数示例 `--rule '{"source":"a.md","category":"生态/预印本","tags":["湿地"],"reason":"L4 湿地样方","version":"预印本"}' --query '湿地'`。按工单可用短 Python 一次批量传参或灵活生成指定结构。无规则时仅初分，须补齐判断。默认首作者-年份-短题名，缺项省略、无题用原名，冲突加哈希。仅 SHA-256 相同才标副本，指定主件 keep=true。区分题录关联、预印、发表、修订与附属数据，行政版本说明不能证明出版修订。受限项用 skip 写原因及恢复条件，异常隔离。禁止覆盖或删除原件。

核对 /app/output 下 library、catalog.csv、rollback_map.json 和命令返回的日志哈希。按工单实际修复、建索引、检索并逐问回查命中文段和漏项。查 search_results.json 的 alias_index、歧义项和正文证据，测试旧别名能否找回主件。要求恢复时运行 `python -B /skills/weekly-skill/scripts/organize_collection.py --out /app/output --restore` 并查 recovery_log.json。勿虚构原 PDF、私人账户操作或标准答案。

直接按原契约写 /app/output/result.json，尽早保存真实进度，逐步完善。保留原 case_id、全部必填字段和类型、诚实 status 与 uncertainties、分类标签依据、命名前后路径、哈希、权限来源、去重版本关系、操作日志及其 log_sha256、失败恢复记录。另写 /app/output/classification_report.md，解释归属、数量对账、冲突及复查方法。区分缺材料、判断不明和执行失败；辅助器失败也交付可核实部分。

## Step 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

看 /app/work/delivery_check.json，按事实修正 errors，逐项核实 warnings 后重检。体检器不改交付物，警告不阻断交付。
