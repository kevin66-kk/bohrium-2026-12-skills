---
name: weekly-skill
description: 将科研论文、数据和起始 PPTX 适配到指定学术汇报模板。用于按受众、时长与页数新建或迁移整册可编辑演示稿，核查母版继承、逐页证据、讲稿及真实 PDF 和 PNG 导出。
---

## Step 1 读契约与全源

读 /input/case.json、实际 task.md 和全部附件。锁定受众、语言、时长、硬页数、必保内容、可改范围及 output_contract。输入只读，工作放 /app/work。先运行

```sh
python -B /skills/weekly-skill/scripts/inspect_template_and_sources.py --input /input --out /app/work
```

读 /app/work/audit_summary.md，按需查 template_audit.json、sources 下逐页全文和原图。核实模板与起始稿身份、母版/版式索引、占位符、页脚、主题色及可用字体。图题命中只是线索，须看原页和补充材料。分清缺失、无法判断和执行失败。尽早按真实契约直写诚实的阶段结果，再迭代。

## Step 2 套版、复核、导出

用问题→方法与对照→主要结果→限制与结论串联，逐页定主张、原文页/节/图表、解释和秒数。核对数值、单位、样本量、误差、图号与正文，保留负结果和不确定性。备注补充读图方法、边界与转场，不复读。

轻量写 /app/work/adapt_spec.json。新建用 template 路径和 slides 数组，每页可写 title、body、notes、layout、figures、evidence。迁移用 template 和 starting 路径即处理全部页，slides 可按 source_slide 局部修订。按模板设 footer 和 font。索引、裁图与重排见 /skills/weekly-skill/references/template-adaptation-guide.md。

master、layout 从 0 起，旧页和 PDF 页从 1 起。图项如 `{"pdf":"/input/paper.pdf","page":2,"clip":[50,140,550,340],"caption":"图 1"}`，替换为真实文件和未旋转 PDF 页上的 pt 坐标。只有需按指定顺序增删旧页时才用 `"order":"spec"`，逐页写清去向。可参考 /skills/weekly-skill/examples/minimal_example/example.md。

```sh
python -B /skills/weekly-skill/scripts/apply_template_and_render.py --spec /app/work/adapt_spec.json --out /app/output
```

逐页对照源稿与目标，含末页。只在真实模板副本上操作，保留母版、版式和占位符。长标题改写，细节入备注，图按容器等比，保全轴、图例和面板。复杂页可用短 python-pptx 脚本精修 deck.pptx，再给上条命令加 --render-only。读 render_manifest.json，逐页看 deck.pdf、previews/slide_XX.png 查字体替换、溢出、遮挡和漏图。导出失败保留可编辑稿，披露未查项，禁止假预览。

## Step 3 直接交付与只读体检

亲自按 /input/case.json 的真实 output_contract 直接写 /app/output/result.json，逐项包含 case_id、全部必填字段、诚实 status、实际文件路径、来源、逐页证据、修改记录及 uncertainties。同步写 /app/output/adaptation_report.md，列源版本、旧页→新页→母版/版式/占位符、批量规则、每页偏差与修复、导出环境及残留风险。契约限制附加键时把细节放报告。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --pptx /app/output/deck.pptx --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。先修 errors，逐条复核 warnings。改稿后重导、同步结果与报告、再查。脚本不改 result.json。技术通过不能证明科学正确或视觉合格。
