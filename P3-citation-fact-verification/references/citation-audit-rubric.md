# 判据与审查单 · v1.0

## 从任务到证据

先列出 task.md 和 case.json 的全部检查项、原 ID、限定材料、指定类型、证据和修订要求。逐项对照，补齐 review_plan 里没提取到的要求。保留本案要求的对照对象、版本或计算过程。若任务要求匹配比较，逐一给出同口径的双方证据、差异和影响。官方基线由平台比较。不要虚构对照分数。

以“可单独判真的主张 × 来源 × 版本”为单位。先看主稿语境、限定词和引文覆盖的分句，再由正文标记追到文末条目，核题名、作者、年份、DOI、版次与附件首页。读被引文的方法、结果及限制，寻找反证。不同来源拼合支持时分别说明各自支持哪部分及剩余缺口。来源身份存疑，先标明歧义。

| support_verdict | 证据门槛 | 处置 |
|---|---|---|
| fully_supported | 可读原文支持该子结论的对象、条件、对照、终点、方向、量级和推断强度，关键限制均保留 | pass，说明为何可保留 |
| partially_supported | 同一核心结果成立，部分范围、时间、亚组或限定词遗漏，收窄后可成立 | issue，写清支持部分和越界部分及替换语句 |
| unsupported_or_contradicted | 已读证据与断言相反、实质无关或不支持核心推断，如相关被写成已证明因果 | issue，区分“未证明”和“明确相反”，给出反例或设计限制 |
| unverifiable_needs_review | 缺少对应原文、身份不清、片段不足、不可读或必须联网 | needs_review 或 unchecked，列缺什么及怎么补 |

非引文判断（如内部表格一致性、单纯编号或声明核查）用 not_applicable。缺被引全文不能推导“不支持”。书目、DOI 和题名只证明著录线索。摘要只能支持其明说且无待核关键条件的内容，标明仅见摘要。综述能证明综述的陈述，追溯原始试验另需原文。引用关系与来源质量、当前出版状态分项判定。

## 六类问题与横贯的定位检查

| 检查面 | 在哪里找、怎样比 | 反误报与修订 |
|---|---|---|
| 事实与来源可靠性 | 正文编号和作者年份 ↔ 文末 ↔ 附件元数据/快照。核版本日期、DOI、同名作者、关联公告。比较预印与正式版的方法、样本及结论 | 区分实测、二手、意见。预印本、同题或年份差不自动构成错误。排除在线优先、分版、补充书目、同年 a/b，再列应改条目 |
| 引用支持 | 分解背景、方法依据、结果解释和讨论中的具体断言，按上表逐对给双边原句。多引文、范围引文逐篇查 | 识别转引、省略否定词、选择性引用、限定词丢失。写应收窄、删除或补哪类一手证据 |
| 方法设计 | 研究问题 ↔ 纳排、分组、对照、随机/盲法、测量、独立重复、失访、混杂与分析单位 ↔ 结果 | 只用本设计适用判据。“未报告”不能证明“未实施”。具体指出缺哪个对照、口径或步骤使何种解释受限 |
| 数值与统计 | 建同一组别、时间点、终点、分析集的摘要 ↔ 正文 ↔ 表格/表注 ↔ 图注对照。写明分子/分母、百分比复算、样本流、单位换算、效应量、CI、p、显著性阈值与方向 | 排除舍入、缺失、配对、亚组、多选、调整值和多重校正。仅在同检验同水平下对照 CI 与显著性。冲突给两端、差值、可能解释和回查依据，不擅定真值 |
| 论证链 | 将讨论结论逆推至结果、方法、假设和独立证据，逐步记录缺失前提、循环引用、选择性外推与反例 | 区分关联与因果、未显著与等效、替代与临床终点、探索与验证。提出与设计相称的最强可保留措辞 |
| 学术规范 | 核署名与贡献、伦理审批/豁免与同意、COI、基金及资助方角色、数据与代码声明及可得条件、重复发表线索 | 已有声明要摘录并限定核验范围。声明存在不能证明链接可用。无适用要求不强判违规，重合需对照题名、队列、时间与结果，勿推定不端 |

**定位贯穿每行。** 标准串 `相对路径#p物理页:L全局行-L全局行`，单行省略末尾范围。页号从 1 起，PDF 封面也计数。非 PDF 用 p1，HTML 为可见文本行。行号跨页递增。摘录须落到首末行，同页连续，不加省略号。脚本折叠空白，兼容单词换行断字。数值、否定、单位和符号照录。补充章节、表行列/图版、条目号与印刷页码到 rationale。JSON 单行材料写键路径，表格同时给表头、单位和行标签。两栏串行、上标和公式回看原页。

声称缺失须先检索同义词、声明、附件和补充材料，写检索范围及相邻锚点。局部取不到只能待核。正面与负面发现都给短引、判定理由、对结论的影响及动作。相同根因合并并列其余位置，独立主张分行。不要只查正则命中。

## 填写 audit_draft.json

每行 12 个必填字符串见[完整例子](../examples/minimal_example/example.md)。字段 `facet` 用原检查项，`check` 可加 ID 数组。`manuscript_location`、`manuscript_quote` 取主稿。`ref_id` 填 references 的 id，不涉及引用用空串。`source_location`、`source_quote` 成对，非引文项可取同稿另一端，没有第二证据均填空串。无材料或运行异常时允许未决条目主稿两字段留空。对支持度有确定判断时，必须有对应被引原文。

- 附加证据或跨页摘录分段写 `"additional_evidence":[{"location":"表.csv#p1:L5","quote":"A,42"}]`。索引漏识别或重号可写 reference_location 与 reference_quote 明确真实条目。孤立号核遍书目后用 norm_issue、not_applicable，另记支持度待核。同稿附录或 case 内嵌被引原文用 embedded_source 说明边界与身份，禁止拿主稿复述自证。
- `rationale` 按“主张、证据、吻合或差异、影响”写，`actionable_revision` 说明改哪处、怎么改、如何验收。通过项写保留理由。需要原案特有类型时原样填 finding_type，另加 category 供脚本按下表检查。保留任务要求的其他逐行字段。

| verification_status | finding_type 或 category | severity |
|---|---|---|
| pass | verified_sound | none |
| issue | factual_error、statistical_inconsistency、citation_mismatch、insufficient_evidence、methodological_flaw、logic_gap、norm_issue | minor、moderate、major 或 critical |
| issue | improvement_suggestion | minor |
| needs_review / unchecked | 同名类型或 insufficient_evidence | 通常 none，另填 limitation |

minor 局部著录或可选改进。moderate 影响解释但核心可保留。major 关键证据链断裂或实质改变一项主要结论。critical 仅用于直接推翻核心结论的确证错误，另写 critical_impact 及证据。不可凭猜测上调。冲突数值用 statistical_inconsistency 并提供两端。证据不足若指已知设计无法支持推论可判问题，材料不可读只能标待查。

**离线边界。** 已看过但不能判用 needs_review，未能开展用 unchecked。limitation 按原因选 missing_material（缺材料）、indeterminate（歧义）、offline（需外查）、runtime_error（运行异常）。写明受影响的主张、已有证据、缺口及复核动作。公告只证明快照当时状态，列 source_version 的日期、来源与标识，明确关联原文。确认已撤需 publication_status 为 retracted，source_kind 为 notice 或 snapshot，提供所附公告原句。无快照时不得声称“查无撤稿”或当前链接有效。依赖外查的文献现状用 unverifiable_needs_review、needs_review 和 offline。待人工按题名及 DOI 核出版社版本历史、Crossref、PubMed、更正与撤稿公告，留存查询日期和原件后重审。

## 输出适配与复验

review_plan 是检查项 ID 字符串数组。逐项核对 task.md，脚本自动检查常见 review_facets 等字段在 facet 或 check 中的覆盖。`contract` 放本案额外顶层字段，按指定类型完整填写。可嵌套复用 `"$findings"`、`"$issues"`、`"$pending"`、`"$evidence"`、`"$counts"`。内建 case_id、status、findings、counts、coverage、evidence、sources、uncertainties、changes 自动生成，summary 可在 contract 自定义。额外格式要求逐一人工复核，脚本只检常见字段列表、字段映射和基础 JSON Schema 类型、必填及枚举。若原案形状与默认结构冲突，以原案为准，另存审查单与转换记录，再按原契约核验并注明转换。

uncertainties、changes 均为字符串数组，记具体未决项及实际更改。证据缺口自动并入 uncertainties。状态 completed（枚举要求时 complete）表示已审完，可有问题。待核、未查、扫描缺页或快照用 partial。全因运行异常失败用 failed。`audit_check.json` 记录覆盖、通过/问题/待核/未查计数、索引和输出摘要；ok 只表示相应阶段结构检查成功。无 --merge 复验按同一草稿重建并逐字节比对，非零时读错误序号，修复根因再合并。
