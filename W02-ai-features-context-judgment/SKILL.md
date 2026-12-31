---
name: weekly-skill
description: 科研编辑复核脚本已标出的疑似 AI 式表达。按 Word 批注、高亮、表格和清单逐项判别应修改或应保留，给出语境依据及处理边界。禁做全文润色、改写和身份鉴定。
---

## Step 1 只读盘点

```sh
python -B /skills/weekly-skill/scripts/inspect_docx_candidates.py --input /input --out /app/work
```

读 /input/case.json 实际指令与 output_contract、当案 input.json、共用要求及原件。盘点只写 /app/work/candidates_index.json。先查 case_id、case_revision、files、materials、warnings。长稿按编号分读 documents 全文，勿凭终端截断判断。P 号含表内与空段，字符区间左闭右开。

## Step 2 逐项审理并直写

读 /skills/weekly-skill/references/context-judgment-criteria.md。每个编号走完四步。

1. **定位与核组**。交叉核对 candidate_ids、labels、anchors、未绑定高亮与清单。批注内部数字不能当候选号，不猜号、不扩项。按 candidate_groups 的 group 段锚、成员和 Word 说明通读各项，首标统领全组，只判一次。查 author_requirements、locked_ranges 与作者原话。先核锁定边界，无明确授权绝不主张改动。
2. **功能与跨节查证**。读 contexts 本段及前后各两段，按 section_outline、design_and_boundary_cues 回查方法、结果、局限、伦理和结论。写明连接、限制或推断的具体对象，特征只述所见，表层触发不等于正式命中或编辑问题。
3. **最小删去消融**。仅在心中去掉高亮，其余实词不动。定义或术语、因果强度、样本与临床适用范围、测量互证、方法先后或分项导航、否定例外和伦理约束会损失什么？复核研究设计能否支持现有主张。
4. **二元裁决**。应保留须说明删弱的具体误读、保护原则和禁改边界。保护有据解释和必要段内枚举，同段序数不等于连续段首排比。应修改仅指明清理对象与须保留的事实、条件和界限，识别零信息连接或拔高、无据排序、从观察关联直推强处方或必然因果。双向复查，严禁输出替换句或改写稿。

创建 /app/output，按实际契约直接写 UTF-8 的 /app/output/result.json 与 /app/output/context_judgment.md，遵守额外必填和层级。默认如下。

- 外层 case_id、result、evidence、status、uncertainties。外层 evidence 每稿列 source、实际 sha256、location。
- result 数组每个冻结 ID 恰一条 candidate_id、feature、judgment（仅“应修改”或“应保留”）、context_function、evidence、direction。逐项 evidence 用含 source、location、quote 的对象数组，分引锚点和决定性上下文，跨节须列远端逐字短引。由同一数组生成六列表，注明案号、总数、状态、限制，每稿单列“来源 路径 SHA-256 摘要”。见 /skills/weekly-skill/examples/minimal_example/example.md。
- 缺件、冲突或无法定位先回查，仍缺依据则在 uncertainties 列受影响编号、原因和影响，status 如实报部分完成、无法判断或失败。不得编造或用第三标签凑数。完整可核才报成功。

## Step 3 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。退出 1 核对 JSON、必填、二元、覆盖或占位错误。逐条复核 warnings，优先排除严重误伤。确有错误回第二步修正并重检，体检不改交付。按 /skills/weekly-skill/environment/resources.yaml 留存 /app/work/run.json。
