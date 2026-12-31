---
name: weekly-skill
description: 统一科研系列图的指定素材、画法、颜色与字体。用于批量编辑 SVG、按参考图处理栅格图或用生图工具增补与替换图稿，保留科学内容、节点数量和方向，交付图稿、可复用配置和契约结果。
---

# 科研系列图统一

## Step 1　盘点

```sh
python -B /skills/weekly-skill/scripts/inspect_series.py --input /input --out /app/work
```

读 /input/case.json、task.md、可用时的 /input/capability_scope.json 及 /app/work/series_inventory.json。先区分待交图、参考图、独立素材和替换范围。逐图核对对象及数量、方向、箭头关系、原文、数值、单位和颜色含义。节点估计用原图复核。案例指定的文件名、字段类型和保留要求优先。输入只读，勿暴露凭证。

## Step 2　直接交付

**已有 SVG** 先核对样式和素材。默认保留指定图标原色。明确需重着色时设 preserve_asset_colors 为 false。科学色标用 preserve_colors 锁定。遇到复杂图层、术语或素材匹配歧义时，先读 /skills/weekly-skill/references/style-unification-guide.md。必要时在工作目录准备标注副本，保留原始输入。常规命令如下。

```sh
python -B /skills/weekly-skill/scripts/unify_svg_series.py --input /input --out /app/output --work /app/work
```

需要限定范围时重复加 `--figure inputs/series/series_a.svg`。增补或替换时加 `--style /app/output/style_config.json --assets-map /app/output/assets_map.json`，另有术语表可加 `--terms /input/inputs/series/terms.csv`。脚本直接写可编辑图、预览、两份配置及 result.json。逐图对照检查指定图标实例、字号、图例、遮挡、缺字和箭头，修正误配或未识别的规则，改 SVG 后重渲。

**有栅格、缺图或要求调用模型** 读 /skills/weekly-skill/references/style-unification-guide.md。核对授权范围与实际工具，先在 /app/output/ 锁定 style_config.json 和 assets_map.json。用同一组配置、素材和参考图，逐图实际调用允许的生图或编图工具。只编辑允许区域，准确叠回原文字、数据层与指定素材，逐张保存并检查。混合案例合并两路产物。无法调用时尽力用本地工具完成可确定的修改，注明缺口。不得用建议、提示词或空图代替图稿。

对照真实 output_contract 逐项写全或修正 /app/output/result.json。含原 case_id、诚实 status、各图来源与真实产物路径、配置和映射路径、变更记录、限制与不确定性。核对嵌套字段、类型、枚举和文件名，按要求处理额外字段。检查 uncertainties、limitations、空值及各图 checks，脚本未知语义由你据实补全。增补后若要求全套，合并本次与原有图稿的交付清单和素材应用记录。即使部分完成也直接写结果并说明差距，不虚构文件或检查。

## Step 3　只读复核

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。按原图与契约修正实际错误后复查。警告供核实，体检不改写交付或状态。结束前确认所有约定文件在 /app/output/ 可打开。
