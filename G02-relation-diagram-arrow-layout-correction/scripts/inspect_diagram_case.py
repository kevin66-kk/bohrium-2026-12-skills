"""Read the original case, keep its full text and make a directed drawing brief."""
import argparse
import hashlib
import json
import re
import shutil
import os
import subprocess
from functools import lru_cache
from importlib.util import find_spec
from itertools import groupby
from pathlib import Path


@lru_cache(maxsize=64)
def _face(path, size):
    from PIL import ImageFont
    if path == "Pillow default":
        return ImageFont.load_default(size=size)
    # Pan-CJK collections normally place the simplified Chinese face third.
    if path.lower().endswith((".ttc", ".otc")) and "cjk" in path.lower():
        try:
            face = ImageFont.truetype(path, size, index=2)
            if "SC" in face.getname()[0]:
                return face
        except OSError:
            pass
    face = ImageFont.truetype(path, size)
    if face.getname()[1] in ("Thin", "ExtraLight"):
        try:
            face.set_variation_by_name("Regular")
        except (AttributeError, OSError, ValueError):
            pass
    return face


def _supported(path, chars):
    # A nonempty bbox alone can describe a .notdef box.
    font = _face(path, 35)
    tofu = bytes(font.getmask("\u0378"))
    return {c for c in chars if (m := font.getmask(c)).getbbox() and bytes(m) != tofu}


@lru_cache(maxsize=1)
def font_inventory():
    home = Path.home()
    roots = [home / ".fonts", home / ".local/share/fonts", home / "Library/Fonts",
             Path("/System/Library/Fonts"), Path("/Library/Fonts"),
             Path("/usr/share/fonts"), Path("/usr/local/share/fonts")]
    if os.name == "nt":
        roots = [Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts",
                 home / "AppData/Local/Microsoft/Windows/Fonts"]
    mpl = find_spec("matplotlib")
    if mpl and mpl.origin:
        roots.append(Path(mpl.origin).parent / "mpl-data/fonts/ttf")
    chinese = set()
    if os.name != "nt":
        try:
            listing = subprocess.check_output(["fc-list", ":lang=zh-cn", "-f", "%{file}\\n"],
                                               stderr=subprocess.DEVNULL, timeout=4)
            chinese.update(Path(p) for p in listing.decode("utf-8", "replace").splitlines())
        except (OSError, subprocess.SubprocessError):
            pass
    files = chinese.union(p for r in roots if r.is_dir() for p in r.rglob("*")
                          if p.suffix.lower() in (".ttf", ".ttc", ".otf", ".otc"))
    # Prefer upright sans faces. Probe the actual glyphs, including less common
    # families registered with fontconfig.
    prefs = ("notosanscjk", "notosanssc", "sourcehansans", "msyh", "pingfang", "wqy",
             "deng", "simhei", "droidsansfallback", "dejavusans", "segoeui", "liberationsans",
             "notosans", "arial", "calibri", "lato", "roboto", "seguisym", "stix", "cambria",
             "freesans", "symbol", "notoserif", "simsun", "unifont")

    def rank(p):
        name = p.stem.lower().replace(" ", "").replace("-", "")
        family = next((i for i, s in enumerate(prefs) if name.startswith(s)), len(prefs))
        alt = any(s in name for s in ("italic", "bold", "thin", "light", "oblique", "mono", "black"))
        return alt, family, "regular" not in name, len(name), str(p)

    found = {"cjk": [], "latin": [], "symbols": []}
    for p in sorted(files, key=rank):
        alt, family, _, _, path = rank(p)
        if (alt or family == len(prefs)) and p not in chinese:
            continue
        try:
            glyphs = _supported(path, "中A⊣₂")
        except (OSError, ValueError, ImportError):
            continue
        if "中" in glyphs:
            found["cjk"].append(path)
        elif "A" in glyphs:
            found["latin"].append(path)
        elif glyphs:
            found["symbols"].append(path)
    return found


class FontBook:
    """Select a supported face per character and align mixed runs on a common baseline."""
    def __init__(self, text):
        fonts = font_inventory()
        cjk, latin = fonts["cjk"], fonts["latin"]
        chars = {c for c in text if not c.isspace() and c not in "\u200b\u200c\u200d\ufe0f"}
        order = cjk + latin if any(ord(c) >= 0x3000 for c in chars) else latin + cjk
        self.faces, self.paths = {}, []
        for path in order + fonts["symbols"] + ["Pillow default"]:
            if not chars:
                break
            try:
                covered = _supported(path, chars)
            except (TypeError, ValueError, OSError):
                continue
            if covered:
                self.paths.append(path)
                self.faces.update(dict.fromkeys(covered, path))
                chars -= covered
        self.missing = sorted(chars)
        self.default = (self.paths or order or ["Pillow default"])[0]

    def _runs(self, text, size):
        for path, chars in groupby(text, lambda c: self.faces.get(c, self.default)):
            yield _face(path, max(1, round(size))), "".join(chars)

    def width(self, text, size):
        return sum(font.getlength(s) for font, s in self._runs(text, size))

    def draw(self, draw, xy, text, size, fill):
        # Center visible ink, including labels ending in a full-width punctuation mark.
        runs, boxes, pen = [], [], 0
        for font, s in self._runs(text, size):
            mask, (dx, dy) = font.getmask2(s, mode="L", anchor="ls")
            box = mask.getbbox()
            if box:
                l, t, r, b = box
                boxes.append((pen + dx + l, dy + t, pen + dx + r, dy + b))
            runs.append((pen, font, s))
            pen += font.getlength(s)
        if not boxes:
            return
        left, top, right, bottom = zip(*boxes)
        x = xy[0] - (min(left) + max(right)) / 2
        y = xy[1] - (min(top) + max(bottom)) / 2
        for pen, font, s in runs:
            draw.text((x + pen, y), s, font=font, fill=fill, anchor="ls")


def key(name):
    return re.sub(r"[\s_.-]", "", str(name)).lower()


def get(record, names, default=None):
    if isinstance(record, dict):
        fields = {key(k): v for k, v in record.items()}
        for name in names.split():
            value = fields.get(key(name))
            if value is not None and value != "":
                return value
    return default


def seq(value):
    return value if isinstance(value, list) else ([] if value is None else [value])


def string(value):
    return "" if value is None else str(value).strip()


def leaves(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from leaves(v, prefix + "." + key(k))
    elif isinstance(obj, list):
        for v in obj:
            yield from leaves(v, prefix)
    else:
        yield prefix, string(obj)


ID = "id node_id key code 编号 标识"
LABEL = "label text name title display_name node_label 标签 名称 文字"
SRC = "source from src source_id from_id source_node from_node start tail origins sources 起点 源 源节点 起始节点"
DST = "target to dst target_id to_id target_node to_node end head destination targets 终点 靶 目标 目标节点"
TYPE = "arrow_type arrowhead edge_type type kind arrow relation_type effect 端头 箭头类型 类型"
MEANING = "meaning semantics semantic description relation effect 含义 语义 作用"
SYMBOL = {"arrow": "→", "both": "↔", "inhibit": "⊣", "line": "—"}
CONNECT = r"(<[-=]+>|↔|⇄|⇌|⇆|⟷|<[-=]+|←|⟵|⊢|[-=]+[>|]|→|⟶|⇒|⊣|⟞|─┤|指向|抑制|促进|—)"


def endpoint(value):
    if isinstance(value, dict):
        value = get(value, ID + " " + LABEL)
    return string(value)


def terminal(spec):
    if re.search(r"inhib|repress|suppress|t[-_ ]?(?:bar|head|shape)|blunt|negative|block|^(?:bar|tee|flat)(?:\s|$)|抑制|负向|平头|阻断|⊣|⊢|⟞|┤|-\|", spec, re.I):
        return "inhibit"
    if re.search(r"bi[-_ ]?direct|two[-_ ]?way|double[-_ ]?(?:headed|arrow)|^both(?:\s|$)|双向|双头|<[-=]+>|[↔⇄⇌⇆⟷]", spec, re.I):
        return "both"
    if re.search(r"undirected|no[-_ ]?arrow|无向|无箭头|^(?:line|—|none)(?:\s|$)", spec, re.I):
        return "line"
    return "arrow"


def pairs(item):
    """Split only explicit endpoints, preserving IDs and multi-source convergence."""
    if isinstance(item, dict):
        source, target = get(item, SRC), get(item, DST)
        if source is None or target is None:
            nested = get(item, "edge connection pair path arrow relation direction 关系 连线")
            if nested is not None:
                yield from pairs(nested)
            return
        for a in seq(source):
            for b in seq(target):
                yield endpoint(a), endpoint(b), ""
    elif isinstance(item, list) and len(item) >= 2:
        if len(item) == 3 and re.fullmatch(CONNECT, string(item[1])):
            yield from pairs(" ".join(map(string, item)))
        else:
            yield endpoint(item[0]), endpoint(item[1]), string(item[2]) if len(item) > 2 else ""
    elif isinstance(item, str):
        parts = re.split(CONNECT.replace("指向|抑制|促进|", ""), item)
        if len(parts) == 1:
            parts = re.split(CONNECT, item)
        for i in range(1, len(parts), 2):
            a, op, b = map(string, parts[i-1:i+2])
            if op in ("←", "⟵", "⊢") or re.fullmatch(r"<[-=]+", op):
                a, b = b, a
            yield a, b, op


def normalize(raw, warnings):
    nodes, edges, corrections = {}, [], []
    groups, levels, tables = {}, {}, []

    def add_node(record, fixed="", group=""):
        if isinstance(record, dict):
            label = string(get(record, LABEL))
            nid = fixed or string(get(record, ID)) or label
            group = string(get(record, "group cluster category column 分组 组别", group))
            level = get(record, "rank layer level 层级 层")
        else:
            label, nid, level = string(record), fixed or string(record), None
        if not nid:
            warnings.append(f"无法识别节点 {record}")
            return
        if nid in nodes and label and label != nid and nodes[nid]["label"] not in (label, nid):
            warnings.append(f"节点 {nid} 标签冲突，请查看原文")
        old = nodes.get(nid, {})
        nodes[nid] = dict(id=nid, label=old.get("label", nid) if label in ("", nid) else label,
                          group=group or old.get("group", ""), level=level if level is not None else old.get("level"))

    def read_nodes(value, group=""):
        if isinstance(value, dict) and not (get(value, ID) is not None and get(value, LABEL) is not None):
            for name, entry in value.items():
                if isinstance(entry, list):
                    read_nodes(entry, str(name))
                else:
                    add_node(entry, str(name), group)
        else:
            for entry in seq(value):
                add_node(entry, group=group)

    def scan(obj, path=""):
        if isinstance(obj, list):
            for part in obj:
                scan(part, path)
        if not isinstance(obj, dict):
            return
        for k, val in obj.items():
            name = key(k)
            full = path + name
            if name in ("nodes", "nodelist", "allnodes", "requirednodes", "mustkeepnodes", "preservenodes",
                        "nodelabels", "nodemap", "vertices", "entities", "节点", "节点列表", "全部节点", "节点清单"):
                read_nodes(val)
            elif name in ("groups", "clusters", "分组", "nodegroups", "columns", "levels", "layers", "层级"):
                grouped = name not in ("levels", "layers", "层级")
                for idx, spec in (val.items() if isinstance(val, dict) else enumerate(seq(val))):
                    label = string(get(spec, LABEL + " group " + ID, idx if isinstance(idx, str) else ""))
                    members = get(spec, "members nodes ids node_ids 节点", spec if not isinstance(spec, dict) else [])
                    for child in seq(members):
                        if isinstance(child, dict):
                            add_node(child)
                        if grouped and label:
                            groups[endpoint(child)] = label
                        elif not grouped:
                            levels[endpoint(child)] = idx
            elif (re.search(r"edges?|arrows?|relations?(?:hips?)?|links?|connections?|corrections?|fixes|errors?|mistakes?|directions|连线|箭头|关系|修正|纠错", name)
                  or (re.search(r"edges|arrows|relations|关系", path) and name in ("correct", "wrong", "expected", "original", "required", "正确", "错误"))) and not re.search(
                    r"count|legend|meaning|style|notation|types|scope|rule|policy|description|layout|说明|规则|图例", name):
                if isinstance(val, dict) and get(val, SRC + " wrong_source correct_source wrong_from correct_from") is None and any(
                    re.search(r"correct|wrong|error|original|expected|required|nodes|edges|正确|错误", key(x)) for x in val):
                    if get(val, "wrong original before 错误") is not None and get(val, "correct after 正确") is not None and not any(isinstance(x, list) for x in val.values()):
                        tables.append((full, [val]))
                    else:
                        scan(val, full)
                else:
                    tables.append((full, val))
            elif isinstance(val, (dict, list)):
                scan(val, full)

    if isinstance(raw, list):
        tables.append(("edges", raw))
    else:
        scan(raw)
    aliases = {}
    for n in nodes.values():
        lbl, nid = n["label"], n["id"]
        aliases[lbl] = nid if lbl not in aliases else ""

    def resolve(name):
        return name if name in nodes else aliases.get(name) or name

    def entries(table):
        if isinstance(table, dict) and get(table, SRC + " wrong original correct before after edge wrong_source correct_source wrong_from correct_from") is None:
            for a, b in table.items():
                if isinstance(b, dict):
                    yield b
                elif re.search(CONNECT, a):
                    yield {"edge": a, "meaning": b}
                elif isinstance(b, str) and re.search(CONNECT, b):
                    yield b
                else:
                    yield {"source": a, "target": b}
        else:
            yield from seq(table)

    def side(item, before):
        keys = ("wrong incorrect before original old erroneous current drawn wrong_edge original_edge wrong_arrow original_arrow wrong_direction original_direction 原图 错误"
                if before else "correct after corrected expected new desired required fixed correct_edge corrected_edge correct_arrow correct_direction should_be 正确 改为")
        part = get(item, keys)
        if part is not None and list(pairs(part)):
            return part
        for prefix in keys.split():
            a, b = (get(item, prefix + "_source " + prefix + "_from"), get(item, prefix + "_target " + prefix + "_to"))
            if a is not None and b is not None:
                return {"source": a, "target": b}

    def unpack(spec, context, family):
        result = []
        for a, b, op in pairs(spec):
            if not a or not b:
                continue
            label = string(get(spec, "label edge_label text 标签", get(context, "label edge_label text 标签")))
            meaning = string(get(spec, MEANING, get(context, MEANING)))
            typ = string(get(spec, TYPE, get(context, TYPE)))
            style = string(get(context, "style line_style stroke 线型"))
            direction = string(get(context, "direction 方向"))
            if get(context, "bidirectional two_way") is True:
                direction = "bidirectional"
            kind = terminal(" ".join((typ, op, direction, style)).strip())
            if kind == "arrow" and typ.lower() in ("", "arrow", "directed", "single", "有向", "单向") and op in ("", "→", "->", "-->"):
                kind = terminal(" ".join((family, label, meaning)))
            result.append(dict(source=resolve(a), target=resolve(b), kind=kind, label=label,
                               meaning=meaning or typ or op, style=style, type=typ or op))
        return result

    def add_edge(edge, supplement=False):
        for other in edges:
            if all(edge[k] == other[k] for k in ("source", "target")):
                if supplement or edge == other:
                    if not other["type"] and edge["kind"] != "arrow":
                        other["kind"] = edge["kind"]
                    for name in ("meaning", "label", "style", "type"):
                        other[name] = other[name] or edge[name]
                    return other
        edges.append(edge)
        return edge

    # The clean edge list owns semantics. Corrections can supplement it.
    protected = set()
    for family, table in tables:
        change = re.search(r"wrong|incorrect|revers|original|current|error|mistake|fix|correction|bad|错误|反向|修正|纠错|原图", family)
        for item in entries(table):
            before, after = side(item, True), side(item, False)
            if change or before is not None or after is not None:
                if isinstance(item, str):
                    parts = re.split(r"\s*(?:改为|应为|修正为|=>\s*(?=.+->))\s*", item, maxsplit=1)
                    if len(parts) == 2:
                        before, after = parts
                old = unpack(before or (item if change or after is not None else None), item, "")
                new = unpack(after or (item if before is not None or not change else None), item, "")
                corrections.append({"before": old, "after": new, "raw": item})
            else:
                parsed = unpack(item, item, family)
                if not parsed:
                    warnings.append(f"请核读未解析的关系 {item}")
                for edge in parsed:
                    add_edge(edge)
                    if re.search(r"correct|expected|required|desired|target|正确|目标", family):
                        protected.add((edge["source"], edge["target"]))
    for fix in corrections:
        if not fix["after"]:
            for before in fix["before"]:
                fix["after"].extend(e for e in edges if (e["target"], e["source"]) ==
                                    (before["source"], before["target"]) and e["kind"] != "both")
        for before in fix["before"]:
            pair = before["source"], before["target"]
            if not fix["after"] or any((e["source"], e["target"]) == pair for e in fix["after"]):
                continue
            if pair in protected:
                warnings.append(f"错误清单与明确目标边冲突 {pair}，请核读原文")
            else:
                # A generic edge list may contain transcriptions of the faulty original.
                edges[:] = [e for e in edges if (e["source"], e["target"]) != pair]
        fix["after"] = [add_edge(edge, True) for edge in fix["after"]]
        if not (fix["before"] and fix["after"]):
            warnings.append(f"需对照原图核实纠错项 {fix['raw']}")
    for e in edges:
        for nid in (e["source"], e["target"]):
            if nid not in nodes:
                warnings.append(f"端点 {nid} 未单列，根据关系保留，请核对标签")
                add_node(nid)
    for nid, n in nodes.items():
        n["group"] = groups.get(nid, groups.get(n["label"], n["group"]))
        n["level"] = levels.get(nid, levels.get(n["label"], n["level"]))
    if not nodes or not edges:
        warnings.append("节点或关系未识别完整，请以原始材料逐项补核")
    return list(nodes.values()), edges, corrections


def layout_for(case, task, raw, scope):
    """Prefer explicit target fields and requests over descriptions of the old figure."""
    hints = []
    for obj in (raw, case, scope):
        for path, value in leaves(obj):
            if re.search(r"layout|orientation|canvas|\.ratio|dimension|aspect|版式|布局|版面|比例|方向", path) and not re.search(
                    r"original|source|input|edges|arrows|原图|原始", path):
                hints.append(value.replace("_", " "))
        canvas = get(obj, "target_layout layout canvas target_canvas 目标版面")
        if isinstance(canvas, dict):
            w, h = get(canvas, "width width_px 宽"), get(canvas, "height height_px 高")
            if w and h:
                hints.append(f"{w}×{h}")
    pattern = re.compile(r"竖[版排向式直屏长]|纵[版排向式]|从上到下|自上而下|portrait|vertical|top[- ](?:to[- ])?bottom|height\s*>\s*width|高(?:度)?\s*(?:大于|高于|>)\s*宽|"
                         r"横[版排向式屏长]|从左到右|自左向右|landscape|horizontal|left[- ](?:to[- ])?right|width\s*>\s*height|宽(?:度)?\s*(?:大于|超过|>)\s*高", re.I)
    votes, ratio, size = [], None, None
    for priority, content in [(1, string(case.get("title"))), (3, task)] + [(5, x) for x in hints]:
        for m in pattern.finditer(content):
            lead = re.split(r"[，,。；\n]", content[max(0, m.start()-24):m.start()])[-1]
            tail = content[m.end():m.end()+16]
            if re.search(r"(?:原图|原有|原始|当前|现有|不要|禁止|不再|避免|文字|标签|字体|original|from)\s*(?:为|是|的|保持|采用|a)?\s*$", lead, re.I):
                continue
            if re.match(r"\s*(?:对齐|分支|排列节点|间距|文字|标签|连线|箭头|alignment|spacing|text)", tail, re.I):
                continue
            score = priority + (6 if re.search(r"改|重排|目标|调整|要求|换|转|变|输出|→|->|\bto\b|target|must", lead, re.I) else 0)
            if re.search(r"(?:为|成|→|->|\bto)\s*(?:一张|a|the)?\s*$", lead, re.I):
                score += 3
            vertical = re.match(r"竖|纵|从上|自上|portrait|vertical|top|height|高", m.group(), re.I)
            votes.append((score, len(votes), "portrait" if vertical else "landscape", m.group()))
        for m in re.finditer(r"(?<![\d.])(\d{1,5})\s*([:：×xX/])\s*(\d{1,5})(?![\d.])", content):
            w, h = int(m[1]), int(m[3])
            if not min(w, h) or not 0.15 <= w/h <= 7:
                continue
            lead = re.split(r"[，,。；\n]", content[max(0, m.start()-18):m.start()])[-1]
            if re.search(r"原图|原始|original", lead, re.I) and not re.search(r"改|转|目标|换|to ", lead):
                continue
            if min(w, h) >= 300 and m[2] in "xX×":
                size, ratio = [w, h], w / h
            elif priority >= 5 or re.search(r"比|画布|横|竖|纵|aspect|ratio|版|目标|输出", lead, re.I):
                ratio = h / w if re.search(r"高宽|height.?width", lead, re.I) else w / h
                if size and abs(size[0]/size[1] - ratio) > .001:
                    size = None
    orientation, matched = max(votes)[2:] if votes else ("unspecified", "")
    if ratio and ratio != 1 and (not votes or max(votes)[0] < 5):
        orientation = "portrait" if ratio < 1 else "landscape"
    if ratio and votes and (ratio - 1) * (1 if orientation == "portrait" else -1) >= 0:
        size, ratio = None, None
    return dict(orientation=orientation, matched=matched, aspect=ratio, size=size, hints=hints)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def original_info(path):
    from PIL import Image
    with Image.open(path) as im:
        w, h = im.size
        im.thumbnail((220, 220))
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im.convert("RGB"), mask=im.convert("RGBA").getchannel("A"))
        colors = sorted(bg.quantize(18).convert("RGB").getcolors(), reverse=True)
    return dict(width=w, height=h, orientation="landscape" if w > h else "portrait" if h > w else "square",
                palette=["#%02x%02x%02x" % rgb for _, rgb in colors], sha256=digest(path))


def inventory(root):
    root = Path(root)
    warnings = []

    def read(name, default):
        try:
            text = (root / name).read_text(encoding="utf-8-sig")
            return json.loads(text) if name.endswith(".json") else text
        except (OSError, ValueError) as exc:
            warnings.append(str(exc))
            return default

    case = read("case.json", {})
    scope = read("capability_scope.json", {})
    raw = read("relations.json", {})
    task = read("task.md", "")
    try:
        original = original_info(root / "original.png")
    except (ImportError, OSError, ValueError) as exc:
        original = {}
        warnings.append(str(exc))
    for spec in case.get("input_files", []):
        if isinstance(spec, dict) and spec.get("sha256") and spec.get("path"):
            path = root / Path(spec["path"]).name
            if path.is_file() and digest(path) != spec["sha256"]:
                warnings.append(f"清单哈希与本地内容不一致 {path.name}")
    nodes, edges, fixes = normalize(raw, warnings)
    tools = {name: shutil.which(name) for name in ("imagegen", "image_gen", "image-edit", "image-generate", "generate_image")}
    return dict(case=case, task=task, relations=raw, capability_scope=scope, original=original,
                nodes=nodes, edges=edges, corrections=fixes, layout=layout_for(case, task, raw, scope),
                image_tools={k: v for k, v in tools.items() if v}, fonts=font_inventory(), warnings=warnings)


def blueprint(inv):
    labels = {n["id"]: n["label"] for n in inv["nodes"]}
    layout = inv["layout"]
    axis = {"portrait": "竖排 height > width", "landscape": "横排 width > height",
            "unspecified": "按任务和原图确认"}[layout["orientation"]]
    aspect = layout["aspect"] or {"portrait": 0.75, "landscape": 4/3}.get(layout["orientation"])
    ratio = ("宽/高 %.5g" % aspect if aspect else "保持原比例") + ("" if layout["aspect"] else "（建议）")
    out = [f"参照附件 original.png 编辑关系图。目标 {layout['orientation']} {axis}，{ratio}。",
           "按任务限定范围重排，保持原图字体风格、配色、图例、分栏及既有科学内容。保留全部文字、上下标与大小写。",
           "控制信息、内部编号和说明不得印到图里。节点原文如下。"]
    for n in inv["nodes"]:
        out.append(f"[{n['id']}] {n['label']}  分组 {n['group'] or '未指定'}  层 {n['level'] if n['level'] is not None else '未指定'}")

    def describe(e):
        a, b = e["source"], e["target"]
        return (f"{a} -> {b} | {labels.get(a,a)} {SYMBOL[e['kind']]} {labels.get(b,b)}"
                f" | {e['kind']} | 边标签「{e['label']}」| 含义「{e['meaning']}」| {e['style']}")

    out.append("仅绘以下目标关系。左列顺序为 source -> target，端头以符号为准。")
    for i, e in enumerate(inv["edges"], 1):
        out.append(f"{i}. {describe(e)}")
    out.append("逐条去掉原图错误线及残余端头，以下旧线不可照抄。")
    for fix in inv["corrections"]:
        old, new = ("；".join(map(describe, fix[k])) for k in ("before", "after"))
        out.append(f"原错误 {old or fix['raw']}  改为 {new or '对照上述目标关系核实'}")
    out.extend(["箭头尖贴目标框，抑制用目标侧垂直平头，双向两端各一尖，无向线无端头。汇聚逐支接入目标不同端口。",
                "不得倒向、增删、合并节点或边。线不穿框、不穿字，不裁切，不添加标题、图标、水印或新论断。"
                "逐一检查起点、终点、符号和字形，返修时锁定已正确区域。",
                "任务全文", inv["task"], "修改范围", json.dumps(inv["capability_scope"], ensure_ascii=False),
                "原始清单供复核，错误项只用于定位，不得重画为目标边。",
                json.dumps(inv["relations"], ensure_ascii=False, indent=2)])
    return "\n".join(out) + "\n"


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    inv = inventory(args.input)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "diagram_inventory.json").write_text(json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "prompt_blueprint.txt").write_text(blueprint(inv), encoding="utf-8")
    print(json.dumps(dict(nodes=len(inv["nodes"]), edges=len(inv["edges"]), layout=inv["layout"],
                          warnings=inv["warnings"]), ensure_ascii=True))


if __name__ == "__main__":
    main()
