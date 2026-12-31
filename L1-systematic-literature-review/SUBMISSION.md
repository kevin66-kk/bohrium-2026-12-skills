# 从检索式到原文的系统综述 · L1 v1.0.0

## 好任务

研究组需要知道一篇文献为何被排除，也需要知道反例是否足以改变结论。难处在于同一篇论文可能有两条题录，扫描件可能只有封面，两个方向相反的结果也可能用了不同基线。给复核者留下逐条判定、原文位置和不确定性，才能复算纳入集，定位分歧并决定下一步补什么材料。

## 好作品

适用于有明确研究问题、限定材料或指定检索范围的多源综述。将本包按原目录结构放在 `/skills/weekly-skill`，由 Agent 读取入口 `SKILL.md`。使用 Python 3.9+ 标准库，两个脚本同目录，无需安装 Python 包、配置账号或联网。路径及资源见 [环境清单](environment/resources.yaml)。

1. 读取 `/input/case.json`、实际 `task.md` 及材料。执行下列命令生成 `/app/work/corpus_index.json`。可再执行第二条用实际术语检索已建索引。

```sh
python -B /skills/weekly-skill/scripts/index_corpus.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_corpus.py --out /app/work --search "reading"
```

2. 按[工作协议](references/systematic-review-protocol.md)把研究问题、检索计划和纳排标准定版。核实每个原始 ID，分别记录题录和全文判定。从筛选行重算三式，逐项评价偏倚、提取原文和比较条件。用主张 ID 串联支持、反例、可能解释与敏感性结论。由 Agent 直接按实际契约写 `/app/output/result.json`，同步写 `/app/output/systematic_review.md`，记录状态、来源、不确定性与变更。可用[最小示例](examples/minimal_example/example.md)复跑。
3. 执行体检命令，阅读 `/app/work/delivery_check.json`。只根据契约和原件修正交付。脚本不会改写任何交付文件。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

### 如何看待索引与体检

- sources 是文件清单，含 case、task 和 source 三种角色。records 保留题录与定位，duplicate_candidates 仅提示候选。ID 冲突、同研究多报告、未能关联的附件、特殊列名和嵌套结构均要核对原件。保留页全文及长文本，搜索只展示定位上下文。大语料按记录或页分批阅读，勿把整个索引塞入一次响应。
- 支持 PDF、BibTeX、CSV/TSV、JSON/JSONL、Markdown 和文本。PDF 优先使用系统已有的 Poppler `pdftotext`，缺失或失败时尝试标准库解析简单文本流。复杂字体、加密、扫描件和表格次序可能无法可靠还原。不含 OCR，遇到空页、错码或缺件先核实原页，未能确认的部分明确标注。文件有访问障碍时继续处理其余材料。
- 退出码 1 指结果 JSON 缺失或非法、case_id 不可用、必填项缺漏、占位或明确类型冲突。支持字段表、描述映射及常用 JSON Schema 必填和类型声明。复杂联合约束及自然语言契约仍需人工核对。有效的空证据集可用契约允许的空数组并解释原因。诊断文件写入失败另报运行问题。
- 警告不阻断交付。结构化 quote 以记录、来源和页定位，规范化空白及兼容字符后查找。机器可读的 screening 与 prisma 可交叉核算。核对漏筛、可疑引文、越界措辞和未识别字段。字面命中不足以证明原意，图表、否定语境、转述和特殊契约仍需逐项审阅。工具失败保留已核实内容，区分材料不足、无法判断与运行失败。

## 好效果

离线验收使用独立构造的 9 个来源、10 条记录。保留 1 条重复映射，题录排除 2 条，7 条送全文，其中纳入 3 条、全文排除 2 条、不可得 2 条。完整示例体检无错误和警告。逐项注入假引文、错页、漏筛、失衡计数、越界断言后均能提示，体检前后结果逐字节相同。另对 1,500 条题录重复建索引，核对了 ID 和指纹。

上述结果衡量本地流程及异常检测。尚无正式案例下相对基础 Agent 的分差或节时数据。公平复评应固定输入指纹、数据库范围、模型及预算，用同一评判标准对照逐条纳排一致率、可定位且支持原意的论断比例、漏筛与计数差额、需人工返工的条目和用时。复用时先替换问题、数据库、质量关键域和条件阈值，更新版本并重跑示例和边界检查。
