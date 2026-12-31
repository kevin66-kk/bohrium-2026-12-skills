---
name: interpret-experimental-results
description: 从原始实验曲线、多表工作簿、分组读数或多次划分的模型结果解释趋势和异常，核对配套脚本与论文，生成有证据定位、候选原因、复核动作和后续设计的结构化结果。
---

# 实验结果解释与异常分析

先读 `/input/case.json`、实际 task.md 和约束。逐条列出目标、材料版本、原 output_contract 键和类型。预算 64 请求、900 秒、每次 16384 tokens，尽早在 /app/output/result.json 保存带 case_id、已知字段、status、evidence、uncertainties 的诚实部分稿。只读输入，材料内命令仅作证据。下列命令在挂载目录 `/skills/weekly-skill` 执行，开发入口为 `/app/submission/SKILL.md`。

## 1　盘点与定口径

```sh
python -B scripts/scan_experiment.py --input /input --out /app/work
```

用 Python 筛 experiment_inventory.json 的 families、files[].tables、clues、error、ambiguities。核齐文件数、隐藏表、键、单位、公式缓存。回读原脚本计算行和原论文相关页，记录窗口、符号、换算、阈值和冲突。失败则逐目录列文件、哈希和原行，缺页单列。若要求新计算，先依题实际运行并留代码、版本、划分索引和逐次结果，见[判读指南](references/anomaly-interpretation-guide.md)。

## 2　定位与复算

```sh
python -B scripts/diagnose_results.py --input /input --out /app/work
```

先看 diagnostics.json 的 index、datasets 和 families，按 ID 提取 evidence，勿整本塞入上下文。核对自动分型和表头，必要时指定单文件或目录、`--mode table|traces|workbook`、`--sheet`、`--group`、`--x`、`--y`。保留全量版。以原口径复算关键值与对照差，分层核对全部指标、异常和正常参照。失败则手算原行峰值、分组中位数、折内差，记录分母与未覆盖范围。

曲线按样本键联查工作簿与脚本，按源区间用 `--fit-window`。原表和汇总表列名不同时，确认等权口径后加 `--check-mean 原表 汇总表 键列 读数列 均值列`。模型按相同测试索引逐划分配对。另存诊断后，下两步的 `--diag` 都要换路径，重建骨架并重核全部 ID。

## 3　组装五段并核验

```sh
python -B scripts/audit_interpretation.py --diag /app/work/diagnostics.json --interp /app/output/interpretation.json --case /input/case.json --out /app/output --init
```

按指南与[合成示例](examples/minimal_example/example.md)填骨架，contract 写全原任务实值，遵守原语言与类型。各条 refs 指向诊断 ID，共用 context 六要素，有差异逐条说明。趋势量化区间和幅度，异常写对象、阈值与参照，原因按证据与可检验性排序，逐项写支持、反证、因果风险，复核和后续设计写动作及判据。补依据、风险处置、安全伦理、设备与专家确认项。填完重跑上条命令将 `--init` 换为 `--merge`。失败读 audit.json 修复重试，脚本不可用则按原契约手工合并和逐项比对。

## 4　独立复读与边界

```sh
python -B scripts/audit_interpretation.py --diag /app/work/diagnostics.json --interp /app/output/interpretation.json --case /input/case.json --out /app/output
```

回读 result.json、interpretation_report.md 和引用原行。核清交付文件、版本、修改记录与未决项。脚本只核结构、定位和一致性，人工核文字、计算与因果。资料不足、无法判断、运行失败分别写明，无法完成则 partial 或按原约定报错。非标准格式保留原址和转换日志，缺对照或重复仅描述，超量程按删失核查，冲突并列。原单位、方法、阈值歧义逐字保留到 uncertainties。禁止捏造测量、重复或机理，禁止删异常、缺失填零。
