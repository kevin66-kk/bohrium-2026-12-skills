# 三节点汇聚示例

以下为合成示例。输入为 1600 × 900 的横图，任务要求竖排，允许本地绘制。原图两个分支均指反，正确清单如下。

```json
{
  "nodes": {"A": "输入甲", "B": "输入乙", "C": "响应"},
  "correct_edges": [
    {"source": "A", "target": "C", "type": "activation", "label": "促进"},
    {"source": "B", "target": "C", "type": "inhibition", "label": "抑制"}
  ],
  "wrong_edges": [
    {"wrong": "C → A", "correct": "A → C"},
    {"wrong": "C → B", "correct": "B ⊣ C"}
  ],
  "target_layout": {"orientation": "portrait", "width": 1500, "height": 2000}
}
```

按 /skills/weekly-skill/SKILL.md 的三步执行。下面示范在核对 PNG 后直接写入 /app/output/changes.md 的内容。

## 修改记录

横版 1600 × 900 改为竖版 1500 × 2000。上排保留 A 输入甲、B 输入乙，下排保留 C 响应。C 的入边两条，出边零条。用 Pillow 本地重绘，未调用模型。未推断新的作用路径。

|原方向|正确方向|含义及端头|
|---|---|---|
|C → A|A → C|促进，尖端到响应|
|C → B|B ⊣ C|抑制，平头到响应|

## 结果格式

此处假设契约要求 figure 和 changes。仅当实际完成记录中的检查后才这样填写 /app/output/result.json。

```json
{
  "case_id": "synthetic-convergence",
  "figure": "figure.png",
  "changes": "changes.md",
  "status": "completed",
  "relation_check": {"nodes": 3, "edges": 2, "corrected": 2, "target_heads": ["A → C", "B ⊣ C"]},
  "tools": ["Pillow"],
  "mode": "deterministic",
  "limitations": ["本地重排，未复刻原图纹理"]
}
```
