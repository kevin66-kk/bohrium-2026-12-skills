# 最小调用示例（可运行合成微案例与示意输出）

> 以下测量曲线、输入契约与输出均为脱敏合成材料，仅用于说明三步调用方式和输出结构，不冒充正式测试案例结果。

## 一键复跑三步流程（只读盘点 → 诊断 → 直写契约与只读体检）

```python
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path("/skills/weekly-skill/scripts")

with tempfile.TemporaryDirectory(prefix="e4-example-") as td:
    root = Path(td)
    inp, work, out = root / "input", root / "work", root / "output"
    inp.mkdir(); work.mkdir(); out.mkdir()

    (inp / "case.json").write_text(json.dumps({
        "case_id": "SYN-E4-PULSE",
        "output_contract": {
            "required": ["case_id", "status", "conclusion", "evidence", "uncertainties"],
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string"},
                "conclusion": {"type": "string"},
                "evidence": {"type": "array"},
                "uncertainties": {"type": "array"},
            },
        },
    }, ensure_ascii=False), encoding="utf-8")

    # 合成 5 条单峰脉冲曲线，其中 pulse5.csv 峰值异常偏高至 10.12
    for idx, peak in enumerate([2.01, 1.98, 2.03, 2.00, 10.12], 1):
        rows = ["time,signal", "s,mV"]
        for t in range(11):
            val = peak * (1.0 - abs(t - 5) / 5.0)
            rows.append(f"{t},{val:.2f}")
        (inp / f"pulse{idx}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")

    # 1. 只读盘点与自动诊断（仅写入 work/）
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "scan_experiment.py"),
                    "--input", str(inp), "--out", str(work)], check=True)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "diagnose_results.py"),
                    "--input", str(inp), "--out", str(work)], check=True)

    # 2. 按真实契约直接写出 /app/output/result.json（合成示意输出）
    result = {
        "case_id": "SYN-E4-PULSE",
        "status": "partial",
        "conclusion": "合成示意输出：pulse5.csv 第 8 行峰值达 10.12 mV，相对其余 4 条基线曲线（均值约 2.01 mV）异常偏高约 5 倍，须核查增益档位与样本浓度。",
        "evidence": [{"file": "pulse5.csv", "row": 8, "metric": "peak", "value": 10.12}],
        "uncertainties": ["未提供批次独立重复与仪器增益日志，仅能定位异常，不可断言因果机理；复测方案待专家与安全确认。"],
        "change_log": ["完成合成示例盘点、诊断与契约直写"],
    }
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 3. 纯只读非破坏性体检（不修改 result.json）
    chk = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "verify_delivery.py"),
                          "--out", str(out), "--case", str(inp / "case.json"), "--work", str(work)],
                         check=True, capture_output=True, text=True, encoding="utf-8")
    print("pulse5.csv peak=10.12", chk.stdout.strip())
```
