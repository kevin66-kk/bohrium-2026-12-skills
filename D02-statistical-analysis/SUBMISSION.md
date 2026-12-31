# D02 · 统计分析与结果解读提交说明

## 好任务

科研人员拿到实验记录表、多组测量快照或 SQLite 数据库后，真正需要的不是孤立的几个 `p` 值，而是一条**口径清楚、假设经过检验、效应量与置信区间配套、结果可复算且可回查原表**的统计分析链。

本 Skill（`audit-research-statistics`）面向“统计分析与结果解读”中高频且易出错的核心场景：
- **适用对象与输入**：包含 CSV、TSV、JSON/JSONL 或只读 SQLite 数据库的科研数据表、任务说明与数据字典；涵盖描述统计、两组独立/配对比较、三组及以上总体与多重比较、连续相关与 OLS 回归、列联表关联分析。
- **期望产出**：只读输入勘察（`inspection.json`）、含清洗与假设检验明细的统计结果（`stats_results.json`）、可读报告（`stats_report.md`）、清洗后数据快照（`cleaned.csv`）、可选 SVG 核查图（`verification.svg`）、满足 `output_contract` 的 `result.json` 与独立账表审计记录（`audit.json`）。
- **明确不处理**：实验方案设计、前瞻性样本量/功效估算、复杂因果推断或论文润色投稿。

## 好作品

为适配有限交互预算（64 请求 / 900 秒），本包精简为 **8 个纯 UTF-8 文本文件**，采用“单命令零配置探索 + 显式参数锁定 + 独立磁盘回读审计”的三脚本协同设计：
- [SKILL.md](SKILL.md)：入口流程（登记来源 → 锁定分母与假设 → 执行统计与保存 → 规范解读 → 回读契约），并附脚本失败时的最小 Python 标准库手工兜底。
- [scripts/inspect_sources.py](scripts/inspect_sources.py)：只读探测 CSV/TSV/JSON/SQLite 表结构、主键/外键、文件 SHA-256、缺失与重复记录、零方差与单位线索，不改动任何原件。
- [scripts/run_stats.py](scripts/run_stats.py)：假设驱动的统计引擎。先检正态性（Shapiro-Wilk / D'Agostino）与方差齐性（Levene / Brown-Forsythe），按设计自动路由 Student/Welch t、Mann-Whitney U、配对 t / Wilcoxon、One-way / Welch ANOVA / Kruskal-Wallis（配套 Holm / BH-FDR / Tukey / Games-Howell 多重比较）、Pearson/Spearman 相关与 HC3 稳健 OLS 回归、χ²/Fisher 精确检验；强制绑定匹配设计的效应量（Hedges' g、Cliff's δ、η²/ω²/ε²、r/ρ、Cramér's V）与固定种子（`seed=42`）置信区间；缺 SciPy 时核心路径仍提供纯 Python + NumPy 兜底。
- [scripts/audit_stats_output.py](scripts/audit_stats_output.py)：独立从磁盘重算并比对 `stats_results.json`、`stats_report.md`、`cleaned.csv`、`verification.svg` 与 `result.json`，核查样本量守恒、双侧 `p` 值与 95% CI 逻辑自洽及契约字段完整性。
- [references/statistical-decision-guide.md](references/statistical-decision-guide.md)：方法路由树、效应量口径、置信区间误读红线与异常处理规则。
- [examples/minimal_example/example.md](examples/minimal_example/example.md) 与 [environment/resources.yaml](environment/resources.yaml)：脱敏合成示例与依赖清单。

## 好效果

所有以下结果均来自本机离线合成测试（Windows Python 3.14.6、NumPy 2.5.2、SciPy 1.18.1、SQLite 3.50.4），**未使用正式评测案例，未编造线上分数**：
- **端到端自测套件（`tests/test_d02_self.py`）**：**12/12 项全部通过**（耗时 47.0 秒），覆盖：
  - 两组正态等方差 / 方差不齐 / 非正态路由、配对检验、三组及以上总体检验与 Holm/BH-FDR 多重比较、连续相关与 HC3 稳健回归、2×2 与稀疏 R×C 列联表及完全分离保护；
  - 缺失 SciPy 时的纯 NumPy 兜底路径；
  - CSV / TSV / JSON / 只读多表 SQLite 输入与连续两次复跑字节级一致性；
  - 空表、全缺失列、极小样本（`n < 3`）、零方差及冲突重复记录的优雅降级；
  - 故意篡改报告数字或契约字段后，`audit_stats_output.py` 准确报 FAIL 并返回非零退出码。
- **提交包合规检查**：`check_submission_pkg.py` 报告 PASS（8 个纯 UTF-8 文本文件，0 二进制，0 `__pycache__`，0 凭证）。
- **已知限制**：自动列选择仅适合快速探索，正式分析须结合任务书与数据字典显式核对分组、结局、单位与重复口径；独立脚本离线通过不代表未见隐藏案例上的最终模型得分。
