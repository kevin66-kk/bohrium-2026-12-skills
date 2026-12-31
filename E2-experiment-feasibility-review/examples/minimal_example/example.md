# 最小调用示例 · 合成光学评审

以下是虚构输入和示意输出。用 Python 3.9+ 执行整个代码块，本地练习可将 skill 改为安装目录绝对路径。示例仅在临时目录模拟 /input、/app/work、/app/output。评审真实案例时，重新读取个案条款和契约。

```python
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

skill = Path("/skills/weekly-skill")
scripts = skill / "scripts"
sys.path.insert(0, str(scripts))
import calc_feasibility as c

root = Path(tempfile.mkdtemp(prefix="optics-example-"))
src, work, out = root / "input", root / "app/work", root / "app/output"
src.mkdir()
case = dict(case_id="optics-demo", output_contract={
    "required": ["评审", "推荐版本", "边界分析", "修订建议"],
    "properties": {"评审": {"type":"array","items":{"required":["版本","结论","费用元","完成小时"]}},
                   "推荐版本":{"enum":["v1","v2","v3","暂缓"]}}
})
(src / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
(src / "task.md").write_text("""选当前可启动的最低成本版，同费按完工早、版本号小者优先。总额≤100元，零点起8小时内，最多8片。预算步长0.01元、时间步长0.25小时。
同批干燥裸片与涂层片各核收4片，随机配对各取3片独立样本，另留20%备用，合计向上取整，两组等分。550 nm平均透光率差≥2个百分点才支持增透。
每片一张擦拭纸，含备用。5张/包，至少2包。v1、v3库存充足，v2须采购验收，各版价格见表。每版另计机费20.20元，已含所有轮次，无其他费用。
Q与操作员可用，单批8片。积分时间仅95、100、105 ms，容差±1 ms须在[90,110] ms内。Q误差0.5 ms合格。
备料与回执并行，两者齐备后才可在表列独占窗测量。封闭光路安全备案覆盖三版，纯材料免审回执仅覆盖v1、v3。v2补核预计6小时。
* 表注：首测含校准记录1.25小时。漂移超过0.2个百分点停机，由设备员复校0.25小时，合格后原片复测确认0.5小时，均占用同窗；无新增耗材，再异常则终止。
另评估v1保留115 ms改用R及申请增预算的最小组合。R仅供此修订，窗[4,6]，允许115 ms，容差带须在[110,120] ms内，其余资质、许可、费用和工时与Q相同。原案预算不变。
""", encoding="utf-8")
(src / "plans.csv").write_text("""version,元每包,备料小时,回执小时,开窗,关窗,积分ms
v1,49.95,1,0,4,5,115
v2,29.95,5,6,4,8,100
v3,19.95,1,0,4,8,100
""", encoding="utf-8")

def run(tool, *args):
    subprocess.run([sys.executable, "-B", str(scripts / tool), *args], check=True)

run("scan_feasibility_inputs.py", "--input", src, "--out", work)
case = json.loads((src / "case.json").read_text(encoding="utf-8"))
common = (src / "task.md").read_text(encoding="utf-8").splitlines()
lines = (src / "plans.csv").read_text(encoding="utf-8").splitlines()
plans = list(csv.DictReader(lines))

def assess(p, device="Q"):
    v, alt = p["version"], device == "R"
    if alt:
        assert v == "v1"  # task.md L7
    n = c.samples(2, 3, 1, 1, "0.2", integer=True)["need"]
    assert n % 2 == 0
    fee = dict(quantity=n, unit_price=p["元每包"], pack_size=5, min_packs=2, fixed="20.20")
    domain = dict(value=p["积分ms"], tolerance=1, low=110 if alt else 90,
                  high=120 if alt else 110, allowed=[115] if alt else [95,100,105])
    gate = dict(science="pass", safety="pass", 设备="available", 免审回执="pending" if v=="v2" else "pass",
                擦拭纸="procurement_needed" if v=="v2" else "available")
    window = dict(start=p["开窗"], end=6 if alt else p["关窗"], lane=device)
    branches = {}
    for label, retry in [("常规",False),("复测确认",True)]:
        steps = [dict(id="备料", duration=p["备料小时"]), dict(id="回执", duration=p["回执小时"]),
                 dict(id="首测", duration="1.25", after=["备料","回执"], buffer="0.25" if retry else 0, **window)]
        if retry:
            steps.append(dict(id="确认", duration="0.5", after=["首测"], **window))
        branches[label] = dict(costs=[fee], steps=steps, device=device, gates=gate,
                               stocks={"裸片":[n/2,4,3],"涂层片":[n/2,4,3],"总片数":[n,8]},
                               domains={"积分":domain})
    return c.review(v, branches, 100, 8)

original = [assess(p) for p in plans]
revised = assess(plans[0], "R")
repair = c.minimum_remediation(original[0], {"换R":revised}, allow_budget=True)
priority = [r["version"] for r in sorted(original, key=lambda r:(r["total_cost"],r["duration"],r["version"]))]
flip = c.flip_boundaries(original, priority, "0.01","0.25")
choice = flip["budget"]["winner"] or "暂缓"
conditions = [
    ["采购员","第5小时","两包合规擦拭纸验收单","逾期暂停v2","改审v3库存与窗口"],
    ["合规员","第6小时","覆盖v2的免审回执","逾期禁止上机","转核v3许可与时窗"]]
rows = []
for i, (p, r) in enumerate(zip(plans, original), 2):
    v = r["version"]
    worst = r["branches"]["复测确认"]
    rows.append(dict(版本=v, 来源=dict(file=f"plans.csv#L{i}", quote=lines[i-1]), 结论=r["decision"],
        费用元=str(r["total_cost"]), 预算余量=r["budget_slack"], 完成小时=format(r["duration"].normalize(),"f"),
        工期余量=r["time_slack"], 关窗余量=worst["timeline"][-1]["slack"], 关键路径=worst["critical_path"],
        算式=f'{worst["cost_items"][0]["billed"]}×{p["元每包"]}+20.20',
        启动条件=conditions if v=="v2" else [], 违约见证=r["hard_violations"], 分支=r["branches"]))
boundary = "仅供前瞻情景评审，不代表真实实验、正式报价、安全伦理许可或未来实测响应。"
result = dict(case_id=case["case_id"], 评审=rows, 推荐版本=choice, status="complete",
              evidence=[dict(file=f"task.md#L{i}", quote=s) for i,s in enumerate(common,1)],
              uncertainties=["v2采购验收单与免审回执未见，6小时为预计。"],
              changes=["2×3×1×1×1.2=7.2向上取整为8片，分组各4片。换机另算，原案未改。"],
              边界分析=flip, 修订建议=dict(换机后=revised, 最小组合=repair), 声明=boundary)
out.mkdir()
(out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
table = ["|版本|裁决|计费（元）|预算余量|最晚完工 / 关窗余量（小时）|关键路径|",
         "|---|---|---|---|---|---|"]
for r in rows:
    table.append(f'|{r["版本"]}（{r["来源"]["file"]}）|{r["结论"]}|{r["算式"]}={r["费用元"]}|'
                 f'{r["预算余量"]}|{r["完成小时"]} / {r["关窗余量"]}|{" → ".join(r["关键路径"])}|')
report = [f"# 示意评审 · 推荐 {choice}", boundary, "\n".join(table),
          "v1 积分115 ms超枚举，容差上沿116 ms越界6 ms。换R后恰好关窗，仍须批准增额"
          + str(repair["minimal"][0]["budget_add"]) + "元。v3 原案通过。",
          "## v2 启动条件", *[" · ".join(s) for s in conditions],
          f'保持另一上限不变，预算降至{flip["budget"]["down"]}元或截止改为{flip["deadline"]["down"]}小时均暂缓。',
          "## 共同依据与判读", *[f"task.md#L{i} {s}" for i,s in enumerate(common,1)],
          *result["changes"], *result["uncertainties"]]
(out / "feasibility_report.md").write_text("\n\n".join(report), encoding="utf-8")
run("verify_delivery.py", "--out", out, "--case", src / "case.json", "--work", work)
print(root)
```

## 示意输出

|版本|总额 / 预算余量（元）|常规 / 最坏完工（小时）|情景判断|
|---|---|---|---|
|v1|120.10 / −20.10|5.25 / 6|不可行。复测分支超窗 1 小时，积分越域。换 R 后关窗余量 0，仍需增额 20.10 元|
|v2|80.10 / 19.90|7.25 / 8|有条件可行。两项凭证须按期齐备，复测时无延误余量|
|v3|60.10 / 39.90|5.25 / 6|可行。最坏分支余 2 小时，当前推荐|

单独收紧任一上限，60.10 元或第 6 小时等号处仍选 v3。再降一个格点至 60.09 元或 5.75 小时则暂缓。本例金额与时间可用十进制字符串，正式交付须遵循实际契约。
