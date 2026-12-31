# 合成示例 · 透光率测量的三个版本

本例完全虚构，所有价格、时段与审批条款仅适用于此情景。用包的可写副本练习。在副本根目录用 Python 3.9+ 运行下段代码，生成独立输入。原目录已有 `input` 时会停止，避免覆盖。

```python
from copy import deepcopy
from pathlib import Path
import json

root = Path("input")
root.mkdir()
root.joinpath("task.md").write_text("""审查 optics 各版本，预算100元，自零时起8小时内完成，最多8片。
同批干燥涂层与裸片各3片，独立随机配对，另加20%并向上取整封存备用。550 nm 下均值差至少2个百分点才支持增透。
测量规程 M 第2条要求积分时间在[90,110] ms，设定值限95、100、105，容差±1 ms。
仪器 A 带夹具可测8片，积分误差0.5 ms。操作员1人连用2小时，含校验及记录，固定费20.20元。
每片一张擦拭纸，每包5张，至少2包，各版可供2包。v1库存精装49.95元/包，v2新购29.95元/包，v3库存记账19.95元/包。
v1、v3备料1小时。v2采购及验收5小时。A在v1开放[4,5]小时，其他版本开放[4,8]小时。
本情景须归档伦理适用性回执。纯材料免审回执覆盖v1、v3，v2未附，补核预计6小时，可与采购并行。
三版均满足封闭光路操作许可。校验漂移超过0.2个百分点时暂停并转设备员，重新校验后再约。
""", encoding="utf-8")

def ref(n):
    return f"task.md#L{n}"

def check(n, detail, status="pass"):
    return dict(source=ref(n), status=status, detail=detail)

base = dict(id="optics", budget=100, deadline=8, available_samples=8,
    units=dict(cost="元", time="h", sample="片"), limits_source=ref(1),
    checks=dict(hypothesis=check(2, "同批涂层较裸片在550 nm下平均透光率提高至少2个百分点"),
                controls=check(2, "同批裸片对照，随机配对，各3片独立样本"),
                risk=check(8, "漂移超过0.2个百分点即停机，设备员复校后重新预约"),
                ethics=check(7, "纯材料免审回执覆盖本版", "not_applicable"),
                safety=check(8, "情景许可覆盖封闭光路操作")),
    samples=dict(groups=2, replicates=3, points=1, per_sample=1, reserve="0.2",
                 integer=True, detail="同批干燥片，封存备用2片", source=ref(2)),
    resources=[dict(name="A", kind="equipment", state="available", match=True, step_id="测量",
                    capacity=8, required=8, precision="0.5", max_error=1,
                    detail="含夹具，误差以ms计", source=ref(4)),
               dict(name="擦拭纸", kind="material", state="available", match=True,
                    step_id="备料", cost_id="纸", capacity=10, required=8,
                    detail="每片一张，按整包核价", source=ref(5))],
    steps=[dict(id="备料", after=[], duration=1, source=ref(6)),
           dict(id="回执", after=[], duration=0, source=ref(7)),
           dict(id="测量", after=["备料","回执"], duration=2, lane="A", start=4, end=8,
                detail="1人含校验及记录", source=ref(6))],
    costs=[dict(id="纸", quantity=8, pack_size=5, min_packs=2, source=ref(5)),
           dict(id="机时", quantity=0, unit_price=0, fixed="20.20", source=ref(4))],
    parameters=[dict(name="积分时间", unit="ms", min=90, max=110,
                     allowed=[95,100,105], tolerance=1, source=ref(3))])

plans = []
for i, price in enumerate(["49.95","29.95","19.95"]):
    p = deepcopy(base)
    p.update(version=f"v{i+1}", source=f"case.json#/plans/{i}")
    p["costs"][0]["unit_price"] = price
    p["parameters"][0]["value"] = 115 if i == 0 else 100
    if i == 0:
        p["steps"][2]["end"] = 5
    if i == 1:
        p["resources"][1].update(state="procurement_needed",
            action="采购负责人在第5小时内核收两包合规耗材，留存验收单并核价")
        p["steps"][0]["duration"] = 5
        p["steps"][1]["duration"] = 6
        p["checks"]["ethics"] = check(7, "未附v2适用性回执，6小时仅为预计", "missing")
        p["checks"]["ethics"]["action"] = "合规员在第6小时内归档覆盖v2的回执，否则暂停并重排"
    plans.append(p)
case = dict(case_id="demo-optics", output_contract=["plans","comparison","conditions"], plans=plans)
root.joinpath("case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
```

在同一目录依次运行，检查 `work/input_manifest.json`、`output/feasibility_matrix.json`、`output/feasibility_report.md` 与 `output/result.json`。

```bash
python -B -X utf8 scripts/evaluate_plans.py scan --input input --out work
python -B -X utf8 scripts/evaluate_plans.py eval --case input/case.json --out output
python -B -X utf8 scripts/audit_feasibility.py --case input/case.json --out output
```

## 合成示意输出

三版均需 `ceil(2 × 3 × 1 × 1 × 1.2) = 8` 片，达到上限。擦拭纸按 `max(ceil(8 / 5), 2) = 2` 包计。

|版本|费用（元）|完工（小时）|判定与依据|
|---|---|---|---|
|v1|2 × 49.95 + 20.20 = 120.10|4 + 2 = 6|infeasible。超预算20.10元，错过第5小时关窗，115 ms 超出区间及离散集合。|
|v2|2 × 29.95 + 20.20 = 80.10|max(5, 6, 4) + 2 = 8|conditionally_feasible。采购和回执补核并行，预计恰好赶上关窗，无延误余量。|
|v3|2 × 19.95 + 20.20 = 60.10|4 + 2 = 6|feasible。100 ± 1 ms 合规，库存与免审均有情景依据，余2小时。|

v2 放行前逐项核销，任一项超时即暂停并重排。

- [ ] 采购负责人在第5小时内核收两包合规耗材，留存验收单并核价。
- [ ] 合规员在第6小时内补齐覆盖 v2 的伦理适用性回执。未取得时保持 `unverified_missing_info`。
