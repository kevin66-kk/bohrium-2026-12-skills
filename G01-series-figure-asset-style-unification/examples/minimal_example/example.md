# 两图统一与第三图增补

首次把原图放在 /input/inputs/series/。两张图的画布可以不同。在各自保留的节点中放置已有图标槽，例如下方的 read 组。内层 image 代表旧图标，替换后仍是一个图标。

```xml
<g data-stage="read" transform="translate(24 20)">
  <rect width="160" height="96" rx="8" stroke="#333" fill="#EEE"/>
  <image href="old.svg" x="60" y="8" width="40" height="40"/>
  <text x="80" y="76" text-anchor="middle">Readout</text>
</g>
```

同目录提供 plate_reader.svg、style.json、assets_map.json 和 terms.csv。映射用 `{"stage_to_asset":{"read":"plate_reader.svg"}}`。样式可用 `{"font_family":"Arial","font_size":16,"stroke_width":2,"palette":{"stroke":"#25496A","fill":"#EAF1F7","text":"#192A40","background":"#FFFFFF"}}`。术语表两行为 `source,target` 与 `Readout,Read`。

按 SKILL.md 运行三步。若案例没有指定改名，检查 /app/output 下两张同名 SVG、两张同名 PNG、两份配置及 result.json。确认文字变成 Read、图标来源正确、矩形位置和数字未变。

新增图时将确认的配置放入本轮 /input/approved/。盘点后执行下列命令，再按本轮契约整理结果并体检。

```sh
python -B /skills/weekly-skill/scripts/unify_svg_series.py --input /input --out /app/output --work /app/work --figure inputs/series/series_c.svg --style /input/approved/style_config.json --assets-map /input/approved/assets_map.json
```

替换单图时换成对应的 --figure 路径。若本轮要求交全套，把原有交付图和本次新图一起列入契约结果，合并各图应用记录。
