# 六维核查

按 overview 核对实盘。分别统计物理文件、可读件、独立哈希与逻辑文献。

|报告项|核对方法|
|---|---|
|文件类型|file_types 含控制文件。核 role、size、status，按内容复核分类。excluded_controls 默认排除，--include-control 仅供审计。|
|元数据字段|metadata_fields_found 为并集。按路径、ID、哈希核 DOI、题名、作者、年份。用 metadata_records 的 source 和 locator 回查原表行或 JSON 指针，记原值、改值、依据与缺项。|
|目录层级|directories 含根与空目录。留相对路径，查 entries、mode 和未跟随链接。同名分列。|
|重复文件|duplicate_hash_groups 给路径，duplicate_groups 给哈希。写清代表选择依据。追溯副本可标 counted=false。不同哈希未必是独立研究。|
|版本差异|version_families_and_admin_notes 列候选族、后继与说明节选。回读 administrative_notes 原行。勿凭 final、时间或版号定主次。|
|权限与来源|unreadable_or_restricted_or_missing 中 missing? 仅表示路径未匹配。按原清单核遗漏与受限目录。记来源、可读性、空页、失败和补查条件。mode 不证明出版授权。|

## 检索与裁决

批量支持 CSV、TSV、JSONL 或 JSON，如 `[{"id":"Q1","query":"温度"}]`。逐 ID 记原式、扩展式、scope 和命中路径。区分 error 与零命中。默认逐行匹配，--regex 对整批生效。--alias 配合 --expand-aliases 查关联版本，alias_path、related_path 只导航。--file、--version 筛选，--offset 翻页。material_hits、material_hashes 为分页前正文命中行与哈希数。

按 --diff 的 before、after 核样本、条件和差值。管理说明仅裁决库内版本。无规则保留两说，不平均。短引不拼接。推算附输入与公式。缺证写缺失字段、补入位置与复查式，扫描件获准 OCR 后逐页核对。

行从 1 起。PDF 用物理页 page、页内 page_line，line 为全局抽取行。DOCX 用 part、paragraph，表格加 table、row、column。XLSX 标 sheet、cell，区分公式与缓存。CSV/TSV 核物理行和含表头的单元格。

## 交接

独占新建，拒绝越界、链接与覆盖。副本逐字节比对，索引逐行留源哈希。回退只撤本次新增项。体检按快照核引，人工核原文与枚举。源或解析器变化后重建。示例见 /skills/weekly-skill/examples/minimal_example/example.md。
