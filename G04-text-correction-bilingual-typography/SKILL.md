---
name: scientific-label-repair
description: Correct scientific figure labels, formulas and units, remove specified text or typeset confirmed Chinese, English and bilingual labels while preserving all other artwork. Use for G04 image edits with a case contract.
---

## Step 1 · 盘点与锁字

```sh
python -B /skills/weekly-skill/scripts/inspect_text_case.py --input /input --out /app/work
```

读 `/app/work/text_inventory.json` 与 `/app/work/text_edit_blueprint.txt`，打开 `/input/original.png`。对照 `/input/case.json`、`/input/task.md`、`/input/font_rules.json`、可选 `/input/terms.json` 和 `/input/capability_scope.json` 全文。核实实际可调用工具、OCR 语种、字体。自动提取只作线索，缺项直接读源文件补全。

逐对象定位到原图像素，含重复项。校订蓝图中每条位置、动作、"原串" → "目标串"、符号表、字体与换行、保护区。以明确目标语言为准，没要求翻译则保留原语言。中文指令不改变英文图。只做指定版本，双语依给定顺序。只用确认译名，绝不省略限定语。删除目标串为空。

## Step 2 · 改图、复核并直写交付

能力允许且有编图工具时，先用核准蓝图和原图局部编辑，锁住画幅、非目标文字、图形、颜色和箭头关系。核对后只合回目标区。精确替字、删除、重排或定点返修可直接用 Pillow。量取含旧字抗锯齿边缘的安全框，仅此路径在 `/app/work/patch_ops.json` 写操作，如 `[{"id":"a","bbox":[20,30,140,72],"text":"MMPs","font_size":25}]`。坐标左上含、右下不含。删除用 `"action":"delete"`。按实测换坐标、文字和字体。

```sh
python -B /skills/weekly-skill/scripts/patch_image_labels.py --base /input/original.png --ops /app/work/patch_ops.json --out /app/output/figure.png --work /app/work
```

长句按语义换行，数字与单位、公式成组，先用空白再调字号。双语分行、基线对齐。详见 `/skills/weekly-skill/references/bilingual-typography-guide.md`。按原尺寸和放大图逐处目检或 OCR 对照大小写、希腊字母、上下标、数字、阈值残影、语言、缺字、遮挡与连线。错处立即局部返修再查。

直接将最终 PNG 存为 `/app/output/figure.png`，在同目录写以下两个 UTF-8 文件。原图直补可取 `/app/work/patch_report.json` 的 non_target_fidelity。其他路径按指南比较原图与终图。缺字、溢出则换可用字体、重选框或改用获准编图工具。

- `labels_check.json` 含 case_id、target_language、font_rules、non_target_fidelity、labels 数组。每项写 id、bbox、action（replace/translate/delete/keep）、old_text、expected_text、language、symbols_units_ok、no_qualifier_dropped、verification_method、status。用原图对最终图统计框外像素变化。实报未核实项。
- `result.json` 顶层写真实 case_id 和 output_contract 所有必填字段，路径取 value。示意 `{"case_id":"实际编号","figure":"figure.png","labels_check":"labels_check.json"}`。参见 `/skills/weekly-skill/examples/minimal_example/example.md`。无需中转或等待检查，始终直写完整结果。

## Step 3 · 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 `/app/work/delivery_check.json`。修正 errors 并复查，逐条核实 warnings。体检只读交付，警告不阻断、不降级、不撤回 result.json。
