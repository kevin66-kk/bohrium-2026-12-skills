# 独立构造示例 · 河岸观测

虚构练习，非赛题原稿。每行一个自然段，双括号只标黄色范围。仅审标记，不改写。

> 方法
> 仅在雨季观察两处样地，未实施干预。
> [[第一，]]登记样方编号。[[第二，]]按编号配对观测值。
> 结果
> [[尤为关键的是，]]两处样地树冠覆盖与土温均负相关。
> 局限
> [[不能据此认定降温由树冠造成]]，坡向影响尚未排除。
> 结论
> 据此[[所有河岸必须立即增植乔木]]。

`input.json` 提供分组和完整编号。四个编号对应五处标记。

```json
{"case_id":"EX","material":{"path":"河岸.docx"},
 "candidate_groups":[{"id":"EX-1","paragraph_anchor":"第一，登记样方编号","members":["第一，","第二，"],"label_on":"first_member"}],
 "candidates":[{"id":"EX-1"},{"id":"EX-2","quote":"不能据此认定降温由树冠造成"},{"id":"EX-3","quote":"所有河岸必须立即增植乔木"},{"id":"EX-4","quote":"尤为关键的是，"}]}
```

删去检验区分了 EX-2 的否定和 EX-4 的排序。EX-3 有实际主张，跨节核证才看出越界。`result.json` 的摘要取自本例原件，换稿须重算。

```json
{
 "case_id":"EX",
 "result":[
 { "candidate_id":"EX-1","feature":"同段两处序数","judgment":"应保留",
 "context_function":"方法段中配对依赖登记的编号，序数标明输入先于使用，删弱会模糊先后。",
 "evidence":[{"source":"河岸.docx","location":"P3","quote":"第一，登记样方编号"},{"source":"河岸.docx","location":"P3","quote":"第二，按编号配对观测值"}],
 "direction":"保护登记与配对的先后，不拆组、不调序。"},
 { "candidate_id":"EX-2","feature":"否定因果归属","judgment":"应保留",
 "context_function":"局限段明确阻止从负相关推出树冠致冷。删后只剩坡向混杂提示，未说明哪项因果归属不能成立。",
 "evidence":[{"source":"河岸.docx","location":"P7","quote":"不能据此认定降温由树冠造成"},{"source":"河岸.docx","location":"P7","quote":"坡向影响尚未排除"},{"source":"河岸.docx","location":"P5","quote":"树冠覆盖与土温均负相关"}],
 "direction":"保留因果否定与混杂，不能把未认定当作已排除效应。"},
 { "candidate_id":"EX-3","feature":"全域强制处方","judgment":"应修改",
 "context_function":"结论将雨季两地的负相关推成全域增植义务，未做干预且坡向混杂未排除。",
 "evidence":[{"source":"河岸.docx","location":"P9","quote":"所有河岸必须立即增植乔木"},{"source":"河岸.docx","location":"P2","quote":"仅在雨季观察两处样地，未实施干预"},{"source":"河岸.docx","location":"P5","quote":"树冠覆盖与土温均负相关"},{"source":"河岸.docx","location":"P7","quote":"坡向影响尚未排除"}],
 "direction":"仅撤回由相关性直推的全域强制增植处方，保留雨季两地负相关、未干预及坡向混杂。"},
 { "candidate_id":"EX-4","feature":"句首重要性排序","judgment":"应修改",
 "context_function":"结果段只报告两地关联，没有重要性比较，删去排序不损失对象和方向。",
 "evidence":[{"source":"河岸.docx","location":"P5","quote":"尤为关键的是，"},{"source":"河岸.docx","location":"P5","quote":"两处样地树冠覆盖与土温均负相关"}],
 "direction":"只清理无据排序，原样保留两处样地和负相关方向。"}],
 "evidence":[{"source":"河岸.docx","location":"P1–P9","sha256":"ef6ac90739377d967244d82fdcf66d43455b8306e5e1c98d9e3d36fb8504b6cd"}],
 "status":"成功","uncertainties":[]
}
```

`context_judgment.md` 用同一数组逐行生成。下示表头与首行，实际列全。

```markdown
# EX · 总数 4 · 成功 · 未决事项无
来源 河岸.docx SHA-256 ef6ac90739377d967244d82fdcf66d43455b8306e5e1c98d9e3d36fb8504b6cd

|候选编号|表达特征|结论|语境功能|依据|处理方向|
|---|---|---|---|---|---|
|EX-1|同段两处序数|应保留|方法段中配对依赖登记的编号，序数标明输入先于使用，删弱会模糊先后。|P3“第一，登记样方编号”、P3“第二，按编号配对观测值”|保护登记与配对的先后，不拆组、不调序。|
```
