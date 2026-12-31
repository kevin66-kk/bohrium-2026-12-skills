# 最小示例 · 合成数据，仅说明接口

假设 /input/ 下有 lab.pptx、study.pdf、task.md、case.json。示例模板的 M0/L0 有标题和副标题，M0/L3 有标题和两个内容框。假设论文第 1 页解释等长观测，第 2 页图 1 报告两组计数 10 和 15，第 3 页指出只观测一次。所有数值、版式、路径和坐标均为示例，运行时用实际文件替换。

示例 case.json 如下。

```json
{
  "case_id": "demo-counts",
  "template": "lab.pptx",
  "constraints": {"audience":"组会","minutes":1,"slide_count":2},
  "output_contract": {"required_fields":["status","artifacts","page_evidence","change_log","uncertainties"]}
}
```

先取证。

```sh
python -B /skills/weekly-skill/scripts/inspect_template_and_sources.py --input /input --out /app/work
```

读 /app/work/audit_summary.md 对照全文和图 1 所在矩形。将以下示例写入 /app/work/adapt_spec.json。

```json
{
  "template": "/input/lab.pptx",
  "footer": "研究组例会",
  "slides": [
    {"layout":0,"title":"相同观测时长下，两组计数有何差别？","body":"单次观测的描述性比较",
     "notes":"先交代计数口径和可比条件。请听众留意，事件次数不能直接解释为受影响人数。",
     "evidence":"study.pdf p.1 方法"},
    {"layout":3,"title":"本次观测中 B 组多记录 5 次",
     "body":["图 1 中 A 组 10 次，B 组 15 次。","仅一次观测，不能推断稳定差异。"],
     "figures":[{"pdf":"/input/study.pdf","page":2,"clip":[50,140,550,340],"caption":"图 1 · 两组事件计数（次）"}],
     "notes":"从横轴辨认组别，再读柱顶标出的计数。差值是 15 减 10。若重复观测，排序是否稳定仍待验证。",
     "evidence":["study.pdf p.2 图 1","study.pdf p.3 局限"]}
  ]
}
```

若任务改为迁移已有稿，排版计划也可仅写 `{"template":"/input/lab.pptx","starting":"/input/old.pptx","footer":"研究组例会"}`，保留原页顺序。先核对旧页数，再按原材料修订每页内容和备注。

```sh
python -B /skills/weekly-skill/scripts/apply_template_and_render.py --spec /app/work/adapt_spec.json --out /app/output
```

检查 deck.pptx 与 render_manifest.json。成功时打开 deck.pdf、previews/slide_01.png 和 previews/slide_02.png。以下演示**缺少 LibreOffice** 时作者按本例契约直接写到 /app/output/result.json 的内容。正式案例必须根据实况和原字段另写。

```json
{
  "case_id":"demo-counts",
  "status":"partial",
  "artifacts":["deck.pptx","render_manifest.json","adaptation_report.md"],
  "page_evidence":[
    {"slide":1,"source":"study.pdf p.1 方法","claim":"等时观测","seconds":15},
    {"slide":2,"source":"study.pdf p.2 图 1、p.3 局限","claim":"15−10=5 次，单次观测","seconds":45}
  ],
  "change_log":["在 lab.pptx 的 M0/L0 与 M0/L3 填入可编辑文字，图 1 等比置入右栏。"],
  "uncertainties":["缺少 LibreOffice，未导出 PDF 与 PNG，替字和裁切待复核。","单次观测不足以估计重复性。"]
}
```

同步写 /app/output/adaptation_report.md。本例可记载两页分别继承的 idx、页脚和页码域、图 1 原始矩形与差值推导，标出未目检的页和原因，并补上实际哈希与版本。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --pptx /app/output/deck.pptx --out /app/output --case /input/case.json --work /app/work
```

本例若文件齐全且契约一致，预期体检退出 0，delivery_check.json 保留 render_missing 警告。实际交付时根据该报告修订，切勿从退出码推断已完成渲染。
