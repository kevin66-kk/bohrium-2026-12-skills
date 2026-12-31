# D03 · 科研数据可视化提交说明

## 好任务

科研数据可视化并非“随便画一张图”，而是从原始数据表或 SQLite 数据库出发，经过缺失/重复与高基数体检、图型与视觉编码选择、发表级渲染导出、独立图注撰写以及磁盘回读核验的完整链路。常见失败包括：无序分类强画折线/饼图、截断条形图基线、使用彩虹色标或红绿难辨配色、缩至单栏后字号过小或边缘裁切、PNG 低于 300 dpi 或含透明通道、PDF 嵌入 Type 3 位图字体，以及图注样本量与实际绘图数据不一致。

本 Skill（`research-data-visualization`）聚焦“科研数据可视化”的五项核心环节：
- **适用输入**：CSV、TSV、JSON/JSONL 或只读 SQLite 数据表，以及任务书、数据字典与目标期刊导出要求。
- **期望产出**：数据与图型体检（`profile.json`）、发表级多格式图件（`figure.png` ≥300 dpi 无 Alpha 白底、`figure.pdf` TrueType 嵌入、`figure.svg`）、独立图注（`figure_caption.md`）、底层汇总数据（`plot_data_summary.json`）、可复跑脚本与规格（`reproduce_plot.py`、`chart_spec.json`）、只读原数据快照、`result.json` 与独立审计报告（`audit.json`）。
- **明确不处理**：实验方案设计、统计方法创新、论文正文撰写及图像滤镜后期美化。

## 好作品

为适配有限交互预算（64 请求 / 900 秒），本包由 **8 个纯 UTF-8 文本文件**构成，支持零配置一键探索与声明式多面板精确出图：
- [SKILL.md](SKILL.md)：入口操作指南（只读体检与选型 → 自动或 `chart_spec.json` 发表级出图 → 四重磁盘回读审计 → 失败手工兜底）。
- [scripts/profile_for_viz.py](scripts/profile_for_viz.py)：只读探测 CSV/TSV/JSON/SQLite 表结构、缺失值、完全重复行、高基数类别、单位后缀候选，输出图型推荐及规避理由，并解析 `case.json` 的 `output_contract`。
- [scripts/render_pub_figure.py](scripts/render_pub_figure.py)：出版级绘图引擎。支持 `group`、`distribution`、`scatter`、`trend`、`heatmap`、`bar`、`pca` 七类图型及多面板组合 `(a)/(b)`；强制 `bar` 零基线防误导；内置色盲友好且灰度可辨配色（`#0072B2/#E69F00/#000000/#009E73` 配点形/线型双通道，热图用感知均匀色标）；自动处理 Linux 无 Arial / 中文字体回退（支持 PyMuPDF 内置 CJK 字体）；同步落盘 PNG/PDF/SVG、独立图注、汇总 JSON、可复跑代码与原数据只读快照。
- [scripts/audit_figure_pack.py](scripts/audit_figure_pack.py)：独立磁盘回读审计器，核验 PNG 格式/DPI/无 Alpha/物理尺寸/四边留白防裁切、PDF 单页与 TrueType 嵌入（0 Type 3）、SVG 颜色覆盖、模拟灰度与红绿色盲可辨性、源文件重算与图注 `n`/分组/误差定义 100% 一致性及 `result.json` 契约完整性。
- [references/viz-design-standards.md](references/viz-design-standards.md)、[examples/minimal_example/README.md](examples/minimal_example/README.md) 与 [environment/resources.yaml](environment/resources.yaml)：设计规范卡、可命令行展开的纯文本脱敏示例（含 CSV / `.sql` / 模板）与依赖声明。

## 好效果

以下全部验证基于本机离线合成测试（Windows Python 3.14.6、NumPy、Matplotlib、Pillow、PyMuPDF），**未接触正式隐藏案例，未编造线上评分**：
- **端到端集成自测（`tests/test_d03_self.py`）**：覆盖 CSV / TSV / JSON / 多表含特殊字符表名 SQLite 体检、高基数与重复行预警、空表与全缺失拦截、非零基线条形图拦截；完整导出并审计双面板组合图（175 mm / 300 dpi）、单栏分布/趋势/热图/条形图/PCA（85 mm / 300–600 dpi）、零配置 `--auto`（CSV 与 SQLite）及独立复跑脚本 `reproduce_plot.py`；并验证 7 类故意注入故障（边缘裁切、篡改图注、篡改汇总、篡改像素、篡改源快照、缺失 `case_id`、缺失契约字段）均被 `audit_figure_pack.py` 准确拦截返回非零退出码。
- **提交包合规检查**：`check_submission_pkg.py` 报告 PASS（8 个纯 UTF-8 文本文件，0 二进制，0 `.png`/`.pdf`/`.db`，0 `__pycache__`，0 凭证）。
- **已知限制**：`--auto` 仅按列类型给出默认视图，复杂科研问题仍需按任务书定制 `chart_spec.json`；在缺少 PyMuPDF 的精简环境中 PDF 检查会降级为结构级核查并在警告中如实提示；离线合成自测通过不代表未见隐藏案例上的最终得分。
