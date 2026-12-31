# 七维可行性检查表 · 3.0

适用于已有研究目标、候选方案和约束材料的开工评审。判据来自当案适用条款。下列模板帮助核对，交付结构以原契约为准。

## 先对齐版本和依据

读真实任务、契约、强制验证与报告要求。按清单 files 的 path、sha256、text 回读原件和工作区内的完整提取本。plans、contracts 是定位提示，须独立查找漏项。区分候选 ID、修订号、正文和文件名的版本，核对生效期、撤回与替代关系。身份有冲突时并列来源，按文件定位临时区分，禁止擅自合并。共用条款须能证明覆盖该版本。

先建三列版本差异表，每列只填本版原值、单位和定位。逐行标相同、改变、删除、缺证、冲突。v2 删改的约束不得回写 v1，v1 的未重复条款也不能自动沿用到 v2。单独编号建议稿并指向原案。version_diffs 的 missing 仅指该记录缺字段。clause_hints 按关键词定位脚注、独占、换料、整包、审批、对照、守恒、复验和外协，提示有数量和长度限制。无命中也要核对原页。

每条关键判断连起两端证据。建议报告表头如下。

|版本与步骤|方案短引及定位|论文或条款短引及定位|占用、算式、阈值、单位、余量|结论、影响与不确定性|责任、时限、凭证、止损、替代|
|---|---|---|---|---|---|---|

- 定位用相对文件名加 PDF 页、图表、章节、CSV/TSV 物理行、XLSX 表名及单元格、JSON 指针或文本行。核对表头、脚注、跨页、负号、小数点、上下标及单位。表格引号内可换行。XLSX 数字可能是日期序号，公式及缓存需回到原表核验。PDF 扫描或缺页不得推测。
- 分开标识论文在原条件下的观察、候选主张、组织方情景合同、计算推导、建议与待核实事项。论文不能证明本地可用性。条款冲突先查适用性和优先级，无法消解时保留两套依据、测算和影响。禁止从其他版取数填空。
- 缺输入列明查过的材料、待补件及影响。无法判断写明需哪类专家核实。工具失败记录原因、已完成范围和恢复办法。若题设无特殊枚举，可用 complete / partial / failed 表达交付进度。完成评审仍可能得出不可行。

## 每版必核的七维

每行逐版标通过、硬失败、待核或有依据的不适用。同一维度内各硬约束分列，禁止投票或用均分盖过单项失败。区分“明确不设必要对照”和“材料未写明是否有对照”。

|维度|核对材料、量化方法与判定|
|---|---|
|假设与变量|复原研究问题、自变量、因变量、混杂、适用对象和边界。按论文方法和本版章节列关键步骤、判读指标、方向、阈值与失败标准。评估可证伪性，不能把预测当观测。|
|对照与重复|查基准、空白、适用的阳性/阴性对照、独立重复与技术重复、随机或配对、批次混杂、重测触发与确认规则。缺组解释为何失去识别能力，补组须重算资源。|
|设备、材料与样本|核型号、附件、容量、精度、校准、操作资质和替代兼容性。逐组逐批列来源、时点、单耗、备用、保存与失效，算可用量减分配及损耗。总库存够不能证明不可互换各组都够。分组台账缺失须补证。对照、质控和留样不得重复占用，额外余量、净得率倒推、逐组取整须区分。|
|时间与成本|逐支列工序、关键路径、预约、机时、人时、材料与分项收费。用下面的核算规则核对预算、时限、并发与窗口，给最坏分支名和余量。|
|参数范围|核 SOP、设备误差、单位、允许集合、区间端点、步长原点、容差及禁配组合。区分中心值和整个容差带。仪器误差与设定容差按原条款处理。|
|风险与降级止损|逐项列设备故障、批次偏差、样本不足、时窗丢失、偏离阈值与缺证等触发信号、后果、暂停/隔离、复核人、替代方案、重验和终止准则。必要时明确无安全备选。|
|伦理与安全|按机构原条款核人体、动物、个人数据、危化和生物安全的适用性、风险级别、审批层级、材料、责任角色、培训、范围、版本、期限和等待依据。豁免须有凭证。过期、在审或范围不清时暂停并转相应负责人。明确禁止或无法按期放行则否决。|

### 同口径核算

- 固定预算币种、价格表版本、班次、时区、工作日和起点。核计费基数、合并采购范围、最低包数、阶梯价、最低机时、人工、外协、运税、附加费及一次性费。按合同指定节点舍入。未知价只报已知小计，非负费用下界已超限可直接否决。
- 每个合法分支完整计入对照、复测、确认和返工。共用库存先合计需求再整包进位，禁止每步重复计固定费或重复使用同一余量。互斥分支不相加，成本与完工分别取最大值，记录各自达到上界的分支。无限重试或等待无上界时不能声称保证达标。
- 列准备、前置审批、供货验收、外协交接周转、换料或灭菌缓冲、校准、占机、等待、复核记录的依赖。资源独立且前驱允许才并行。按需追溯最迟节点，取所有后继最迟开工与自身关窗、总截止的最小值再扣本步占用。共同容量、连续时长、多时隙须另核。

## 在工作区按需调用

```python
import sys
sys.path.insert(0, "/skills/weekly-skill/scripts")
import calc_feasibility as c
```

函数接收字符串、整数或 Decimal，数值返回 Decimal。读数时可用 `json.loads(text, parse_float=Decimal)`。CLI 以 JSON 输出，数值用十进制字符串表示。交付时按原契约保留数值类型与精度。未提供的必要数字保留未知，不要以默认值代填。

- `c.charge(quantity, unit_price, pack_size=None, min_packs=0, fixed=0, outsource=0)` 返回 billed 和 subtotal。整包用 divmod，余数非零则商加一，再与最低包数取大，乘包价后加一次固定费及外协费。若起订量以件计，先按件取大再换包。无包装按实际数量计价。`c.total(*amounts)` 求同单位合计。
- `c.schedule(steps, deadline=None)` 每步只需 id、duration，可选 after 前驱列表、start、end、lane 独占资源。开工取最迟前驱完工与开窗时刻的较大值。查 timeline 的 missed、duration、critical_path、late、overlaps。窗口主导时关键链从等待后的节点起算。正时长占用首尾可相接。只核给定排程，出现重叠先查可否合法移位，再判是否无解。
- `c.samples(groups, replicates, points, per_sample, reserve=0, available=None, integer=False)` 计算组数 × 重复 × 时点 × 单耗 × (1 + 额外余量率)，integer=True 仅末尾上取整。查 need、remaining、enough。试剂可按批再加死体积等合同项。
- `c.in_domain(value, low=None, high=None, step=None, tolerance=0, allowed=None)` 核离散成员、从 low 起的步长和容差带闭区间。开区间或特殊原点另核。类别区分大小写，数字标签按数值等价比较，编码前导零有意义时直接比较原字符串。

```sh
python -B /skills/weekly-skill/scripts/calc_feasibility.py cost 8 29.95 --pack-size 5 --min-packs 2 --fixed 20.20
python -B /skills/weekly-skill/scripts/calc_feasibility.py total 59.90 20.20
python -B /skills/weekly-skill/scripts/calc_feasibility.py schedule A:5 B:6 M:2:A,B:4:8:Q --deadline 8
python -B /skills/weekly-skill/scripts/calc_feasibility.py samples 2 3 1 1 --reserve 0.2 --available 8 --integer
python -B /skills/weekly-skill/scripts/calc_feasibility.py domain 100 --min 90 --max 110 --step 5 --tolerance 1 --allowed 95 100 105
```

排程参数为 `id:时长:逗号分隔的前驱:开窗:关窗:独占资源:buffer`，可留空或省略尾部。buffer 追加在该步末尾，占同一窗口和资源，阻塞后继，返回的 duration 已含它。不同资源的缓冲要独立建步。示例中的采购 A 和回执 B 可并行，M 在第 6 小时开始，第 8 小时结束，恰好关窗。

### 多分支、整改与临界点（按需导入，不约束交付格式）

`c.margin(name, used, limit, relation="<=")` 返回带符号 slack、非负 deficit 和 ok。下限用 `">="`，两种方向均为负值违约。离散集合、审批和科学性直接给实值、允许状态与结论，不虚构数值分差。

```python
# 示意分支。真实项目须按各自来源构造每个分支。
b = dict(costs=[dict(quantity=8, unit_price="29.95", pack_size=5, min_packs=2), "20.20"],
         steps=[dict(id="采购", duration=5), dict(id="回执", duration=6),
                dict(id="读数", duration=2, after=["采购","回执"], start=4, end=8, lane="Q")],
         device="Q", stocks={"对照":[3,4,3], "总片数":[[3,3,2],8]},
         domains={"积分":dict(value=100, low=90, high=110, tolerance=1, allowed=[95,100,105])},
         gates={"science":"pass", "safety":"pending", "纸":"procurement_needed"})
r = c.review("P/v2", {"规定流程":b}, budget=100, deadline=8)
print(r["branches"]["规定流程"]["constraints"], r["hard_violations"], r["pending"])
print(c.minimum_remediation(r))
```

- `review` 对每版单独调用，branches 为分支名到完整输入的映射。CLI 子命令 review 也可从标准输入读同名四参数 JSON。costs 各项为非负金额或 charge 参数，未知填 None。steps 用 schedule 参数。stocks 各项为 [占用或分项列表,可用量,可选科学下限]，未知量用 None。domains 各项为 in_domain 关键字参数。无适用项才填空映射。gates 按事项给资源五态或 pass / pending / fail，缺 science 或 safety 默认待核。所有未覆盖的硬约束和关键缺口须另列进 gates。缺前置时长则保留未决并另算已知下界。返回各分支 constraints、timeline、conflicts、成本明细，以及全版最坏 total_cost、duration、cost_branches、time_branches 和裁决。脚本只核已给的数据，不能证明分支齐全。
- `c.minimum_remediation(r, {"改稿编号":重算后的同版结果}, sample_keys=["对照"], allow_budget=False, allow_delay=False)`。仅枚举有依据的改动，保留版本、上限、分支及原约束名，分别重建费用、排程、消耗、门槛。逐项核准后才允许放宽上限。budget_add、deadline_add 为固定配置下所需最小增量，不能修复独占窗、禁用或对照缺失。按组列最大缩量 sample_cut，缩样须输入科学下限。换机须明确 device 及替代资质。补证清单 proofs 取待核门槛并集，具体分支见 pending。minimal 只保留增额、延期、各组缩量、换机数和补证集合均无法同时改善的路径。任一更小且其余不差即淘汰劣解。rejected 给阻断项和数值下界。无解写明搜索域，不能宣称全局最小或凭建议稿放行。
- `c.flip_boundaries([r1,r2,r3], ["P/v2","P/v3","P/v1"], "0.01","0.1")`。优先序必须按当案目标与并列规则独立算出。适用共同上限、零起点等距格点、固定优先序及成本工期不随上限变化的情形。固定另一上限，排除其他硬伤，按候选需求上取整至首个合法点，列首选变化的 at、below、equal、above 及距当前最近的下调/上调后新上限 down/up。None 表无首选或无翻转。仅在有据假定全部待核门槛可如期兑现且数值不变时，另算 include_pending=True。非等距域、动态目标或修改分支须逐点重算。

## 从证据到决策

|必需资源状态|判断依据及处置|其余条件满足时的裁决上限|
|---|---|---|
|available|规格、附件、数量、校准、人员、时段均已核实|feasible|
|outsourceable|有合格渠道，计入签约、交接、周转、费用与验收|conditionally_feasible|
|procurement_needed|有供货依据，计入起订、货期、到货检查和费用|conditionally_feasible|
|unavailable|明确排除且原版无合格替代|infeasible|
|unverified_missing_info|未提及、有歧义或缺关键证明，列补件和核实人|conditionally_feasible|

每条启动条件独立写五要素。例如采购员须在第 5 小时前提交规格相符的两包验收单，逾期冻结上机，转核另一获准的供货路径并重算。合规负责人须在第 6 小时前取得覆盖该版本和用途的有效回执，逾期停止该版，若无合规替代则暂缓。示意时限须换成当案倒排结果。撤销条件须有实际凭证并重验其影响。

1. 硬失败优先判 infeasible。技术、科学、伦理或安全硬缺陷不得用低成本、加权分抵消。有缺口或仍需采购、外协、审批时至多 conditionally_feasible。每个条件写明谁在何时前提交什么、验收阈值、未达时停止与替代路径。全证据通过才 feasible。
2. 需要比较时，按原目标和约束用 Python 对同一口径排序，分开当前可启动与条件兑现后的结论。逐版列淘汰原因与余量。没有可行版时明确暂不启动，提出最小修订并另算，不能回填原版。
3. 要求穷举时，独立维度用 itertools.product，联合域仅遍历合同合法元组。先查约束再按目标排序。记录域来源、规模、每个候选可复算值、失败原因计数口径、可行数、最优与并列规则。对推荐值从原数独立代回。翻转分析固定其他条件，验证等号、相邻点及最近使结论改变的合法值。若域内不能翻转，给出穷举证据。
4. 结果和报告共用同一份已核算数值。报告先给决策、对比和下一步，再列分版依据、风险、确认项与变更。changes 说明换算、假设和修订前后差异。保留题设要求的专项验证产物。情景评审不代表真实报价、正式许可或实测未来响应。

体检按实际契约运行，以下仅说明识别范围，不另设交付字段。

- 版本和裁决可识别 plan_id、candidate_id、version、decision、verdict、版本、结论等。正文提及不能替代独立裁决。核对 hard_violations、evidence_gaps 和资源状态是否与可行结论冲突。
- 在同一记录内可复核 cost_items 分项合计、timeline 末步完工、分支上界、预算和工期余量、约束的 used / limit / slack。金额和时间须同单位。混合单位、自由文本算式、复杂 schema 与定制目标仍需独立复算。
- 引用示意 `{"file":"task.md#L1","quote":"原文中的连续短语"}`。页行可写 `paper.pdf#p.3:L2`，跨物理行的单元格写 `rows.csv#L2-L3:C4`，工作表写 `book.xlsx#设备!F8`，JSON 写 `case.json#/plans/0`。提取差异、同名文件和表格重排可能造成误报。警告须回到原件判断，不能据此删除有效证据。逐件核查报告及附件。
