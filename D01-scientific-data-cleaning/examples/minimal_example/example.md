# 合成汇总表转录示例

所有组别、数值及故障均为合成。先读 `workorder.md`、`dictionary.json` 和 `metric_rules.csv`，再对照 `rules.json`。从提交包根目录在 Bash 运行，输出到包外独立目录。

```bash
set -eu
src=examples/minimal_example
out=../work/s1-demo
mkdir -p "$out"
python -B -X utf8 scripts/profile_raw.py --input "$src/dirty.csv" --key id metric --output "$out/profile.json"
for step in clean_pipeline verify_consistency; do
  python -B -X utf8 "scripts/$step.py" --input "$src/dirty.csv" --input-root "$src" --rules "$src/rules.json" --out "$out"
done
```

## 示意输出（仅限本合成示例）

原始 11 行 = 净表 10 行 + 完全重复移出 1 行 + 隔离移出 0 行。序号从表头后第 1 条记录算起。

| 原记录 | 核对结果 |
| --- | --- |
| 1–3 | 第 2 条与首条相同。G-01 的浓度与 12.50 mg/L 等值，温度与 25.00 °C 等值，源写法见日志。 |
| 4–8 | `value` 有 4 个空值，分别代表未检测、低于检出限、非法源值和录入缺失。第 8 条为真零。 |
| 9 | 浓度 110 mg/L 超过上限，标记后保留。 |
| 10–11 | G-08 的浓度存在 15 与 16 两种转录，两行同时保留并复核。 |

在 `quality_report.json` 检查 `fields.value`，预期缺失 4、转换 2、异常 1。以本次运行的 `consistency_audit.json` 为审计依据。
