# 历史版图例替换示例

下例沿用公开 case.json 的字段与目录。图像、坐标、版本依赖和数值均来自离线合成演示。实际调用时重读本例之外的任务输入，替换所有示例值。

在 720 × 420 的合成图中，任务指定 v1 的 reference.png，v2 的 current.png 是另一份草稿。v1 已确认主图折线为青色。右上图例要求把两行色块改成与各自曲线同色的带圆点线段，改标 Trace A 和 Trace B。主图、轴线、其他标注及图例框都需保持。

```sh
python -B /skills/weekly-skill/scripts/inspect_version_case.py --input /input --out /app/work
```

核对 `versions.base_version → v1 → reference.png` 与任务原文及 SHA-256 一致。在蓝图记录上述排除与继承决定，确认矩形内除符号和字行外的内容与底图一致。下例的能力声明允许 Pillow，使用同尺寸候选 /app/work/candidate.png，候选在框外有模拟像素漂移。若使用编图工具，亦先检查位置与边框。

```sh
python -B /skills/weekly-skill/scripts/local_edit_helper.py blend-roi --base /input/reference.png --edited /app/work/candidate.png --roi 496,40,688,112 --feather 0 --out /app/output/figure.png --work /app/work
python -B /skills/weekly-skill/scripts/local_edit_helper.py make-comparison --base /input/reference.png --edited /app/output/figure.png --out /app/output/before_after.png --work /app/work
```

从 pixel_audit.json 读实际计数，查看上轮青色折线仍在以及图例对应无误。直写 /app/output/changes.md。以下数字仅说明记录方式，文件摘要与像素数会随输入、字体和软件环境变化。

> 任务指定历史确认底图 v1 reference.png，SHA-256 为 23db5b81433c380d52d2b58aea23c011f449b72a37b9686b1daf93c883e2097e。排除草稿 v2 current.png，继承青色主线。使用 Pillow 候选替换右上图例两行色块为同色线段和圆点，改标 Trace A、Trace B。图例半开框 (496,40,688,112) 内变化 1,287 / 13,824 像素，约 9.31%。保护主图、轴线及框外全部区域，288,576 像素无一改变，保真率 100%，RGBA8 每通道 MAD 为 0。该例为合成示意，无实际实验数据。

本例的合同给出三个固定路径，直接写入 /app/output/result.json。只对具有相同合同的案例沿用这种结构。

```json
{
  "case_id": "G03-R02",
  "figure": "figure.png",
  "comparison": "before_after.png",
  "changes": "changes.md"
}
```

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

若下一轮要求承接本轮确认结果，以该结果的实际文件与新 SHA-256 开始盘点并把两条新图例加入保护清单。
