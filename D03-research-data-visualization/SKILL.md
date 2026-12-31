---
name: research-data-visualization
description: 读取科研 CSV、TSV、JSON 或 SQLite 数据表，诊断缺失、重复与高基数结构，按分析目的选型并生成发表级 PNG、PDF、SVG 图件、独立图注及可复跑代码，再从磁盘复核导出质量与数据一致性。适用于科研分组比较、分布、相关回归、趋势、热图、分类汇总与多变量展示。
---

# 从科研数据表到可投稿图件与一致性审计

先读 `/input/case.json`、实际 `task.md`、数据字典和说明材料。严格只读 `/input/` 原件，在 `/app/work` 做探索和中间处理，尽早将实际结果与图件写入 `/app/output`。不要根据文件名猜数据口径，不要仅输出“建议画某图”的文字。

## 1 只读体检与图型初选

```sh
S=/skills/weekly-skill/scripts
W=/app/work
O=/app/output
C=/input/case.json
mkdir -p "$W" "$O"
export MPLBACKEND=Agg MPLCONFIGDIR="$W/mpl" PYTHONDONTWRITEBYTECODE=1
python -B "$S/profile_for_viz.py" --input "$DATA" --out "$W/profile.json"
```

- SQLite 数据库加 `--table "<精确表名>"`（先查表清单再指定，保留大小写与特殊字符）。
- 读取 `profile.json` 中的行数、重复行、各列类型/缺失/单位候选/基数、`warnings` 与 `recommendations`（含推荐图型与规避理由）。
- 核对真实研究目的与数据字典：严禁静默将缺失值改写为 0；重复记录默认保留，确认属导出重复才去重并记录；高基数类别（>8 类）须改用分面、水平排序或 Top-K+Other，避免单图堆叠。选型规范与反模式红线见 [viz-design-standards.md](references/viz-design-standards.md)。

## 2 出图、图注与可复跑代码

### 方式 A：零配置快速探索出图

```sh
python -B "$S/render_pub_figure.py" --input "$DATA" --auto --out "$O" --case "$C"
```

### 方式 B：按任务定制 `chart_spec.json`（推荐用于多面板与正式交付）

在 `/app/work/chart_spec.json` 写清 `source`、`width_mm`（单栏 85–89 mm / 双栏 170–180 mm）、`dpi`（300–600）、`caption_title`、`context` 与 `panels`（支持 `group`、`distribution`、`scatter`、`trend`、`heatmap`、`bar`、`pca`），再运行：

```sh
python -B "$S/render_pub_figure.py" --spec "$W/chart_spec.json" --out "$O" --case "$C"
```

- `bar` 强制零基线，禁止截断基线夸大差异；误差棒须显式声明 `ci`（95% Student-t CI）、`sd`、`sem` 或 `none`。
- 默认使用色盲与灰度可辨色板（Okabe-Ito 变体 `#0072B2/#E69F00/#000000/#009E73`）配不同标记/线型，连续矩阵使用感知均匀色标（`viridis`/`cividis`），禁止彩虹色标（`jet`）。
- 每次成功运行都会在 `$O` 输出：`figure.png`（白底无 Alpha，≥300 dpi）、`figure.pdf`（TrueType 嵌入，无 Type 3）、`figure.svg`、`figure_caption.md`、`plot_data_summary.json`、`chart_spec.json`、`profile.json`、`reproduce_plot.py`、`profile_for_viz.py`、原始数据只读快照以及 `result.json`（自动补齐 `case_id` 和 `output_contract` 顶层字段）。

## 3 磁盘回读与四重一致性审计

```sh
python -B "$S/audit_figure_pack.py" --dir "$O" --case "$C" --source "$DATA" --rerender
```

- 审计会从磁盘重新读取成品文件，核查：
  1. **PNG 质量**：单帧、无 Alpha/透明、DPI ≥ 300 且与规格匹配、物理宽高匹配、白底、非空白、四周留白无裁边；
  2. **PDF / SVG 矢量规范**：单页、TrueType 字体嵌入且 0 Type 3、尺寸匹配、颜色与规格一致；
  3. **色觉与灰度可辨性**：检查模拟灰度亮度差及红绿色盲区分度；
  4. **图-数-注-契约一致**：按快照重算各面板统计量与 `n`，逐项比对 `plot_data_summary.json`、`figure_caption.md`、文件 SHA-256 及 `result.json` 全部必需字段。
- 若 `audit.json` 报 FAIL，按 `errors` 逐条修正 `chart_spec.json` 或补全 `result.json` 中待填契约字段（注意脚本不会静默覆盖已有手写 `result.json`，会在 `result.draft.json` 保留草稿供核对）后重跑审计直到 PASS。保留 `figure_caption.md` 原自动统计段不篡改的前提下，可在其末尾自由追加科研解读、实验条件与统计局限说明；若任务需要多图件或定制专项图型，另用可复跑 Matplotlib 脚本输出高分辨 PNG/PDF/SVG（`dpi>=300`、白底无 Alpha、TrueType 字体、色盲友好配色）并直接按 `/input/case.json` 契约完整填写 `/app/output/result.json`。

## 4 失败与边界兜底

- 遇空表、全列缺失、SQLite 表不存在、字体缺失或非标准数据结构导致脚本报错时，不要静默跳过或编造数字：
  1. 先用标准库 `csv`/`json`/`sqlite3`（`mode=ro`）定位真实行列与缺失编码，在 `/app/work` 写出最小可复跑 Matplotlib 脚本（设 `Agg`、`pdf.fonttype=42`、`facecolor='white'`、`dpi>=300`）导出 PNG+PDF；
  2. 用 Pillow 核对 PNG 尺寸、DPI、无 Alpha 与四边留白，手写独立图注并在 `result.json` 中如实写明 `status`（如 `partial`）、数据来源、排除规则和未决限制。
- 本 Skill 不负责实验方案设计、统计方法创新、论文正文撰写与图像后期滤镜美化。示例与模板提取命令见 [examples/minimal_example/README.md](examples/minimal_example/README.md)。
