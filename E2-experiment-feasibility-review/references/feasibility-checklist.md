# 七维可行性检查表

## 固定原案与证据

按清单 path、sha256、text 核原件。分开三个 ID × 确切版本，查生效期、替代关系与共用条款适用性。禁止跨版补值。论文支撑方法，合同限定情景。

每版每项硬约束一行。两端连续逐字短引保留原单位和限定语。余量以富余为正，标明是否含等号。定性项对照事实，缺数留未知。

|ID、版本、步骤|方案原文件定位与短引|依据原文件定位与短引|换算及精确代入式|阈值与余量|判定、影响与处置|
|---|---|---|---|---|---|

相对路径加页/图表、物理行、工作表及单元格或 JSON 指针。核表头、跨行、脚注、符号、日期和公式缓存。缺页或冲突列出处、影响及补件或双算结果。

## 每版七维

|维度|复核方法|
|---|---|
|预算|核币种、计费基数、阶梯、最低机时、人工、外协、运税、附加费和舍入。包数=max(起订包数,⌈含损耗需求/每包量⌉)。缺价列已知小计与未知项，仅在可证下界超限时据此否决。|
|工期与预约|统一零点、时区、班次和工作日。列审批、到货验收、准备校准、占机、换批清洗、等待、周转与记录的前驱、起止、人时。开工=max(前驱完工,开窗,资源释放)。核连续独占窗口、设备与人员并发、关窗及总截止。可合法移位时先查替代排程。|
|设备与参数域|逐项比型号、附件、容量、精度、校准、SOP 与参数联合域。核单位、允许集合、步长原点、端点、禁配、容差带与仪器误差。|
|样本与耗材|逐组逐批核来源、独立与技术重复、时点、单耗、对照、质控、留样、重测、损耗、保存与失效。按规定区分额外余量和净得率倒推，按指定层级取整。分组不可互换，库存总量不能证明组内足量。|
|科学性|从论文和原案列可证伪假设、自变量、结局、关键步骤、判读阈值和失败标准。核空白、基准及适用的阳性/阴性对照、随机或配对、独立性和批次混杂。说明缺组对识别的影响。|
|伦理与安全|核样本类型、用途、个人数据权限、风险分级、培训、审批层级、申请材料、等待期、许可范围与有效期。豁免也须凭证。过期、在审或范围不清即暂停转审。|
|风险与异常|对设备故障、批次偏差、样本不足、丢窗及参数越界，列触发信号、后果、暂停隔离、复核人、重验、降级和终止准则。无安全备选则停止。|

## 从分支到账目和决策

1. 分列沉没、不可撤销预购和后续增量，重合项计一次。按预算口径算名义总额。最早止损列节点、已付、未付必付与退出费。互斥分支不相加，分别标出成本、完工、消耗的最坏路径与极值。
2. 资源标 available / outsourceable / procurement_needed / unavailable / unverified_missing_info。硬失败优先判不可行，低价不抵消。关键事实不足且不能定界判无法判定。待采购、外协或待批且条件可验收时至多有条件可行，全部核实才可行。映射到原枚举。
3. 原案按当前与齐证后分别排序，列淘汰与并列依据。无可行版暂缓。按需穷举合法元组，记域来源、规模、可行数、淘汰口径，独立代回最优解。
4. 单变预算或工期重排，区分单版达标与推荐翻转。列精确临界值、等号归属、两侧首选。按步长验邻点和首个翻转点，连续域写开闭区间。无翻转给界或穷举证据。
5. 对不可行原案列不可约冲突集（IIS），证明合取无解、逐删任一条后该子集有解。另列获准修订（降通量、分阶段或换合规窗口），注明最小化目标、改变量和更小改动失败的证据，重算全部受影响约束。不得牺牲安全伦理、核心对照或必要重复。域内无合规修复则明示，禁回填原判。
6. 安全、伦理、设备档期、专家确认各一行。列材料已证实、待核实假设、责任人、时限、凭证、验收阈值、逾期停止与备选。两份交付共用结论和数值，changes 记换算、假设与修订。

## 在工作区复算

```python
import sys
sys.path.insert(0, "/skills/weekly-skill/scripts")
import calc_feasibility as c
```

用原数字符串、整数或 Decimal。CLI 返回数字字符串，交付恢复契约类型。缺数不套默认值。

- `c.charge(quantity, unit_price, pack_size=None, min_packs=0, fixed=0, outsource=0)` 返回 billed 和 subtotal。整包填包价，按件起订先取大再换包。一次性费用勿重复。`c.total(*amounts)` 求同单位和。
- `c.schedule(steps, deadline=None)` 每步含 id、duration，可加 after 列表、start、end、lane。查 missed、critical_path、late、overlaps。仅核给定排程，首尾可接。
- `c.samples(groups, replicates, points, per_sample, reserve=0, available=None, integer=False)` 按组×重复×时点×单耗×(1+额外余量率)，integer=True 仅末尾上取整。查 need、remaining、enough。
- `c.in_domain(value, low=None, high=None, step=None, tolerance=0, allowed=None)` 核成员、从 low 起的步长与容差带闭区间。开区间和有意义的前导零另核。

```sh
python -B /skills/weekly-skill/scripts/calc_feasibility.py total 59.90 20.20
python -B /skills/weekly-skill/scripts/calc_feasibility.py schedule A:5 B:6 M:2:A,B:4:8:Q --deadline 8
python -B /skills/weekly-skill/scripts/calc_feasibility.py samples 2 3 1 1 --reserve 0.2 --available 8 --integer
python -B /skills/weekly-skill/scripts/calc_feasibility.py domain 100 --min 90 --max 110 --step 5 --tolerance 1 --allowed 95 100 105
```

排程写作 id:时长:逗号分隔的前驱:开窗:关窗:独占资源，可留空或省略尾部。示例 M 在 max(5,6,4)+2=8 小时恰好关窗。
