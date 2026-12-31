# 设计与复核手册

以原始 `case.json`、任务说明和科研材料为准。先制作一行一条的要求表，列出「原文定位｜约束或判据｜单位和适用范围｜绑定字段｜验证式｜通过条件」。原始案例有特定分支、档位、版本名、格式、硬阈值或验证命令时，逐项执行，额外结果放进 `deliverables`。不要假定题目只考脚本能检查的条件。

## 1 从证据到判读

- 用 `python -B scripts/inspect_plan_inputs.py --out /app/work --show study.pdf --loc p:2` 查指定页，文件名按索引替换。可加 `--lines 1:60`，按片段内行号分批读完。CSV/TSV 的 `row:1` 是首条记录，带换行的引号字段占一条。XLSX 用 `工作表!行号`，列以制表符分隔，原始空列保位。JSON、YAML、MD、TXT 用 `file`。回看图、表脚注和方法段，核对单位前缀、负号、误差及条件。组织方可行域只来自本次契约。
- 在 `evidence` 里为每条短引指定唯一键。值为 `{"file":"price.csv","loc":"row:2","quote":"A,3,50"}`，必须是提取文本中连续原句，可另加页内表号、列名或 JSON Pointer。每个 `refs` 是键的数组。JSON 优先引用单条完整记录，CSV 引表头和相应行。避免引用整篇或让无关数字混入。逐条复核「引文究竟支持什么」。脚本会核对原文件、SHA-256、定位、逐字文本、数值覆盖和可识别的同名字段，不能判断推论是否成立。
- `design.question/hypothesis/decision` 依次写比较对象与时点、可证伪的预期方向、主终点及支持/否定/不可判的判据。写对照通过条件、参考值出处、可接受偏差、重复不一致的处置和解盲时点。阈值若为设计假设，明确标注，列入待确认。不要把文献的历史均值写成本次未来结果。
- `variables` 至少含 independent、dependent、confounder 三种 role。各写 name、definition、method、unit、range、refs。指出实验单位、独立重复与技术重读，批次、顺序与操作者如何随机化、分层或固定。描述原始记录字段和单位。减少独立重复会影响精度，除非有依据和计算，不给检出率或功效承诺。

## 2 对照矩阵与样本账

每个版本的 `arms` 行有唯一 id、kind、condition、excludes、levels、reps、refs。写清实际取值、对照和谁比较、预期判别模式与失败后哪些结论作废。

|kind|与谁比较|排除的混杂|不通过时|
|---|---|---|---|
|test|主比较组|固定除自变量以外的条件|不跨不平衡批次解释|
|blank|无目标信号的同流程空白|本底、残留或污染|查零点与批次|
|negative|匹配载体或未处理对象|基体、处理本身的效应|暂停归因|
|positive|已知能响应的参考物|系统失灵、假阴性|停止判读并复核校准|
|gradient|至少两个明确水平|饱和、非线性、方向反转|限制判读区间并重算|

`samples = Σ(levels × reps)`，两项均为正整数。每组都计样本、材料和机时。异质重复分行，别把同一读数既当实验又当对照重复计入。若契约按测位计数，同时另列独立样本数。将契约必需的 kind 放入 `limits.required_controls`。确实不适用的通用对照须移出该列表并在 `limits.control_exceptions` 按 kind 写明依据、替代检验及残余风险。不得豁免原始要求。

## 3 资源、参数与时间轴

草稿的 E、M、P、S 仅是可改名的键，每个步骤列 `devices/materials/params` 键数组。步骤的 action 写执行者、输入、操作、记录、完成门槛与失败去向。所有必用项均要绑定。仅备选资源可标 `optional:true`。选择替代项要重验量程、单位、价格、可用性与校准可比性。

|对象|必须核对|计算约定|
|---|---|---|
|limits|currency、budget、deadline_h、可选 min_samples/max_samples、refs|单一币种，同一时间原点，时间统一为 h|
|equipment|model、unit 为 h、rate、cap_h、windows、available、substitute、refs|每台独占，windows 为可预约的 [起,止] 数组，空数组表示无窗。实际占机总时长核 cap_h。可选 billing_h 为每段向上取整的计费粒度|
|materials|spec、unit、price、stock、available、substitute、refs|价格按单位，提供 pack 时按整包计价，库存仍按原单位。available 为布尔值，未知不可填真|
|domains|device、unit、values、range、basis、on_exit、refs|数值有限列表或闭区间 min/max 加 step，从 min 起步。range 为设备闭量程。类别参数用字符串列表 values 与设备档位 supported 取交集|
|params|每键含 unit、value|value 可为单值或逐个检查的数组。在 condition 或另表给出与臂、步骤的对应关系|

参数依据分开记载。手册限定具体型号、档位与分辨率。预实验只支持同体系已覆盖的工作区间。论文只证明其报道条件。没有本案依据的参数标待确认。取组织方有限域、设备量程、材料兼容范围的交集，空集即停。保留不同来源的原单位和换算式，不能擅自扩大允许集合。检查每项相互依赖条件和禁配组合，逐版用 Python 枚举过滤。规范字段中的数值需能在本项引文找到，跨单位推导无法直接验证时附换算底表并标明待复核。

步骤 `h` 为正时长，`after` 为前置 id 数组。按任务优先级排列，循环或未知前置会被拦截。可加最早 `release_h` 或固定 `start_h`。有通量依据时给 `per_sample_h`，独立检查 h = setup_h（默认 0）＋ samples × per_sample_h。每段在全部所需设备窗口交集内连续排放，独占已占用的区间。人员不足时加前置关系，勿默认可以并行。计入预热、转运、清洗、记录和复核。最晚结束为工期，按依赖和争用回溯驱动链，窗口等待见 schedule。净节省 = 全部时长之和 − 工期，可为负。无窗时仅给试排。列表调度不保证最优，尝试调整顺序和批次再判冲突。

每种 `usage` 的 unit 必须与库存一致。需求 = samples × per_sample ＋ Σ(臂计数 × per_arm[臂id]) ＋ fixed ＋ reserve，per_arm 为可选的每份额外消耗。逐项核库存，写清备用与重测的费用来源。费用 = 计费机时 × rate ＋ 各物料计价数量 × price ＋ 其余 `fixed_costs` 各行 qty × price。每行写 item、qty、price、refs。禁止重收已包含项目。复测未纳入预算或窗口时应停测并重新申请。

若有额外数值硬条件，可在 `limits.rules` 数组写 `{"name":"阴性对照测位下限","path":["arm_counts","negative"],"unit":"测位","min":2,"refs":["limit"]}`。path 从每版 audit 取重算值，第二个键用实际臂 id。可检查 cost、duration_h、samples、booking_h 下的具体设备或 inventory 下某材料的 margin 等数值。给出 min、max、values 中至少一项，额外规则与基础硬条件必须同时满足。逐项核实单位和原文语义。多条同时结束的关键路径见 critical_paths，超过 32 条时查 schedule 的 tied 前置关系。价格缺失时总价保留为空，检查其余分项，不以零元计。

## 4 修订、异常与复跑

1. `versions` 按 v1、v2、v3 排列。v1 给有科学依据的基线，不人为制造违规。v2 用实际最紧余量定位瓶颈，仅修改能解决问题的量。v3 比较合规候选的对照覆盖、独立重复、并行机会和止损余量。前两版可展示冲突，终版须满足所有硬条件。若组织方给出三份既有方案，保留原 ID、原值和修订前后映射。
2. v2、v3 可用 `extends` 继承紧邻前版。顶层字段整体替换，改 steps 就要提供完整步骤数组。每版单写 change 与 tradeoff，列约束触发、旧值、新值、影响和残余代价。可用 `claims` 填声明的 cost、duration_h 等对账。selection 解释为何推荐 v3，relaxations 列若需放宽的量、理由和授权人。版本差值均为后版减前版。
3. `risks` 每行写 mode、trigger、stop、alternative、refs。至少逐项评估污染或漂移、无信号、重复性差、样本不足、缺货和排满。给出何时检查、客观阈值、立即停止的环节、封存记录、谁确认后何时可重启。若条件不适用说明理由。确认项单列 safety、ethics、equipment、expert，写待谁核对什么。uncertainties 记录外推限制与未证实假设。影响硬条件判断的缺口另列 blockers，强制 partial。
4. `deliverables` 按契约补齐额外键。若某个额外键要求完整的计算结果，可用字符串 `$plans`、`$comparison`、`$validation` 或 `$experiment_plan` 引用。自动生成的 selected_plan 是版本 ID，plans 含分版 audit。核对原文要求的嵌套类型、键名、个数和附件。若需特殊格式，用工作目录内的 Python 从审计结果按原契约转换并独立复核，保留原审计链，无法满足则如实标明。
5. 校验命令去掉 `--merge` 可预演。加上它会发布三件套，首次可合并已有同案例 result.json 的额外字段，后续只改草稿。追加说明写在 Markdown 末尾标记之后，重跑保留。只读 `--check` 应重新核对原件与三件套。退出码 0 为规划检查通过，1 为 partial 或三版均冲突，2 为运行失败或文件不一致。后两者要看 issues 或标准错误，不能把上次输出当作本次成功。查清被改文件后另存旧版，从草稿在干净目录再生。
6. 所有检查以实际输入和已映射规则为限。缺价格或预约依据时不得以零代替。区分缺材料、条件矛盾、解析失败。三版均不可行只说明已检查的候选失败。要声称全域不可行，须另交枚举覆盖或数学下界证据。

