# 合成示例 · 批量波形与分组读数

以下全部是自造的无身份标识教学数据。可把代码块存到工作区的 demo.py，从技能根目录用 `python -B -X utf8 路径/demo.py` 执行。文件只写入 demo.py 同级的临时目录，打印结果后自动清理。正式案例应从原材料重新构造解释。

```python
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory

def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")

def run(name, *args):
    subprocess.run([sys.executable, "-B", "scripts/"+name+".py", *args], check=True)

with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
    root = Path(tmp)
    src, work, out = [root/d for d in ("input", "work", "output")]
    src.mkdir()
    case, interp = src/"case.json", out/"interpretation.json"
    save(case, {"case_id":"synthetic-pulse", "output_contract":["decision"]})
    (src/"method.md").write_text("响应单位未注明，量程阈值不明。", encoding="utf8")
    (src/"arms.csv").write_text(
        "group,time,signal\ncontrol,0,2\ncontrol,1,3\ncontrol,2,4\ncontrol,3,3\n"
        "test,0,3\ntest,1,4\ntest,2,5\ntest,3,4\n", encoding="utf8")
    for i, peak in enumerate([9,10,10,11,25], 1):
        lines = ["time,signal","0,0",f"1,{peak/2}",f"2,{peak}",f"3,{peak/2}","4,0"]
        (src/f"pulse{i}.csv").write_text("\n".join(lines), encoding="utf8")

    params = ["--input",src,"--out",work]
    run("scan_experiment", *params)
    run("diagnose_results", *params)
    diag = work/"diagnostics.json"
    audit = ["--diag",diag,"--interp",interp,"--out",out,"--case",case]
    run("audit_interpretation", *audit, "--init")
    ev = json.loads(diag.read_text(encoding="utf8"))["evidence"]
    def find(**criteria):
        return next(k for k, r in ev.items() if all(r.get(a)==b for a,b in criteria.items()))
    g = find(code="group_shift", group="test")
    t = find(kind="trace", file="pulse5.csv")
    a = find(code="robust", file="pulse5.csv", metric="peak")
    b = find(kind="trace", file="pulse2.csv")
    assert ev[g]["delta"] == 1 and ev[a]["value"] == 25 and ev[a]["row"] == 4
    p = json.loads(interp.read_text(encoding="utf8"))
    p.update(
        status="partial", contract={"decision":"保留峰值，先核增益与计量单位"},
        context=dict(hypothesis="组别是否关联 signal，独立波形文件的峰值是否一致",
                     control="组内按 time 匹配 control，波形只用同族分布作参照，未建立组与波形映射",
                     resources="仅有合成 CSV，设备和批次未知",
                     time_cost="优先一次离线复算，新增采集需另核工时与预算",
                     parameters="分组 time 0 至 3，波形 0 至 4，间隔 1，单位待确认",
                     risk="量程不明，暂停绝对量判断，采集前确认设备、安全和授权"),
        trends=[dict(refs=[g], finding="test 均值 4，对照 3，各时点均高 1",
                     basis="arms.csv 第 2 至 9 行，按相同的四个 time 等权比较"),
                dict(refs=[t], finding="第五条从 0 升到 25 后回到 0，未见连续平顶",
                     basis="第 2 至 6 行，峰位 time=2，按原序梯形积分为 50")],
        anomalies=[dict(refs=[a,t], file="pulse5.csv", row=4, metric="peak", value=25,
                        finding="第五条 signal 峰值偏高", threshold="稳健 |z|>3.5，实际约 10.12",
                        comparison="五条峰值中位数 10，MAD 1，观测偏差 +15，外栅栏上限 14")],
        causes=[dict(rank=1, refs=[t,b,a], hypothesis="优先查导出增益改变",
                     support="第五条非零点均为第二条的 2.5 倍，可直接核算",
                     against="无增益记录，真实幅度变化也可等比例放大",
                     causal_risk="形状相似不能证明仪器改档"),
                dict(rank=2, refs=[a,t], hypothesis="单点录入偏差的解释较弱",
                     support="峰高越过外栅栏", against="相邻两点也升高，与只错一个点不符",
                     causal_risk="离群只表示少见，不能据此认定录错")],
        checks=[dict(refs=[a,t,b], action="对齐 pulse2.csv 与 pulse5.csv 第 3 至 5 行 signal 并索取导出档位",
                     criterion="各比值均为 2.5 且档位换算吻合才支持增益假设，否则查输入幅度")],
        next_steps=[dict(refs=[a,b], change="负责人确认安全量程后，固定同一参考输入与采样窗，仅切换经批准的两个增益档",
                         criterion="若原始计数按档位比变化且换算后落入设备校准容差，支持增益解释，容差未知则暂缓判定")],
        uncertainties=["响应单位未注明，量程阈值不明。","缺独立重复，时点不能充当独立样本"],
        change_log=["按原序计算五条合成波形和两组时点，保留所有观测"])
    save(interp, p)
    run("audit_interpretation", *audit, "--merge")
    run("audit_interpretation", *audit)
    print((out/"interpretation_report.md").read_text(encoding="utf8"))
```

## 合成示意输出

1. **趋势**　两组各四个时点，均值差 +1。第五条波形在 time=2 达峰，面积 50。
2. **异常**　pulse5.csv 第 4 行峰值 25，较族中位数高 15，稳健 z 约 10.12。
3. **原因**　优先核对导出增益，非零点等比支持该方向，但真实输入差异尚未排除。相邻点同时放大削弱单点录错解释。
4. **复核**　重算第 3 至 5 行相对第二条的比值，核档位和原始计数，缺日志时不下因果结论。
5. **后续**　同参考输入比较获批的两个档位，按校准容差判断。单位与范围未决，状态 partial。
