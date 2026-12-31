# 最小合成示例

以下数字、任务和输出均为合成示意，不能用于正式案例。从 Skill 根目录开始，在同一个终端运行。假设 /input/template.pptx 的母版 0 版式 1 含标题和正文槽。实用时按索引改路径和版式号。例子在独立的 demo 子目录工作。

## A 从模板新建

```sh
S=$PWD/scripts
mkdir -p /app/work/sample
cd /app/work/sample
mkdir -p demo/a/in
cp /input/template.pptx demo/a/in/
echo '{"case_id":"demo-a","mode":"create","template":"template.pptx","audience":"同行","minutes":2,"min_slides":2,"max_slides":2,"output_contract":["main_finding"]}' > demo/a/in/case.json
echo '两页，说明对照与适用边界，表中为同一批次。' > demo/a/in/task.md
echo '只测量同一批次，未独立重复。' > demo/a/in/study.txt
printf '组别,通过数,总数\n参照,4,8\n候选,6,8\n' > demo/a/in/counts.csv
python -B "$S"/inspect_deck_and_sources.py --input demo/a/in --out demo/a/work
```

读完索引后，用以下内容填写 demo/a/work/deck_spec.json。相对路径相对于命令所在目录。

```json
{
  "mode":"create", "template":"template.pptx", "input_dir":"demo/a/in",
  "version":"v1", "audience":"同行", "minutes":2, "min_slides":2, "max_slides":2,
  "contract":{"main_finding":"本批候选组通过 6/8，参照组 4/8。"},
  "uncertainties":["没有跨批次重复证据。"],
  "slides":[
    {
      "op":"insert","master_index":0,"layout_index":1,
      "narrative_role":"对照结果","seconds":75,"reason":"先交代分母和两组观测值",
      "title":"候选组多通过两例","bullets":["两组各测八例"],"figures":[],
      "tables":[{"source":"counts.csv","caption":"表 1　通过例数，源自 counts.csv"}],
      "speaker_notes":"先看最右列，确认比较基数相同。若问能否计算配对差异，汇总表没有个体记录。下面谈样本边界。",
      "evidence_anchors":[
        {"source":"counts.csv","page":1,"locator":"数据行 1","quote":"参照,4,8"},
        {"source":"counts.csv","page":1,"locator":"数据行 2","quote":"候选,6,8"}
      ],
      "facts":[{"value":"6","anchor":2,"source_phrase":"候选,6,8","slide_phrase":"候选 6 8"}]
    },
    {
      "op":"insert","master_index":0,"layout_index":1,"narrative_role":"限制",
      "seconds":45,"reason":"交代缺失的验证","title":"结果能推广吗",
      "bullets":["证据限于单一批次"],"figures":[],"tables":[],
      "speaker_notes":"回到开头的差值，批次本身可能影响观察。若问下一步，建议先预定评价标准，再做独立复测。这个建议尚未实施。",
      "evidence_anchors":[{"source":"study.txt","page":1,"locator":"设计，第 1 行","quote":"只测量同一批次，未独立重复。"}]
    }
  ]
}
```

```sh
python -B "$S"/build_and_render_deck.py --spec demo/a/work/deck_spec.json --out demo/a/out
python -B "$S"/audit_deck.py --pptx demo/a/out/deck.pptx --spec demo/a/work/deck_spec.json --inputs demo/a/work/deck_inputs.json --out demo/a/out --case demo/a/in/case.json --merge
```

## B 保留结果页，只改第二页给非专业听众

```sh
mkdir -p demo/b/in
cp demo/a/in/template.pptx demo/a/in/study.txt demo/a/in/counts.csv demo/b/in/
cp demo/a/out/deck.pptx demo/b/in/start.pptx
echo '{"case_id":"demo-b","mode":"edit","template":"template.pptx","start":"start.pptx","audience":"公众","minutes":2,"slide_count":2,"output_contract":["main_finding"]}' > demo/b/in/case.json
echo '仅改第二页，解释推广的含义。' > demo/b/in/task.md
python -B "$S"/inspect_deck_and_sources.py --input demo/b/in --out demo/b/work
python -B - <<'PY'
import json
from pathlib import Path
p = Path("demo/b/work/deck_spec.json")
plan = json.loads(p.read_text(encoding="utf-8"))
a = json.loads(Path("demo/a/work/deck_spec.json").read_text(encoding="utf-8"))
plan.update(version="v2", contract=a["contract"], uncertainties=a["uncertainties"])
for i, row in enumerate(plan["slides"]):
    for key in ("narrative_role", "seconds", "evidence_anchors"):
        row[key] = a["slides"][i][key]
plan["slides"][0].update(reason="保留原始对照表")
plan["slides"][1].update(op="update", reason="用生活语言解释外推限制",
    title="换一批还会一样吗", bullets=["我们只看过这一批"],
    speaker_notes="请回想第一张表。如果换一批就改变结果，刚才的差距可能很偶然。若问怎样确认，可以独立再测一次，现有记录没有这一步。")
p.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
PY
python -B "$S"/build_and_render_deck.py --spec demo/b/work/deck_spec.json --out demo/b/out
python -B "$S"/audit_deck.py --pptx demo/b/out/deck.pptx --spec demo/b/work/deck_spec.json --inputs demo/b/work/deck_inputs.json --out demo/b/out --case demo/b/in/case.json --baseline demo/b/in/start.pptx --merge
```

## 合成示意输出（摘录）

```json
{
  "case_id":"demo-b","status":"partial","pptx":"deck.pptx",
  "main_finding":"本批候选组通过 6/8，参照组 4/8。",
  "change_log":{"version":"v2","changes":[
    {"page":1,"source_slide":1,"op":"keep","shape_ids_changed":[]},
    {"page":2,"source_slide":2,"op":"update","reason":"用生活语言解释外推限制",
     "before":{"summary":"结果能推广吗…"},"after":{"summary":"换一批还会一样吗…"},
     "rollback":"Restore start.pptx p2 in original order"}
  ]}
}
```

合成审计示意为 2 页、0 个硬错误。假设缺少 LibreOffice，render_manifest.json 记录 unavailable，保留 partial，未生成 PDF 或 PNG。若成功渲染，检查 deck.pdf 和 previews/slide_01.png、slide_02.png，回查两组分母、表头与限制。根据真实完成情况填写 review 后重跑审计。
