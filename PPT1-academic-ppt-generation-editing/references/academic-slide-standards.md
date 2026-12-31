# 学术汇报的决策与检查

## 读题与分配时间

先写清听众要做的判断、允许的语言和术语、总分钟、页数上下界（封面、备份和致谢是否计入）、强制页序、不可改页、引图权限和交付命名。逐项对读 case.json、task.md 和材料。题意散落在自然语言时，自动识别只作提示。不同文件要求冲突时列出冲突位置、采用的解释和影响，遵守案例给出的优先级。逐页读完整正文及补充材料，在工作区列出材料、页码范围、关键图表和排除理由。

把时间优先给决定结论的比较。按每页 seconds 相加核查时长并预留转场。超页时先合并重复背景和方法，保留对照、主要结果和反例。换受众时，评审先听决策意义和风险，同行先听基线、估计量和误差，跨学科听众先听术语的直观含义和分母。实验研究交代样本、对照、效应与不确定性，综述交代证据覆盖与分歧，理论工作区分假设、命题、证明思路与失效条件。

每页标题给出可守住的判断或问题，正文通常 2–4 点，图注标明图号、来源、测量单位、组别和必要条件。备注展开一个台上不宜堆字的解释，指出应该看图的哪里，再用一句过渡引到下一页，预留一个可能的质疑和能回答它的材料位置。没有证据的追问直接说明缺口。叙述时区分原文观察、作者解释、自己的推论与建议。

## 规格与坐标

- 在 deck_inputs.json 里查 decks[].masters[].layouts[]、placeholders、theme、slides[].shapes 和 sources[].pages[]。脚本不会覆盖已有计划。不同案例使用独立工作目录。输入路径相对 input_dir，大小写和子目录必须一致。
- `mode` 为 create 或 edit，`template` 指真实模板，`start` 指真实原稿。填 audience、minutes、min_slides、max_slides、version、uncertainties 数组。核对自动解析的 contract 键，按原契约填值和类型。脚本生成的 case_id、pptx、pdf、previews、slide_count、version、change_log、evidence、status、uncertainties 等据实回填。若契约要求额外文件，先实际创建并验证，再填路径。
- slides 按成稿顺序排列。原稿页码 source_slide、证据 page 从 1 起。master_index、layout_index 从 0 起，后者相对于所选母版。idx 是占位符标识，shape_id 是本页形状标识，二者不能互换。坐标 box_emu 为左、上、宽、高，914400 EMU 等于 1 英寸。spec 的 title_box、body_box、box、caption_box 用英寸 [x,y,w,h]，字号用 pt。
- 每个非删除页有 narrative_role、reason、evidence_anchors。新页写 title、bullets 字符串数组、speaker_notes，按需写 figures、tables。可指定 title_idx、body_idx、title_pt、body_pt。优先继承样式，先删冗词，再调字号。主标题建议 26–36 pt，正文 18–24 pt，表和图注至少 12 pt。使用原有文字层级和色彩，保护标志、页脚、页码及装饰区。
- 根据槽位的实际位置选择布局。只有图时让图占正文区，有文字时优先用第二个内容槽，否则默认左文右图，可用 split 调整左列比例。多个自动图表上下排。图表 box 包含图注，默认留 0.48 英寸，可设 caption_height 或独立 caption_box。手定图框时同时检查 body_box。无合适槽位才在同版式安全区加可编辑文本框。

## 局部修改与版本

| op | 约束 |
|---|---|
| insert | 明确 layout_index，无 source_slide。create 仅用此操作，模板示范页不计入成稿。 |
| keep | 原页及备注保持不动，仍需在规格中加证据和叙事角色。 |
| reorder | 移动不改内容，在新位置列原页号。移动兼改写用 update 并说明两种变化。 |
| update | 仅写要改的字段。按标题或正文占位符改，或用 replacements 指定形状，备注可单改。 |
| delete | 保留一条含原页号和理由的记录，构建时跳过。 |

edit 要逐一交代所有原页，不能省略。生成骨架默认 keep，修改字段时同步改 op。删掉未针对的 title、bullets、speaker_notes 等键，避免把文本写到错误的槽位。`replacements:[{"shape_id":7,"find":"旧词","text":"新词"}]` 要求单个文字运行内唯一命中，可保留周边格式。省略 find 会改写整个文本框，混排、上下标和超链接要逐一复核。模板和原稿母版不一致时保留原稿并报告差异，勿默默套用新主题。原稿缺备注且禁止改该页时保留原页，另附讲稿并披露冲突。

无硬错时审计自动在 spec 旁的 versions/成稿哈希/ 存档 deck.pptx、deck_spec.json、change_log.json。同案例同底稿沿用输出目录，换版时自动记录前版哈希，可在 history 数组补写修改理由。改稿前另存需保留的渲染件，增加 version，清空旧 review，仍从已核对的底稿重放全部操作。回退时用 change_log 的源稿哈希、原页号、原摘要和上版 spec 复跑。比较前后错误页数、原样保留页数、审查轮次和实际人工改动。

## 证据、图表和数值

- 每条锚点含 source、page、locator、quote。引用正文中的连续短句或原表行，注明章节、图、面板或行列。PDF 用文件物理页码，纯文本、CSV、JSON 为第 1 页，XLSX 按工作表排序。索引只验证短引在该页出现，页眉命中、错面板、相反结论仍可能漏检。起始稿仅可证明原稿写了什么，科学主张回到原论文或数据。
- 可为关键原值写 `facts:[{"value":"6","anchor":2,"source_phrase":"Candidate,6,8","slide_phrase":"Candidate 6 8"}]`。anchor 为本页第几条锚点，从 1 起。两段短语分别来自原文和实际可编辑页面，含组名和数值，可带单位。分别检查两端，即使数字集合相同也要核对分组。图内像素需目视核对。计算值另给原始量、公式、精度和适用范围，不能当逐字原值。不得混用相对变化与百分点、标准差与标准误、观察与因果。
- 原图优先用 figures 项 `{"source":"paper.pdf","page":4,"clip":[60,105,510,345],"caption":"…"}`。clip 为未旋转 PDF 页面左上原点的 [x0,y0,x1,y1] 点数，默认 240 dpi。按全文与图注确认边界，保留叠加文字、面板字母、图例、比例尺和误差线。仅当整幅图已完整嵌入时可用同页 xref 替代 clip。也可直接指定输入 PNG/JPEG。检查原图是否可读。无法取图时引用对应原文并列明缺失，避免从像素估造曲线。
- 原生可编辑表用 `tables:[{"source":"data.csv","columns":["Group","Correct"],"rows":[1,2],"caption":"…"}]`。UTF-8 CSV/TSV 首行作唯一列名，rows 从首行数据算 1，省略选择项即取全表。只在明确获准时设顶层 allow_redraw 为 true，再用 `figures:[{"source":"data.csv","kind":"bar","x":"Group","y":"Correct","caption":"…"}]`。line 要求数值 x、y 且按原行顺序连线。保留输入中的单位和精度。需要误差棒、对数轴或多系列时优先引用原图。重绘为高清位图，manifest 记录数据映射。
- update 可在图、表项中设 shape_id，替换原图片、同维度表或单系列分类图的数据。沿用已有图注可省略 caption，可用 replacements 改原图注。给原表或原生图加新图注时单设 caption_box。禁止用新图覆盖旧图。复杂组合图、嵌入对象、跨页链接、动画和自定义放映需另查关系和播放效果。

## 出稿检查

先看 deck_audit.json 的 errors 和 warnings。越界、明显重叠（相交超过较小框 20%）、裁剪校正后图片比例误差超过 8%、正文小于 12 pt、超过 6 点或 130 个词及汉字、备注近似复读、锚点未命中、漏字段会导致非零退出。默认继承字号和行数是估计值。组内旋转、刻意叠放、全幅背景和原稿自带问题须回看。不要为通过检查擅改保护页。

LibreOffice 有时静默替字。对照主题字体、manifest 的显式字体和 PDF 字体，逐页看 PNG，放大检查上下标、中文方框、轴刻度、图例、脚注、可见页数、裁切和页边距。缺少查看能力时记录未查项。逐项核对契约值类型和引用文件。review.science 和 review.visual 各写真实复核摘要，交代核对范围与未决项。两项已做且渲染齐、无硬错时才可 complete。返回码 0 只表明无硬错，缺导出仍为 partial。--merge 可保留已有同案例扩展字段，spec 的非空定制项优先，自动字段按实物重算。
