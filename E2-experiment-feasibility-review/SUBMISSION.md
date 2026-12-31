# E2 · 实验方案可行性评估 · R4

## 好任务

便宜的方案可能赶不上设备窗口，总库存也可能掩盖某组缺样。开工前逐版查清冲突、最少补件和可行边界，便于课题组复核取舍。

## 好作品

将目录安装到 /skills/weekly-skill。按 [SKILL.md](SKILL.md) 顺序运行，使用 Python 3.9+ 标准库。PDF 解析与维护见[环境说明](environment/resources.yaml)。

1. 扫描 /input 内的 case.json、task.md 和附件。从摘要定位必填项、候选版本和硬约束，再按 /app/work/input_manifest.json 回查原件。缺页或冲突注明影响。
2. 按[检查表](references/feasibility-checklist.md)逐版精算，分开原判与修订。排程工具只核给定安排，另按个案验证最优性。直接交付 /app/output/result.json 与 feasibility_report.md 或指定报告。
3. 只读体检检查 JSON、case_id、必填字段、占位与类型。诊断在 /app/work/delivery_check.json。漏版、缺短引或算式、互斥成本求和、结论差异仅作提示。枚举、引文真实性与个案规则须另核。

## 好效果

[合成示例](examples/minimal_example/example.md)复跑选出 v3。独立离线试用中，三版原案有一版因独占窗口短 1 小时淘汰，整窗后移 1 小时可修复。另两版在预算由 75 点降至 74 点时首选切换。交付体检 0 错误、0 警告，复查未改交付字节。

仅作情景预审，不代表实际报价、许可或未来实测。未做平台对照，无法据此推断评分增益。
