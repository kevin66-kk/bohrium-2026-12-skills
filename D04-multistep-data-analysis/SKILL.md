---
name: multistep-scientific-analysis
description: 面向科研多源表格（CSV、TSV、JSON、Excel、SQLite）的端到端多步骤数据分析：数据接入与盘点、可溯源清洗、统计分析与建模、发表级制图、失败恢复检查点及按个案契约直接交付可复算报告。
---

# 多步骤科研数据分析工作流

先读 `/input/case.json`、实际 `task.md`、数据字典与来源说明。严格只读 `/input` 原件，在 `/app/work` 保留各阶段检查点与可复跑脚本，最终交付产物写入 `/app/output`。一切以真实研究问题、观测单位、纳排规则、比较方向和 `output_contract` 为准，绝不凭文件名或领域标签猜字段。预算 64 请求、900 秒、单次含推理 16384 tokens。

## 1. 快速启动可恢复五阶段流水线（写入 `/app/work`）

对标准表格/SQLite 多步骤任务，先用内置检查点引擎一键跑通接入 → 清洗 → 统计 → 制图 → 初稿（支持 `--resume` 断点续跑与分阶段重跑，详见 [操作手册](references/orchestration-playbook.md)）：

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/pipeline_runner.py run-all --input /input --work /app/work --out /app/work/stage_out --case /input/case.json
```

已明确角色时可加 `--table '表名' --y '响应列' --group '分组列' --x '解释列'`；也可随时只跑单阶段（`ingest` / `clean` / `analyze` / `visualize`）并按 SHA-256 校验检查点。

## 2. 逐阶段核查与个案深度定制（零心算、可复现！）

严格核查每阶段产出，遇复杂多表连接、Excel 多工作簿、特定统计模型或定制图表时，**直接在 `/app/work` 基于锁定清洗表编写并运行可复跑 Python 脚本**，将最终净表、图表（PNG ≥ 300 dpi + PDF/SVG，白底无 Alpha，色盲友好）与复现脚本输出到 `/app/output/`：
1. **接入（ingest）**：核对原件 SHA-256、SQLite 表与外键、多源是否重复快照（禁止叠加计数），有据合并后核查行数变化；
2. **清洗（clean）**：区分缺失码与真零，默认不插补、不静默删重复或异常，逐条留痕并保证行数守恒；
3. **分析（analyze）**：检验正态性/方差齐性/独立性，报告效应方向、点估计、95% CI、自由度、原始与多重校正 `p` 及敏感性对比，绝不将相关推断为因果或把非显著等同于无差异；
4. **制图（visualize）**：逐张核对变量、单位、图例、有效 `n`、零基线与版面裁切，保证图-数-文三处数值一致；
5. **异常与恢复**：遇脏数据、缺表、依赖受限或步骤失败，记录失败点与恢复方式，交付已验证部分并如实标 `partial`。

## 3. 直接按契约交付 `/app/output/result.json` 与纯只读体检

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**（保留精确 `case_id`、全部必填顶层字段与正确类型/枚举、诚实 `status`、各阶段证据与文件 SHA-256、恢复/变更日志及 `uncertainties`），同时写出清晰可读的 `/app/output/analysis_report.md`（无需受限于模板占位符绑定）。随后运行纯只读非破坏性体检器（结果写 `/app/work/delivery_check.json`，绝不修改或降级 `result.json`）：

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

退出码 `1` 表示硬交付错误（JSON 非法、缺 `case_id`、缺必填 `output_contract` 字段或类型冲突），须立即修复重跑；如使用了全自动流水线，亦可选用 `/skills/weekly-skill/scripts/verify_pipeline.py` 做检查点复算核查。
