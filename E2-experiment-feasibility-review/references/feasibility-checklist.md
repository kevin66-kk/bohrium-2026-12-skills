# E2 复核手册 · 1.0

适用于已有候选与约束的开工评审。事实来自输入文件，检查项是审查框架。阈值、机构级别和时长均由本案给出。不要把本表或合成示例当作外部规范。完整可运行输入见 [三版本示例](../examples/minimal_example/example.md)。

## 先对齐版本和证据

1. 读取实际任务、契约、强制验证与交付文件名。对照清单的文件路径、SHA-256、正文版本、生效期和修订链。每份候选独立建账。比较若干版本时先列出变更的参数、步骤、资源与原文位置，再列约束余量、结论变化及原因。若原件只能确定文件号，保留该号并显式记录版本待核，禁止自行递增。
2. 一项一证据链。source 写成“方案相对路径#节/页/表行或 JSON 指针 → 合同路径#条目/版本 → 原值与单位”。用实际 PDF 页和图表复查文本层，特别核对小数点、负号、上下标、单位、表头、脚注与跨页。YAML 按原文行检索，CSV/TSV 注意带换行的单元格。缺页说明已查范围及所缺内容。不可读部分单列，不用文件名推断结论。
3. 分清论文实测条件、候选提案、组织方前瞻合同、推导值、建议与待确认项。引文只证明其原实验的适用范围。以适用的有效条款审查资源、费用与审批。互相矛盾且无优先规则时保留两个定位与两种结果，记未核实。按同一币种、时间原点和样本单位换算，在 changes 留下原值、算式和原因。
4. 先找不可跨越的失败，再列缺口。一次改动另开版本，记录被改字段、依据、影响及重跑结果。多个可行版本按题设目标、余量与残余风险取舍。同分给并列或决胜规则。不擅自选择最便宜者。若没有可行版，明确暂不启动和最小可验证修订。

## 七维勾检

|维度|对照材料与判定|未解决时的交付|
|---|---|---|
|假设与变量|研究目标、论文图表及方案章节。给出可证伪问题、自变量、结局、混杂、效应方向、单位、判读阈值与失败标准|指出哪项对比不能识别目标效应，谁核定指标|
|对照组|分组表、随机或配对规则、批次分配。辨明独立重复与技术重复，核对空白、基准或适用的正负对照|说明缺组影响，补组须重算样本、机时与成本|
|设备与材料|设备台账、附件、精度、校准有效期、耗材规格、批号、库存、保存、供应与验收|逐件给状态和替代的等效性、时限、费用、放行证据|
|时间成本与样本|步骤、人员班次、机时、合同计费基数、到货、预约、审批、检测周转、样本合法来源、数量与保存期|列瓶颈、等待与并行依据，给超额数和最迟确认点|
|参数范围|逐一核查方案值、单位、允许集合、闭区间、步长、容差来源及组合禁配|给出违例值与阈值，提出域内修订并重跑影响项|
|风险与异常|按故障、批次漂移、样本不足、失窗、越界、缺证分别写触发信号和影响|明确暂停或隔离、复核人、可用备选、重新验收及停止标准|
|伦理与安全|核样本类型、用途、机构范围、有效版本、审批级别、材料、责任人、有效期及数据权限|列所有前置文件与预计周期依据。界限不清转相应专家，未放行不得开工|

## 最小建账规范

输入由 Agent 按原件映射为 UTF-8 JSON。根对象用 `{"case_id":"原标识","plans":[...],"issues":[],"changes":[],"deliverables":{}}`。可直接传规范化 plans 数组或含 review_model 的对象。case.json 同构时省 --spec。支持 candidate_plans、candidates 和候选内的 versions 数组（只继承候选 ID）。需要共用时明确建 shared，仅允许 budget、deadline、available_samples、units、limits_source。所有数值以十进制字符串或 JSON 数值表示。缺失写 null，布尔值用 true/false。不得把缺项补成零。

每个方案包含以下字段。表中的方括号表示数组。按示例生成字典，推荐用 Python 循环逐份读取原始文件以节约上下文。不要从相邻版本复制专属数值。

|字段|内容与判定|
|---|---|
|id, version, source|非空，二元组唯一。亦识别 plan_id 或 candidate_id 及 plan_version 或 revision。无可靠标识时用原文件定位作临时区分，status 置 missing，写明原因|
|budget, deadline, available_samples, limits_source, units|三项上限及逐项来源。units 含 cost、time、sample。样本上限按可用量，窗口统一换成距起点的偏移量|
|checks|键 hypothesis、controls、risk、ethics、safety，每个值含 status、detail、source，需要时 action。可增设任意名字的检查，category 取 hypothesis / controls / resources / schedule / parameters / risk / ethics|
|resources[]|name、kind（equipment 或 material）、state、match（型号/附件/规格及适用条件核实后才 true）、detail、source。核对 capacity ≥ required、precision ≤ max_error，后者指误差上限。设备精度确不适用时列 precision_na 理由。step_id 关联占用或交付节点，若预约节点另设用 booking_id|
|costs[]|唯一 id、quantity、unit_price、source，可含 pack_size、min_packs、fixed、outsource。同一行只加一次附加费。纯固定费行显式给零单价、零数量|
|steps[]|唯一字符串 id、after 前驱 ID 数组、duration、source。首节点明确写 []。detail 记录操作、人数、人时、检测周转等。预约写 lane、start、end。确定免预约才写 booking=false 和依据|
|samples|groups、replicates、points、per_sample、reserve、integer、detail、source。detail 说明来源、保存、取用、可用量及取整口径|
|parameters[]|name、value、unit、tolerance、source，加 min 和 max 或 allowed 数组，可并用，可加 step。纯枚举按原件注明精确匹配，unit 写无量纲并显式给 tolerance=0。缺容差不能自行认定为零|

每行可加 status、action。pass 须附依据，fail 是明确违反，pending 是有待兑现的条件，not_applicable 须附理由与适用条款。missing、unverified、未给出必要证据一律归 unverified_missing_info。新增未编码约束（组合禁配、人员、保存期、验证门槛等）逐项建 checks，写推导与结论。缺失项应保留原行并标记，删除会丢失范围。action 写清谁、何时、提供什么、达到什么阈值、失败后怎么办。

### 四种资源状态

|state|要件|结论上限|
|---|---|---|
|available|现场条件、附件、校准、量和时段均有据|可行|
|outsourceable|服务范围与质量可验证，列 cost_id 及 step_id，纳入传送和检测周转|有条件，待签约与验收|
|procurement_needed|缺库存，有明确供货渠道，列 cost_id 及 step_id，核货期与到货验收|有条件，待到货|
|unavailable|该版缺必需条件且无合格替代|不可行|

未知状态写 missing 并列待核。若原设备不合格但存在替代，原版本保留失败，改版指明替代设备的验收条件、成本、时段和重算结果。

### 复算口径与必验项

- 整包计价用 max(ceil(需求 / 包装量), 最低包数) × 每包价 + 固定费 + 外协费。未设包装按实际数量计，最低量默认为 0。不适用的附加费才可省略。适用但未知时显式 null。各行求和与预算比较。已知小计已超限时，未知行不能消除硬冲突。
- 节点最早开工 = max(全部前驱完成时刻, 可用窗口起点)，完工 = 开工 + 时长。最长完工时刻对照截止并反查关键路径。窗口主导时从该节点起算，工期含前置等待。采购、审查、人员和设备有独立依据才并行。操作、换批校准、占机、读出与送检周转分列，人工时另算人数 × 在岗时长。统一零点、节假日和时区。独占 lane 的正时长区间不得重叠，首尾相接允许。脚本核验所给排程，不自动寻找替代时隙。可移位时另版串行或改窗复算。
- 组数 × 独立重复 × 采样点 × 单次用量 × (1 + 额外余量比例)。integer=true 在末尾向上取整。若合同用回收率、含损耗的净量或逐组取整，按原公式另算并在 checks 登记，不得混同。保存时限还需对照实际周转。
- 连续参数用 [value − tolerance, value + tolerance] 完整落入 [min,max]。离散集合核中心值，步长核 (value − min) 是 step 的整数倍。允许域是联合表时核整行组合，不将各列任意拼合。题设要求验证、寻优或最小改动时在 work 写短脚本，用 itertools.product 或合同列出的合法元组逐项代入，记录枚举规模、失败原因计数、并列处理、目标与复核算式。对入选值独立代回，检验阈值等号、相邻点与最小翻转量。需实测才知道的量只给验收门槛和失败路径，不能虚构测得改善。
- 人工复算可用 `from decimal import Decimal as D, getcontext, Inexact`，设置 `getcontext().prec=100` 与 `getcontext().traps[Inexact]=True`，再用 `q,r=divmod(D(qty),D(size))`、`packs=max(q+int(bool(r)),D(minimum))`。缺数保持未知。保留分项、单位、上下限与差额，按合同规定的时点舍入。

### 伦理与安全分级速查

以下是情景审查分流，实际级别以提供的机构条款为准。每条记录适用性、申请人、所需材料、状态、预计等待来源、覆盖范围、最迟获批节点与逾期处置。

|情形|核验凭据与转交|
|---|---|
|不涉及或豁免|核对适用范围及书面判定依据，禁止从沉默推断豁免|
|一般设备与材料|查授权人员、有效操作规程、培训和防护记录，交设备或安全负责人签核|
|涉及人体、动物或个人数据|分别交相应伦理、动物管理或数据治理机构核对批准、同意或豁免、用途、访问与留存边界|
|危险因素或受限场所|由机构安全负责人核风险分级、场所许可、专项评估、应急与处置文件。未确认前暂停|
|在审、过期、范围不清或明确禁止|在审计入等待且待核，范围变化需复审。明确禁止、拒绝且无替代或确定赶不上则判该版不可行|

## 交付和复跑

- 矩阵保存原始账本 input、精算 calculations、逐条 checks、blockers、conditions、uncertainties 与版本对照。报告呈现同源表格和勾选项。结论优先级为硬失败 infeasible → 缺口或前置条件 conditionally_feasible → 全部通过 feasible。result.status 说明交付完整性，complete 与 partial 均不表示已获许可。
- result 自动含 case_id、status、evidence、uncertainties、changes、boundary、plans、comparison、conditions、risks。原契约中超出自动字段的内容按名称和原类型放入 deliverables，例如推荐理由、论文依据、候选修订及验证记录。未知字段初次落为 null 并提示 unresolved，补齐后再审。--merge 只用于同一账本，保留补写的扩展字段，自动字段始终重算。变更账本后去掉 --merge。
- 默认扫描清单和 review_model.json 位于输出同级 work。异地模型审计加同一 --spec。审计以有理数和拓扑排序复算，检查版本、原件哈希、全部表格、必填键和常见类型。清单中可确定的结构化 ID 与版本必须逐一覆盖。source 中箭头前的首个定位若命中候选表行或 JSON 指针，须对应当前版本。其他格式手工核对。ledger=matrix_only 表示只能复核矩阵内的输入，须回查模型。审计不能证明转录无误、文献适用或专项验证已做。按原案逐项对读，额外文件放 /app/output。
- 材料缺失列需补件、影响版本及结论上限，无法判定列待专家决策与触发点，运行失败记具体命令、失败原因与已保存成果。脚本异常先保存诚实的部分 result.json，再逐一修复。边界声明要涵盖组织方前瞻合同不等于实际机构资源、实时供应商报价、正式伦理或安全许可及未来测量结果。
