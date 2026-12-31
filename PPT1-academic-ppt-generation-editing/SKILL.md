---
name: academic-deck
description: 基于真实 PPTX 母版模板或起始演示稿制作与局部编辑学术汇报，绑定论文图表与逐页证据、生成非复读讲稿、导出真实 PDF/PNG 预览并按个案契约直接交付。
---

# 学术 PPT 生成与编辑

先读 `/input/case.json`、实际 `task.md` 与 [版式与证据规范](references/academic-slide-standards.md)。严格只读 `/input`，草稿与旧版本存 `/app/work`，最终产物写 `/app/output`。预算 64 请求、900 秒、每次含推理 16384 tokens，请为渲染预览和版式精修预留时间。

## 1. 只读体检模板、起始稿与全部科研材料（不写 `/app/output/`）

```sh
mkdir -p /app/work /app/output
python -B /skills/weekly-skill/scripts/inspect_deck_and_sources.py --input /input --out /app/work --init /app/work/deck_spec.json
```

核对 `/app/work/deck_inputs.json` 中的 `case_id`、`output_contract` 全部字段、固定受众/时长/页数/语言、真实 `.pptx` 模板版式与占位符坐标、起始稿现有逐页内容及论文全文与图片清单（长文分批读至末页，勿凭标签推断）。

## 2. 规划页面或局部编辑，并基于真实母版编译与渲染预览

按任务模式（`create` 套用真实模板；`edit` 基于起始稿做 `keep`/`update`/`insert`/`delete`/`reorder`，严禁新建空白 `Presentation()` 替代模板或破坏母版、页脚与未改动页！）编辑 `/app/work/deck_spec.json`（参考 [合成示例](examples/minimal_example/example.md)），再编译并渲染真实预览：

```sh
python -B /skills/weekly-skill/scripts/build_and_render_deck.py --spec /app/work/deck_spec.json --out /app/output
```

- **真实图表零占位**：仅嵌入从原论文 PDF 抽取/裁剪的真实图（锁定纵横比防拉伸）或基于真实数据表重绘的图表；严禁放假曲线或空白占位框。
- **非复读讲稿与逐页证据**：每页写清叙事角色、核心主张、原文页码/图表定位短引，讲稿备注写过渡、口头强调与答辩补充证据，禁止把页内要点原样抄进备注。
- **真渲染回看**：若容器有 LibreOffice，检查 `/app/output/deck.pdf` 与逐张 `/app/output/previews/slide_*.png`，发现溢出、遮挡、裁切或字体替换即改 `deck_spec.json` 重跑；若无渲染器则诚实记录 `render_manifest.json` 并在 `uncertainties` 披露，绝不伪造预览。如需高度定制版式，也可直接在工作区写短 `python-pptx` 脚本改真实模板/起始稿副本并输出到 `/app/output/`。

## 3. 直写 `/app/output/result.json` 与只读体检（绝不覆写或降级交付）

**直接按 `/input/case.json` 的真实 `output_contract` 写出 `/app/output/result.json`**（包含精确 `case_id`、全部必填契约字段、诚实 `status`、`.pptx`/`.pdf`/`previews` 路径、逐页证据映射、`change_log` 版本变更与回退说明及 `uncertainties`），并写出可读 `/app/output/deck_report.md`。随后运行纯只读非破坏性体检器（结果写 `/app/work/delivery_check.json`，绝不修改 `result.json`）：

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --pptx /app/output/deck.pptx --out /app/output --case /input/case.json --work /app/work
```

退出码 `1` 表示硬交付错误（`.pptx` 无法打开、页数超限、`result.json` 缺必填契约字段或 `case_id` 不符），须立即修复重跑；`warnings` 提示越界、拉伸、小字号、高密度、缺备注或未渲染，逐项回查精修。如需更深逐页 diff 核对，亦可选运行 `/skills/weekly-skill/scripts/audit_deck.py`。
