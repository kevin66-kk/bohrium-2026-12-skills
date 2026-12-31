---
name: protect-figure-versions
description: 用于科研图的局部换色、材质或形状调整、图例与素材替换，尤其适合指定历史底图、跨轮继承、保护非目标区域并交付实图、对照与记录的 G03 任务。
---

# Step 1　编辑前锁定唯一底图

```sh
python -B /skills/weekly-skill/scripts/inspect_version_case.py --input /input --out /app/work
```

通读 /app/work/version_inventory.json 与 /app/work/edit_blueprint.txt。核对任务全文、版本依赖、清单哈希与原图差异。逐轮追溯指定父版及确认项，区分底图、参照和供体。历史版优先于文件名或时间推测，不混入旁支。核实 locked_base 的路径、版本与 SHA-256，先在蓝图写明选择和排除依据、目标、保护区、继承项。证据有误或不唯一时按原文复核，给上条命令追加 `--base 实际路径 --reason "依据"` 更新记录。下文 `<locked_base>` 换成带引号的实路径。

# Step 2　只改目标并直接交付

创建 /app/output。放大查看底图，用原图坐标划定最小编辑范围，扣除穿过目标的保护对象。按 capability_scope.json 及实际能力优先调用指定编图、生图或局部重绘工具，传入锁定原图、指定素材和可用掩膜。根据蓝图逐条写入提示词 **只改什么、哪些不动、逐项保留哪些已确认修改**。锁定画布、位置、光照与文字，候选存 /app/work/candidate.png。

有漂移时只回贴对齐的目标。工具不可用或需精确色值、图例、素材时按任务用 Pillow/NumPy 制作真实补丁。target.png 为原尺寸灰度掩膜，白改黑保。矩形可将掩膜参数换成 `--roi x0,y0,x1,y1`（右下不含）。交叠、羽化、跨轮接续详见[操作指南](/skills/weekly-skill/references/version-protection-guide.md)。

```sh
python -B /skills/weekly-skill/scripts/local_edit_helper.py blend-roi --base <locked_base> --edited /app/work/candidate.png --mask /app/work/target.png --out /app/output/figure.png --work /app/work
python -B /skills/weekly-skill/scripts/local_edit_helper.py make-comparison --base <locked_base> --edited /app/output/figure.png --out /app/output/before_after.png --work /app/work
```

已直出合格 figure.png 可仅运行第二条并加原定范围参数。核看全图、接缝、图例映射与前轮锚点，按 /app/work/pixel_audit.json 复查区外漂移，必要时重做并更新对照。

直写 /app/output/changes.md，列底图版本、文件、完整 SHA-256、排除理由、继承验证、目标与操作、保护范围、变化率、保真率、MAD 和限制。不得补造实验细节或虚报检查。

直接写 /app/output/result.json，顶层填 /input/case.json 原 case_id 和 output_contract 每个必填键，路径照抄 value，其他字段依实填。下例仅示范[公开合同](/skills/weekly-skill/examples/minimal_example/example.md)，按实际案例替换。不以工作记录或检查结果为交付前提。

```json
{"case_id":"G03-R02","figure":"figure.png","comparison":"before_after.png","changes":"changes.md"}
```

# Step 3　只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

查看 /app/work/delivery_check.json，修复实际错误并复查。警告仅供核查，保留完整交付。
