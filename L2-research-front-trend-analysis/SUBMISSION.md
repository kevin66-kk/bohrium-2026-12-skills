# 研究前沿与趋势分析 · L2

版本 1.0.0，适用赛题 challenge-073af7d3。入口为 `/skills/weekly-skill/SKILL.md`。

## 好任务

研究组决定是否跟进一项方法时，需要知道它何时出现、在哪些对象上得到验证、什么条件下会失效。跨库导出的同一篇论文可以制造产出高峰，换名可以制造新主题，验证条件变化又会让两个结论看似相反。只看热词与总被引，很难据此安排下一次实验。

本作品面向给定资料范围内的趋势分析、综述筛选和受约束的选题评估。交付应能让另一位研究者从研究 ID 重算每个分母，从一句原文查回代表作和研究空白的依据。覆盖范围止于实际获得的原件和已执行步骤。未执行的数据库查询与实验均列为方案。

## 好作品

将本目录原样安装到 `/skills/weekly-skill`，使用 Python 3.9 及以上标准库和具备读写文件能力的 Agent。无需联网、额外安装或作者目录。脚本、方法与虚构示例随包提供。路径和使用条件见 `/skills/weekly-skill/environment/resources.yaml`。

1. 将实际 case.json、task.md 和获授权的原材料置于 /input。执行下方第一条命令，核对摘要与输入清单。脚本遍历子目录，支持文本层 PDF、CSV/TSV、JSON/JSONL、BibTeX、Markdown 和纯文本。在工作目录生成 trend_corpus.json，保留来源、分页文本、元数据、日期候选、重复关系、题名词与关键词共现、处理告警。初步年计数只供查错。
2. Agent 读原件和 `/skills/weekly-skill/references/trend-analysis-standards.md`，确定问题、筛选协议和纳排，填写逐条证据矩阵，裁决版本与术语。在短 Python 中复用 tabulate 按独立研究统计，报告换口径、删一篇或改分窗的影响。以实际 output_contract 直接写 /app/output/result.json 及 /app/output/trend_analysis.md，逐步补全。每项判断须带证据与边界，诚实报告状态、缺失、未决和改动。
3. 执行第二条命令。体检只在 /app/work/delivery_check.json 记录结果。非法结果 JSON、缺 case_id 或明确必填字段、占位和类型冲突才判硬错。年份、引文、冲突、范围和越界风险由 Agent 回原件复核。修正后再查，已有交付始终保留。

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

完成第 2 步后执行

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

自查可从 `/skills/weekly-skill/examples/minimal_example/example.md` 的虚构四行表开始。检验同一研究在在线年与见刊年之间移动后，两年窗成员和主题份额是否一起改变。迁移领域时重建检索词块、定义与排除语境、分窗依据和代表作口径，记录修订版本并全量复算。

**适用边界**　PDF 按内容流解析，不含 OCR。加密、扫描、复杂分栏或缺字的页需核原件。未标明的年份单列，不据正文历史年份补值。非标准题录、附件关系和同名作者可能误分，需逐一复核。大语料按源和页分批审读。无法访问或预算不足须保留已核部分并报告未审范围。为空时核查路径、格式和纳排，禁止宣称没有研究。体检器支持常见字段表和基础 JSON Schema 结构，不能替代对自由文本约束、复杂组合类型、引文语义或因果关系的人工判断。

## 好效果

在本地动态构造的 2019–2025 年混合格式样例中，9 份来源含 10 条题录。直接数导出行会把 2021 年算作 2 条。识别大小写与 URL 形式不同的相同 DOI 后，保留 9 条，年度计数依次为 1、1、1、2、2、1、1。将一篇在线发表于 2022 年、见刊于 2023 年的基准工作改按见刊年计，两年计数由 2、2 变成 1、3。说明日期口径足以改变表观增长，样本无法证明领域拐点。

离线测试还检查了双页 PDF、长文末尾证据、同义标签、空窗、冲突材料、伪引与虚构年份、缺字段和坏文件。体检前后交付内容与修改时间保持一致。这是合成数据上的可复算校验，尚无正式案例对照、节时比例或平台分数。
