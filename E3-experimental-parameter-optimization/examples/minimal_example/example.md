# 合成示例 · 光学校准片读数

以下输入、数值和示意输出仅用于离线复跑。使用独立沙盒，保留正式输入原状。

## 输入

示例 `/input/task.md` 内容为“在同批校准片上检验延长曝光能否改善扣暗读数。要求预测下界达标，优先降低独立重复均值的随机误差，同等误差选低费用。比较三版并报告验证和风险。”

示例 `/input/case.json` 全文如下。时间窗以班次开始后分钟计，每张片含装卸占 2 分钟，准备占 2 分钟。每版另计一张暗对照和一张独立确认片，库存仅抵一次。历史读数为同口径独立观测，单位 AU。

```json
{
  "case_id": "demo-optical",
  "output_contract": ["plans","choice","validation","status","sources","uncertainties","changes","confirmations"],
  "domains": {"ms":[10,20,30],"rep":[2,3]},
  "limits": {"material_ms":25,"exposure_sum_ms":60,"lower_AU":54,"dark_max_AU":3},
  "history": {"x":[10,10,10,20,20,20],"y":[48,50,52,60,62,64]},
  "tariff": {"pack":3,"stock":1,"price":"7.20","per_min":"0.50","fixed":"2.50","budget":23},
  "windows": {"reader":[[5,17]]},
  "candidates": [
    {"id":"v1","ms":30,"rep":3},
    {"id":"v2","ms":20,"rep":2},
    {"id":"v3","ms":20,"rep":3}
  ]
}
```

## 运行

```sh
python -B /skills/weekly-skill/scripts/inspect_opt_inputs.py --input /input --out /app/work
```

核原件后执行以下示例。为便于阅读，按原示例契约保留金额字符串。示例限制里的累积曝光指处理组设置 ms × rep，不含单独的暗对照和确认片。

```python
import json, math, sys
from pathlib import Path
sys.path.insert(0, "/skills/weekly-skill/scripts")
import calc_param_opt as c
d = json.loads(Path("/input/case.json").read_text(encoding="utf-8"), parse_float=c.D)
p, lim = d["tariff"], d["limits"]
m = c.fit(**d["history"])
def metrics(q):
    n = q["rep"] + 2
    minutes = 2 + 2*n
    b = c.bill([dict(id="card", qty=n, stock=p["stock"], pack=p["pack"], price=p["price"]),
                dict(id="reader", qty=minutes, price=p["per_min"])], p["fixed"], p["budget"])
    s = c.schedule([dict(id="run", duration=minutes, resource="reader")], d["windows"])
    pred = c.predict(m, q["ms"]) if q["ms"] <= lim["material_ms"] else None
    return dict(cards=n, bill=b, schedule=s, cost=b["total"], prediction=pred,
                se=math.sqrt(float(m["s2"])/q["rep"]))
checks = {
    "material": lambda q:q["ms"] <= lim["material_ms"],
    "coupling": lambda q:q["ms"]*q["rep"] <= lim["exposure_sum_ms"],
    "response": lambda q:q["prediction"] is not None and
        q["prediction"]["prediction_interval"][0] >= lim["lower_AU"],
    "cost": lambda q:q["bill"]["within_budget"],
    "time": lambda q:q["schedule"]["fits"] is True
}
s = c.search(d["domains"], checks, metrics, {"se":"min","cost":"min"})
plans = []
for q in d["candidates"]:
    row = {**q, **metrics(q)}
    row["unassessed"] = ["response"] if row["prediction"] is None else []
    row["failed"] = c.violations(q,d["domains"]) + [
        k for k,f in checks.items() if k not in row["unassessed"] and not f(row)]
    plans.append(row)
best = min(s["front"], key=lambda r:(r["se"],r["cost"]), default=None)
if best:
    choice = next((r["id"] for r in plans if (r["ms"],r["rep"]) == (best["ms"],best["rep"])),
                  f"修订为 {best['ms']} ms × {best['rep']}")
else:
    costs = [v["row"]["cost"] for v in s["rejected"] if v["failed"] == ["cost"]]
    choice = (f"无解，其他条件均满足时最低需 {min(costs)} 元，预算 {p['budget']} 元。申请差额后重算。"
              if costs else "无解，暂停并按淘汰记录核实可协商项。")
target = lim["lower_AU"]
result = dict(case_id=d["case_id"], plans=plans, choice=choice, status="complete", feasible=bool(best),
    search=dict(tested=s["tested"], frontier=[(r["ms"],r["rep"]) for r in s["front"]],
                exclusions=[(r["row"]["ms"],r["row"]["rep"],
                             [k for k in r["failed"] if k!="response" or r["row"]["prediction"]])
                            for r in s["rejected"]]),
    scope="仅前瞻规划，未执行实验、未获正式报价或安全伦理审批，未来响应未实测。",
    sources=["case.json /limits /domains /history /tariff /windows /candidates", "task.md L1"],
    changes=["v1→v2 排除超限，缩短曝光并减少重复","v2→v3 增一独立重复提高精度"],
    validation=f"有可行点且经确认后，固定光路与增益，暗对照≤{lim['dark_max_AU']} AU 后随机取片逐张扣暗。"
               f"拟定前两张任一低于 {target} AU 则停查。通过后补足重复，独立新片及处理组均值均≥{target} AU 方达标。"
               "最多一轮，报警立即停止。",
    uncertainties=["同批线性模型，跨批漂移未知。v3 无机时缓冲，若校准延迟须重新排程。"],
    confirmations=["安全员核光源防护","伦理负责人核无受试对象","设备管理员核机位和校准","专家核线性假设和判读规则"])
out = Path("/app/output")
out.mkdir(parents=True, exist_ok=True)
(out/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
lines = ["# 校准片规划（合成示例）",result["scope"],
         f"共 {s['tested']} 点，可行 {len(s['feasible'])} 点。选择结论为 {choice}", *result["sources"]]
for r in plans:
    lines.append(f"## {r['id']} · {r['ms']} ms × {r['rep']}")
    pred = r["prediction"]
    estimate = (f"扣暗预测 {pred['estimate']:.2f} AU，95% 单次预测区间 "
                f"{[round(x,2) for x in pred['prediction_interval']]} AU，均值随机标准误 {r['se']:.3f} AU"
                if pred else "超材料限，响应未评估")
    packs, minutes = r["bill"]["lines"][0]["units"], r["schedule"]["loads"]["reader"]
    lines.append(f"{r['cards']} 张，{p['fixed']} + {packs}×{p['price']} + {minutes}×{p['per_min']}"
                 f" = {r['cost']} 元，占机 {minutes} 分钟。未通过项 {r['failed']}。{estimate}。")
lines += result["changes"] + [result["validation"]] + result["uncertainties"] + result["confirmations"]
(out/"parameter_optimization_plan.md").write_text("\n\n".join(lines),encoding="utf-8")
```

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 示意输出与手算核对

六点中仅 (20,2)、(20,3) 通过，二者都在前沿。30 ms 超材料上限，响应不予外推。10 ms 预测下界约 43.59 AU。20 ms 预测 62 AU，单次新观测的 95% 预测区间约 [55.59,68.41] AU。该设置无其他达标曝光档，设备误差需另核。

|版|片数及采购|机位|情景总额|判读|
|---|---|---|---|---|
|v1|5 张，2 包|[5,17]|22.90 元|30 ms 超限，90 ms 超耦合线，禁止推荐|
|v2|4 张，1 包|[5,15]|2.50 + 7.20 + 10×0.50 = 14.70 元|均值随机标准误约 1.414 AU|
|v3|5 张，2 包|[5,17]|2.50 + 14.40 + 12×0.50 = 22.90 元|约 1.155 AU，按精度优先选用|

v3 比 v2 多 8.20 元和 2 分钟，预算余 0.10 元。若预算降至 22.89 元或可用机时仅 11 分钟，改选 v2，保留独立验证。若预算降至 14.69 元，全域无解，仍交付计算记录并说明 0.01 元缺口。示例仅适用上述契约，实际必须按原版本、公式与字段重算。
