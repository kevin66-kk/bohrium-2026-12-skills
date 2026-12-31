# 逐段编辑手册

## 读清委托

核对 case_id、source、files 中的 SHA-256、inputs 中的清单和公共要求。special 只用于明示对象。语言、体裁、范围、锁定项按 Word 与个案要求配置，contract 有字段、语言或状态枚举要求时依约交付。

- paragraphs 依文档顺序编号，P 号计入空段和表内段。先读委托、directives 所指段及 cells 指向的表头和各行，分清逐字锁与事实锁。编号索引表不授权改表。
- targets 用 paragraph_id 定位。context 指前后正文，只供连读。yellow 给选区与原词，comments 的 range 给起段、起点、止段、止点。偏移以含标签的原段计，从 0 起，右端不含。点批注无选区，跨段批注不扩大范围。
- values、symbols、states 和 fidelity_anchors 提示数字、符号、状态与须回看整句的例外或证据。citations 给引文键和所在句起止，按去前置编辑标签的正文计。逐项与原文对照，复查复合引文、缩写、统计区间和自动编号。无提示也要读全段。重号不任选，漏号不顺推。

## 从问题重建段落

读上段末句和下段首句，确定本段功能。先用一句话说清原段的实质命题，再补齐每句独有的对象、动作、数据、条件、来源和限制。删去“值得注意的是”“这一结果深刻揭示了”等包装，若其中有独有解释，只去包装。把“不仅……而且……”还原为真实的并列、条件或先后关系。避免每段都用同一套总分总。下例均为虚构片段。

### 工程方案

先找各阶段的输入、拟执行动作、进入下一阶段的必要条件。把愿景里的指标改写成可检验的问题，写清每个值是候选、待冻结、已定还是实测。原稿没给的阈值、顺序或冻结日期不能补。区分“才可启动”和“即可启动”。

> 本方案拟全面推进标定与采集工作。拟先标定探头，漂移低于 0.5 mV 才可采集。值得注意的是，该值为候选值，待预试后冻结。两项工作均未开始。

可写“拟先标定探头，漂移低于 0.5 mV 才可采集。该阈值为候选值，待预试后冻结。标定和采集均未开始。”去掉空泛总领，保住严格不等号、两项进度及冻结时点。

授权保留时先看原句是否已直接说明技术路线与未开展状态。若清楚且无冗余，照录整段，strategy 写授权来源和保留理由。正文不得写“同原文”。

### 实证结果与讨论

逐项对照组别、时期、统计量、比较对象、方向、显著性和出处。全部相同才合并重复报告。把数字嵌回组名，仅对同向且同基准的项目共用谓语。反向、未显著和未测各自写明，“未检出显著差异”不能缩成“相同”。

> 甲地株高高于乙地，也就是说，乙地植株较矮。甲地叶面积低于乙地。甲地株高的离散度低于零模型中位数，叶面积的离散度也低于零模型中位数，但种子质量例外，其离散度高于该中位数。

可写“与乙地相比，甲地植株较高，叶面积较小。在甲地，株高和叶面积的离散度均低于零模型中位数，种子质量的离散度则高于该中位数。”例外紧跟它修正的比较。逐一反查数值、单位、正负号、分母及精度，同值不同事件要分别保留。讨论先写观察，再写可能解释与证据缺口。相关、相容、提示、支持、证实不可随意互换。

### English journal prose

Use a concrete subject and a finite verb. Cut empty framing such as *delve into*, *pivotal*, *multifaceted*, *underscores* and *it is worth noting that*. Replace *not only … but also …* with the actual relation. Keep quotations and locked terms intact. In an English manuscript, write the checks and notes in English too.

> It is worth noting that the planned interviews may shed light on how participants explain a switch (Day, 2020). The proposed analysis of the sequence may shed light on how the next speaker responds (Rao, 2022).

“Planned interviews may reveal how participants explain a switch (Day, 2020). The proposed sequence analysis may show how the next speaker responds (Rao, 2022).”

Keep proposals prospective. A self-report tells us what a participant says. An interactional sequence can show the order of turns. Neither alone establishes motive. Label a constructed or illustrative example before the exchange and retain any disclaimer about recordings or frequency. Preserve the sample, course, site and limits on generalization. Keep each citation beside its own clause. If merging obscures attribution, use separate sentences.

## 双向复核与交付

从原稿逐句找到独有信息的落点，再给成稿的每个断言找依据。遮住其他分句，只读引文和相邻主张，核实作者、年份、编号与支持内容。把合句拆回去，逐项检查共同前提和否定范围。连读相邻成稿，不借用邻段独有的条件、引文或结果。

同一组记录生成两份文件。按原段序写 result.replacements，每项 id、paragraph_id、text。text 是去掉编辑标签的完整单段，保留必要的原文序号和引语。无标题、评语、括号批注、删改标记或省略号。顶层 evidence 每段一项，含 id、source、paragraph_id、anchor（原文连续短引）。result.fidelity_checks 每号一行。

|键|填写要点|
|---|---|
|id|原编号，与正文、依据一一对应|
|strategy|哪处如何拆合或重排，原样保留须指出授权和具体理由|
|facts|逐对象核实数值、条件、基准、方向、例外与研究状态|
|evidence|逐条列引文键及所支持的主张、证据类型、力度与适用范围|
|removed|指出删掉的具体套语或重报命题，未删写无|
|risk|未报告、歧义或待复核事项及影响，确无写无|

Markdown 用案例号作标题，用 `## E01` 等二级标题隔开各段，标题下只有正文。另起二级标题写同序六列表，转义表内竖线，表后列原稿 SHA-256、status 与未决项。

逐号完成才报 success，部分可交用 partial，缺稿无法判断用 undetermined，解析或执行失败用 failed。哈希不符先核实版本。缺稿交空列表，uncertainties 列所缺文件、受影响编号及后果，不据摘要代写。体检只查默认格式和部分词面差异，疑点回读原稿，勿为消警恢复冗词。

复验后单独在工作目录记 case_id、input_sha256（直接取 files）、output_sha256（对两份最终文件用 hashlib.sha256(path.read_bytes()).hexdigest()）、语言与范围、脚本命令、模型版本与随机设置、过程、异常、诊断和 status。不可见项记未披露。诊断由运行方捕获，体检器只读。
