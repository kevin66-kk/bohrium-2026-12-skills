# 术语编纂与证据核对

## 先定范围和版本

1. 以 case.json 指向的 input.json 为准，核对模式、scope、brief、来源许可、material_version、数量目标与 run_profile。按当次预算提前留足写盘和复核时间。若案例有歧义，先从任务指定路径消歧，不合并多个案例。输入、旧表、模板永远只读。
2. 盘点索引含全文或读失败原因。按 input_path、references 和 files 中当前案的路径读原件。检查 provenance、摘要值、source-cards 与来源索引的关系。索引的 indexed 只表示脚本读到了数据。Agent 未实际阅读的段落仍为 unread。
3. 先读 work_sheet 和 work_sources。一个 source_id 表示一个可定位入口。同一入口的 JSON 与卡片只登记一次。相同 work_id 的多个入口可保留各自 source_id、原链接与定位，统计独立作品时只算一篇。缺标识再核对规范化 DOI、题名、作者与年份。题名相同但标识冲突须人工辨别，禁止因疑似同作删去证据。相同原句的镜像不增加独立支持力度。
4. 由任务和输出模板确定字段，schema_skeleton.json 只辅助填表，逐份核实层级、类型与附加字段。清除示意行、枚举说明与占位值。生成记录不可将脚本运行时间当作 Agent 结束时间。未给版本或型号如实写未知。

## 如何决定收录

从**概念**开始，分别摘出中英文原形、位置和足以辨明所指的最短连续语段。再逐项回答下表，在 concept_note 或 status_reason 留下能改变裁决的关键对照。

| 核对项 | 两侧必须比对的内容 | 常见错误 |
|---|---|---|
| 对象与上位概念 | 整件试样、特定孔段、单一特征或整条曲线 | 用同一词根认定同义 |
| 被测量与量纲 | 体积、面积、长度、比值，单位与分母基准 | 将单位质量的量与总量合并 |
| 条件与操作定义 | 样品状态、探针、方法、平衡条件、几何模型 | 把单一实验的方法写成通用定义 |
| 边界与反例 | 排除项、临界点、相邻概念、适用范围 | 从图示或记忆补上等号、机理和阈值 |

- **同句明示对译**要看两种名称究竟修饰哪一对象。括注中的单位、仪器、算法名不能径作英文译名。**跨文献等值**需要两侧各有原句和具体位置，逐一比较上述要素，在 concept_note 互指证据 ID 并说明吻合与未知之处。保留两条各自真实的支持类型。
- **term_usage** 证明实际用词。**definition** 证明含义、操作判据或足以区分所指的陈述。**bilingual_mapping** 仅用于原文明示的对译。每条选主要作用，附注说明同句还能支撑哪些判断。禁止将单语句标为直接对译，禁止复制同一句凑类型。关键词只支持用法。
- **collected** 须同时有中英表达、概念等值、定义与边界，且无未决冲突。definition 用上位概念与区分特征简述，usage_boundary 写能用的条件和容易误用的近邻。表内状态只表示整理者收录，评审结论另记。比对单复数、连字符、大小写、缩略词和旧别名后，只将已证实同义的实际词形收入 aliases，保留单位、上下标及符号大小写。歧义词分列，错译只留在修订前值。
- **pending** 保留可核的一侧与有效证据 ID，未知字段按模板留空，无证据写空数组。status_reason 必须指出已知依据、缺哪一侧或哪个判据、下一步去哪里找什么。仅有一语、仅列关键词、二手笔记、定义缺失或范围争议未决都不得收录。缺件不能凭任务说明臆造候选。

| 事实状态 | 如何记录与处理 |
|---|---|
| missing | 输入未提供所需材料或字段。写明缺件和应补的原件位置 |
| unread | 材料已在场但未读、无法辨识或预算用尽。列明待阅页段，不用其作证 |
| access_failed | 明示全文受限或实际获取失败。注明依据与受影响结论，若摘要已读可仅引用摘要。没有发起访问就不写尝试过 |
| concept_mismatch | 有证据证明两侧概念不对应。列出相冲突的对象、量纲或条件，保留旧值并修正，无法核定新对应则待补证 |

四态用于说明事实，不能替代两表的 status。可同时描述不同材料或不同阶段。未提供全文且无受限记录时用 missing。单侧不足不能据此判不对应。已证明旧译错误且找到了合格的新对译时，可修订后收录。

## 按模式执行

### audit

先固定旧库来源、版本与继承范围。逐行读 old_diagnostics、旧证和原件，复核引用、支持类型和对译，逐 term_id 留结论。预检提示只用于安排回查。不得将模拟旧表视为既有审定成果。

| 裁决 | 落盘方式 |
|---|---|
| 原样保留 | 原 ID 进正式表，摘要写明保留依据和核对范围 |
| 修订后收录 | 原 ID 进正式表，changes 保存修改前后值、证据及理由 |
| 归并 | 选择证据可靠、有连续使用记录的主 ID。每个并入行以旧 ID 作 term_id，merged_into 指向现存主 ID，before 保存旧行，after 保存主行，解释同义判据与选择依据 |
| 转待补证 | 沿用旧 ID，保留可靠部分，记录原状态、缺口与回查动作。旧笔记无原件也要逐行交代 |

证据仍有效且关联不变时沿用原 ID。改变归属、引文或定位时分配新 ID，保存旧证与新证对应，重连主行并去重。被合并 ID 不再用作新词条。主行本身有修改时另记一笔。以旧 ID 集合对照两表和归并去向，避免静默丢条。

### build

逐个 brief 主题查实际原句，先筛候选再去重。为独立概念分配稳定新 ID，串起表、证据、来源。摘要逐主题记录命中或缺口，说明真实搜集范围、独立材料数和不足目标的原因。离线只报告所给原件，禁止声称已联网。新表初次交付写 `{"changes":[]}`。无原件且无可识别候选也照交空表与缺件说明。

### maintain / update

先按 audit 核对旧版，再对照 requests 清单。每项在 changes 或 summary 单独写出完整 request_id、完成程度、涉及 ID、依据、结果与限制。无改动也写理由。不要只枚举编号。新增先查旧名及别名，分配未用 ID，before 为 null。对材料表征任务逐项检查下列问题，结论取自当前原件。

1. 孔容是否指同一体积量，是否按质量归一，是否限某个孔段？表面积是否有特定测定方法或比表面积限定？
2. 重复词形的定义、坐标、分箱与归一基准是否一致？并入哪一行，哪些证据可转接？
3. 同作入口分别对应哪些 source_id 和 work_id？说明保留定位与去重后的独立篇数。
4. 孔宽、孔径、直径是否有几何前提？逐字符核对原数值、单位、开闭端点与适用孔型。未明示的端点不得补齐。
5. 新概念如回滞环，区分等温线整体、吸脱附分支与曲线特征。核查双语、定义、图注和条件，不从图名猜机制。
6. 逐源说明未获全文的事实状态、仍可核的结论、哪些须暂缓及补证位置。

## 落盘与复核

七件均为 UTF-8。相对 `outputs/X` 保留整段映射至 `/app/output/outputs/X`。绝对 `/app/output/outputs/X` 不重复拼接。以实际契约为准，目录越界或冲突先核实，禁止覆盖输入。没有平台细则时采用以下字段。

| 文件 | 内容 |
|---|---|
| terms.json | library_version 和 terms。每行 term_id、zh、en、subfield、definition、usage_boundary、aliases 数组、evidence_ids 数组、status、status_reason |
| pending.json | terms 同字段，status=pending，空表仍有 terms 数组 |
| sources.json | sources 含 source_id、work_id、title、language、url、read_scope、excerpts。保留已给的作者、出版年、DOI 等真实标识，链接缺失可用 null。每段 excerpt_id、quote、locator |
| evidence.json | evidence 含 evidence_id、term_id、source_id、excerpt_id、quote、locator、support_type、concept_note |
| changes.json | changes 含 action、term_id、before、after、reason、evidence_ids，按需加 merged_into、request_id、from_version、to_version。快照宜用完整行 |
| run-log.json | model、tools、mode、network_used、started_at、ended_at、human_edits、limitations，附材料版本。记录实际工具与含时区起止时间 |
| summary.md | 范围与版本、两表实数、独立作品数、关键依据、逐项处置、未完成部分和下一步 |

**从原件核字。** 两表 quote 沿用原 excerpt_id 与定位，复制同一连续短句，保持空格、标点、大小写与原语言，不翻译、补词、删词拼接或纠错。情境摘要、卡片编者注、旧证和模板不能自证。定位具体到页、节、表行、摘要句序或关键词位置，单给链接不足。仅见摘要、片段或关键词就逐源注明，勿声称读了全文。PDF 无文本层或版面不可靠时须离线逐页核对，无法辨认则记 unread。

**交付同步。** 首次直接写七件并逐件另存 raw/，不递归、不覆盖。修订保留原始版，按实际操作者记录时间、原因、依据及前后值。真实人工改动在 changes 和 human_edits 单列 actor=human，自动复核另记。同步写 /app/output/result.json，按当次契约核对字段与嵌入值。未给契约时至少写原 case_id、mode、directory、files（七个文件名映射到相对 /app/output 的路径）、counts.collected、counts.pending 与 limitations。可加 independent_work_count，勿拿来源入口数代替。

**最后核对。** 两表 ID 唯一互斥。从 evidence_ids 回查 evidence.term_id、(source_id, excerpt_id)、quote 与 locator，再反向排孤证。逐个核对旧 ID、合并目标、请求、文件路径和计数。预算将尽即停止扩展，将已知但证据不足的候选留待补证，在日志与摘要列出未读范围、未完成请求和原因，交齐七件、raw 与结果。字面比对不能裁定同义、量纲或语境。
