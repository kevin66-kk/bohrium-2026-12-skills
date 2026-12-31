# 研究方法与统计审查 · challenge-9e7302fd

## 好任务

作者收到“统计方法不当”时，首先要知道哪一项分析、哪一个前提出了问题。复核人还要分清作者确实把相关观测当独立样本，还是稿件只漏写了处理方法。这个 Skill 将每个判断落在原句上，给出影响、可执行的修订和验收办法。合规项保留通过依据，无从判断的材料列明补件需求。

## 好作品

从 [SKILL.md](SKILL.md) 的四组命令开始。Python 3.9+，文本处理只用标准库。PDF 需要 PyMuPDF 或 pypdf，安装方式、来源与预算见 [环境声明](environment/resources.yaml)。离线运行，无需账号。每案使用独立工作目录，勿混用不同案例的草稿。

1. 对读 `/input/case.json`、任务 task.md 与实物附件清单。索引递归读取 PDF、TXT、MD、JSON、JSONL、CSV、TSV 和 TeX。只取文稿事实，根目录的 case.json、task.md 和 environment/resources.yaml 不作引文。保留文本文件的原始排版和 JSON、表格内容，统一换行，换页符分隔物理页。PDF 逐页提取。`/app/work/manuscript.txt` 带页头和页内行号，`manuscript_index.json` 保留文本及源文件字节哈希，`stats_signals.json` 含定位和候选复算。
2. `--init` 建立 `/app/output/review.json` 和明确标为 partial 的初始结果，已有审查单不会被覆盖。草稿的空值尚未验收。按[矩阵](references/review-rubric.md)和原题逐条填单。先核决定主结论的比较，再核补充分析与反例。每完成一批就保存，预留复验时间。
3. `--merge` 重读输入并比对索引，逐项核对引文、分级、状态、覆盖与契约。通过后生成 `result.json`、`review_report.md` 和 `review_audit.json`。失败返回非零并记录 errors，已有结果可能仍是旧版。查清原因后改审查单、重新合并。输入变化时先重新索引并回查受影响的证据。
4. 去掉 `--merge` 独立重算，比对结果、报告及上次成功审计存档，避免覆盖被改动的交付内容。只有两次均返回 0、复读原始契约无遗漏、每项证据支持相应论断，才完成验收。`ok` 只标记程序校验情况，`status` 区分完整、部分和失败。运行失效要说明失败步骤，材料不足写明影响与补件，不能用通过代替待核。

### 编辑与复核约定

- `findings` 按原题顺序排列。可自定唯一字符串 id，省略时按 R1 起编号。`facet` 使用五面内码，`check` 保留本案原检查项。自动核对顶层 review_facets / required_facets 的名称、ID 或键。任务正文中的其他要求另行列入 check 逐项比对。原题另有类型或嵌套格式时，保留其字段和相应证据映射。
- `location.source` 使用输入根下相对路径，`page` 为从 1 起的物理页码。`line`、`end_line` 指引文首尾行，重复处给出行号。可加索引中的 section、table 或 figure。节名按当前标题核对，表图标签仅核对本页存在，须人工确认表头和单元格归属。跨页、跨文件分别短引，追加至 support。精确匹配优先，允许空白、排版连字符和英文跨行断词差异，审计保留实际命中的 source_text。
- `result_fields` 存个案扩展，合并到结果顶层。`"$findings"`、`"$evidence"` 分别复用审查行和证据数组。标准字段 case_id、status、findings、evidence、sources、uncertainties、changes、unchecked、source_review 和 numeric_review 由审查单及脚本提供。契约识别字段名列表、字段映射、fields、required_fields、required 与 properties 等常见结构，校验显式类型、枚举和嵌套必填键。复杂 schema、自然语言要求或定制输出格式须逐项人工对照原约定，定制字段应能追到同一批证据。
- `uncertainties` 与 `changes` 为字符串数组。可在 `source_review` 写核查范围和告警复查结论。对未检查项在 `unchecked` 写入项名与原因，缺原文不造引文。用 `numeric_review` 将 N 编号映射到判断编号或排除原因，核对审计中 unannotated_checks。运行方式和可编辑结构见[合成微稿](examples/minimal_example/example.md)。

### 适用边界

无 OCR，不保证检测所有缺页或截断。遇图像、损坏、乱码、加密、非支持格式、表格错列或缺补充表，核对原件，说明哪些结论受限。手工确认无关附件或页码偏移可在 source_review 说明。统计扫描覆盖常见中英文写法，比例要求相邻分数，组和要求同一行有明确总体和至少两个具名组，区间与检验要求局部相邻且可辨认估计类型。跨表、未标识的列、不同模型和因果主张须独立审查。稿件以外的引文只按已提供材料核实，不代做外部检索或发表决策。

## 好效果

合成微稿可复跑得到五条判断、六次引文核验。四项限定通过，一项提示表格比例与计数冲突。把其中一个物理页改错即可观察拦截，修正后可重复核验。这个例子展示了定位、复算和误报控制的工作方式。尚无官方对照成绩。

验证增益时固定全文 SHA-256、任务版本、模型与预算，按平台配对运行记录比较两种条件。逐案核对必查项覆盖率、原句与位置命中率、类型和严重度判对率、合规项误报、有效交付率及回查耗时。区分服务失败、材料缺失和方法判断错误，保留各次原始记录。引用命中只能说明找得到原句，结论是否成立仍需按原文复核。
