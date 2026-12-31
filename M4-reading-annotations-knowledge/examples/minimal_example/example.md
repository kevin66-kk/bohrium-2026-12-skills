# 最小调用示例（脱敏合成资料库与示意输出）

> 以下合成文件、批注、笔记与输出均仅用于说明三步调用方式与交付结构，不代表正式测试案例结果。

## 1. 合成输入（`/input/`）

包含 `/input/case.json`、`task.md`、带黄色/红色高亮与下划线/便签批注的 `library/paper.pdf`、完全重复副本 `copies/paper_alias.pdf`、新旧版本笔记 `library/lab_v1.md` / `lab_v2.md`、行政版本说明 `version_notes.txt`、扫描空页 `scan.pdf` 与加密文件 `locked.pdf`。

## 2. 完整三步调用

```sh
mkdir -p /app/work /app/output

# 第 1 步：只读盘点全部文件与保真抽取批注（仅写 /app/work/）
python -B /skills/weekly-skill/scripts/extract_annotations.py --input /input --out /app/work

# 可选只读检索核对
python -B /skills/weekly-skill/scripts/extract_annotations.py --input /input --out /app/work --search "precision"

# 第 2 步：对照真实材料与版本说明，直接按 output_contract 写出 /app/output/result.json 与 /app/output/knowledge_notes.md

# 第 3 步：纯只读非破坏性体检（结果写 /app/work/delivery_check.json，绝不改动 result.json）
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 3. 合成示意输出（`/app/output/result.json` 节选）

```json
{
  "case_id": "offline-demo",
  "status": "partial",
  "notes": [
    {
      "id": "N1",
      "kind": "结论",
      "topic": "漂移",
      "tags": ["校准"],
      "entities": ["Lin"],
      "time": "2026-05-07",
      "path": "library/paper.pdf",
      "annotation_ids": ["A-example-1"],
      "summary": "校准漂移低于 2 单位，须复核偏移量。"
    }
  ],
  "links": [
    {"source": "N1", "target": "N2", "type": "同文不同页", "evidence": ["A-example-1", "A-example-2"]}
  ],
  "evidence": [
    {"path": "library/paper.pdf", "page": 1, "annotation_id": "A-example-1", "quote": "Calibration drift falls below 2 units."}
  ],
  "operations": [
    {"action": "dedup_check", "source": "copies/paper_alias.pdf", "duplicate_of": "library/paper.pdf"}
  ],
  "uncertainties": [
    {"path": "scan.pdf", "code": "no_text", "recovery": "扫描无文本页须人工核对或经授权 OCR 后复核坐标"},
    {"path": "locked.pdf", "code": "encrypted", "recovery": "需申请授权可读副本后补充抽取"}
  ]
}
```
