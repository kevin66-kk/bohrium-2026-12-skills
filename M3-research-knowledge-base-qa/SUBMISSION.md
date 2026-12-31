# 科研知识库问答 · M3

适用赛题 `challenge-80dd5ddc`，版本 1.0.0。

## 好任务

交接实验记录时，一份旧稿、一个重命名副本和一条库内管理说明，可能让同一指标出现两个数值、三个文件名。研究员要知道哪个数值适用于当前任务、旧值为什么还在，以及资料能否证明出版商也作了修订。可交接的成果应让下一位研究员从问题追到原文，从整理后的条目追到原路径，并知道还需补什么。

## 好作品

把本目录整体安装至 `/skills/weekly-skill`，保留两脚本相邻。向 Agent 提出“按本次资料管理工单修复可检索目录，逐问引用，保留版本冲突和恢复记录”，从 `/skills/weekly-skill/SKILL.md` 进入。

1. 用 `python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work` 只读盘点。工作索引保留每条路径、可读状态、精确哈希、全文行、页码和元数据线索。搜索示例为 `python -B /skills/weekly-skill/scripts/index_kb.py --search '旧称|新称' --regex`。回看示例为 `python -B /skills/weekly-skill/scripts/index_kb.py --show '材料/记录.md' --lines 1-80`。
2. Agent 通读实际工单、管理说明和命中原件，核对各版本与重复组，在 `/app/output` 完成要求的索引、映射或恢复操作。按 case.json 的真实契约直接交付 result.json，另交 qa_report.md。逐问记录检索、短引、裁决与缺口，逐项记录操作及复查结果。源文件只读。
3. 运行 `python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`。读取 `/app/work/delivery_check.json` 并人工回看提示。结构错误返回 1，可疑引文及遗漏只提醒。体检器不重写结果。

环境和可选 PDF 提取器见 `/skills/weekly-skill/environment/resources.yaml`。仅有标准库也可处理文本和 XLSX。PDF 无可用解析器、页无文本或权限不足时保留可得记录和恢复条件。未接入私人文献库、在线出版平台或 OCR。较大库需预留容纳全文索引的内存和磁盘。任一源文件、元数据或规则变化后重新建库，核对哈希再复用证据。

定位规则、缺证判据及交接清单见 `/skills/weekly-skill/references/kb-qa-standards.md`。可复跑的虚构小例见 `/skills/weekly-skill/examples/minimal_example/example.md`。维护时更换解析器后应复核 PDF 抽取顺序、页行坐标和短引。

## 好效果

离线合成库含 9 份科研文件和 7 份控制与辅助资料。无版本过滤时，同一温度指标有 3 个物理命中，经哈希分为 2 份独立内容。按版本与管理说明复查后可同时保留现行值和历史值。实际测试能定位 PDF 第 2 页和文本第 12001 行，扫描件两页都记为无可提取文本。加入不存在的引用文件或改写短引会产生警告，删必填字段会产生结构错误。两种情况下交付文件均保持原样。

复核时可在同一库、同一权限下，按问题统计有据论断中可回链的比例、重复证据误计数、冲突双方覆盖数、无依据问题的误答数和定位步骤。最小示例可逐行对照原文与哈希。上述观察限于离线功能验证，尚无官方基础 Agent 配对数据，不推算平台分数或节时比例。
