# 合成示例与可提取模板

所有数值均为虚构，仅用于本地验证。为遵守提交文本白名单与文件数上限，以下五个代码块按标记路径存放。运行命令会在新的工作目录展开，路径从 Skill 根目录算起。

```sh
python -B scripts/render_pub_figure.py --example /app/work/demo
cd /app/work/demo/examples/minimal_example
S=/skills/weekly-skill/scripts
python -B "$S/profile_for_viz.py" --input observations.csv --out profile.json
python -B "$S/render_pub_figure.py" --spec chart_spec.json --out figs
python -B "$S/audit_figure_pack.py" --dir figs --source observations.csv --rerender
python -B figs/reproduce_plot.py --out replay
python -B -c "import sqlite3,pathlib; db=sqlite3.connect('demo.sqlite'); db.executescript(pathlib.Path('create.sql').read_text(encoding='utf8')); db.close()"
python -B "$S/render_pub_figure.py" --input demo.sqlite --table readings --auto --out auto
python -B "$S/audit_figure_pack.py" --dir auto --source demo.sqlite
```

独立演示应在无正式 /input/case.json 的环境中运行。本地先把 S 设为 scripts 的绝对路径。建库使用新文件。若已存在同名表则拒绝执行。

~~~csv examples/minimal_example/observations.csv
批次,设定值 (V),读数 (mV)
A,1,8
A,2,11
A,3,14
B,1,10
B,2,13
B,3,16
B,4,
~~~

~~~sql examples/minimal_example/create.sql
BEGIN;
CREATE TABLE readings ("批次" TEXT, "设定值 (V)" REAL, "读数 (mV)" REAL);
INSERT INTO readings VALUES
('A',1,8),('A',2,11),('A',3,14),
('B',1,10),('B',2,13),('B',3,16),('B',4,NULL);
COMMIT;
~~~

~~~json examples/minimal_example/chart_spec.json
{
  "source": "observations.csv", "width_mm": 175, "dpi": 300,
  "caption_title": "Figure 1. Synthetic instrument readings",
  "context": "Synthetic demonstration only. Each row represents a separate simulated reading.",
  "panels": [
    {"kind":"group","x":"批次","y":"读数 (mV)","title":"分批比较","error":"sd"},
    {"kind":"scatter","x":"设定值 (V)","y":"读数 (mV)","group":"批次","title":"原始读数","fit":"none"}
  ]
}
~~~

~~~json templates/chart_spec_template.json
{
  "source": "../examples/minimal_example/observations.csv",
  "width_mm": 85, "dpi": 600, "seed": 2718, "duplicates": "keep",
  "context": "Synthetic example. Replace the source, units, context and field names together.",
  "panels": [{"kind":"group","x":"批次","y":"读数 (mV)","error":"sd","title":"分组读数"}]
}
~~~

~~~md templates/caption_template.md
# 图 [编号]　[研究对象、条件与观察量]

[面板顺序、坐标及单位]。[颜色、符号、线型、色标及范围]。
[样本单位与来源]，总 n=[ ]，分组数=[ ]，各组 n=[ ]。
[估计量、误差定义、统计方法、假设与多重比较说明]。
[关键数值与区间]。[排除与缺失规则、局限、数据定位及复算路径]。
~~~

## 合成示意输出

CSV 示例有 7 行，读数缺失 1 行，两面板均取 n=6。A、B 各 3 行，均值分别为 11 与 13 mV，样本 SD 均为 3 mV。面板 (a) 的误差棒端点为 [8,14] 和 [10,16]，(b) 显示原始配对点，无拟合线。预期 figs/ 下出现三种成图、图注、规格、汇总、体检、复跑代码、快照及结果，审计另写 audit.json。上述仅为示意，未使用正式案例。
