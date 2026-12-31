# 科研知识库问答 · M3

赛题 `challenge-80dd5ddc`，版本 2.0.0。适用于有权读取的本地科研资料、目录修复工单和有来源约束的批量问答。

## 好任务

课题交接时，同一观测记录的两版可能连“是否达到门限”都写反。旧稿换名后仍在库里，新稿又有一份备份，简单计数会把副本当成独立证据。研究员需要知道该采用哪一版、管理说明管到哪里、其他资料能否互证，以及哪些问题仍缺原始记录。交接人还要能重开目录，按旧称找到可读文件，复算哈希并回到结论所在行。

## 好作品

整体安装到 `/skills/weekly-skill`，保留两脚本相邻。以“按本次工单修复资料库，恢复指定文件，逐问附原文和版本依据”调用 Agent，入口为 `/skills/weekly-skill/SKILL.md`。通读真实 `/input/case.json`、task.md、问题与管理记录。所有材料只读。

1. **建库与复查**。执行下面的第一条命令。其余命令仅作示例，替换为实际检索式、工单表和相对路径。索引在 `/app/work/kb_index.json`，保留文件与目录权限、字节数、SHA-256、重复组、全文坐标、别名和版本候选、失败及空页。按原 ID 对齐问题和零命中项。路径召回只用于导航，核读上下文后再引证。

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_kb.py --batch /input/questions.tsv --limit 8
python -B /skills/weekly-skill/scripts/index_kb.py --search '指标' --alias '旧称' --expand-aliases
python -B /skills/weekly-skill/scripts/index_kb.py --diff '记录_v1.md' '记录_v2.md'
python -B /skills/weekly-skill/scripts/index_kb.py --show '记录_v2.md' --lines 1-80
```

2. **直接交付**。Agent 按原 case_id 和真实 output_contract 直接写 `/app/output/result.json`，同步写 `/app/output/qa_report.md`。在该目录实做工单要求的修复、归档映射、目录重建或独立副本恢复，记录源与目标、前后哈希、跳过、冲突及回退。重开产物，按 ID、别名和正文复查。逐问绑定连续原文、版本、路径、哈希和坐标。单版确证要查适用范围。冲突并列双方，只有存在有效管理依据时才裁决。区分查尽无依据与材料受限待核。

3. **只读体检**。执行 `python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`，读取 `/app/work/delivery_check.json`。结果 JSON 无效、缺 case_id、缺必填项、占位或类型冲突返回 1。引文、旧版单引、实物与哈希、重复和异常遗漏只告警。Agent 复核原件后修正并重跑。体检不重写交付文件。

### 环境与维护

Python 3.9 以上，建议 UTF-8。标准库处理文本、JSON、CSV/TSV、YAML、BibTeX、静态 HTML、DOCX 和 XLSX。PDF 依次尝试已有 PyMuPDF、pypdf。依赖来源和部署说明见 `/skills/weekly-skill/environment/resources.yaml`。权限受限、加密、扫描页或没有 PDF 解析器时保留可得信息和补查条件。无 OCR、在线检索、私有账号或出版商数据库访问。全文索引需有足够内存和磁盘。

文件角色、别名、管理说明关联和差异标签均为候选，需回读原件。DOCX 按部件和段表定位，不能推出印刷页。源文件、解析器、元数据或规则变化后重新建库，重查哈希和页行。详见 `/skills/weekly-skill/references/kb-qa-standards.md`。可复跑的虚构示例见 `/skills/weekly-skill/examples/minimal_example/example.md`。

## 好效果

以下均为离线合成资料观测，可用同一批输入、同一权限对比检索模式。

|场景|实际观察|
|---|---|
|九份科研文件和七份控制、辅助文件|温度检索命中 3 条路径，按 SHA-256 为 2 份内容。两版差异同时标出温度、光照条件和结论翻转，副本对比无文本差异。|
|别名与自命中|原词只出现在别名表时，扩展可经 ID 关联到原件。另一个只存在于工单中的查询词默认 0 命中，放开控制范围后可复查来源。|
|长文与多格式|定位 PDF 第 2 页、文本第 12001 行和超过 20 万字符单行中的全角原词。无第三方包时完成 DOCX 段表定位。图像与空白页均标明无可提取文本。|
|破坏性样本的只读检查|替换短引、错填页行、只引旧稿、删改恢复副本或目录均告警。缺必填项返回 1。体检前后对比交付树的路径、哈希和修改时间，均未变化。|
|独立前向试用|另一位 Agent 在新工单中盘点 12 份输入，回答 4 问，重建 6 行目录并恢复 1 份逐字节相同的副本。回查 14 条引文和 7 条操作关联的 2 个文件。问题表中的候选仪器编号没有被当作答案。|

上述试验检查功能、定位与交接可复核性。尚无本版官方固定案例或基础 Agent 配对数据，不据此估计平台得分、排名或节时比例。
