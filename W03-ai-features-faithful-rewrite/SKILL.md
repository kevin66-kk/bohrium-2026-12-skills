---
name: faithful-scientific-rewrite
description: 按 Word 编号、黄标和批注改写中英文科研稿，重组套语、重报与机械排比，保护事实、研究状态、引文归属和论断力度，交付可粘贴整段与逐号保真核对表。
---

## 1 只读定位

```sh
python -B -S -X utf8 /skills/weekly-skill/scripts/inspect_docx_rewrite.py --input /input --out /app/work
```

通读索引与 /skills/weekly-skill/references/faithful-rewrite-guide.md。显示截断则分段读全 /app/work/rewrite_index.json。核实 case_id、files 哈希、inputs、special、contract、issues。按 Word 委托把 targets 对回原段、批注、黄标、锁定表及上下文。固定案 E01–E08，开发案另有 E09，自备稿按实。仅改授权编号段，黄标定位问题，段内可调衔接。表格和未编号段只读，逐字锁不动。

## 2 逐段重写

读出本段要回答的问题。圈出每句独有的条件、对象、证据与限制，核读 fidelity_anchors 原句。批注里的解释或举例未经授权不写入正文。由具体动作或发现起笔，重排主干，合并同义重报，拆开不同证据，删净空泛拔高。接回上下段，若只换了近义词或还需读者猜比较对象，重写。

- 方案按步骤、启动条件、拟验问题及验收值何时冻结写，待验不写成达标。获准且已清楚的首段（如 C01 E01）逐字交回，在表中注明授权和“原文已直接交代路线与未开展状态，无冗余包装，原样保留”。
- 实证逐性状核对组别、方向、显著性与种子质量等例外。分清组间比较与零模型基准。机制保留原推测力度。
- 英文用简洁期刊散文，C03 全英文。分开研究方案、构造示例、访谈自述与实际互动序列。按原样本与场景限定推论。

原稿与成稿双向逐项核对数字、单位、术语、前提、否定和因果。每条引文紧随原主张分句，合句后逐条回读。

用同一组记录生成 UTF-8 的 /app/output/result.json 与 /app/output/faithful_rewrite.md，按需建目录。交 case_id、result、evidence、status、uncertainties。按 /skills/weekly-skill/examples/minimal_example/example.md 逐号配齐三项。

- result.replacements 写 id、paragraph_id、text。整段可直接粘贴，不夹编号标签、评语、批注、删改痕迹或省略号。
- result.fidelity_checks 一段一行，写编号、结构改动或保留理由、锁定事实与状态、引文落点与证据边界、具体删冗、未报告或待复核项。
- evidence 给文件、段号和原文短引。缺件或冲突仅交可确认部分，注明影响。

## 3 只读体检与留档

```sh
python -B -S -X utf8 /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --work /app/work
```

回查 errors、warnings，确有问题才同步修正并复验。无告警仍须核对语义。按手册与 /skills/weekly-skill/environment/resources.yaml 在 /app/work/run_record.json 留存实际输入输出 SHA-256、设置、过程、诊断与最终状态。
