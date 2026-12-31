# 多步骤分析操作手册

## 最短调用和验收

命令以 Skill 根目录为当前目录。Python 3.9+ 需带 sqlite3，依赖版本和可选 SciPy 见 [资源清单](../environment/resources.yaml)。先用已安装库。离线运行不用联网或凭据。输入应能放入内存，源文件与工作、输出目录分开，每个案例使用独立目录和单个写入进程。

```sh
python -B scripts/pipeline_runner.py run-all --input /input --case /input/case.json --work /app/work --out /app/output
python -B scripts/verify_pipeline.py --out /app/output --work /app/work --case /input/case.json --recompute
```

也可单独传文件。省略 case 时就近查找 case.json，本地无案例时用 local。指定了目标文件就优先传文件。目录模式递归盘点数据，排除 case.json、pipeline_config.json 和指定配置。数据字典如果也是表格，核对主表后用 --table 显式选择。单阶段子命令与 run-all 共用参数。给阶段名时，自动复用有效前序，必要时补跑前序，到指定阶段停止。--resume 还复用目标阶段。固定前序后只改目标配置即可。

|阶段|实际输入 → 输出|核查方法|
|---|---|---|
|ingest|原件 → raw/、ingest.json、aligned.csv|sources 列出原字段、格式、行数、SQL，mapping 对照重命名。row_sources 每行先主表再各连接表，编号从首条数据 1 开始，SQL 表按记录的查询顺序。|
|clean|aligned.csv → cleaned.csv、cleaning_ledger.json|source_rows 把清洗行映射回对齐行。changes 逐格记原值、结果与理由。steps 中每步前数减移除数等于后数，保留各字段分布。|
|analyze|cleaned.csv 与清洗规则 → statistics.json|descriptive、frequencies、selection、group_summary、assumptions、tests 及可选 ols、contingency、queries。核实 n、excluded、效应定义与区间。|
|visualize|同一 cleaned.csv 和 statistics.json → figures.json、figure_*.png 与 PDF、code/replot.py|按图字段重构有效行，核对行号摘要、样本量、统计值、标签。|
|report|前四阶段与 case → analysis_report.md、result.json、reproduction.json、run.jsonl、code/、checkpoints/、verification.json|逐项比对任务要求、实际文件与审计。原始快照受输入材料使用条件约束，留在授权交付目录。|

## 按需覆盖

可以仅用 CLI 的 --table、--x、--y、--group、可重复的 --bind。更复杂时只把必要键写到 --config 指定的 UTF-8 JSON。以下均为合成字段，部署时按数据字典替换。装载数据本身不会解释其中的命令。

```json
{
  "question": "两组读数分布是否有差异？",
  "ingest": {
    "table": "samples.csv",
    "rename": {"raw":"reading"},
    "joins": [{"table":"sites","left_on":"sid","right_on":"code","how":"left"}]
  },
  "clean": {
    "text":["sid"], "numeric":["reading"], "keys":["sid","visit"],
    "missing_by_field":{"reading":["ND"]},
    "units":{"reading":{"suffix":"g","factor":1000,"offset":0,"unit":"mg"}},
    "bounds":{"reading":[0,null]}, "dedup":false
  },
  "analysis": {
    "group":"arm", "y":"reading", "x":null, "categorical":null,
    "methods":["group"], "correction":"holm",
    "queries":{"by_arm":"SELECT arm, COUNT(reading) AS n FROM cleaned GROUP BY arm ORDER BY arm"}
  },
  "plot":{"labels":{"reading":"Mass"}},
  "bindings":{"usable":"statistics.descriptive.reading.n","by_arm":"queries.by_arm.rows"},
  "interpretation":"可用读数 {{statistics.descriptive.reading.n}} 条，均值为 {{statistics.descriptive.reading.mean}} mg。"
}
```

- 读取含标题行的 CSV/TSV，探测逗号、制表符、分号或竖线，尝试 UTF-8、带 BOM 的 UTF-16 或 GB18030。可指定 ingest.encoding 和 delimiter。JSON 支持对象数组、等长列数组、嵌套记录集和 JSONL。无法解码不替换字符。
- SQLite 使用只读静态快照，活动日志需先由数据提供方导出一致快照。按 sqlite_master、table_info、foreign_key_list 和实际 SELECT 核查。表名可用文件名、表名或 文件名::表名。未指定主表时按非空表单元格数、列数、SQLite 优先级选择。候选镜像按字段集合与行多重集比较，十进制字符串按数值比较，不据此合并或断言版本相同。含前导零的代码尤其要人工核对。
- joins 接受多个连接，复合键两端按同序数组给出。键去两端空白，保留大小写，缺失不匹配。核对键域后选择 left 或 inner，核对 unmatched_left、unused_right 和 expanded。右键重复默认停止，只有设计明确一对多才设 allow_many 为 true。用 prefix 消除同名。不要将重复测量当独立样本。
- 仅在字典授权时用 clean.dedup 为 exact 或 drop_missing 字段数组。单位变换为去指定后缀、乘 factor、加 offset，应用于该列全部非空值。混合量纲须先确认并逐类转换，禁止猜测或仅改标签。全部缺失时可用 numeric 指定变量类型。
- 角色省略时自动选择，传 null 可关掉相应候选。分类优先低基数标签，其次可能的整数编码。响应优先最后一个变化的非编号数值，x 优先另一个候选。连续唯一整数可能是真实变量，显式指定可覆盖。多元回归给 analysis.predictors 数组。methods 从 group、correlation、ols、categorical 中选，默认尝试适用项。只描述时设 independent 为 false，均值 t 区间对相关样本也不可作推断。
- analysis.queries 可附带只读 SELECT，作用域是按清洗表重建的内存 SQLite 表 cleaned，空值为 NULL，数字列为 REAL，其他为 TEXT。指定 ORDER BY 与唯一别名，避免时间、随机函数及隐式排序。每查询最多 1000 行，正文展示前 20 行。源库 SQL 另见 ingest.json。查询失败保留其他分析，标为部分交付。

## 七项检查点

|检查项|判断依据和边界|
|---|---|
|缺失值|空串、NA、N/A、NULL、NaN、? 默认视为缺失，不含 0。用 clean.missing 替换全局码，missing_by_field 增补。至少三分之二能解析且无补零整数才自动推为数值，失败值在 invalid_numeric 与 changes 留痕。区分原缺失、解析失败、清洗后缺失与模型逐项排除。|
|异常值|先看单位与物理上下界。每列有效 n≥4 时以 1.5 倍四分位距和绝对修正 Z 大于 3.5 标记，MAD 为零不作除法。只标记，不据此推断录入错误。任务要求敏感性分析时另存配置及证据。|
|重复记录|完全重复按对齐后全行字符串判定，近似用 Unicode NFKC、大小写、空白和五位有效数字。主键冲突与缺键单列。保留冲突，确认独立单位后才决定去留。|
|统计假设|先核设计、样本量与分布。SciPy 用 Shapiro-Wilk，适用 n 为 3–5000，否则 n≥30 用渐近 Jarque-Bera，再查中位数中心 Levene。筛查不能证明前提成立。零方差、秩亏和极小样本保留描述与警告。|
|图表选择|分组用观测点、中位数和四分位距，关联用完整配对散点，单变量用直方图，分类用频数或列联热图。频数从零起，窄跨度偏移明示。色彩配合形状，单位与短标签映射见清单。320 dpi 白底 PNG 和嵌入 TrueType 的 PDF 均保留。|
|代码运行|查看 run.jsonl、配置、版本、后端、种子、检查点及失败原因。复制完整输出后运行 python -B code/replay.py 从原始快照重算，或 python -B code/replot.py 复绘。两者在输出目录旁生成新产物。|
|数据库字段|核实实际表、类型、键、行数和查询，不从列名推断单位。纯文件输入明确无库，不能编造查询。坏库、空表、编码异常或未选表须解释对结论的影响。|

## 统计口径与回填

- 两组正态性筛查通过时，按等方差筛查选 Student 或 Welch，否则 Mann–Whitney。多组两项通过用 ANOVA，否则 Kruskal–Wallis。可按预设方案给 group_method 指定 student、welch、mannwhitney、anova、kruskal。三至十二组默认另做 Welch 或 U 两两比较，pairwise 为 false 可关闭。常规检验和两两比较分族，分别校正，默认 Holm，可选 bh。关注方向与效应，秩比较需要额外分布条件才能解释为中位数差。
- Pearson 与 Spearman 分别看线性与单调相关。OLS 包含截距，检查秩与残差，异方差提示时用 HC3。列联表期望频数均至少 5 用 Pearson χ²，稀疏二乘二用 Fisher 双侧精确检验，较大稀疏表用固定边际置换。区间为单项效应 95% 区间，具体算法见 ci_method。默认种子 1729，重抽样区间使用 999 次，退化区间须结合警告。没有估计条件时保留空值。
- result.json 支持 output_contract 字段列表、描述对象、required、required_fields、fields、required_keys 和 properties。校验常见结构、类型和枚举，不覆盖完整 JSON Schema 语义。查看 unresolved_fields 后用 bindings 取 ingest、cleaning、statistics、plots、metrics、artifacts 下的值，支持嵌套对象和数组构造。索引从 0 开始。键内有点号时使用 JSON Pointer，如 /statistics/descriptive/V.1/mean。interpretation 用同样路径绑定实测值，可同时填充 answer。只写方法、限制与可由证据支持的解释，禁止手填统计数。固定证据字段遇到特殊契约类型时，先在工作区适配生成与校验逻辑。
- 审计从磁盘重算摘要和记录数，逐格重放账本，核对有效样本、表内数值与完整报告，检查 PNG 边距与分辨率、PDF 字体和完整性。--recompute 还在相同依赖环境下重跑推断。它不能证明实验设计、字段语义或所有图中文字排版正确，仍需检查实际图件。哈希可发现漂移，不提供防恶意重签的保证。

## 失败与预算

第 1–3 轮读题、列清单、启动首跑。第 4–8 轮读审计和抽样核对。第 9–14 轮只补任务指定分析和绑定。第 15–20 轮验图、复算、验收产物，最后 120 秒优先留给审计和部分交付。不要循环安装库或输出整表。

检查点在阶段文件落盘后提交，记录 SHA-256、父检查点、局部配置与代码签名。失败的阶段返回 2，保存 failure.json、失败检查点和 partial 结果。检查点 degraded 表示有警告，逐条判断是否影响交付。核验未过返回 1，先查 verification.json 和缺失契约。修正后追加 --resume，从首个无效阶段开始，历史版本留在 work/history。工作与输出目录须可写。若环境本身不能写入，明确报告权限问题。

## 最小合成示例

从 Skill 根目录执行，第二条复用首条的目录。

```sh
python -B examples/minimal_example/materialize.py /app/work/demo
python -B examples/minimal_example/materialize.py /app/work/demo --resume
```

首次使用新目录。加 --prepare-only 仅展开 input/readings.csv、schema.sql、lookup.sqlite、case.json、pipeline_config.json 和 templates 下的配置、报告模板。站点编码对应维表主键，obs 是合成记录标识，reading 为毫伏。模板由同一脚本逻辑生成，报告通过配置定制。

**合成示意输出**　对齐 10 行，移除 1 行完全重复，保留 9 行。读数缺失 1 个，8 个有效值均值 5.0 mV，其中真零保留。两组 Mann–Whitney U 为 1，双侧精确 p 为 0.05714285714285714。此例只说明接口，不代表平台成绩。
