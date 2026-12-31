---
name: weekly-skill
description: 复核科研 Word 稿中脚本已标出的疑似 AI 式表达。按冻结编号判应修改或应保留，附语境短引和处理边界。禁止改写、扩项和推断作者身份。
---

## Step 1 只读盘点

```sh
python -B -S /skills/weekly-skill/scripts/inspect_docx_candidates.py --input /input --out /app/work
```

读 /input/case.json 的指令与 output_contract、当案 input.json、共用要求和原稿。只在 /app/work 建 candidates_index.json。核 files、materials、warnings 与案号。按 source 分读 documents 全文。P 号含空段和表格，偏移左闭右开。

## Step 2 三问判别并直写

先读 /skills/weekly-skill/references/context-judgment-criteria.md。逐 ID 三问，形式触发不等于应修改。

1. **Q1 范围与组边界？** 据作者原话核 author_requirements、locked_ranges，锁定无授权一律应保留，只记风险。用 Word 标号与批注核齐 candidate_ids、anchors 和未绑定黄标，禁猜号。candidate_groups 按段锚核全组，首标统领，只判一次。段内枚举不等于连续正文段首排比 S10a。
2. **Q2 只删高亮会失去什么？** 据 contexts 读本段与前后各两段，不动其余实词。丢失定义、方法先后或分项导航、因果与适用边界、测量互证、否定例外或伦理约束，初判应保留。纯连接、模板总结、无据排序或包装无信息增量，判应修改。
3. **Q3 主张是否越过证据？** 沿 section_outline 和 design_and_boundary_cues 回读方法、结果、局限、伦理。观察关联或有限案例被拔高为确定因果、绝对管理处方或无据价值，可审范围内判应修改。守住有据解释和限定。

创建 /app/output，按契约直写 UTF-8 result.json 与 context_judgment.md。

- 外层 case_id、result、evidence（每稿 source、location、实际 sha256）、status、uncertainties。
- result 数组每个冻结 ID 一条 candidate_id、feature、judgment（仅“应修改”或“应保留”）、context_function（本段与本节的具体作用及删弱损失或越界）、evidence（至少两条 source、location、quote 对象，逐字分引本句锚点与决定性邻文或远端原句）、direction（修改只指清理点与须原样保留的信息，保留写保护原则与禁改边界）。严禁给替换句。
- 同源生成六列表，注明案号、总数、状态、限制与各稿 SHA-256。见 /skills/weekly-skill/examples/minimal_example/example.md。
- 缺件、冲突或锚点不明先回查。仍不足则列受影响 ID、原因和影响，报部分完成、无法判断或失败。禁补造、禁第三标签。完整可核才报成功。

## Step 3 只读体检

```sh
python -B -S /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。退出 1 查 JSON、契约、二元与覆盖。核实 warnings，确有错误回第二步修正重检。按 /skills/weekly-skill/environment/resources.yaml 留存 /app/work/run.json。
