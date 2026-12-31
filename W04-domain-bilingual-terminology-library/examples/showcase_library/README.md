# 在定温吸附实验里查一个双语术语

本目录是**独立示范样例与结构参考**。四份短文为本包自编的合成教学微语料，允许随包复跑。所有收录判断只适用于这次课堂任务。没有论文或 DOI，不能当作学术文献引用。**正式案例严禁混用本例的语料、词条、证据、ID 与日志。**

## 一条词怎么核对

从[实验报告用词表](outputs/demo_case/summary.md)进入。此次独立前向试跑按六个主题建表，收录 6 条、待补证 1 条，共 8 条证据，覆盖 4 份课堂短文。

| 查阅路径 | 可以核实什么 |
|---|---|
| [D03 相对压力](outputs/demo_case/terms.json) → [E03](outputs/demo_case/evidence.json) → [K1-3](materials/sources.json) | 分子为平衡压力，分母为同温饱和蒸气压。比值无量纲 |
| D04 比吸附量 → E04、E05 → K2-1、K3-1 | 两段各给一语定义，同在平衡点取值，均以干样质量为分母，单位均为 mmol/g。两条证据分别标 definition |
| [D07 回滞环](outputs/demo_case/pending.json) → E08 → K4-3 | 只有中文图签。证据只标 term_usage，英文与定义留空，需补查双语图注和释图原文 |

[来源表](outputs/demo_case/sources.json)逐源注明阅读范围。[变更表](outputs/demo_case/changes.json)是新建表的空记录。[日志](outputs/demo_case/run-log.json)记录实际编纂时间、工具与局限。[原始输出](outputs/demo_case/raw/)为首次生成的七个独立副本。[result.json](result.json)中的路径相对此目录。

## 只读重查已有产物

将提交包挂载到 /skills/weekly-skill。以下用示范目录同时模拟输入根和交付根，盘点跳过已有 outputs/ 和根目录的 result.json。体检从原料重建核字依据，不采信成品自证。本机复查时将两个挂载点换为本机绝对路径，工作目录放在提交包外。

```sh
python -B -X utf8 /skills/weekly-skill/scripts/inspect_term_case.py --input /skills/weekly-skill/examples/showcase_library --out /app/work/demo_check --emit-skeleton --work /app/work/demo_check
python -B -X utf8 /skills/weekly-skill/scripts/verify_delivery.py --case /skills/weekly-skill/examples/showcase_library/case.json --out /skills/weekly-skill/examples/showcase_library --work /app/work/demo_check
```

报告在 `/app/work/demo_check/delivery_check.json`。本次结果为 0 个结构错误、0 条复核警告。退出码 0 仍须查看 warnings。

## 从原料重新建表

只把 [case.json](case.json)、[input.json](input.json)、[材料目录](materials/)中的 [brief.json](materials/brief.json) 与 [sources.json](materials/sources.json) 按原相对路径放入独立的 /input。使用空的 /app/output 和独立的 /app/work。让 Agent 按 [SKILL.md](../../SKILL.md) 执行三步，第二步由 Agent 依据原句直接编写七件与平台结果。重新记录此次运行的工具和时间。复查时比较证据、含义与边界，无需复现本次措辞。
