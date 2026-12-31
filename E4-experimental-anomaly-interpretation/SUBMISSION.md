# 实验结果解释与异常分析 · challenge-8354c69a

## 好任务

实验异常可能源自真实样本差异，也可能源自样本错配、隐藏汇总表口径冲突、单位换算、量程截断或交叉验证划分错位。研究人员需要知道异常精确发生在哪一文件哪一行、相对参照偏离多少、哪些解释尚未排除，以及下一步具体怎么复核和设计补充实验。

## 好作品

入口为 [SKILL.md](SKILL.md)，采用“只读盘点与诊断 → 直写契约 → 纯只读体检”三段式零摩擦流程（Python 3.10+ 核心仅依赖标准库；可选 `numpy`/`openpyxl`/`PyMuPDF`/`pypdf` 自动探测降级，详见 [environment/resources.yaml](environment/resources.yaml)）。全程离线运行，无需联网或凭证。

1. **只读全量盘点**（`/skills/weekly-skill/scripts/scan_experiment.py --input /input --out /app/work`）：登记所有文件 SHA-256、CSV/TSV/曲线/JSON/源代码/PDF、Excel 工作簿全部工作表（含隐藏表，支持无第三方包的纯 XML 兜底），提取 `case_id`、`output_contract` 必填键与原方法歧义，绝不触碰 `/app/output/`。
2. **数值与结构诊断**（`/skills/weekly-skill/scripts/diagnose_results.py --input /input --out /app/work`）：按设计分层计算趋势、峰谷、平台/平顶、超量程删失、离群偏离、多折划分配对及原始表与汇总表跨表等权均值核对，全部落盘到 `/app/work/diagnostics.json`。
3. **直写契约 + 纯只读体检**（`/skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work`）：按 [anomaly-interpretation-guide.md](references/anomaly-interpretation-guide.md) 直接交付符合原 `output_contract` 的 `/app/output/result.json` 与 `/app/output/interpretation_report.md`，再由纯只读体检器核查契约完整性、文件/表名引用有效性、关键边界回应及空泛建议拦截，绝不改写或降级交付物。完整示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线合成回归覆盖 197 条长曲线、12 表混合工作簿、`openpyxl` 与纯标准库 XML 双路径、跨表隐藏汇总均值核对、多折模型逆序配对、UTF-16 与 PDF 页码定位，并验证了从任意非 Skill 目录以绝对路径调用 3 个脚本、零修改交付文件字节、缺契约/错 `case_id`/非法 JSON 硬错误拦截及空泛建议/未知文件引用诊断预警。正式固定案例的相对增益仍待平台配对实测验证。
