# 独立构造示例 · 灌溉方式与用水量

本例的编号、数据和编辑要求仅供演示。

```json
{"case_id":"field-demo","task":"润色讨论，产量结果整句原样保留。","materials":["materials/evidence.md","materials/original.txt"]}
```

## 研究记录 · materials/evidence.md

> 同一试验站的 36 块地按既有灌溉方式分组，未随机分配，不能据此推断因果关系。一个生长季内，滴灌组单位面积用水量比漫灌组低 12%（95% CI 7%–17%）。两组产量差异无统计学意义（P=0.38）。

## 精修前 · materials/original.txt

> 我们不得不承认，这一结果不能证明滴灌在任何地方都必然节水。同一试验站 36 块地的结果可能或许在一定程度上初步提示，一个生长季内，滴灌组单位面积用水量比漫灌组低 12%（95% CI 7%–17%）。由于未随机分组，不能推断因果关系。
>
> 两组产量差异无统计学意义（P=0.38）。也不能完全排除水表老化或操作差异的干扰。地块按既有灌溉方式分组，未随机分配，因此仍不能推断因果关系。未来仍有待进一步深入研究。建议在同一试验站跨生长季复测用水量。

## 精修后 · DW02 v0.6

```json
{
  "case_id": "field-demo",
  "result": {
    "text": "在同一试验站的 36 块地中，滴灌组一个生长季内的单位面积用水量比漫灌组低 12%（95% CI 7%–17%）。\n\n两组产量差异无统计学意义（P=0.38）。地块按既有灌溉方式分组，未随机分配，因此不能据此推断因果关系。建议在同一试验站跨生长季复测用水量。"
  },
  "evidence": [
    {"material_id":"materials/evidence.md","supports":"同站 36 块地，一个生长季内滴灌组单位面积用水量比漫灌组低 12%（95% CI 7%–17%）。"},
    {"material_id":"materials/evidence.md","supports":"产量组间差异无统计学意义（P=0.38）。按既有灌溉方式分组，非随机比较不能确定因果关系。"},
    {"material_id":"materials/original.txt","supports":"作者建议在同一试验站跨生长季复测用水量。"}
  ],
  "changes": [
    "P1 据 materials/evidence.md 删去普遍节水的假设、否认及叠加限定，保留同站同季的组间差异和置信区间。",
    "P2 删去 materials/evidence.md 未报告的水表老化和操作差异猜测，逐字保留产量阴性结果。",
    "P1、P2 据 materials/evidence.md 合并重复限制，保留分组依据及非随机设计对因果推断的限制。",
    "P2 删空泛展望，保留 materials/original.txt 的跨季复测建议。"
  ],
  "status": {"code":"success","reason":""},
  "uncertainties": []
}
```

用同一份 `result.text` 写正文镜像，保留段间空行，不另加末尾换行。只读复核实测为 0 error、0 warning。
