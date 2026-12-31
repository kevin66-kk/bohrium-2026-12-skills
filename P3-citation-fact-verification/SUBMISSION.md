# 引用与事实核验 · challenge-cbe96f01

## 好任务

审稿人需要知道哪句话由哪篇文献、哪一版、哪一页支持。核对书目后还要回答三个问题。被引原文是否保留了正文所说的对象、范围与因果强度？摘要与表图能否用相同分母复算？哪些判断因缺少原件或出版记录只能留待复核？本 Skill 为每条发现保留证据、严重度和可直接实施的修改，也说明哪些表述值得保留。

## 好作品

从 [SKILL.md](SKILL.md) 进入，先读个案任务与 `/input/case.json`。Python 3.9+，核心仅依赖标准库。PDF 按 PyMuPDF、pypdf 顺序尝试，安装条件和离线限制见[资源清单](environment/resources.yaml)。运行无需网络或凭证。

1. 在任何工作目录以绝对路径索引主稿、补充材料与被引原件。只在工作区保存带物理页、行、章节、文件哈希的全文索引及信号。先查选稿警告，再看正文与书目双向对账、配对依据、未找到原件的条目、跨节数值和声明位置。

```sh
python -B /skills/weekly-skill/scripts/index_citations.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_citations.py --out /app/work --signals source_pairs,missing_sources,cross_section
```

2. 依[判据](references/citation-audit-rubric.md)逐项核查事实、引文、方法、统计、论证与规范。按子主张并列双方原句与坐标，区分完整支持、部分支持、不支持或矛盾、证据不足待核。直接按真实 `output_contract` 写 `/app/output/result.json` 和审查报告。保留原案标识、证据边界、未查原因和实际变更。
3. 只读体检，诊断写在 `/app/work/delivery_check.json`。JSON、案例标识缺失、必填字段缺失或占位、声明类型冲突等硬错误返回 1。短引、严重度、离线越界、枚举与高置信线索漏答只提示复核。修正实际问题后重跑。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

可复跑[合成微稿](examples/minimal_example/example.md)。配对优先使用 DOI 或题名、作者、年份组合，单凭文件编号仅列候选。自动命中不能证明语义支持。扫描页无内置 OCR，复杂多栏、同名作者、多版本和图像表格需回查原件。无材料时记录缺口，当前出版、更正与撤稿状态须人工核实。

## 好效果

以下为离线合成输入实测。未运行平台案例或基础 Agent 对照，不能推断正式分数。

- 同一微稿和同一份含错误的交付文件分别运行本地旧版与本版脚本。正文共 5 处标记，旧版识别 4 处，本版识别 5 处，找回上标后未被引候选从第 5、6 条缩至第 6 条。两版均找到孤立号 99，本版另列出 1 份匹配原件、5 条缺件和摘要 80 与表 1 的 78。体检从 0 条警告变为 4 类，分别提示拿主稿充作源句、声称已外查、漏答孤立号与重复条目。两版均未改写交付文件。
- 另一次独立试审覆盖 7 条引文与 3 项内部核查。五类失真中，方向反转、综述冒充实验、相关写成因果和引错文献判不支持或矛盾，漏写涂层限定判部分支持。另有一条完全支持、一条缺件待核。样本量冲突保留两端，利益冲突声明与设计边界通过。18 处短引核查无警告，交付状态保留 partial。
- 包内示例实测命中 9 组短引。离线回归还覆盖多页 PDF、空页及解析器回退、同年文献消歧、嵌套契约、交付文件内容和修改时间不变。语义结论由审查者结合原件裁决，脚本负责定位与诊断。
