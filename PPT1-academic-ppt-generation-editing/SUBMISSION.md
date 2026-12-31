# 学术 PPT 生成与编辑 · ppt-6ad93034

## 好任务

科研人员需要按单位或会议母版从论文/数据生成可编辑学术 PPT，或在已有起始演示稿上局部改受众、控页数、更新图表且不破坏母版、页脚与非目标页。本 Skill 解决“整段粘贴塞满页、抛弃模板新建空白、占位假图、改动波及全稿、缺少逐页证据和渲染复核”的典型失效。

## 好作品

入口为 [SKILL.md](SKILL.md)，所有脚本使用绝对路径 `/skills/weekly-skill/scripts/...`（依赖见 [environment/resources.yaml](environment/resources.yaml)），离线运行：

1. **只读体检模板/起始稿与科研材料**（`inspect_deck_and_sources.py`）：无截断抽取论文 PDF/文本/表格，深度解析真实 `.pptx` 母版、版式、占位符坐标、主题字体与起始稿逐页对象，仅写入 `/app/work/`。
2. **基于真实母版编译、局部编辑与真渲染**（`build_and_render_deck.py`）：支持按模板新建与基于起始稿的 `keep`/`update`/`insert`/`delete`/`reorder` 外科手术式修订，锁定纵横比嵌入真实 PDF 裁剪图或数据驱动图表，输出逐页 `change_log.json`，并调用 LibreOffice + PyMuPDF 渲染真实 `.pdf` 与逐页 PNG 预览（缺渲染器时诚实披露）。
3. **直写契约 + 纯只读非破坏性体检**（`verify_delivery.py` 与可选 `audit_deck.py`）：按 `/input/case.json` 真实 `output_contract` 直接交付 `/app/output/result.json` 与 `deck_report.md`，纯只读体检器核查 `.pptx` 可打开性、页数范围、几何越界/拉伸/字号/密度/非复读备注及契约完整性，绝不覆盖或降级交付物。完整示意见 [minimal_example/example.md](examples/minimal_example/example.md)。

## 好效果

离线回归覆盖从真实多版式模板新建、基于起始稿改受众保留非目标页、插删重排、原生图表更新与版本回退，以及 17 项负向反例拦截与只读非破坏性交付校验全部 PASS；在无 LibreOffice 本机环境下亦验证了诚实降级。正式案例效果与渲染质量仍待平台实测验证。
