---
name: faithful-scientific-rewrite
description: 按 Word 编号、高亮、原生批注与作者委托，改写中英文科研论文、方案或报告中已圈定的套话、重复和机械结构，保住事实、证据与语气，交付整段替换稿和逐段保真核对表。
---

## Step 1 只读定位

```sh
python -B /skills/weekly-skill/scripts/inspect_docx_rewrite.py --input /input --out /app/work
```

只写 `/app/work/rewrite_inventory.json`。先读 `/skills/weekly-skill/references/faithful-rewrite-guide.md`，按需看 `/skills/weekly-skill/examples/minimal_example/example.md`。查 inputs、metadata、issues，核实 case_id、材料哈希、公共要求、output_contract、case_specific_instruction。按 sequence 分批读当前稿全文、表格、批注和高亮，再逐号用 targets、candidates、context 对回原段和作者锁。固定案 E01–E08，公开开发案另含 E09，自备稿按实。Word 委托划界，编号圈段，黄色定位病句。未编号段和只读表不动，索引、示例或跨段批注不扩大权限。

## Step 2 逐段改写，直接交付

先列每段独有命题、证据来源、条件、例外、否定范围及 locks。指出哪处妨碍理解，再改整段。空泛起手换成具体对象，机械过渡改用真实关系，名词堆改成动作，删拔高并合并重报，对称排比按证据分组。保留必要分项。若已简洁准确、无明显病灶且委托允许（如 C01 E01），判“保留原文”，给出原段全文和具体理由，勿硬换同义词。

沿用原语言，C03 用英文。把成稿放回上下段连读，衔接只在本段内调。逐句双向核对原稿，锁定片段逐字不动。数值、精度、单位、统计量、符号、引文须逐项保住次数、对象和落点。核实比较方向、共同条件与论断强弱，计划、解释、构造示例不能写成实测。

方案稿分清阶段门槛和待冻结值。生态稿逐性状配对方向与基准，单查种子质量例外和零模型。研讨课稿分开自述与互动序列，逐条核对作者年份和外推边界。只采用当前稿实际给出的信息。

创建 `/app/output`，直接写 UTF-8 的 `/app/output/result.json` 与同版 `/app/output/faithful_rewrite.md`。外层 case_id、result、evidence、status、uncertainties，按契约增补字段，默认另列 changes。evidence 逐号定位文件、原段和批注。result.replacements 每项含 id、paragraph_id、text（可粘贴整段）。文档先给替换稿，再给与 result.fidelity_checks 对应的六栏核对表。

1. 编号及原段号
2. 原句 → 替换稿或保留决定
3. AI 特征诊断与策略或保留依据
4. 数值、单位、引用、术语及归属核对
5. 认识论力度、计划与已完状态核对
6. 邻段与只读表边界确认

逐项写实，标明待核项。缺稿、定位不明或冲突时交付可确认部分，说明缺项、影响与实际状态，不补造。

## Step 3 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 `/app/work/delivery_check.json` 的 errors、warnings、coverage、comparisons。逐号查缺漏、锁定差异、残留套话和越界，确有问题回第 2 步同步修正再验，疑点记入 uncertainties。退出码 0 只表明结构无硬错，仍须回读原文判断语义。
