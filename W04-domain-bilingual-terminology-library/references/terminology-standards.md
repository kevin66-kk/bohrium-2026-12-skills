# 术语编辑与证据核对

适用于给定专业语料中的中英术语建库、旧表评审和版本维护。优先服从当次任务及其模板。下文为缺省写法。可查 /skills/weekly-skill/examples/minimal_example/example.md 理解表间关系，不移用示例内容。

## 从原文判定概念

1. 先读 case.json 的交付约束、本案 input.json 的 scope、brief、来源范围和预算。以材料版本为准。只看本案及其明确共享的材料。检查 sources.json、来源卡、provenance、原始文献之间的对应关系。索引 files 含原文或读取失败说明，可按 path 分段查看。留意 warnings 和 work_sources，同一 work_id 的多个入口保留各自定位，统计独立文献时只算一次。不同 work_id 但 DOI 相同也须复核。
2. 按主题定位真实词形，跟读前后文。比较中英两侧所指对象、被测量、单位与归一基准、方法、适用条件和排除项。优先用原文明示的对译。分属两篇的中英文材料须各自给出原句与定位，在 concept_note 逐点说明上述要素如何吻合、哪项仍未知。只靠字典直译、拼写相近或两个关键词并列，均不足以认定对应。
3. 逐项问证据能支持什么。**term_usage** 证明原文实际用词。**definition** 要有界定、判据或足以界定对象的陈述。**bilingual_mapping** 要有明确对应关系。跨文献推断时，保留两侧真实支持类型、互指证据 ID 并写出比对理由，不把单语原文标作直接对译。不要为凑类型而重复同一句。同一条引文可以同时帮助理解上下文，说明其主要作用及限制。
4. 含义、边界与两种表达均有支撑且无未决冲突，才收录。definition 用自己的话写“上位概念＋区分条件”，usage_boundary 给出适用和易混的反例，别把特定样品结论外推成通用标准。单复数、连字符、大小写、缩写只提示候选，检查所指相同才列为 aliases。保留符号大小写、上下标和单位。多义词分开标语境，不靠相同字面合并。
5. 证据单侧、范围不足、读不到关键部分或冲突无法裁决，转待补证。保留可靠的一侧和实际证据，未知一侧按模板留空。旧表中错误译名可在 before 保存，不升级为别名。status_reason 说明“已知依据、仍缺哪一侧或什么边界、应回查何处”。区分 missing 未提供、unread 有材料未读、access_failed 尝试访问失败、concept_mismatch 有根据判定概念不符。没有全文不等于概念错误。

## 依模式操作

- **build**　逐主题查原文、归并候选、确定首选词形和稳定新 ID。汇报覆盖到的主题、缺口与对应证据，不把任务清单当作来源。没有足以形成候选的材料时，保留空数组并说明缺件，不为每个主题造词。
- **audit**　以旧版每一行为单位追溯旧证。核对原文、具体位置、支持类型、双语和边界。逐 ID 在摘要或变更里说清原问题、保留或修订结论及依据，未改项也交代核对范围。旧笔记不能独立支撑学术收录。新版本记录旧库版本、来源和继承范围，保留有效证据 ID。若引文所指或内容变了，另给新证据 ID 并留旧值。
- **maintain / update**　先做旧表核对。再逐 request_id 记录执行、部分执行或无法执行及原因，关联受影响 ID。无变更的请求也在摘要中答复。修订沿用原 ID。合并保留主 ID，逐个被合并 ID 写指向，重连有效证据并去重。转待补证仍使用原 ID。新增先检索旧词和别名，分配未用过的 ID。不得重用已合并 ID。原版本只读。

**多孔材料案例的核对问题**　孔容的两侧是否都指相同的体积量，是否涉及单位质量、总体或某一孔段？孔宽、孔径、直径的几何前提和分界点归属是否明示？分布的横坐标和归一方式相同吗？表面积有无特定测定方法或比表面积限定？等温线、吸脱附分支、回滞环各自描述的是整条曲线还是某个特征？按原文逐一辨别。数值阈值、开闭区间和机理不得凭记忆补齐。若请求还涉及同论文不同入口或未取得全文，分别交代去重和受影响的结论。

## 最小交付与自查

均用 UTF-8。先看真实模板和 result.json 的必填键、层级、值类型与目录要求。下列文件名均相对本案交付目录。相对 outputs/案例号 保留整段，不与其他案例混放。不向 /input 写文件。

| 文件 | 对象与逐行字段 |
|---|---|
| terms.json | library_version 和 terms 数组。每行 term_id、zh、en、subfield、definition、usage_boundary、aliases 数组、evidence_ids 数组、status=collected、status_reason |
| pending.json | terms 数组，同字段，status=pending。没有候选也保留 {"terms":[]} |
| sources.json | sources 数组。每项 source_id、work_id、title、language、url、read_scope、excerpts 数组。保留原有作者、年份、DOI 等文献标识，缺链接如实注明。每段 excerpt_id、quote、locator |
| evidence.json | evidence 数组。每项 evidence_id、term_id、source_id、excerpt_id、quote、locator、support_type、concept_note |
| changes.json | changes 数组。推荐 action、term_id、before、after、reason、evidence_ids。维护可加 request_id、from_version、to_version。合并以旧 ID 作 term_id 并加 merged_into。before、after 保存可比较的原值与新值，宜用完整行，新增 before 为 null。建新表可写 {"changes":[]} |
| run-log.json | model、tools、mode、network_used、started_at、ended_at、human_edits、limitations。记录实测含时区的起止时间、实际模型及可知版本、工具和材料版本。不可见的信息写未知。保留输入模式名 |
| summary.md | 任务范围、版本、覆盖、正式和待补证各多少、独立文献数、关键判断、逐项修订、未完成及原因、下一步补证。数量不足说明原因，不能声称收录即获第三方认可 |

**原文链**　从原始字段直接复制必要的连续片段，保持标点、空格、大小写和原语言，不作拼接、省略、翻译或纠错。来源卡的情境摘要、编者注、旧证和模板不能给引文作证。沿用原 excerpt_id 和原定位，同一 source_id 下唯一。两表的短句和 locator 宜完全相同。可用页码、节、表行、摘要句序或关键词位置精确回查，仅给链接不足。只见摘要、关键词或摘录就逐源写明，不声称读了全文。PDF 无文本层、提取乱码或分页有疑问时，用已有离线工具逐页看原文，不能辨认则记明未读范围。

**双向复查**　两张术语表的 ID 唯一且互斥。逐条从 evidence_ids 查回 evidence.term_id，再以 (source_id, excerpt_id) 回原件核字。反向排查孤证。逐一检查旧 ID 仍在两表之一或有合并记录指向现存 ID，变更引用的是本版有效证据。逐一核对请求、计数和 result.json。体检器按字面发现线索，别名、翻译判断、限定条件和目录外的原件需人工或模型复核。

**留档**　按题面将自动原始七件套保存在本案 raw/，不要递归复制 raw/，不要覆盖已有原始版本。人工改动须单列 actor=human、时间、前后值、理由和依据，同步日志和最终结果。若上层契约限定输出白名单，依其归档规定处理。原始材料、配置和模板保持只读。参考运行上限以 run_profile 为准，提前为落盘和复查留出时间。
