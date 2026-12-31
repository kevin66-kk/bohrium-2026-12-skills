# 研究前沿与趋势分析 · L2

赛题 `challenge-073af7d3`，版本 2.0.0。入口为 `/skills/weekly-skill/SKILL.md`。

## 好任务

研究组要决定一项方法是否值得跟进，常遇到三类误读。多个数据库导出的同一篇论文会制造年度高峰。同一方法换名会显得突然兴起。验证条件变化会让两篇论文的结果看似矛盾。尤其在文献少、时间紧、预算固定时，研究者需要知道哪个结论会随一篇文献、一年边界或一个失效条件而改变。

本 Skill 面向已获授权的论文、短报和多源题录。交付让读者从研究 ID 重算趋势，追溯阶段变化与代表作，核实冲突和空白的依据，再判断拟议方案能否满足限制。分析范围止于实际读到的材料和已执行的步骤。

## 好作品

将本目录原样安装到 `/skills/weekly-skill`。运行脚本只用 Python 3.9 及以上标准库，无需联网、安装第三方包或配置凭证。路径和权限见 `/skills/weekly-skill/environment/resources.yaml`。由可读写文件的 Agent 执行以下三步。

### 1　只读盘点

把真实 case.json、task.md 与材料放在 /input。读任务和契约，运行

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py --input /input --out /app/work
```

遍历子目录，处理文本层 PDF、CSV/TSV、JSON/JSONL、BibTeX、Markdown 和纯文本。/app/work/trend_corpus.json 保留路径、指纹、分页文本、原始标识、日期候选、重复簇与解析警告。用 `python -B /skills/weekly-skill/scripts/profile_trends.py --check-drift` 可单看别名、缩写冲突、词形与年份跨度。索引计数用于排错。回原件核同名异义、重复版本和日期，按独立研究重新计数。

### 2　按契约直接交付

尽早将已核部分直写 /app/output/result.json，同步补全 /app/output/trend_analysis.md。保留原 case_id、必填结构、实际状态、证据、未知与变更。对照 `/skills/weekly-skill/references/trend-analysis-standards.md` 的六节，逐项交代问题与双轨检索、两轮纳排与守恒、时间与稳健性、术语和分期代表作、冲突综合、空白与受约束方案。每个关键判断定位到原文。外部检索和拟议验证明确标注执行状态。

将研究 ID、日期、原词和规范主题构成的 JSON 数组通过标准输入送入下条命令。按实际范围添加 --slice、--start、--end。示例给出了完整输入。

```sh
python -B /skills/weekly-skill/scripts/profile_trends.py compute-slices --records - --brief
```

结果只打印到标准输出。逐年、逐窗列成员、n/N、增长率和百分点。核换用预印本、在线与见刊日期后谁移窗或失去日期，再比较逐篇删除、整体平移和固定首尾移动内界的方向。去掉 --brief 可读完整附表。省略 --records 才取未经筛选的工作索引。小样本、缺年或方向敏感时限于描述。

### 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

只写 /app/work/delivery_check.json。结果 JSON 缺失或非法、缺 case_id、明确必填缺失、占位或类型冲突返回 1。切片、代表作、引文、年份、证据层次和越界风险只警告。逐项回查后由 Agent 修订两份交付并重查。报告路径不可安全写入时从标准输出读诊断。

**复用与限制**　先运行 `/skills/weekly-skill/examples/minimal_example/example.md`，再按新领域重建词表、比较字段、纳排条款和分窗依据，留版本并全量复算。PDF 解析不含 OCR，扫描、加密、字体映射和分栏须复核。别名、年份和版本匹配都是候选。空结果查路径、编码和过窄条件。大语料按页行分批读，缺件、不可判断和工具失败分述范围与恢复办法。体检覆盖常见字段表和基础 schema，不能证明复杂契约、引文语义、因果解释或全球新颖性。

## 好效果

以下均为离线合成数据实测。

| 核验 | 观察结果 |
|---|---|
| 多源计数 | 9 源 10 条，按规范化 DOI 检出 1 对副本。2021 年从原始 2 条变为 1 条。去重后 2019–2025 年依次为 1、1、1、2、2、1、1。改用见刊优先后，2022 和 2023 年从 2、2 变为 1、3。 |
| 示例重放 | 校准示例斜率法份额从 2/2 降至 1/2。去 C 后持平，分界后移一年转为上升 33.33 个百分点。4 条短引均通过核对。 |
| 独立复算 | 两窗各 3 项，遍历 63 种非空主题分配。逐篇删除共 378 次，与独立分数运算所得方向和差值范围一致。 |
| 独立前向试用 | 新的纸本扫描模拟任务从 10 条记录筛得 7 项研究。核心窗谱线类份额下降 33.33 个百分点，整体前移一年变为上升 50 个百分点。试用者据此限制趋势结论，并分别核算 60 与 90 分钟的本地验证方案。 |
| 保护交付 | 正常、警告、硬错误下比对文件字节与修改时间，均无改动。误将工作区指向输出子目录、报告路径硬链接至交付文件时也未写入。 |

这些对照检验了计数、敏感性与文件保护。未运行正式案例或付费评测，无基础 Agent 的同条件成绩、节时比例或排名结论。
