# 论文转学术 PPT · ppt-c7b80f0d

## 好任务

将连续叙述的科研论文转为可讲解、可编辑、可追溯证据的学术 PPT，难点在于提炼真正贡献主线而非切段粘贴，同时确保每页数字、单位、图号、实验图 vs 示意图性质、本文 vs 他人结果归属忠于原文，演讲备注不复读页面要点，并严格保留目标模板母版与渲染可读性。

## 好作品

入口为 [SKILL.md](SKILL.md)，所有命令使用绝对路径 `/skills/weekly-skill/scripts/...`（依赖见 [environment/resources.yaml](environment/resources.yaml)），全程离线：

1. **只读全文与模板体检**（`extract_paper_and_template.py`）：无截断解析 PDF 章节树、全部 `Fig./Table/Eq.` 图注与嵌入图、检测加密/扫描页，同时解析真实 `.pptx` 模板母版、版式与占位符坐标，仅写 `/app/work/`。
2. **主线分镜与真实母版编译渲染**（`compile_paper_deck.py`）：严格套用给定模板母版与版式生成可编辑 `.pptx`，按页/图号真实提取或裁剪原图且锁纵横比，生成原生表格与三段式解耦讲稿备注，调用 LibreOffice + PyMuPDF 渲染真实 PDF 与逐页 PNG（无渲染器时诚实披露）。
3. **直写契约 + 纯只读非破坏性体检**（`verify_delivery.py` 与可选 `audit_paper_deck.py`）：按 `/input/case.json` 真实 `output_contract` 直接交付 `/app/output/result.json` 与 `evidence_trace_report.md`，纯只读体检器核查 `.pptx`、页数、图号真实性、几何/拉伸/高密度/备注复读与契约完整性，绝不改写或降级交付物。完整示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线回归在多页合成科研论文 PDF（含实验曲线图、原理示意图、定量表、加密与扫描页）和真实多版式 `.pptx` 模板上端到端通过，覆盖 19 项异常拦截与只读非破坏性交付校验；无 LibreOffice 环境下诚实降级不伪造预览。正式案例表现与视觉渲染仍待平台实测验证。
