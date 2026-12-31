# 合成微论文复跑

下例为自行编写的脱敏示意。所有设备、数值和判断均为合成，不能套用到正式案例。从 Skill 根目录执行，使用空的示例工作目录。将前两个代码块分别保存为 demo/input/paper.txt 和 demo/input/case.json，均为 UTF-8。

```text
Abstract
At week 6, mean drift in 80 sensors rose by 12% from day 1.
Introduction
We asked how mean drift changed between day 1 and week 6.
Methods
We measured the same 80 sensors on day 1 and at week 6.
Results
At week 6, mean drift in these 80 sensors fell by 12% from day 1.
Discussion
Our comparison concerns only these 80 sensors at the two visits.
```

```json
{"case_id":"synthetic-drift","review_facets":["方向与范围"],"output_contract":["case_id","status","findings","evidence","uncertainties","scope_note"]}
```

```sh
python -B scripts/parse_paper.py --input demo/input --out demo/work
python -B scripts/audit_logic_review.py --map demo/work/paper_map.json --review demo/output/logic_review.json --out demo/output --case demo/input/case.json --init
cat demo/work/sentences.txt
```

## 合成示意输出 · 主张与证据矩阵

|行|主张|第一端|对照与解释|处置|
|---|---|---|---|---|
|F1|摘要称第六周均值上升|p.1 Abstract ¶1 S001 “rose by 12%”|p.1 Results ¶4 S004 “fell by 12%”，同一基准和批次，方向相反|high，回查记录后统一方向|
|F2|分析限于同批设备的两个时点|p.1 Discussion ¶5 S005 “only these 80 sensors”|p.1 Introduction ¶2 S002、Methods ¶3 S003、Results ¶4 S004，问题、测量与报告范围一致|none，保留范围|

## 合成示意输出 · 审查单

将草稿 demo/output/logic_review.json 写成下列内容。短句号写法会在合并时展开，定位与引文无需手抄。

```json
{
  "case_id":"synthetic-drift",
  "status":"complete",
  "reviewed_ranges":[["S001","S005"]],
  "uncertainties":["内部方向冲突成立。缺原始记录，不能决定上升或下降哪一项正确。"],
  "changes":["对齐两时点、设备数与比较方向，分别记录冲突及范围一致项。"],
  "checks":{
    "事实核验":["F1"],
    "引用支持":{"status":"not_applicable","reason":"这篇微论文未引用外部文献。"},
    "方法设计":["F2"],
    "统计报告":["F1","F2"],
    "论证链":["F1","F2"],
    "学术规范":["F2"],
    "方向与范围":["F1","F2"]
  },
  "findings":[
    {
      "id":"F1","type":"cross_section_mismatch","role":"author_claim",
      "claim":"摘要称这80个传感器第六周的均值比第一天上升12%。",
      "attribution_checked":true,"attribution":"两节均直接报告作者实测方向，无转述或假设。",
      "evidence":["S001","S004","S003"],
      "reasoning":"同批、同基准、同一指标与时间窗，摘要上升而结果下降。方向决定主结论，须核对记录，文字本身无法裁定。两次测量的操作安排未受影响。",
      "affects_main_claim":true,"fixable_by_rewriting":false,"affects_reproducibility":false,
      "severity":"high",
      "revision":"核对第1天与第6周均值记录。若 S004 正确，将 S001 中 rose by 12% 改为 fell by 12%。若 S001 正确，反向更正 S004。"
    },
    {
      "id":"F2","type":"verified_consistent","role":"author_claim",
      "claim":"比较限于同批80个传感器的两个测量时点。",
      "attribution_checked":true,"attribution":"作者界定本研究的实测范围。",
      "evidence":["S005","S002","S003","S004"],
      "reasoning":"引言所问的时点在方法和结果均出现，设备数及基准一致，讨论未扩大适用对象。这里仅确认比较范围，不裁定方向。",
      "affects_main_claim":false,"fixable_by_rewriting":false,"affects_reproducibility":false,
      "severity":"none",
      "revision":"保留 S005 的同批80个传感器及两个时点限定。"
    }
  ],
  "contract":{"scope_note":"核对文内方向和范围，未复算原始记录。"}
}
```

```sh
python -B scripts/audit_logic_review.py --map demo/work/paper_map.json --review demo/output/logic_review.json --out demo/output --case demo/input/case.json --merge
python -B scripts/audit_logic_review.py --map demo/work/paper_map.json --review demo/output/logic_review.json --out demo/output --case demo/input/case.json
```

合成示意输出中，result.json 有两行、七处证据引用和 scope_note，报告按严重度列出全文定位与修订。audit.json 的 status 为 PASS，表示审查单通过校验。论文的方向冲突仍需作者处理。只修改报告再执行最后一条命令，应得到非零退出码。
