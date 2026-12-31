---
name: correct-relation-diagrams
description: 根据已有科研机制图、节点及正确关系清单校正错连、反向汇聚、双向与抑制端头，按目标横竖版或分组重排，交付 PNG、逐边修改说明和案例结果。适用于已给定关系的改图，不推断新机制。
---

# 关系图校正与重排

## Step 1　盘点、锁定方向

先读 /input/capability_scope.json、/input/task.md 和 /input/case.json，查看原图。运行

```sh
python -B /skills/weekly-skill/scripts/inspect_diagram_case.py --input /input --out /app/work
```

对照 /input/relations.json 通读 /app/work/diagram_inventory.json 和 /app/work/prompt_blueprint.txt。逐项核对 ID、原文、分组、图例、边标签、源、靶、端头、线型及原错线。以明确给定的正确关系为准。原图只提供原貌与错误证据。区分画布方向和文字方向，锁定尺寸、层级与栏序。核实未解析项及重名节点，勿让旧箭头混进目标集合。

## Step 2　出图并直接交付

结合允许范围、环境资源和实际工具列表选用引擎。命令行探测无法穷举模型工具。

- 允许且可用时，先将原图和核准的蓝图交给生图或编图模型，指定目标比例。可附下方脚本绘制的布局参考。候选图放 /app/work。逐条沿线检查端点，放大核对汉字、上下标、线型和留白。点名错处定向复修，冻结其余内容。将核准图以真实 PNG 保存至契约路径。
- 没有可用模型，或修后仍有错线、漏字时，在允许范围内用 Pillow 精确重绘。用作参考时仅将 --out 改为 /app/work/layout.png。正式出图运行

```sh
python -B /skills/weekly-skill/scripts/render_relation_diagram.py --input /input --out /app/output/figure.png --work /app/work
```

检查 /app/work/render_audit.json 的缺字、框位和箭头，目检最终 PNG。竖版高大于宽，横版宽大于高。汇聚各支只在目标端收尖，抑制用平头，双向两端核对。保持全部节点、标签与指定分组，禁止穿框、遮字、裁切、残留错线或添加科学结论。异常字段和返修方法见 /skills/weekly-skill/references/diagram-correction-guide.md。

直接写 /app/output/changes.md，列全节点 ID 与标签、原方向和正确方向逐条对照、全部最终边及含义、原新尺寸和布局、实际工具与限制。原方向无证据则标未确认。立即在 /app/output/result.json 写入原 case_id、output_contract 所有必填键及真实值、诚实 status、relation_check、tools、mode、limitations。公开契约为 figure 取 figure.png、changes 取 changes.md。新案例按实际契约同步改路径和字段。不等检查结果才写，不依赖任何中转文件。未完成项如实写明。

## Step 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

读 /app/work/delivery_check.json。修正真实缺陷后复查，警告供人工核实，保留已交付结果和真实状态。体检不判断图中语义。格式示例见 /skills/weekly-skill/examples/minimal_example/example.md。
