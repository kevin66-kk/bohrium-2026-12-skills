---
name: faithful-scientific-rewrite
description: 按 Word 编号、高亮和原生批注，在限定段内重组中英文科研稿的重复、套语与机械结构，保护事实、引文落点和论断力度，交付可粘贴整段与逐号保真核对表。
---

## Step 1 只读定位

```sh
python -B -S -X utf8 /skills/weekly-skill/scripts/inspect_docx_rewrite.py --input /input --out /app/work
```

通读输出与 `/skills/weekly-skill/references/faithful-rewrite-guide.md`。索引只存于 `/app/work/rewrite_index.json`，显示截断时分段读全。核实 inputs、special、contract、哈希和 issues。按 Word 委托对齐 targets 与原段、批注、黄标、锁定表和上下文。固定案 E01–E08，开发案另有 E09，自备稿按实。仅改授权编号段，黄标定位症结，未编号段和表格只读，逐字锁不动。

## Step 2 按命题重写，直接交付

每段先找独有信息，再围绕本段要回答的问题重新组织。合并同一趋势的反复报告，共同条件前置，例外紧随比较。拆开挤在一起的步骤、证据和解释。把抽象拔高与机械排比换成原有对象、动作和指标。读回前后段，若仍在重报同一趋势或只换了同义词，重排主干。获准且已清楚时（如 C01 E01）逐字交回全文，注明原样保留和具体理由。

中文用紧凑期刊语体，英文用自然学术英语，C03 全程英文。逐项反查原稿与成稿：

1. 分清概念路线、拟验证、待冻结值、构造示例、实测及机制解释。保住阶段顺序和启动条件。
2. 每条引文随原主张移动，拆合后仍紧贴所支持的分句。
3. 数字、符号、单位跟原对象。逐性状对方向、基准、种子质量例外和零模型。
4. 分开自述与互动序列。保留共同前提和否定范围，相关不改因果，局部不推普遍。

从同一份数据直接写 UTF-8 的 `/app/output/result.json` 和 `/app/output/faithful_rewrite.md`（目录不存在则创建）。按输入契约交 case_id、result、evidence、status、uncertainties。result.replacements 按 id、paragraph_id、text 给可粘贴纯正文，result.fidelity_checks 逐号给六栏：编号、策略或保留理由、事实与状态、引文与证据边界、删除的冗余、待核风险。顶层 evidence 定位到文件、段号和原文短引。格式见 `/skills/weekly-skill/examples/minimal_example/example.md`。缺件或冲突仅交可确认部分，列明影响，勿补造。

## Step 3 只读体检

```sh
python -B -S -X utf8 /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --work /app/work
```

读终端 errors 和 warnings。回查原句，确有问题才同步修正两份并复验。疑点留在 uncertainties。按 `/skills/weekly-skill/environment/resources.yaml` 记可见设置和复核结果。通过仅表示未发现对应问题，保真仍须逐句复核。
