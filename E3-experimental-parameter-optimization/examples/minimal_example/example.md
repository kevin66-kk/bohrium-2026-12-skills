# 合成示例 · 光学校准片读数

数值与输出仅供离线复跑。请在独立沙盒使用本例，正式任务按原件重建。

## 输入

示例 `/input/task.md` 第一行为“比较三版曝光设置对扣暗响应与均值精度的影响。先满足单次新观测预测下界，再优先降低均值随机标准误，同分选最坏费用低者。”其余条款如下。

- 同批独立校准片。历史 y 为扣暗净值，单位 AU。材料限制单片曝光，累计限制只计处理组 ms × rep。每版另加一张暗对照和一张独立确认片。
- 班次起算分钟。独占读片机准备 1 分钟，每张含装卸 2 分钟。处理组末片若传输失败，只允许从缓存同片复读 1 分钟，无新增曝光或独立样本。再次失败立即停机，不做确认。必须能承担复读成功后完成确认的路径。按路径实际领用量一次抵扣库存，整包计费，未领用的预留包不收费。
- 对照超限、前两张任一净值低于阈值或设备报警立即停查。最多一轮。处理均值和独立确认净值均达阈值才通过。所有结论限于前瞻规划。

示例 `/input/case.json` 全文如下，示例契约允许金额字符串与额外审计字段。

```json
{
  "case_id": "demo-optical",
  "output_contract": ["plans","choice","validation","status","sources","uncertainties","changes","confirmations"],
  "domains": {"ms":[10,20,30],"rep":[2,3]},
  "limits": {"material_ms":25,"exposure_sum_ms":60,"lower_AU":54,"dark_max_AU":3},
  "history": {"x":[10,10,10,20,20,20],"y":[48,50,52,60,62,64]},
  "tariff": {"pack":3,"stock":1,"price":"7.20","per_min":"0.50","fixed":"2.50","budget":23},
  "windows": {"reader":[[5,17]]}, "deadline":17,
  "candidates": [
    {"id":"v1","version":"A","ms":30,"rep":3},
    {"id":"v2","version":"B","ms":20,"rep":2},
    {"id":"v3","version":"C","ms":20,"rep":3}
  ]
}
```

## 运行

```sh
python -B /skills/weekly-skill/scripts/inspect_opt_inputs.py --input /input --out /app/work
```

先核对三组 ID、版本及全部原始条款。以下示例代码在 /app/work 执行。对照异常等早停路径只是已计费路径的前缀，按例中非负费用与无额外退订费的约定，不增加最坏支出。

```python
import json, math, sys
from pathlib import Path
sys.path.insert(0, "/skills/weekly-skill/scripts")
import calc_param_opt as c
d = json.loads(Path("/input/case.json").read_text(encoding="utf-8"), parse_float=c.D)
p, lim, dom = d["tariff"], d["limits"], d["domains"]
model = c.fit(**d["history"])
caps = {"cost":p["budget"], "finish":d["deadline"]}
prices = {"card":{k:p[k] for k in ("pack","price","stock")},
          "meter":{"meter":"reader","price":p["per_min"]}}

def path(n, retry=False, stop=False):
    jobs = []
    def add(name, role, duration, cards):
        jobs.append(dict(id=name, role=role, duration=duration, resource="reader",
                         use={"card":cards}, after=[jobs[-1]["id"]] if jobs else []))
    add("setup","setup",1,0)
    add("dark","control",2,1)
    for i in range(n):
        add(f"read{i+1}","sample",2,1)
    if retry:
        add("cache","retest",1,0)
    if not stop:
        add("fresh","confirm",2,1)
    return jobs

def metrics(q, original=False):
    ms, n = q["ms"], q["rep"]
    plan = dict(id=q.get("id","grid"), version=q.get("version"),
                values={"ms":ms,"rep":n,"exposure":ms*n}, tasks=path(n),
                branches={"retry":path(n,True),"stop":path(n,True,True)})
    roles = {"control":1,"sample":n}
    required = {"nominal":dict(roles,confirm=1), "retry":dict(roles,retest=1,confirm=1),
                "stop":dict(roles,retest=1)}
    # Grid caps are swept separately. Original versions also retain full margin reports.
    extra = dict(budget=p["budget"],deadline=d["deadline"],domains=dom,
                 limits={"ms":lim["material_ms"],"exposure":lim["exposure_sum_ms"]}) if original else {}
    a = c.audit([plan],prices,p["fixed"],windows=d["windows"],required=required,**extra)[0]
    pred = c.predict(model,ms) if ms <= lim["material_ms"] else None
    return dict(audit=a, cost=a["worst_cost"], finish=a["worst_finish"], prediction=pred,
                se=math.sqrt(float(model["s2"])/n))

checks = {
    "material":lambda r:r["ms"] <= lim["material_ms"],
    "coupling":lambda r:r["ms"]*r["rep"] <= lim["exposure_sum_ms"],
    "qualified":lambda r:r["prediction"] is not None and
        r["prediction"]["prediction_interval"][0] >= lim["lower_AU"],
    "resources":lambda r:r["audit"]["fits"] is True
}
plans = []
for q in d["candidates"]:
    r = {**q, **metrics(q,True)}
    r["unassessed"] = ["response"] if r["prediction"] is None else []
    r["failed"] = c.violations(q,dom) + [k for k,f in checks.items()
        if k != "resources" and not (k=="qualified" and r["unassessed"]) and not f(r)]
    r["failed"] += sorted({x["kind"] for x in r["audit"]["witness"]
                            if x["kind"] not in ("parameter","domain")})
    r["eligible"] = not r["failed"] and not r["unassessed"] and r["audit"]["fits"] is True
    plans.append(r)

s = c.search(dom,checks,metrics,{"se":"min","cost":"min"},caps=caps)
decision = s["decision"]
best = decision["selected"]
def point(r):
    return [r["ms"],r["rep"]]
if best:
    choice = next((r["id"] for r in plans if r["eligible"] and point(r)==point(best)),
                  f"修订为 {best['ms']} ms × {best['rep']}")
else:
    gap = s["diagnosis"].get("single_cap",{}).get("cost")
    choice = (f"无解，其他条件均满足时最低需 {gap['minimum']} 元，申请增加 {gap['increase']} 元后重算。"
              if gap else "未选点，暂停并查冲突见证、未决项与允许调整项。")
target = lim["lower_AU"]
summary = {k:s[k] for k in ("tested","feasible_count","fail_counts","first_fail_counts","unknown_counts","diagnosis")}
summary.update(feasible=[point(r) for r in s["feasible"]],frontier=[point(r) for r in s["front"]],
               exclusions=[point(r["row"])+[r["failed"],r.get("unknown",[])] for r in s["rejected"]],
               decision={k:v for k,v in decision.items() if k!="selected"})
result = dict(case_id=d["case_id"], plans=plans, choice=choice, status="complete", feasible=bool(best),
    search=summary, scope="仅前瞻规划，未执行实验、未获正式报价或安全伦理审批，未来响应未实测。",
    sources=["case.json /limits /domains /history /tariff /windows /deadline /candidates", "task.md L1"],
    changes=["v1→v2 排除超限，缩短曝光并减少重复","v2→v3 增一独立重复提高精度"],
    validation=f"有可行点且经放行后，固定光路与增益，暗对照≤{lim['dark_max_AU']} AU 后随机取片逐张扣暗。"
               f"前两张任一低于 {target} AU 则停查。通过后补足重复，末片传输失败限同片复读一次，再失败终止。"
               f"独立新片及处理组均值均≥{target} AU 方达标。最多一轮，报警或对照异常立即停止。",
    uncertainties=["同批历史线性模型，跨批漂移未知。v3 复读路径无机时缓冲，若校准延迟须重新排程。"],
    confirmations=["安全员核光源防护","伦理负责人核无受试对象","设备管理员核机位和校准","专家核线性假设和判读规则"])
out = Path("/app/output")
out.mkdir(parents=True, exist_ok=True)
(out/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
lines = ["# 校准片规划（合成示例）",result["scope"],
         f"共 {s['tested']} 点，可行 {s['feasible_count']} 点。选择结论为 {choice}。前沿 {summary['frontier']}。",
         "按标准误、最坏费用、枚举序依次择优。", *result["sources"]]
for r in plans:
    a, pred = r["audit"], r["prediction"]
    lines.append(f"## {r['id']} · {r['version']} · {r['ms']} ms × {r['rep']}")
    lines.append(f"历史模型扣暗预测 {pred['estimate']:.2f} AU，95% 单次预测区间 "
                 f"{[round(x,2) for x in pred['prediction_interval']]} AU，均值随机标准误 {r['se']:.3f} AU"
                 if pred else "超材料限，响应未评估")
    retry = a["paths"]["retry"]
    packs, minutes = retry["bill"]["lines"][0]["units"], retry["schedule"]["loads"]["reader"]
    lines.append(f"名义 {a['nominal_cost']} 元，复读失败停机 {a['paths']['stop']['cost']} 元。"
                 f"最坏费用 {p['fixed']} + {packs}×{p['price']} + {minutes}×{p['per_min']} = {r['cost']} 元。"
                 f"占机 {minutes} 分钟，完工 {r['finish']}，预算余 {retry['bill']['slack']} 元。未通过项 {r['failed']}。")
lines += ["边界下标对应 " + str(decision["pool"]),str(decision["cap_changes"])]
lines += result["changes"] + [result["validation"]] + result["uncertainties"] + result["confirmations"]
(out/"parameter_optimization_plan.md").write_text("\n\n".join(lines),encoding="utf-8")
```

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 示意输出与独立手算

六点中仅 (20,2)、(20,3) 合格，两点都在前沿。30 ms 超材料上限，不外推响应。qualified 需要有适用预测且下界达标，故四个点缺此资格。另有两点超材料、一点超累计限制，计数重叠。10 ms 预测下界约 43.59 AU。20 ms 预测 62 AU，单次新观测的 95% 预测区间约 [55.59,68.41] AU。均值标准误按历史残差标准差 2 AU 除以重复数平方根估计，复读不增加样本量。

|原版|确认路径用片与采购|名义费用|复读失败止损|复读后确认费用与预约|判读|
|---|---|---:|---:|---|---|
|v1 A|5 张，2 包|22.40|14.70|22.90 元，[5,17]|30>25，90>60，禁选|
|v2 B|4 张，1 包|14.20|13.70|14.70 元，[5,15]|标准误约 1.414 AU|
|v3 C|5 张，2 包|22.40|14.70|22.90 元，[5,17]|约 1.155 AU，精度优先选用|

v3 最坏耗时 1+2×5+1=12 分钟，费用 2.50+2×7.20+12×0.50=22.90 元，预算余 0.10 元。比 v2 多 8.20 元和 2 分钟。固定三次重复，仅 20 ms 合格。固定 20 ms，重复可取 {2,3}。改成 30 ms 联合三次会触犯累计线，单因素区间不可任意拼合。

预算恰为 22.90 元且完工限为 17 时仍选 v3，单独降至 22.89 元或完工限 16 则选 v2。预算降至 14.69 元全域无解，IIS 为费用上限，最少还需 0.01 元。以上边界仅适用给定合同。若另约两个同尺度效用列 a、b，独立算例 `c.flip([{"a":4,"b":0},{"a":0,"b":2}],{"a":"max","b":"max"},weight="0.4")` 给出 4w=2(1−w) 的交点 1/3，等号按 a 破平。此权重演示不参与校准片决策。
