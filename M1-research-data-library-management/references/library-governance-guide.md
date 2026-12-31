# 科研资料库交接卡 · 3.0

[三步命令](/skills/weekly-skill/SKILL.md) · [可运行示例](/skills/weekly-skill/examples/minimal_example/example.md)

## 1　核授权、范围与证据

先从工单摘录必交字段、附件、目录、授权、保留期、恢复清单和问题。按 library_inventory.json 分别数逻辑文档、来源路径、摘要组与目标。每条来源有去向，辅助表留复查位置。directories 含空目录和拒列目录，拒列时子项数未知。files 列 path、type、size、mtime_ns、mode、access、sha256。模式位、实际可读和再分发许可分别核实。链接不跟随，变化件重盘。

| 盘点摘要 | 复核方法 |
|---|---|
| same_name_diff_hash | name_collisions 按 NFC 和大小写折叠比名。按 sha256_by_path 保留完整摘要、原路径和独立 ID，分目录禁覆盖。unresolved_names 中未知摘要待核。 |
| diff_name_same_hash | duplicate_groups 含所有同哈希组，摘要只计异名组。复用实体仍为每条原路径留一行及别名。alias_map 仅投影明确声明，多义时保留所有候选。 |
| version_evidence | version_notes 是候选，explicit_fields 计含显式关系字段的行。回读正文、表行或行政说明，核主语、方向、否定与范围。行政现行不能证明出版修订。仅同题、哈希不同、final/v2 或时间先后均留待核。 |
| exceptions | issues 逐件查 path、code、detail、recovery，一件可有多项异常。按输入根对照元数据的 path、file_path、source_path、路径、文件路径。missing 只指未见该路径，复核基准目录、旧称、自由文本和受限范围。 |

metadata、aliases、permissions、version_notes 用 source、locator、fields、context 回查，矛盾留原值和取舍。JSON 用指针，JSONL 另带行号。CSV/TSV 定位记录结束行。MD/TXT、YAML、BibTeX、HTML 按行查。DOCX 按属性或 word/document.xml#pN 查，含空段计数，仅查部分成员。PDF 初筛 Info、简单 XMP 和页信号，对象号不是页码。扫描、加密、残缺或疑似空白另核。

## 2　落库和真实恢复

单写者，三根分离。stdin 传 JSON 数组或 source 到 target 的对象。已有计划用 `--plan` 读 UTF-8 JSON 或 CSV，嵌套值用 JSON。目录按工单，未指定可用 `library/项目/类别/ID/current/原名`、`history/版本ID/原名`、`quarantine/ID/原名`。拒绝越界、链接和保留交付名。

| 行字段 | 填写与验收 |
|---|---|
| source、target、doc_id、aliases、rights | 两根下 POSIX 相对路径、原 ID、别名数组、授权与出处。自定 ID 说明生成方法。 |
| metadata、provenance | 同键对象，如 `{"title":"采样"}` 与 `{"title":"catalog.csv L2/title"}`。作者、年份、项目、仪器等无证据留未知。 |
| version_kind、supersedes、version_of、differences、evidence | 关系类别、被替代旧件或关联文档、按主键或段落实测的增删改、说明及两端定位。无依据省略关系。 |
| action、reason、recovery | 默认 copy。duplicate 跟在主件后指向同一目标。recover 记原缺件、备份和授权。skip 可省目标，不开源件。损坏、空件或缺失请补交，加密、拒读申请授权导出。quarantine 仅隔离获准保留的疑件，同目标不检索。 |

1. expected_sha256 锁定可信摘要或盘点值，存入 extra。`--dry-run` 仅模拟。实跑分块暂存、验哈希、独占发布并回读。查 operations_log.json 的 seq、utc、status、size、mode、target_mode、undo。退出 0 也查 failed、conflict、pending，保留现场，核空间、权限和路径。
2. recover 从落库 target 写独立临时文件，回读重算后关闭清理。查 restore_check，要求 `source_sha256 == restored_sha256 == target_sha256` 且 bytes 等于 size。再核永久恢复件内容。无原摘要只能证明与备份一致。
3. 同映射重跑先验双端哈希。比对路径、别名、摘要、实体数，记录 copied 新增和 reused 复用数，禁止追加编号。简写重试沿用动作、预期摘要及同内容已核字段。日志追加，manifest.csv 每对路径只列最新行，按文本导入。
4. 更新或 `--rebuild-index` 重验成功行和清单摘要，核 index_history 的 status、verified_pairs、manifest_sha256。重建只恢复索引。中断先查 pending、staging、planned_dirs 和实物身份。

**回退**　留审计副本，授权后逆序查 seq。仅当 undo 指明新增、无保留引用且摘要仍等于 if_sha256 才可移除，再逆序清理记录中空目录。原件、复用件、冲突前文件不动。用 restore_through_seq 对应日志前缀和 restore_columns 调用 index_bytes，在工作区比对 restore_sha256。记录结果，按有效映射重建复查。

## 3　检索和交接

`--search` 核清单和目标，按 NFC 和大小写折叠查字面子串。字段定位到记录，文本到行，DOCX 到段，PDF 仅查清单。看 stderr 补读原文。逐题保留原式、变体、过滤、主件 ID、路径、定位、短答和限制。按主件与目标合并副本，辅助表单列。零命中不能证明不存在。

逐项核 result.json、library_report.md、实物树和工单，引用最新操作及首次新增的回退记录。体检只写工作区 delivery_check.json。退出 1 限结果 JSON 无效、缺标识或必填字段、占位及类型错误，2 为调用或路径错误。核实枚举、必交件、双端摘要、映射和版本告警。复杂约束、授权和语义须回读原件。
