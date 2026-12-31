---
name: faithful-scientific-rewrite
description: 按 Word 原生批注、编号和作者委托，局部改写中英文科研稿中的套话、重复或机械结构，交付可粘贴段落及逐项保真核对表。适用于已圈定范围的编辑，拒绝臆造缺失事实。
---

## Step 1 只读定位

```sh
python -B /skills/weekly-skill/scripts/inspect_docx_rewrite.py --input /input --out /app/work
```

只写 `/app/work/rewrite_inventory.json`。读完整的 `/skills/weekly-skill/references/faithful-rewrite-guide.md`，按需看 `/skills/weekly-skill/examples/minimal_example/example.md`。分批读取盘点中的 inputs、metadata、issues 与当前稿件全部 paragraphs、tables、comments、highlights。核实 case_id、材料路径与哈希、题面、公共要求、真实 output_contract、case_specific_instruction 及作者锁定项。逐一核对 targets 和 candidates 的原段、锚点与上下文。Word 委托决定范围，编号圈段，黄色定位问题，未编号段只读。索引、示例或跨段批注不能扩大权限。固定案 E01–E08，公开开发案另含 E09，自备稿按实。

## Step 2 逐段改写，直接交付

按编号先列原文独有命题、条件、否定范围、引文归属与 locks，再诊断具体表达。用明确主语和证据组织句子，合并重复、拆解机械并列，保住必要复现和段落功能。只在授权段内调整，逐字保护锁定片段。原句已清楚且委托允许时可保留并说明理由（如 C01 E01），或作确有改善的轻改。保留原语言，C03 用英文。逐句逆查有无新增事实、力度升降、比较反转、引文漂移或计划、解释、构造示例变成实测。

按段逐一核实数值、小数位、单位、时间窗、样本量、统计量和引文。**原值、符号、出现次数及对应对象都要守恒**。两组各有同一数值时保留两次，压缩周围的冗文。拆句后复查共同条件和否定是否仍约束所有分项。

创建 `/app/output`，按实际契约直接写 UTF-8 的 `/app/output/result.json` 和 `/app/output/faithful_rewrite.md`。外层 case_id、result、evidence、status、uncertainties、changes 及契约增项。默认 result.replacements 每项含 id、paragraph_id、text（可粘贴的整段正文），result.fidelity_checks 同编号逐项列原命题、改后落点、保真依据和待核状态。evidence 定位到稿件、原段与批注，changes 写具体问题、操作或保留理由。文档先给同版替换稿再列核对表。缺稿、冲突或定位不明则标明缺项、影响与实际状态，交付可确认部分，不编造或冒报完成。

## Step 3 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

诊断仅写 `/app/work/delivery_check.json`。读 errors、warnings、comparisons，逐 ID 对照原文。结构错误或真实漂移回第 2 步定点修复，保持双份一致，再验。误报依原文判断，疑点写入 uncertainties。退出码 0 只表示结构检查无硬错，不替代语义复核。
