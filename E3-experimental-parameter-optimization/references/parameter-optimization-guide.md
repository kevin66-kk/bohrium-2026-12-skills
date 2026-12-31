# 有限域实验规划与复核指南

## 从原件到三份独立账

输入变更后重新盘点。先读 `opt_brief.json` 的 contract 字段路径、candidates、constraints 和 warnings。required 相对父对象，[] 表示逐项核验。missing 只说明这一版未定位该类信息。按 case.json、task.md 和真实原件逐项确认，不将关键词或文件名当事实。`opt_inputs.json` 的 files 保留可提取全文与 SHA-256，candidate_refs、constraint_refs 和 clues 可回查遗漏、脚注、否定和例外。查 PDF 实际页与印刷页、表图和注脚，核 OCR 正负号、指数和单位。表格核空列、合并格和公式缓存。JSON 指针中 ~、/ 分别转义为 ~0、~1，金额保留原数字串。

1. 明确相对基线要检验的效应与反证条件。区分可控变量、固定量、干扰、实验单位、对照、技术复读与独立重复。论文提供机理与适用范围，历史数据支持估计，组织方契约规定情景条件。核批次、设备、测法、币种、计时起点和版本可比性。来源冲突先查权威版本和适用范围，同范围硬界取交集，未解分情景，禁止平均或借用。
2. 以文件、原 ID、版本锁定三行。按每版原参数、原顺序独立复算，已失败也列其他可核项。修订另列原值→新值、依据、响应/费用/工期差额和未决项。每条原要求按下表落账，正余量为有余，开端点等号仍失败。

|版本与参数|文件、页行、逐字短引|单位换算和代入|阈值及余量|通过/失败/未知与处置|
|---|---|---|---|---|
|合成例 B/r2，档位|task.md L1「板材上限2档」|设定2档，示例按无偏差|2≤2，2−2=0档|通过，若漂移为正则暂停|

3. 每条路径从公共前缀起算处理组、对照、复测、独立确认、损耗及留样。按许可合并的批次汇总。净需=max(0,总量−免费库存)，净需为零不买，否则包数=max(起订包数,⌈净需/包规⌉)。列单价、条件费、固定费、税运、舍入点、余额。预购不可退时，各物料按跨路径最大需求备齐，每条路径只计一次承诺和新增支出。对比按需名义、预购后正常、止损、最坏费用，互斥路径取最大。最晚完工可能属另一分支。无概率依据不算期望。每个止损节点按已完成前缀加必需收尾重算，区分校准失败与读完空白才失败。
4. 工序写准备、装卸、清洗切换、冷却、等待、运输、确认和交接。统一纪元、时间单位、预约粒度。按吞吐量分批，每台机位和不可并行人员分别建独占资源，列依赖、可用窗、拟占用区间、首尾余量。区分依赖关键路径、总占机和含等待的日历完工。单点可行后仍需联合排整轮。

## 计算接口和最小调用示例

Python 3.9+ 标准库。三个命令都接收单个 JSON 对象，直接传入或从 stdin 读取。结果到 stdout，Decimal 和分数输出为字符串，按真实契约显式转型。以下均为合成示例，不作正式数据。

独立沙盒的 `/input/task.md` 首行为「板材上限2档。规划响应=10+2x AU，先最大化响应再最小化最坏费用。采购预付，末片丢失切换复测一次，再失即洗停。」示例 `/input/case.json` 如下，直接复用下列 audit 输入作为其余实验条款，置于 `/input/terms.json`。

```json
{"case_id":"demo","output_contract":["plans","choice","sources","status","uncertainties","changes","confirmations","scope"]}
```

```json
{
  "candidates":[{"id":"A","version":"r1","values":{"x":1}},{"id":"B","version":"r2","values":{"x":2}},{"id":"C","version":"r3","values":{"x":3}}],
  "domains":{"x":[1,2,3]},"limits":{"x":2},
  "steps":{
    "blank":{"resource":"R","duration":1,"use":{"plate":1}},
    "sample":{"resource":"R","duration":"$x","repeat":2,"use":{"plate":1}},
    "switch":{"resource":"R","duration":1},
    "retry":{"resource":"R","duration":"$x","use":{"plate":1}},
    "confirm":{"resource":"R","duration":1,"use":{"plate":1}},
    "wash":{"resource":"R","duration":1}
  },
  "serial":{"nominal":["blank","sample","confirm","wash"],"retry":["blank","sample","switch","retry","confirm","wash"],"stop":["blank","sample","switch","retry","wash"]},
  "required":{"nominal":{"blank":1,"sample":2,"confirm":1},"retry":{"retry":1,"confirm":1},"stop":{"wash":1}},
  "prices":{"plate":{"stock":1,"pack":3,"price":"4.20"},"time":{"meter":"R","price":"0.25"}},
  "prebuy":["plate"],"fixed":"1.00","budget":12,"windows":{"R":[[2,15]]},"deadline":12
}
```

```sh
python -B /skills/weekly-skill/scripts/inspect_opt_inputs.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/calc_param_opt.py audit < /input/terms.json > /app/work/ledger.json
python -B /skills/weekly-skill/scripts/calc_param_opt.py search '{"domains":{"x":[1,2,3]},"derive":{"y":["+",10,["*",2,"$x"]],"m":["+",4,["*",3,"$x"]],"cost":["+",9.40,["*",0.25,"$m"]],"finish":["+",2,"$m"]},"checks":{"material":["<=","$x",2],"window":["<=","$finish",15]},"caps":{"cost":12,"finish":12},"goals":{"y":"max","cost":"min"}}'
python -B /skills/weekly-skill/scripts/calc_param_opt.py flip '{"rows":[{"a":2,"b":0.85},{"a":4,"b":0.10}],"goals":{"a":"max","b":"max"},"weight":"0.5"}'
```

示意输出。R 以分钟计，金额为元，每步独立用新片。按需名义用4片购1包，复测确认用5片购2包。预购承诺为2×4.20=8.40元，另付固定费1元。B/r2 最坏路径占机 1+2×2+1+2+1+1=10 分钟，第2分起，完工12，窗余3，期限余0。预算余 12−(1+8.40+10×0.25)=0.10 元。

|原版|按需名义|预购后正常|再失止损|最坏费用|完工|判读|
|---|---:|---:|---:|---:|---:|---|
|A/r1|6.45|10.65|10.90|11.15|9|前沿，12 AU|
|B/r2|6.95|11.15|11.65|11.90|12|前沿，14 AU|
|C/r3|7.45|11.65|12.40|12.65|15|材料、预算和期限失败|

3 点中 2 点可行。B 比 A 多 2 AU、0.75 元、3 分钟。固定其他条件，预算从 11.90 降至 11.89 元或期限从 12 降至 11 分钟即改选 A，低于 11.15 元或第 9 分钟无解。额外敏感性示例以 1 AU 和 1 元作单位锚点，令 a=y−10，b=12−费用，2w=0.75(1−w) 解得 3/11，左侧 A，等号按 a 破平及右侧均 B。此假设不替换原排序。

Agent 将示意结果按契约直接写 `/app/output/result.json`，将以上算式、表格、推荐与条件步骤写 `/app/output/parameter_optimization_plan.md`，无需中间交付格式。示例缺实测放行线，状态为 partial。

```json
{"case_id":"demo","plans":[{"id":"A","version":"r1","fits":true,"worst_cost":"11.15"},{"id":"B","version":"r2","fits":true,"worst_cost":"11.90"},{"id":"C","version":"r3","fits":false,"worst_cost":"12.65"}],"choice":"B/r2","sources":[{"path":"task.md","locator":"L1","quote":"板材上限2档"},"terms.json /prices /serial /windows"],"status":"partial","uncertainties":["规划响应无历史方差，须先核空白和独立确认判据"],"changes":["从A到B增加一档，C越界排除"],"confirmations":["安全防护","伦理适用性","设备预约","专家核判据"],"scope":"未执行真实实验，未获正式报价或安全伦理审批，未来响应未实测。"}
```

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

### 换用实际数据

- **audit**　共用串行流程用 steps、serial，步骤名默认作 role，repeat 为正整数，duration、repeat 和 use 的数量可引用本版 values。流程不同时每版改给 tasks 及 branches，如 `"branches":{"stop":[...]}`，每条都是完整任务数组。任务必有唯一 id、正 duration，可给 role、use、after 前驱、resources 独占资源列表、release、固定 start。每个独立单位单列，required 只核角色计数。stock 顶层限实物，价格内抵免费库存，pack、min_packs、fee 分别为包规、起订量和发生采购才收的费用，meter 按设备总占机计费。load_limits 限占机，limits/floors 为含等号上下界，domains 核白名单。
- 查每版 paths 的 bill、schedule、margins、witness、unknown。指定 prebuy 物料后，on_demand_nominal 为按需名义，prebuy_cost 仅含预购，nominal_cost 和各路径 cost 已含预购。查 worst_cost、worst_finish、cost_branch、finish_branch。未给预购按路径采购。缺必需分支时最坏值未知。排程先锁固定时段，再按就绪顺序贪心插入单窗。critical_duration 仅计依赖，finish 含等待。缺窗未知，单次排不开须换序或枚举工位，不能据此证明无解。
- **search**　domains 数组去重或 `{"min":0,"max":1,"step":0.2}`。按序计算 derive，checks 放硬规则，caps 只放允许协商的含等号资源上限。`$列名` 引用已知量，支持二元 + −(输入 -) * / min max ceildiv、比较、and/or/not、三元 if。十进制除不尽时用同尺度整数或交叉相乘，避免隐式舍入。pre 首筛跳过后续计算。rule_counts 区分重叠淘汰、互斥首败、跳算、未知。未判定项单列，不填零。报告全域基数、tested、feasible_count、front 和淘汰见证。大域分块合并局部前沿后再筛，未查完注明覆盖范围。
- **flip**　search 的 decision 已自动扫描上限。单用 flip 提供通过所有非 caps 硬规则的 rows，保留仅因 caps 出局者。winner、runner_up 为 rows 或 decision.pool 的零基下标。默认 goals 顺序逐列择优，最后按输入序。cap_changes 固定其余上限，below 为左侧，at 为等号与直到下一阈值前的右侧，null 无解。换窗需重排。指定 weight 时最小化 w·损失1+(1−w)·损失2，max 列取负。先给同尺度锚点与依据。lower、upper 是全体合格竞争者限制的胜区，查 left、at、right。runner_tie 仅对应当前第二名。保留精确分数。无偏好给条件选择。
- 无解先排除空域、未知、剪枝和排程遗漏。diagnosis.iis 是按包含关系不可约的一个冲突，未必条数最少。给出 feasible_if_removed_from_iis 每条删除见证，仅用于诊断。single_cap 在其余硬界均通过的点上求最小用量−现限及达到点。多资源联动只列同一点缺口向量的非支配集，禁止拼各列最小值。列主管、补证和批准后重算步骤。安全伦理、必要对照与验证不可删。

## 预测、选点和停止

记录仪器、校准、时点、净值分子分母、单位、方向、汇总、容差、盲法与区组。区分历史观测、规划阈值、代理预测和未来待测。历史同口径才拟合，按独立批次或时间留出，报样本数、系数、误差、区间与外推。可用兼容命令 `surrogate`，输入 x、y、at，degree 为1或2。普通最小二乘含截距，二次含平方及交互。在独立同方差正态假设下，单次新观测点态区间为预测±t×残差标准差×√(1+杠杆值)，区间用浮点。loo_rmse 逐行留一不能替代分组验证。零残差、秩亏、联合外推或样本稀少须说明限制，改用有据的区间或覆盖设计。无方差不捏造置信度。

固定其余坐标逐个重算邻档的保守响应下界 L、费用、工期和最紧余量。允许集仅留合规且 L≥L*−δ 的点，δ 未给则分列损失，不跨禁区连线。另核设定误差带最坏值。关联因子列四角成本和合法性，交互差 L11−L10−L01+L00，缺角不外推。给联合白名单，禁止任意拼接单轴允许集。

|时点|条件动作和记录|
|---|---|
|启动前|分列安全、伦理、设备可用性、专家确认，每项写角色、时点、凭证与拒绝动作。冻结输入版本、对照、独立确认资源。首轮取合规基线和分散点，给具体档位、随机顺序和独立数。|
|每轮|记录批次、原读数、质控、估计/实测、淘汰、累计支出与剩余承诺。只追加质控合格数据，重估误差和全域前沿，按约定下界、增量包费和窗余量选补点，联合重排。无新观测只写条件分支。|
|判读|先定阈值 T、最小增益 δ、连续次数 k、轮数上限 R 和新样本确认数 m，缺值列待核假设。独立确认达 T 才报达标，连续 k 轮同尺度最优下界增量<δ 则停滞复核。到 R、域尽、剩余资源不够确认和清洗即停。|
|异常|报警、校准或对照出带即安全停机、隔离批次。缺读保留原始记录，查因后仅依合同限次复测，超次终止。指标矛盾先守硬界与主终点，无既定优先级则暂停交专家。复机前复核权限、对照和完整剩余路径。|

最后复核两份交付。体检只读，退出1核 JSON、case_id、必填、占位、类型或枚举，退出2核调用和工作区。短引用 path、locator、quote 或文内文件页行。Markdown 单列「推荐 B/r2」「最坏费用 11.90 元」「最晚完工 12 分钟」便于对照。告警基于可识别的明确字段和文字，复杂逻辑、单位、适用范围、两份结论和原始算式仍需人工复算。
