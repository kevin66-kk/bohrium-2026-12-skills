# 一份合成微论文如何变成四页组会报告

所有文字、表格、引文和结果均为合成示意，样例不依赖正式案例。下面各 Python 块按顺序连在一起，从 Skill 根目录用 `python -B -X utf8` 执行。需要 `environment/resources.yaml` 所列依赖。示例在当前目录的 `paper-demo` 下创建全新子目录，已有同名目录时请换名。正式运行改用真实输入和 `SKILL.md` 的四步命令。

## 合成输入与提取命令

```python
import collections.abc
import json, subprocess, sys
from pathlib import Path
from pptx import Presentation

base = Path("paper-demo").resolve()
src, work, out = [base / d for d in ("input", "work", "output")]
src.mkdir(parents=True)
case = dict(case_id="synthetic-pulse", audience="传感器组", slide_count=4,
            duration_minutes=4, template="lab.pptx",
            output_contract=["editable_pptx","slide_evidence_map","speaker_notes","takeaway"])
def save(path, d):
    path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
save(src / "case.json", case)
(src / "task.md").write_text("向传感器组汇报，四分钟四页。", encoding="utf-8")
paper = src / "study.md"
lines = ["触发延迟会影响事件定时。", "共用脉冲法使两路输入相同。",
         "Table 1. 本研究在室内测得的延迟", "门控 8.20 ms", "旁路 9.40 ms",
         "仅测试室内台架，现场可靠性未知。"]
paper.write_text("\n".join(lines), encoding="utf-8")
Presentation().save(src / "lab.pptx")
def run(name, *args):
    subprocess.run([sys.executable, "-B", "scripts/" + name + ".py", *args], check=True)
story = work / "storyboard.json"
run("extract_paper_and_template", "--input",src,"--out",work,"--init",story)
```

## 分镜节选与填写方式

从同一份表里选择支撑比较的两行，保留尾零。实验条件写进要点，提醒听众如何看表的提示留给讲者。下列第三条是含原生表格的完整页定义。

```python
book = json.loads(story.read_text(encoding="utf-8"))
book["changes"] = ["按贡献排序并重排表格，保留单位和精度"]
book["contract_values"] = {"takeaway":"该室内台架上门控延迟较短，现场表现未知。"}
def page(stage, claim, bullets, ids, notes, **kw):
    return dict(master=0, layout=3 if "visual" in kw else 1,
                narrative_stage=stage, slide_claim=claim, bullets=bullets, seconds=60,
                paper_anchors=[dict(source=str(paper),page=1,quote=lines[i]) for i in ids],
                speaker_notes=dict(zip(("transition","emphasis","backup"),notes)), **kw)
book["slides"] = [
    page("problem","触发链路会改变计时读数",["事件发生时刻","设备响应时刻"],[0],
         ["先看一个时间戳。","请听众想想延迟发生在哪里。","首句提示了定时风险。"]),
    page("method","两路共用输入以控制差异",["共用脉冲法","门控与旁路"],[1,3,4],
         ["接下来固定光源。","沿着两条路径说明对照怎么选。","方法句交代了输入条件。"],
         methods=["共用脉冲法"]),
    page("results","室内台架上门控延迟更短",["同一输入","按路径读表"],[1,2,3,4],
         ["有了相同起点，就能比较响应。","请从第一行读到第二行。","原表的两项数值均以毫秒记录。"],
         figure_or_table_ref="Table 1", figure_kind="table_summary", attribution="this_paper",
         quantities=["8.20 ms","9.40 ms"],
         visual={"source":str(paper),"page":1,"table":[["路径","延迟"],["门控","8.20 ms"],["旁路","9.40 ms"]]}),
    page("limitations","现场可靠性仍待验证",["证据止于室内","下一步先做现场验证"],[5],
         ["把观察放回实际使用场景。","区分测量发现和下一步建议。","末句没有报告室外试验。"])]
save(story,book)
```

## 预检、生成及合并命令

```python
args = ["--storyboard",story,"--context",work/"paper_and_template.json","--case",src/"case.json"]
run("audit_paper_deck","--plan",*args,"--out",work)
run("compile_paper_deck","--storyboard",story,"--out",out)
run("audit_paper_deck",*args,"--pptx",out/"deck.pptx","--out",out,"--merge")
```

## 合成示意输出

|页|主张依据|定位及核验|
|---|---|---|
|1|触发影响计时|study.md 第 1 页首句|
|2|控制输入|第 1 页方法句和两行路径名|
|3|门控延迟更短|第 1 页 Table 1，本文数据表，8.20 ms 与 9.40 ms|
|4|外推边界|第 1 页末句，现场验证为建议|

合成示意审计节选（无 LibreOffice 分支）为 `{"passed":true,"errors":[],"seconds":240,"render_status":"unavailable"}`。此时 `result.json` 的 `status` 为 `partial`，`uncertainties` 记录渲染缺口。能导出时对照 PNG 检查原生表格、数字精度和可读性。此示例不代表正式评测成绩。
