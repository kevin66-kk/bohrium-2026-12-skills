# 自编演示 · 单次观测记录

仅示范组织方式。以运行时原件、编号及契约为准。

`记录.txt` 的三段依次为

> 操作分两步。第一，登记仪器编号；第二，记录同一时点的两次读数。  
> 尤其值得高度关注的是，两次读数相差 0.2 毫米。  
> 本表只报告该时点的读数差，不判断长期漂移。

清单将第一段两个序数合为 EX-1，第二段开头的评价语标为 EX-2，第三段的否定范围标为 EX-3。组的 paragraph_anchor 是“操作分两步”，members 为“第一，”和“第二，”，只在首项标号。

```json
{
  "case_id": "EX",
  "result": [
    {
      "candidate_id": "EX-1",
      "feature": "同一自然段内两个序数分别引出操作",
      "judgment": "应保留",
      "context_function": "先登记仪器编号，再记录两次读数，区分设备识别和读数记录。段内序数标明先后，便于按步骤核对。",
      "evidence": [
        {"source": "记录.txt", "location": "P1", "quote": "第一，登记仪器编号"},
        {"source": "记录.txt", "location": "P1", "quote": "第二，记录同一时点的两次读数"}
      ],
      "direction": "保留两项标记及其对应顺序，不能把两步合成无先后的并列描述。"
    },
    {
      "candidate_id": "EX-2",
      "feature": "句首叠加强调程度",
      "judgment": "应修改",
      "context_function": "把一次读数差说成特别值得关注。上文只交代同一时点的重复记录，未给判断差异大小的阈值，强调缺乏依据。",
      "evidence": [
        {"source": "记录.txt", "location": "P2", "quote": "尤其值得高度关注的是"},
        {"source": "记录.txt", "location": "P1", "quote": "同一时点的两次读数"}
      ],
      "direction": "只清理句首无据评价，保留两次读数的差值 0.2 毫米及测量条件。"
    },
    {
      "candidate_id": "EX-3",
      "feature": "用否定句限制解释范围",
      "judgment": "应保留",
      "context_function": "同一时点的重复测量不能支持跨时点趋势判断。该否定排除了把读数差解释成长期变化的读法。",
      "evidence": [
        {"source": "记录.txt", "location": "P3", "quote": "不判断长期漂移"},
        {"source": "记录.txt", "location": "P1", "quote": "同一时点"}
      ],
      "direction": "保留否定及其对象，不能把未作判断弱化成趋势暗示，也不能写成已排除漂移。"
    }
  ],
  "evidence": [{"source": "记录.txt", "location": "P3", "quote": "只报告该时点的读数差"}],
  "status": "成功",
  "uncertainties": []
}
```

可读表以同一数组逐行展示六项，依据列保留来源、位置和原文。另标注案号、状态和实际限制。
