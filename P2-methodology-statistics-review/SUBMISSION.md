# 研究方法与统计审查 · challenge-9e7302fd · R3

## 好任务

一处主事件计数出入能否改变显著性判断？连续两天的测量是否已按个体汇总？审查者必须回到原稿、核准分析单位和统计口径，再给出作者可以复算和答复的意见。本 Skill 服务于科研全文的方法与统计审查，不做外部文献检索、翻译、润色或录拒裁决。

## 好作品

从 [SKILL.md](SKILL.md) 进入。将本目录安装到 `/skills/weekly-skill`，使用 Python 3.9+ 离线运行，不需要账号或网络。文本处理与统计复算只用标准库。PDF 按 PyMuPDF、pypdf 顺序探测，至少需要一种可用解析器。[资源清单](environment/resources.yaml)列明版本要求、来源与本地安装方式。

1. 读 `/input/case.json`、实际 task.md 和科研材料。按入口执行 `/skills/weekly-skill/scripts/index_manuscript.py`，只写 `/app/work`。递归处理 PDF、TXT、MD、JSON、JSONL、CSV、TSV 和 TeX。查看 manuscript.txt 全文、manuscript_index.json 中的 SHA-256、页文、章节及表图位置，再用 stats_signals.json 定位复算线索。索引不创建交付目录。
2. 按[判定矩阵](references/review-rubric.md)逐项审查。需要时调用 `/skills/weekly-skill/scripts/stat_check.py` 或其同名函数，保留输入出处、方法、代入值与假设。直接按原 output_contract 和 case_id 写出 `/app/output/result.json` 及 `/app/output/review_report.md`，个案另有文件要求则遵从。逐项写明逐字证据、定性、影响、分级和可验收的修订或保留理由。用本案允许的字段记录运行状态、证据来源、未检查范围、不确定性与变更。
3. 用 `/skills/weekly-skill/scripts/verify_delivery.py` 原位只读核查。仅在工作目录生成 delivery_check.json。缺少或非法结果、个案标识错误、契约必填缺失、占位与明确类型冲突须修复后重跑。引文、跨页、分级、修订、保留依据和遗漏数值只作提示。脚本不改输出文件。可按[最小合成示例](examples/minimal_example/example.md)复跑三步，核查 8 与 9 两种事件计数为何影响结论。

### 适用边界

无 OCR。扫描、缺页、加密、双栏串行或图表错列时回查原页，标出可审范围、无法判断的位置和所需补件。整体未完成时如实交付 partial 或 failed。脚本仅识别部分表述、简单分隔表和可机器解析的契约，复杂嵌套规则、同名异义、模型前提及主张是否得到支持仍须人工核验。方法词共现或未命中均不自动定错；全部合规可全部保留。

## 好效果

离线使用同一 Python 环境、同一合成稿和相同索引参数对照 R2 与 R3。含摘要和表 1 的微稿中，R2 提示了区间与 p 值冲突，R3 同时定位到合并方差 t 检验自由度与事件分子冲突，并保留跨处证据。另一组中英文数值片段的复核提示从 3 项变为 16 项，其中 10 项优先核算、6 项需结合语境。数量只反映这些输入上的线索覆盖，不能换算成确证问题数或评分增益。

从非 Skill 工作目录用绝对路径回放多页 PDF、扫描及无解析器降级、直接契约交付和正反例。对合法、非法及带提示的结果检查文件字节与修改时间，体检均未写回。逐格取 0 至 8 的 6,272 个非退化 2×2 小表，Fisher 双侧结果与独立组合数枚举一致。另一次合成仪表研究试用中，自动检查未提示算术冲突，全文审查保留按仪表汇总的 Welch 分析，并发现讨论的优效断言超出证据。

以上仅为本地合成验证。未运行正式案例、平台白板配对或付费评测，无法据此推断平台得分。
