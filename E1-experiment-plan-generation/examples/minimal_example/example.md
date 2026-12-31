# 微案例｜覆膜是否使纸片变厚

以下材料、型号、判据、库存和价格均为合成示例。把代码保存到提交目录外的 `../demo.py`，在 Skill 根目录运行 `python -B -X utf8 ../demo.py`。仅需标准库。每次在上级目录新建独立工作区，保留输入与交付物供复查。

```python
import json, subprocess, sys, tempfile
from pathlib import Path

root = Path(tempfile.mkdtemp(prefix="paper-", dir=Path.cwd().parent))
src, work, out = (root / k for k in ("input", "work", "output"))
src.mkdir()
draft = work / "plan_bundle.json"
def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
def run(name, *args):
    subprocess.run([sys.executable, "-B", "-X", "utf8", "scripts/"+name+".py", *args], check=True)

save(src/"case.json", dict(case_id="demo-paper", output_contract=[
    "plans", "comparison", "selected_plan", "risks", "confirmations", "blind_key"]))
(src/"task.md").write_text("比较同批覆膜与未覆膜纸片的厚度，给出三版并说明盲底保管办法。", encoding="utf-8")
notes = {
    "method": "合成方法卡：随机分配同批纸片，覆膜或保留原样。用1 N测力读中心厚度，读数范围0至2 mm。空载查零点，0.5 mm查响应，0.2和0.8 mm查单调性。每次重置夹具。",
    "limit": "合成契约：预算66 CNY，截止3.25 h。含全部对照共8至16个测位。每一测位计一份，校验测位不计为独立纸片。",
    "book": "虚拟测厚仪G，含夹具与量块，可用时窗[0.75,3.5] h，上限1.5 h，24 CNY/h。每测位0.125 h含按盲码分派预制片和复位。甲备样与乙制盲表各0.75 h，复核0.25 h，人工已含。",
    "stock": "每测位1套K（按组配纸片或校验签），另备2套，库存18套，2 CNY/套，可用。",
    "force": "合成设备页：G测力范围0.5至2 N，契约可选1或1.5 N。"}
evidence = {}
for key, text in notes.items():
    (src/(key+".txt")).write_text(text, encoding="utf-8")
    evidence[key] = dict(file=key+".txt", loc="file", quote=text)
run("inspect_plan_inputs", "--input", src, "--out", work, "--init", draft)
b = json.loads(draft.read_text(encoding="utf-8"))
b.update(evidence=evidence, deliverables={"blind_key":"乙保管盲底，质控通过且读数锁定后交复核人。"})
b["limits"].update(currency="CNY", budget=66, deadline_h=3.25, min_samples=8, max_samples=16, refs=["limit"])
b["equipment"]["E"].update(model="G", rate=24, cap_h=1.5, windows=[[0.75,3.5]],
    available=True, substitute="换机须复核测力与量块", refs=["book"])
b["materials"]["M"].update(spec="K", unit="套", price=2, stock=18, available=True,
    substitute="同批纸片不可跨批替换", refs=["stock"])
b["domains"]["P"].update(unit="N", values=[1,1.5], range=[0.5,2], basis="设备页与方法卡",
    on_exit="停读并核对档位", refs=["force","method"])
def var(role, name, definition, method, unit, span):
    return dict(role=role, name=name, definition=definition, method=method, unit=unit, range=span, refs=["method"])
b["design"] = dict(question="覆膜是否增厚？", hypothesis="覆膜组中心平均厚度高于原样组。",
    decision="空载绝对值和量块绝对误差均≤0.01 mm且梯度递增后才解盲。均值差>0.02 mm支持，否则证据不足。",
    variables=[var("independent","覆膜","有无膜","核对盲底","类别","有、无"),
               var("dependent","厚度","纸片中心单点","G读数","mm","0至2"),
               var("confounder","测力","接触力","逐次核对G档位","N","固定1")], refs=["method"])

def plan(i, paper, qc, change, tradeoff):
    def arm(kind, label, excludes, reps, levels=1):
        return dict(id=kind, kind=kind, condition=label, excludes=excludes, levels=levels, reps=reps, refs=["method"])
    arms = [arm("test","覆膜","同批以控制基材",paper), arm("negative","原样","基材本底",paper),
            arm("blank","空载","零漂",qc), arm("positive","0.5 mm量块","失响应",qc),
            arm("gradient","0.2与0.8 mm量块","饱和或倒序",qc,2)]
    n = sum(a["levels"]*a["reps"] for a in arms)
    def step(key, action, h, after):
        return dict(id=key, action=action, h=h, after=after, devices=[], materials=[], params=[], refs=["book","method"])
    prep = step("prep","甲备同批随机分配的覆膜与原样片及校验签",0.75,[])
    prep.update(materials=["M"], refs=["stock","book"])
    code = step("code","乙独立生成随机读序与盲码",0.75,[] if i==3 else ["prep"])
    read = step("read","按分组取样，先校验再盲读纸片，质控有两套时首尾各一套",n*0.125,["prep","code"])
    read.update(devices=["E"], params=["P"], per_sample_h=0.125)
    review = step("review","复核质控后比较均值",0.25,["read"])
    return dict(id=f"v{i}", change=change, tradeoff=tradeoff, arms=arms, samples=n,
        params={"P":dict(unit="N",value=1)}, steps=[prep,code,read,review],
        usage={"M":dict(per_sample=1,fixed=0,reserve=2,unit="套")}, fixed_costs=[], refs=["limit","book","stock"])
b["versions"] = [plan(1,4,2,"每组四片并做首尾校验","覆盖多，成本与机时超限"),
                 plan(2,2,1,"减至每组两片和单次校验","省机时但无法排查末端漂移"),
                 plan(3,2,2,"甲乙并行，恢复首尾校验","能查漂移，机时无余量")]
b["risks"] = [dict(mode=m, trigger=t, stop=s, alternative=a, refs=["method","book","stock"])
    for m,t,s,a in [("污染或漂移","空载超阈","停止比较","清洁后另约复核"),
                    ("无信号","量块不响应","封存读数","申请检修"),
                    ("重复性差","同组极差>0.05 mm","暂停解盲","核对测点后重新排期"),
                    ("样本不足","任一纸片组少于两片","停止入组","同批补样后重排"),
                    ("缺货","K不足14套","不启动终版","补齐后复算"),
                    ("排满","无连续1.5 h","取消终版","申请新窗后重算")]]
b.update(confirmations=dict(safety="待核对夹具防夹措施", ethics="待核对材料来源要求",
    equipment="待核实G与K", expert="待确认判据及独立片数"),
    uncertainties=["判据均属设计假设。每组两片只作探索，无法保证检出能力。"],
    selection="优先v3，在限额内保留末端漂移检查。", relaxations=["如需复测，先追加机时与经费。"])
save(draft,b)
run("validate_plan", "--inputs", work/"plan_inputs.json", "--bundle", draft,
    "--out", out, "--case", src/"case.json", "--merge")
print(out, json.loads((out/"result.json").read_text(encoding="utf-8"))["status"])
```

## 合成示意输出

|版本|纸片＋校验测位|机时 h|费用 CNY|预算余量 CNY|总工期 h|判定|
|---|---:|---:|---:|---:|---:|---|
|v1|8＋8|2|84|−18|3.75|预算、机时和工期超限|
|v2|4＋4|1|44|22|2.75|合规，缺末端复核|
|v3|4＋8|1.5|64|2|2.5|规划可行，待确认|

`result.json` 的 `status` 为 `feasible`。`plan_audit.json` 第三版应有 `samples=12`、`serial_h=3.25`、`saved_h=0.75`、`cost=64`。复算为 14 套 × 2 ＋ 1.5 h × 24。备样与制表均在 0.75 h 结束，读数占用 [0.75, 2.25] h，复核到 2.5 h。可在 `experiment_plan.md` 核对判据、停测条件与引文。这里没有真实报价、审批、预约或实测结论。
