---
name: weekly-skill
description: 科研编辑复核已标注的疑似 AI 式表达。按 Word 批注、高亮、表格与候选清单逐项判断应修改或应保留，提供可回查依据与处理边界。用于语境判别，不做全文润色或作者身份鉴定。
---

## Step 1 只读盘点

```sh
python -B /skills/weekly-skill/scripts/inspect_docx_candidates.py --input /input --out /app/work
```

读取 /input/case.json 的实际指令与 output_contract、当前案 input.json、共用说明、Word 作者要求、锁定区和候选清单。盘点只写 /app/work/candidates_index.json。先看 case_id、files、warnings、candidate_ids，再按编号读取 candidates 的 labels、anchors、contexts、group。长稿分段读 documents 全文，勿凭终端截断内容下结论。P 号含表内段与空段，位置为原文字符左闭右开区间。

逐项核对批注原文、清单、颜色和表格。以明确编号为准，批注内部数字不是候选号。复查 unassigned_highlights 与冲突，勿按次序猜号。candidate_groups 的 paragraph_anchor、members 和 Word 说明共同定界；首项标号统领同段各项，通读全组，只判一次。

## Step 2 逐项判别并直写

读 /skills/weekly-skill/references/context-judgment-criteria.md。先说明实际句法位置和语境功能，再检验只去掉被标表达会损失什么。段内枚举不等同连续段首排比。保护有效定义、否定、条件、转折、方法次序、必要导航及证据边界；清理空泛包装、无据排序或越过研究设计的推论。跨节核对方法、结果、局限与结论。禁止见词即改、扩项、补造事实或给出替换句和改写稿。

创建 /app/output，按本案契约直接写 UTF-8 的 /app/output/result.json 与 /app/output/context_judgment.md。以同一批判断生成可读表，注明案号、来源、状态和限制。遵守所有额外必填字段、类型和层级。无更细规定时用以下结构。

- 外层 case_id、result、evidence、status、uncertainties。外层依据记录来源、定位和范围，不能代替逐项依据。
- result 为数组，每个输入编号恰一条，六项为 candidate_id、feature、judgment、context_function、evidence、direction。judgment 只能是“应修改”或“应保留”。逐项 evidence 用含 source、location、quote 的对象数组，逐字短引锚点及决定性上下文。修改只指明清理对象和不可丢信息；保留说明保护原则和禁改边界。字段示例见 /skills/weekly-skill/examples/minimal_example/example.md。
- 完整且可核验才报成功。缺件、冲突或无法定位时先回查原件；仍无依据则在 uncertainties 列明受影响编号、缺项和影响，status 按契约报部分完成、无法判断或失败及原因。不得以第三种结论充数。

## Step 3 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。退出码 1 表示 JSON、必填或占位错误；逐条复核 warnings，尤其核对编号集合、组内成员、短引与表格一致性。确有错误时回到第二步修正并重检，体检器不改交付。按 /skills/weekly-skill/environment/resources.yaml 留存运行信息。
