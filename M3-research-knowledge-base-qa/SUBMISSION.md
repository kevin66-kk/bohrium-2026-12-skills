# 科研知识库问答 · M3

赛题 `challenge-80dd5ddc`，版本 3.0.0。面向获授权的本地科研资料库。

## 好任务

课题交接时，旧稿和现行稿可能对同一读数给出相反判定。改名的副本会让单一来源看起来有多份佐证。问题表中的假设也可能成为搜索命中。交接人需要知道每条判断来自哪一版、哪一行，哪条管理规则适用，哪些文件缺失或受限，以及如何按原 ID 和旧称找回可读资料。

## 好作品

整体挂载到 `/skills/weekly-skill`，保留 scripts 下三个 Python 文件的位置。可请求 Agent “按本地工单修复目录并恢复指定副本，逐问回链，说明冲突、缺件和撤销步骤”。入口为 `/skills/weekly-skill/SKILL.md`。

### 1　只读建库与核读

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work
```

读 `/app/work/kb_brief.json`。对照真实 case.json、task.md 和表格，核准 workorder_checklist 内的问题 ID、显式检索式、操作、交付路径及契约。six_dimensions 列出文件类型、元数据字段与出处、目录层级、重复路径、候选版本差异、权限与来源。缺件单列，版本差异附两侧原句和坐标。原文、别名和完整映射在 `/app/work/kb_index.json`。工单和问题表只用于核对任务。

以下示例按需选用。先审核摘要中的 queries，按工单选择字面或正则。混合模式分批查。回读差异和上下文时换用实际相对路径。

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --batch /app/work/kb_brief.json --limit 8
python -B /skills/weekly-skill/scripts/index_kb.py --search '旧称' --expand-aliases
python -B /skills/weekly-skill/scripts/index_kb.py --diff '记录_v1.md' '记录_v2.md'
python -B /skills/weekly-skill/scripts/index_kb.py --show '记录_v2.md' --lines 1-40
```

### 2　按工单交付

Agent 在 `/app/output` 实际生成修复件、可查目录或独立恢复副本。重开源和目标，复算完整 SHA-256，按 ID、别名和正文重查。记录变更、失败、跳过和回退步骤。保留所有路径，同哈希只计一次。

尽早直写 `/app/output/result.json` 和 `/app/output/qa_report.md`。原样保留 case_id，逐字段满足真实 output_contract。每个关键论断绑定证据 ID、文件、版号、哈希、坐标与连续逐字短引。单版注明条件。冲突并引双方，有管理依据才裁决并说明旧版偏差。相关材料查尽仍无依据与相关原件受限待核分开写，均列检索式、范围、缺件和补查路径。只交工作索引无法完成恢复工单。

### 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 `/app/work/delivery_check.json`。结果 JSON 无效、缺 case_id、缺必填、必填占位或类型不符返回 1。逐问回链、同哈希重复计证、版本、缺证记录、治理覆盖和实物风险给软告警。核对原件后修正并重跑。体检不重写交付树。

### 依赖与边界

Python 3.9 以上，标准库处理行文本、JSON、CSV/TSV、静态 HTML 和 DOCX/XLSX。PDF 优先使用已有 PyMuPDF，回退 pypdf。没有解析器、加密、扫描无文本或权限受限时保留能取得的记录和补查条件。无需网络，无 OCR、私有账户或出版商版本访问。全文索引消耗内存。无版号用 unknown 和哈希。DOCX 不推算印刷页码，表格公式不重算。

工单预提取、字段冲突、同族关联、优先级与差异标签均需核读。预览最多 32 对，完整差异可另查。引文存在、哈希一致仍需人工判断语义与适用范围。输入、解析器或管理规则有变化时重新建库和核验。部署见 [环境](environment/resources.yaml)，坐标、异常和恢复见 [复核规范](references/kb-qa-standards.md)，可在空白环境重放 [九文件示例](examples/minimal_example/example.md)。

## 好效果

以下为本版离线合成试验观测。所有正式工单按实际输入处理，不预设文档数或答案。

|核查|实际观察|
|---|---|
|一次建库|独立试用盘点 15 件输入，其中科研资料 9 件。提取 5 问、2 个编号操作、4 个交付路径。发现同哈希镜像、同名异内容表、加密台账和清单缺件。预览同时定位阈值与结论变化。|
|同输入检索对照|相同索引、正则和分页设置下，1 次批查与 5 次单查逐项比对，除批查附原 ID 外返回一致。正文命中行数为 3、2、1、0、0，对应不同哈希数为 2、2、1、0、0。|
|交接与缺证|独立试用重开 10 行目录，校对 9 个实盘源哈希，缺件不填哈希。恢复副本与源逐字节一致。体检复核 8 条引文、8 个源路径和 2 件实物，未报错或告警。无裁决冲突、可读范围无依据和受限待核仍分别记录，整体为 partial。|
|错误注入|控制文件误引、错页行或单元格、单位大小写变化、同问只引旧稿、漏管理行、同哈希重复计证、遗漏检索范围及源或目标字节变化均触发提示。缺必填等结构错误返回 1。体检前后交付文件字节和修改时间一致。|

这些对照只反映脚本行为和操作次数。没有本版平台固定案例或基础 Agent 配对评测数据，不据此推算得分、排名或节时比例。
