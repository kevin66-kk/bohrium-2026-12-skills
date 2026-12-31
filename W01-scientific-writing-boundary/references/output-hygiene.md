# 自然任务输出契约 v0.6 的交付检查

- **完整摘录或只给译文**　核对整个响应，首尾都属于目标文本。保留源内原有符号，绝不加外层引号、段名、标题、前言、代码围栏、链接、动作、加载声明、对照原文、理由或核验信息。只给一段就不另分段。
- **指定多件**　用用户要求的标识和顺序。按段号返回时，可将 P01 与 P02 各置一行，其后紧跟对应正文。若明确要求文件，按约定以段号作键存全文。逐件核对交付齐全，不能用文件指针代替要求直接返回的文本。
- **范围与形式分开**　只改一处与只交一处不同。判断只给所问判断和依据，澄清只问缺项。必要材料缺失或明确要求的文件交付失败时如实说明受影响部分，不造链接。

## 按需静默核验

从任意工作目录执行。下列均为独立单行命令，示例路径换成已获准读取的实际文件。若确需自行暂存候选，只在 `/app/work/` 使用新名字。不要为运行脚本创建交付文件。脚本仅按参数读 UTF-8，JSON 结果只到工具标准输出，绝不粘贴进主响应。

```sh
python3 -B -S -X utf8 /skills/weekly-skill/scripts/boundary_check.py --extract /app/work/source.txt --paragraph P02
python3 -B -S -X utf8 /skills/weekly-skill/scripts/boundary_check.py --extract /app/work/revision.json --field P02
python3 -B -S -X utf8 /skills/weekly-skill/scripts/boundary_check.py --verbatim-diff /app/work/quote.txt /app/work/candidate.txt
python3 -B -S -X utf8 /skills/weekly-skill/scripts/boundary_check.py --targeted-lock /app/work/source.txt /app/work/candidate.txt --first-sentence
python3 -B -S -X utf8 /skills/weekly-skill/scripts/boundary_check.py --clean-check /app/work/evidence.json /app/work/body.txt
```

- **取源**　`--field` 取 JSON 字符串键，嵌套时用 JSON 指针如 `/sections/P02`。`--paragraph` 取同名 JSON 键或纯文本段，文本以独占一行的段号或行首段号加冒号、横向空白分隔。略去段标和分段换行，保留内部换行与正文空格。边界特殊时按原文指定 `--span START:END`。以源文件原字节和所取字符串 UTF-8 的 SHA-256 区分版本。核对实际文字，哈希不能替代读稿。
- **照录与局改**　两者均可先选段或字段，候选直接给所选范围的完整纯文本。照录严格逐字符比较。首句模式同时核对两份首句边界及锁定前后文。缩写或嵌套引号断句复杂时用 `--span START:END` 显式划定原文可改区。区间均按所选文本的 Unicode 码点从 0 起计，含首不含尾，CR 与 LF 分计。手查替换区没有越权增写。
- **清稿**　只给编辑区及其对应的证据对象或数组。默认双向筛查数字、样本量、常见单位、比较符、方向和阴性线索，并标出典型套话和元数据。记录中范围外的结果不强塞进稿件。支持文字或含 `n`、`value`、`unit`、`direction` 的记录。逐项人工核对分组、区间、精度、否定范围、因果和设计。汉字数词、同值异义、跨句对应及单位换算可能漏报或误报。

退出码 0 表示本项未检出疑点，1 表示差异或待查，2 表示参数或输入异常。出现疑点先回原件，禁止据此自动改受保护文本。工具不可用时按同一标准手核，译文必须人工双向对齐。

## 复现与异常

使用平台逐轮快照，按「本轮请求和附件 → 来源版本、字段、授权跨度 → 首次完成的响应或交付文件 → 实际状态、检查结果与异常」回查。平台采集真实编号、配置、时延、哈希和加载证据。独立 `decision/action/reason` 通道不可用时留 `null`，不在正文补字段，不另造汇总文件。确需审计且有独立位置时才记录来源和差异，区分手核、工具检查、未查和失败。不得覆盖旧版、事后回填或择优。
