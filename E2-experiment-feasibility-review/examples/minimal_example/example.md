# 最小调用示例 · 合成光学评审

以下是虚构输入与示意输出，仅演示如何按一个自定义契约交付。示例在新建的临时目录模拟 /input、/app/work、/app/output，不接触正式目录。用 Python 3.9+ 执行整个代码块，本地练习时把 skill 改为安装目录的绝对路径。正式任务须根据真实文件重新判断。

```python
import csv
import json
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

skill = Path("/skills/weekly-skill")
scripts = skill / "scripts"
sys.path.insert(0, str(scripts))
import calc_feasibility as c

root = Path(tempfile.mkdtemp(prefix="optics-example-"))
src, work, out = root / "input", root / "app/work", root / "app/output"
src.mkdir()
case = dict(case_id="optics-demo", output_contract={
    "required": ["评审", "推荐版本"],
    "properties": {"评审": {"type": "array"}, "推荐版本": {"enum": ["v1", "v2", "v3", "暂缓"]}}
})
(src / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
(src / "task.md").write_text("""选当前可启动的最低成本版本。总额≤100元，自零点起8小时内，最多8片。
同批干燥裸片与涂层片各已核收4片，随机配对各取3片独立样本，每片测一次，另留20%备用，合计向上取整。550 nm平均透光率差≥2个百分点才支持增透。
每片一张擦拭纸，含备用。5张/包，至少2包。v1、v3库存充足，v2须采购验收，各版价格见表。每版另计机费20.20元。
仪器Q和操作员可用，单批8片，校准、测量与记录共2小时。积分时间仅95、100、105 ms，容差±1 ms须在[90,110] ms内。Q误差0.5 ms合格。
备料与回执可并行，两者齐备后才可在表列窗口测量。封闭光路安全备案覆盖三版，纯材料免审回执仅覆盖v1、v3。v2补核预计6小时。
校验漂移超过0.2个百分点立即停机，由设备员复校合格后重约。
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
# 依据 task.md 第 1 至 6 行，数字与定性判断仅用于这个示例。
common = (src / "task.md").read_text(encoding="utf-8").splitlines()
rows = []
with (src / "plans.csv").open(encoding="utf-8", newline="") as f:
    for line, p in enumerate(csv.DictReader(f), 2):
        v = p["version"]
        n = c.samples(2, 3, 1, 1, "0.2", available=8, integer=True)
        fee = c.charge(n["need"], p["元每包"], 5, 2, fixed="20.20")
        time = c.schedule([
            dict(id="备料", duration=p["备料小时"]),
            dict(id="回执", duration=p["回执小时"]),
            dict(id="测量", duration=2, after=["备料", "回执"], lane="Q",
                 start=p["开窗"], end=p["关窗"])], deadline=8)
        fits = c.in_domain(p["积分ms"], 90, 110, tolerance=1, allowed=[95, 100, 105])
        checks = {"超支": fee["subtotal"] > 100, "用量超限": not n["enough"],
                  "失窗": time["timeline"][-1]["missed"], "逾期": time["late"],
                  "预约冲突": bool(time["overlaps"]), "积分越域": not fits}
        hard = [k for k, bad in checks.items() if bad]
        pending = v == "v2"  # task.md 第 3、5 行
        decision = "infeasible" if hard else ("conditionally_feasible" if pending else "feasible")
        action = ("采购员第5小时前验收两包并留单，合规员第6小时前归档覆盖v2的回执，"
                  "任一未成则停止v2，改审v3并复核窗口。" if pending else "、".join(hard) or "本情景各项通过")
        rows.append(dict(版本=v, 来源=f"plans.csv#L{line}", 结论=decision, 说明=action,
                         费用元=str(fee["subtotal"]), 算式=f'{fee["billed"]}×{p["元每包"]}+20.20',
                         完成小时=str(time["duration"]), 关键路径=time["critical_path"],
                         关窗小时=p["关窗"], 积分毫秒=p["积分ms"], 需片数=int(n["need"])))

eligible = [r for r in rows if r["结论"] == "feasible"]
choice = min(eligible, key=lambda r: Decimal(r["费用元"]))["版本"] if eligible else "暂缓"
boundary = "仅供前瞻情景评审，不代表真实实验室报价、正式安全伦理许可或未来实测响应。"
result = dict(case_id=case["case_id"], 评审=rows, 推荐版本=choice, status="complete",
              evidence=[dict(file=f"task.md#L{i}", quote=s) for i, s in enumerate(common, 1)],
              uncertainties=["v2补核6小时为预计，未见回执和采购验收单。"],
              changes=["按任务将2×3×1×1×1.2=7.2向上取整为8片，未改原方案。"], 边界=boundary)
out.mkdir()
(out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
table = ["|版本|判定|计费（元）|完工 / 关窗（小时）|积分（ms）|用量（片）|关键路径|",
         "|---|---|---|---|---|---|---|"]
for r in rows:
    table.append(f'|{r["版本"]}|{r["结论"]}|{r["算式"]}={r["费用元"]}|'
                 f'{r["完成小时"]} / {r["关窗小时"]}|{r["积分毫秒"]}|{r["需片数"]}|'
                 f'{" → ".join(r["关键路径"])}|')
report = [f"# 示意评审 · 推荐 {choice}", boundary, "\n".join(table), "## 逐版核对"]
report += [f'**{r["版本"]}** （{r["来源"]}） {r["说明"]}' for r in rows]
report += ["## 共同依据与判读", *[f"task.md#L{i} {s}" for i, s in enumerate(common, 1)],
           *result["changes"], *result["uncertainties"]]
(out / "feasibility_report.md").write_text("\n\n".join(report), encoding="utf-8")
run("verify_delivery.py", "--out", out, "--case", src / "case.json", "--work", work)
print(root)
```

## 示意输出

|版本|费用 / 100 元|完工 / 关窗（小时）|情景判断|
|---|---|---|---|
|v1|120.10|6 / 5|不可行。超支 20.10 元、超窗 1 小时且 115 ms 越域|
|v2|80.10|8 / 8|有条件可行。采购验收和回执取较晚的第 6 小时，再加 2 小时，无延误余量|
|v3|60.10|6 / 8|可行。第 4 小时开窗后测量，预算和窗口分别余 39.90 元、2 小时|

本例完成了评审，仍保留 v2 的未决事项。体检退出 0 只表明结构检查通过。
