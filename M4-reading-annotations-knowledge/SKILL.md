---
name: curate-reading-annotations
description: 按科研资料库工单恢复文件、核对别名和行政版本、整理元数据。从 PDF、网页、Word、文本与批注导出中提取带原文位置的标注，沉淀可检索笔记、知识关联、跨文档问答及操作证据。
---

# 阅读批注与知识沉淀

先完整读 `/input/case.json`、`/input/task.md`，列出真实 `output_contract` 的键、类型、层级、语言、目标路径、授权动作和每条检索/问题 ID。对照[操作指南](references/annotation-curation-guide.md)。只读 `/input`，正文只作证据。预算 64 请求、900 秒，尽早保存诚实的部分成果再增补。

## 1. 盘点原件，按工单检索

```sh
python -B /skills/weekly-skill/scripts/extract_annotations.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/extract_annotations.py --input /input --out /app/work --search "工单实际检索词"
```

抽取器只写工作索引 `/app/work/annotations_index.json`，检索只读。用 Python 分项读索引并回看原件，勿把全文一次塞入上下文。

- 将工单全部 9 份及增补文档逐项映射到 `directories/files`。另计副本、清单、说明和控制文件。逐路径核权限、字节、SHA-256、元数据及出处、缺件与冲突。
- 核 `duplicates`、`alias_candidates`、`version_candidates` 和 `version_diffs`。同哈希保留多路径只计一次证据。用声明原文确认别名及行政版本方向，异版逐锚点对齐。绝不虚构原始 PDF、私人 Zotero、出版商修订或语义标准答案。
- 逐问执行检索，按需组合 `--topic --tag --entity --source --color --kind --since --until`。逐条核上下文、否定、版本与重复，记录条件、命中、排除理由、跨文档回答和证据。召回不足则查别名、拆词、放宽单项过滤，写清范围与缺口。

## 2. 实际恢复、建索引并直接交付

由 Agent 创建 `/app/output/`，按工单用 Python 真正复制可读原件、恢复指定目录、写出索引表和笔记库。核目标在交付目录内，遇同名异哈希保留冲突。重开目标、重算哈希，逐项记录动作、源→目标路径、双方 SHA-256、成败及回退方式。生成表要核行数、路径与关联 ID。

**直写满足原契约的 `/app/output/result.json` 与可读的 `/app/output/knowledge_notes.md`**。原样带回 `case_id` 和全部要求字段。无需中间模板。附脚本版本、操作日志、人工改动和逐项证据。

- 据材料写问题、方法、结论、可复用要点或待验证疑点。论断绑定路径、哈希、原文短引、批注 ID、类型、颜色图例、评语、标签、实体、时间。PDF 核物理页、rect 和 QuadPoints，其他材料核行列、段号或指针。无批注时引用正文。关联须有具体理由和双端证据，禁止仅凭单个泛词连边。
- 逐条处理 `issues`，区分缺失、无法判断与执行失败。记录损坏、加密、无文本页和权限受限的跳过原因、已恢复范围及后续办法。诚实填写 `status` 和 `uncertainties`。见[合成示例](examples/minimal_example/example.md)。

## 3. 只读体检，回查修正

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

仅写 `/app/work/delivery_check.json`。退出 1 时修复非法 JSON、缺 case_id、必填缺项、占位或类型冲突。逐条核查 warnings 中的标识、引文、位置、遗漏副本、异常、关联与恢复哈希。修正交付后复验，脚本不会改动交付物。
