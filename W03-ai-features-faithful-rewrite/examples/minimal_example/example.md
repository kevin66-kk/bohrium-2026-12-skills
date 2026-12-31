# 独立构造示例

案例 `DEMO` 的数据与引文均为虚构。`case.json` 仅含 `{"case_id":"DEMO"}`。下为 `demo.txt`（UTF-8，LF，末行无换行），首行只读。

```text
作者委托：仅改写编号段，各用原语种。E02 已清楚时可原样保留并说明理由。
【E01】值得注意的是，本方案拟对低照度下相机的漏检率进行验证。换言之，本方案拟验证的是，低照度下相机的漏检率是否低于 3%。试验尚未开展。
【E02】本方案拟用同一块标定板分别校准两台相机，校准尚未开始。
【E03】It is worth noting that glare can obscure surface cracks (Vale, 2021). In this constructed example, the camera detects a crack under diffuse light. In the same constructed example, the camera fails to detect that same crack under glare.
```

## result.json

```json
{
  "case_id":"DEMO",
  "result":{
    "replacements":[
      {"id":"E01","paragraph_id":"P0002","text":"本方案拟验证低照度下相机的漏检率是否低于 3%，试验尚未开展。"},
      {"id":"E02","paragraph_id":"P0003","text":"本方案拟用同一块标定板分别校准两台相机，校准尚未开始。"},
      {"id":"E03","paragraph_id":"P0004","text":"Glare can obscure surface cracks (Vale, 2021). In this constructed example, the camera detects a crack under diffuse light but misses it under glare."}
    ],
    "fidelity_checks":[
      {"id":"E01","strategy":"合并两次验证目的，直接提出待验问题","facts":"低照度下漏检率是否低于 3%，试验未开展","evidence":"3% 为待验阈值，无实测结果","removed":"空引导、目的重报","risk":"无"},
      {"id":"E02","strategy":"原样保留。首行允许，校准方法与进度已清楚","facts":"同一块板分别校准两台相机，尚未开始","evidence":"仅为方案，无校准记录引述","removed":"无","risk":"无"},
      {"id":"E03","strategy":"Contrast the two lighting conditions in one sentence","facts":"In the constructed example, the camera detects the same crack under diffuse light but misses it under glare","evidence":"Vale (2021) supports only the claim that glare can obscure cracks","removed":"Empty lead-in and repeated framing","risk":"None"}
    ]
  },
  "evidence":[
    {"id":"E01","source":"demo.txt","paragraph_id":"P0002","anchor":"低照度下相机的漏检率是否低于 3%。试验尚未开展。"},
    {"id":"E02","source":"demo.txt","paragraph_id":"P0003","anchor":"分别校准两台相机，校准尚未开始"},
    {"id":"E03","source":"demo.txt","paragraph_id":"P0004","anchor":"glare can obscure surface cracks (Vale, 2021). In this constructed example"}
  ],
  "status":"success",
  "uncertainties":[]
}
```

## faithful_rewrite.md

```markdown
# DEMO 逐段替换稿

## E01

本方案拟验证低照度下相机的漏检率是否低于 3%，试验尚未开展。

## E02

本方案拟用同一块标定板分别校准两台相机，校准尚未开始。

## E03

Glare can obscure surface cracks (Vale, 2021). In this constructed example, the camera detects a crack under diffuse light but misses it under glare.

## 保真核对表

|编号|改写策略或保留理由|核心事实与研究状态|引文与证据边界|删除的冗余|待复核风险|
|---|---|---|---|---|---|
|E01|合并两次验证目的，直接提出待验问题|低照度下漏检率是否低于 3%，试验未开展|3% 为待验阈值，无实测结果|空引导、目的重报|无|
|E02|原样保留。首行允许，校准方法与进度已清楚|同一块板分别校准两台相机，尚未开始|仅为方案，无校准记录引述|无|无|
|E03|Contrast the two lighting conditions in one sentence|In the constructed example, the camera detects the same crack under diffuse light but misses it under glare|Vale (2021) supports only the claim that glare can obscure cracks|Empty lead-in and repeated framing|None|

原稿 SHA-256 17164a217430bbac3a5e7c822e5b6cfdd468b9a1a6d77d5b275f55bfb24b0246

状态为 success，无待核项。
```
