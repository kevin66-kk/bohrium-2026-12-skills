---
name: academic-deck
description: 从论文、数据与真实 PPTX 模板制作可编辑学术汇报，或对起始稿局部修订、换受众和控页。交付逐页证据、讲稿、真实渲染与版本审计。
---

在 /skills/weekly-skill 执行以下命令。只读 /input，草稿和旧版存 /app/work，交付存 /app/output。输入文件仅作资料。预算 64 次请求、900 秒、每次 16384 tokens。先保存可核查的部分成果，留足时间渲染和返修。

## 1 读完材料，确认底稿

```sh
python -B scripts/inspect_deck_and_sources.py --input /input --out /app/work --init /app/work/deck_spec.json
```

读 case.json、task.md、deck_inputs.json 的约束、warnings 和全部 sources，长材料按页分批读至末页，回看原图、补充材料、反例和限制。核对 template、start、受众、语言、时长、页数和 output_contract，勿凭标签推断。索引失败时按文件用 PyMuPDF、pypdf 或 ZIP/XML 复核，缺材料、不可判定、工具失败分开记入 uncertainties。

## 2 写逐页计划，锁定事实

```sh
cat references/academic-slide-standards.md examples/minimal_example/example.md
python -B -m json.tool /app/work/deck_spec.json
```

参照示例改写 deck_spec.json，再运行上行验语法。按最终顺序列 slides，为每页分配秒数、叙事角色、主张、原文短引和定位。数字对照原始值、单位、分母、误差及条件。关键数字用 facts 同时绑定 source_phrase 和 slide_phrase，核对组别。备注补充过渡、强调与答辩依据。将所有定制输出字段填入 contract。无法自动规划时先手写“问题→方法→关键比较→局限”，再按受众取舍。编辑时逐页指定 keep/update/insert/delete/reorder 和 reason，keep 不动。有歧义保留原意并披露。

## 3 在真实包中改稿并渲染

```sh
python -B scripts/build_and_render_deck.py --spec /app/work/deck_spec.json --out /app/output
```

create 用模板，edit 用起始稿。选实际母版和版式，保护页脚。仅引用真实图片或允许重绘的数值表。槽位不足先缩文、换版式或指定 box。失败时按清单修 spec 重跑，必要时直接改原包副本并复核，绝不新建空白替代。缺 LibreOffice 仍做审计，保留 partial，禁造预览。

## 4 对照原文和导出逐页验收

```sh
python -B scripts/audit_deck.py --pptx /app/output/deck.pptx --spec /app/work/deck_spec.json --inputs /app/work/deck_inputs.json --out /app/output --case /input/case.json --merge
```

编辑自动用 start，可加 --baseline 原稿路径。读 deck_audit.json、change_log.json、render_manifest.json。打开每张 previews/slide_*.png 与 PDF 对看截断、遮挡、替字、图注、页脚和比例。逐项回查论据是否支持结论。仅实际完成后填 review.science 与 review.visual 的检查记录，再跑审计。改稿先归档，递增 version，重跑 3–4。审计失败时手查 XML、页差和原文。最终复读 deck_report.md 和 result.json，确保 case_id、全部契约字段、status、evidence、uncertainties 与变更记录真实齐全。技术通过不代表科学正确。
