# 合成案例 · 比较两批独立试件

这里的数值是合成的。每张表都是同一批试件的完整导出。件号唯一，末尾相同记录为导出重复。读数单位 mm，空白为缺测，0 是真值。目标为甲减乙。示例在提交包的上级目录运行。

## sample.csv

```csv
件号,组别,读数
A1,甲,0
A2,甲,1
A3,甲,2
A4,甲,3
A5,甲,4
A6,甲,
B1,乙,2
B2,乙,3
B3,乙,4
B4,乙,5
B5,乙,6
B5,乙,6
```

## sample.sql

```sql
CREATE TABLE IF NOT EXISTS "试件表" ("件号" TEXT, "组别" TEXT, "读数" REAL);
INSERT INTO "试件表" VALUES
('A1','甲',0),('A2','甲',1),('A3','甲',2),('A4','甲',3),('A5','甲',4),('A6','甲',NULL),
('B1','乙',2),('B2','乙',3),('B3','乙',4),('B4','乙',5),('B5','乙',6),('B5','乙',6);
```

## 生成与运行

以下 Python 片段仅展开本示例。在新建内存库执行上面的合成 SQL，再保存至工作区。不要执行未知来源的 SQL 脚本。

```python
from pathlib import Path
import sqlite3
base = Path("work/minimal")
base.mkdir(parents=True, exist_ok=True)
text = Path("submission/examples/minimal_example/example.md").read_text(encoding="utf8")
for ext in ("csv", "sql"):
    block = text.split("```"+ext+"\n", 1)[1].split("\n```", 1)[0]
    (base/("sample."+ext)).write_text(block+"\n", encoding="utf8")
db = sqlite3.connect(":memory:")
db.executescript((base/"sample.sql").read_text(encoding="utf8"))
target = sqlite3.connect(base/"sample.sqlite")
db.backup(target)
target.close()
db.close()
```

```sh
python -B -X utf8 submission/scripts/inspect_sources.py --input work/minimal --out work/scan
python -B -X utf8 submission/scripts/run_stats.py --input work/minimal/sample.csv --out work/csv --group 组别 --y 读数 --unit mm --dedup exact --plot --merge
python -B -X utf8 submission/scripts/run_stats.py --input work/minimal/sample.sqlite --table 试件表 --out work/db --group 组别 --y 读数 --unit mm --dedup exact --plot --merge
python -B -X utf8 submission/scripts/audit_stats_output.py --out work/db
```

## 合成示意输出

两个来源各有 12 条记录，去除 1 条导出重复，排除 1 条缺测，纳入 10 件。甲乙各 5 件，平均值分别为 2 和 4 mm。有 SciPy 时主分析为 Student t，均值差 −2 mm，df = 8，双侧 p 约 0.0805，95% CI 约 [−4.306, 0.306] mm。样本没有给出足够证据拒绝等均值假设，区间仍包含较大的下降。详见每个目录的 `stats_report.md`、`stats_results.json` 与 `audit.json`。
