"""Apply a series style without reconstructing scientific diagrams."""
import argparse
import base64
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from inspect_series import svg_info
from verify_delivery import required_fields, required_files

NS = "http://www.w3.org/2000/svg"
XL = "{http://www.w3.org/1999/xlink}href"
ET.register_namespace("", NS)
ET.register_namespace("xlink", XL[1:XL.index("}")])
GEOMETRY = {"path", "rect", "ellipse", "polygon", "circle", "polyline", "line"}
TEXT = {"text", "tspan", "textPath"}
INK = GEOMETRY | TEXT | {"use"}
NUM = r"[-+]?(?:\d*\.?\d+)(?:[eE][+-]?\d+)?"


def kind(el):
    return el.tag.split("}")[-1]


def norm(s):
    return re.sub(r"[\s_.:/-]+", "", str(s).casefold())


def obj(d):
    return d if isinstance(d, dict) else {}


def pick(d, *keys, default=None):
    table = {norm(k): v for k, v in obj(d).items() if v is not None and v != ""}
    return next((table[norm(k)] for k in keys if norm(k) in table), default)


def scalar(d, *keys, default=None):
    v = pick({k: v for k, v in obj(d).items() if isinstance(v, (str, float, int))}, *keys)
    return str(v).strip() if isinstance(v, (str, float, int)) else default


def read_json(p, notes):
    if p:
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as e:
            notes.append(f"{p.name}: {type(e).__name__}")
    return {}


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def below(path, directory):
    return directory.resolve() in path.resolve().parents


def xml_root(data):
    if re.search(rb"<!ENTITY\b", data, re.I):
        raise ValueError("XML entities")
    root = ET.fromstring(data)
    if kind(root) != "svg":
        raise ValueError("expected svg")
    for el in root.iter():
        if not el.tag.startswith("{"):
            el.tag = "{" + NS + "}" + el.tag
    return root


def terms_table(p, notes):
    """Only explicit spelling pairs. Never substitute a substring of a label."""
    table = {}
    if not p:
        return table
    try:
        with p.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            source = pick(row, "source", "original", "from", "raw", "old", "variant", "alias",
                          "aliases", "term", "source_term", "original_term", "old_term", "原词", "原文", "别名")
            dest = pick(row, "target", "canonical", "to", "preferred", "standard", "new",
                        "normalized", "standard_term", "canonical_term", "target_term", "preferred_term",
                        "new_term", "统一术语", "标准术语", "标准词")
            if source and dest:
                for s in re.split(r"[|;；]", source):
                    s = s.strip()
                    if not s or not dest.strip():
                        continue
                    if s in table and table[s] != dest.strip():
                        notes.append(f"Conflicting terms: {s}")
                        table[s] = s
                    else:
                        table[s] = dest.strip()
        if rows and not table:
            notes.append("Unrecognized terms headers. Check columns in " + p.name)
    except (OSError, ValueError, csv.Error) as e:
        notes.append(f"{p.name}: {type(e).__name__}")
    return table


def make_style(raw):
    """Normalize common flat and nested style sheets into reusable role tokens."""
    if (raw.get("format") == "g01-style-v1" and
            {"font_sizes", "font_size", "font_family", "stroke_width", "terms", "roles", "color_map"} <= raw.keys()
            and {"arrow", "text", "fill", "stroke", "background"} <= obj(raw.get("palette")).keys()):
        return raw
    d = {**raw, **obj(raw.get("style"))}
    pal = pick(d, "palette", "colors", "color_palette", default={})
    colors = {**obj(pal), **d}
    seq = [s for s in pal if isinstance(s, str)] if isinstance(pal, list) else []
    font = {**obj(d.get("typography")), **obj(d.get("font")), **obj(d.get("fonts")), **d}
    stroke = {**obj(d.get("line")), **obj(d.get("stroke")), **d}
    node = obj(pick(d, "node", "nodes", "node_style"))
    primary = scalar(colors, "primary", "main", "primary_color", default=seq[0] if seq else "#275776")
    accent = scalar(colors, "accent", "secondary", "highlight", default=seq[1] if len(seq) > 1 else "#167D80")
    line = scalar(stroke, "stroke_color", "stroke", "line_color", "border_color", "color",
                  default=scalar(colors, "stroke", "line", "outline", "border", "edge", default=primary))
    bg = scalar(colors, "background", "bg", "background_color", "canvas",
                default=scalar(d.get("background"), "color", "fill", default="#FFFFFF"))
    fill = scalar(colors, "node_fill", "node", "fill", "fill_color", "surface", "box_fill", "light",
                  default=scalar(node, "fill", default=seq[1] if len(seq) > 1 else "#DDECF4"))
    text = scalar(colors, "text_color", "font_color", "text", "ink", "foreground",
                  default=scalar(font, "color", default="#182F42"))
    family = scalar(font, "font_family", "family", "font", "body", "sans", "base",
                    default="DejaVu Sans, sans-serif")
    size = scalar(font, "font_size", "font_size_px", "base_size", "size", "size_px", "label_size", default="16")
    width = scalar(stroke, "stroke_width", "stroke_width_px", "line_width",
                   default=scalar(obj(d.get("stroke")), "width", "width_px",
                                  default=scalar(d.get("line"), "width", default="2")))
    roles = pick(d, "roles", "stage_colors", "node_colors", "stage_fills", default={})
    reserved = {"primary", "main", "secondary", "accent", "text", "stroke", "fill", "arrow", "edge",
                "node", "nodefill", "background", "bg", "surface", "highlight", "line", "outline", "border"}
    by_role = {k: v for k, v in obj(pal).items() if norm(k) not in reserved and isinstance(v, str)}
    return {
        "format": "g01-style-v1",
        "palette": {"primary": primary, "accent": accent, "fill": fill, "stroke": line,
                    "text": text, "background": bg,
                    "arrow": scalar(colors, "arrow", "connector", "edge", default=line)},
        "font_family": family, "font_size": size, "stroke_width": width,
        "font_sizes": obj(pick(font, "font_sizes", "sizes")),
        "roles": {**by_role, **obj(roles)},
        "color_map": obj(pick(d, "color_map", "replace_colors")),
        "preserve_colors": pick(d, "preserve_colors", "locked_colors", default=[]),
        "preserve_asset_colors": pick(d, "preserve_asset_colors", default=True),
        "terms": obj(d.get("terms")),
    }


def role_keys(e):
    return [s for s in [e.get(k) for k in ("data-stage", "data-stage-id", "data-node", "data-role", "data-object",
                                            "data-asset", "data-type", "aria-label", "id")] +
            e.get("class", "").split() if s]


def asset_rules(raw):
    """Resolve stage -> object -> asset indirection, keeping explicit aliases."""
    d = obj(raw)
    lib = pick(d, "assets", "icons", "library", default={})
    stage = pick(d, "stage_to_asset", "stage_to_icon", "stages", "mapping", "mappings", "stage_assets",
                 "asset_map", "assets_map", "stage_map", "objects", "object_to_asset", "rules")
    if stage is None:
        stage = raw if isinstance(raw, list) else (lib or d)
    files, aliases = {}, dict(obj(d.get("aliases")))
    if isinstance(lib, list):
        lib = {str(pick(x, "id", "name", "key", "stage")): x for x in lib}
    items = stage.items() if isinstance(stage, dict) else enumerate(stage if isinstance(stage, list) else [])
    for key, value in items:
        if isinstance(value, str):
            ref = value
        else:
            ref = scalar(value, "asset", "svg_file", "file", "path", "asset_path", "asset_file", "icon",
                         "asset_id", "filename", "src", "source", "svg")
        name = scalar(value, "stage", "stage_id", "object", "node", "id", "key", "name", default=str(key))
        if not ref:
            continue
        entry = obj(lib).get(ref)
        path = entry if isinstance(entry, str) else scalar(entry, "file", "path", "filename", "src", default=ref)
        if path.lower().endswith(".svg"):
            files[name] = path
            for extra in ("label", "match", "selector", "aliases", "labels"):
                matches = obj(value).get(extra, [])
                for alias in matches if isinstance(matches, list) else [matches]:
                    if isinstance(alias, str):
                        aliases[alias.lstrip("#.")] = name
    return files, aliases, obj(lib)


def build_assets(raw, map_path, root, svgs, notes):
    files, aliases, old = asset_rules(raw)
    library, skip = {}, set()
    if raw and not files and obj(raw).get("format") != "g01-assets-v1":
        notes.append("Check unrecognized asset mapping keys and match stages explicitly")
    for ref in sorted(set(files.values())):
        path = Path(ref)
        if path.is_absolute() and path.as_posix().startswith("/input/"):
            path = root / path.as_posix()[7:]
        options = [(map_path.parent if map_path else root) / path, root / path]
        hits = [p for p in svgs if p.name == path.name]
        if len(hits) == 1:
            options += hits
        source = next((p.resolve() for p in options if p.resolve() in svgs), None)
        if source:
            skip.add(source)
        cached = obj(old.get(ref))
        try:
            if cached.get("svg") and isinstance(cached["svg"], str) and "<svg" in cached["svg"]:
                data = cached["svg"].encode("utf-8")
            elif source:
                data = source.read_bytes()
            else:
                notes.append("Missing or ambiguous asset: " + ref)
                continue
            xml_root(data)
            source_text = data.decode("utf-8-sig")
            library[ref] = {"svg": source_text, "sha256": hashlib.sha256(source_text.encode()).hexdigest()}
        except (OSError, ET.ParseError, ValueError) as e:
            notes.append(f"{ref}: {type(e).__name__}")
    return {"format": "g01-assets-v1", "stage_to_asset": files, "aliases": aliases,
            "assets": library, "applications": []}, skip


def declarations(text):
    return {k.strip().lower(): re.sub(r"\s*!important\s*$", "", v.strip(), flags=re.I)
            for piece in (text or "").split(";") if ":" in piece for k, v in [piece.split(":", 1)]}


def css_rules(root):
    rules = []
    for e in root.iter():
        if kind(e) == "style":
            for sels, block in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", e.text or "", flags=re.S)):
                for sel in sels.split(","):
                    sel = sel.strip()
                    if re.fullmatch(r"(?:[\w*-]+)?(?:[.#][\w-]+)*", sel):
                        rules.append((100 * sel.count("#") + 10 * sel.count(".") + int(sel[:1].isalpha()),
                                      sel, declarations(block)))
    return sorted(rules, key=lambda x: x[0])


def computed(e, parent, rules):
    props = dict(parent)
    props.update(e.attrib)
    for _, sel, rule in rules:
        tag = re.split(r"[.#]", sel)[0]
        if tag not in ("", "*", kind(e)):
            continue
        if all((name == e.get("id") if symbol == "#" else name in e.get("class", "").split())
               for symbol, name in re.findall(r"([.#])([\w-]+)", sel)):
            props.update(rule)
    props.update(declarations(e.get("style")))
    return props


def set_style(e, updates):
    inline = declarations(e.get("style"))
    for key, value in updates.items():
        e.set(key, str(value))
        inline[key] = str(value) + ("px" if key == "font-size" and re.fullmatch(NUM, str(value)) else "")
    if inline:
        e.set("style", ";".join(k + ":" + v for k, v in inline.items()))


def number(s, default=0.0):
    m = re.fullmatch(r"(" + NUM + r")(?:px)?", str(s or "").strip())
    return float(m.group(1)) if m else default


def box(e):
    if kind(e) in {"ellipse", "circle"}:
        rx, ry = (number(e.get(k, e.get("r"))) for k in ("rx", "ry"))
        return number(e.get("cx")) - rx, number(e.get("cy")) - ry, 2 * rx, 2 * ry
    return tuple(number(e.get(k)) for k in ("x", "y", "width", "height"))


def viewport(e):
    vb = re.split(r"[,\s]+", e.get("viewBox", "").strip())
    if len(vb) == 4:
        return tuple(number(s) for s in vb)
    return 0, 0, number(e.get("width")), number(e.get("height"))


def background(root, fill):
    x, y, w, h = viewport(root)
    for e in root:
        if kind(e) in {"defs", "metadata", "style", "title", "desc", "namedview"}:
            continue
        if kind(e) == "rect" and (norm(e.get("id")) in ("background", "bg") or
                                  (e.get("width") == e.get("height") == "100%") or
                                  (w and h and box(e) == (x, y, w, h))):
            e.set("data-g01-background", "true")
            return
        break
    if fill.lower() not in ("transparent", "none", "preserve"):
        rect = ET.Element("{" + NS + "}rect", {"data-g01-background": "true", "stroke": "none",
                         "x": "%g" % x, "y": "%g" % y, "width": "%g" % w if w else "100%",
                         "height": "%g" % h if h else "100%", "fill": fill})
        root.insert(0, rect)


def restyle(root, style, changes, notes):
    pal, rules = style["palette"], css_rules(root)
    roles = {norm(k): v for k, v in style["roles"].items()}
    locks = {str(c).lower() for c in (style.get("preserve_colors") or [])}
    remap = {k.lower(): v for k, v in style["color_map"].items()}
    background(root, pal["background"])
    counts = Counter()
    terms = style["terms"]

    def walk(e, inherited, role=None, marker=False, preserve=False):
        t = kind(e)
        if t in {"clipPath", "mask", "pattern", "linearGradient", "radialGradient", "filter", "metadata"}:
            return
        keys = [norm(k) for k in role_keys(e)]
        if e.get("data-g01-asset"):
            if style.get("preserve_asset_colors", True):
                return
            keys.append(norm(e.get("data-g01-asset")))
        if e.get("data-g01-background"):
            if pal["background"] != "preserve":
                set_style(e, {"fill": pal["background"], "stroke": "none"})
            return
        role = next((k for k in keys if k in roles or k in pal or k in style["font_sizes"]), role)
        spec = roles.get(role)
        spec = {"fill": spec} if isinstance(spec, str) else obj(spec)
        marker = marker or t == "marker"
        preserve = preserve or e.get("data-preserve-color") == "true" or any(
            k in ("heatmap", "colorbar", "legend", "scale", "datapoints") for k in keys)
        current = computed(e, inherited, rules)
        if t in TEXT and e.text and not len(e):
            label = e.text.strip()
            new = terms.get(label, label)
            if new != label:
                if isinstance(new, str) and re.findall(NUM, label) == re.findall(NUM, new):
                    e.text = e.text.replace(label, new, 1)
                    changes["terms"].append([label, new])
                else:
                    notes.append("Skipped numeric change in term: " + label)
        if t in INK:
            updates = {}
            connector = (marker or t in {"line", "polyline"} or "marker-end" in current or "marker-start" in current
                         or any("arrow" in k or "connector" in k for k in keys))
            default_fill = pal["arrow"] if connector else pal.get(role, pal["fill"])
            fill = spec.get("fill", default_fill)
            if t in TEXT:
                fill = spec.get("text", pal["text"])
                sizes = style["font_sizes"]
                size = next((sizes[k] for k in keys if k in sizes), sizes.get(role, style["font_size"]))
                updates["font-family"] = style["font_family"]
                if not (t == "tspan" and "baseline-shift" in current):
                    updates["font-size"] = size
            stroke = spec.get("stroke", pal["arrow"] if connector else pal["stroke"])
            for k, desired in (("fill", fill), ("stroke", stroke)):
                old = current.get(k, "black" if k == "fill" else "none").strip().lower()
                if old in {"none", "transparent"} or old.startswith("url(") or old in locks:
                    continue
                if k == "fill" and t == "line":
                    continue
                if old in remap:
                    updates[k] = remap[old]
                elif not preserve:
                    updates[k] = desired
                if k == "stroke" and number(current.get("stroke-width"), 1) != 0 and not preserve:
                    updates["stroke-width"] = style["stroke_width"]
            if updates:
                counts[t] += 1
                set_style(e, updates)
        inherited = {k: v for k, v in current.items() if k in ("fill", "stroke", "stroke-width", "font-size")}
        for child in e:
            walk(child, inherited, role, marker, preserve)
    walk(root, {})
    changes["styled"] = dict(counts)


def icon_instance(data, stage, ref, serial, bounds):
    svg = xml_root(data["svg"].encode("utf-8"))
    x, y, w, h = bounds
    if "viewBox" not in svg.attrib:
        svg.set("viewBox", f"0 0 {number(svg.get('width')) or w:g} {number(svg.get('height')) or h:g}")
    # Every instance owns its marker, gradient and clip identifiers.
    ids = {e.get("id"): f"g01_{serial}_{e.get('id')}" for e in svg.iter() if e.get("id")}
    for e in svg.iter():
        if e.get("id"):
            e.set("id", ids[e.get("id")])
        for key, value in e.items():
            if key in ("href", XL) and value.startswith("#"):
                e.set(key, "#" + ids.get(value[1:], value[1:]))
            elif "url(" in value:
                e.set(key, re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + ids.get(m[1], m[1]) + ")", value))
    svg.attrib.update({"data-g01-asset": stage, "data-g01-source": Path(ref).name,
                       "x": "%g" % x, "y": "%g" % y, "width": "%g" % w, "height": "%g" % h,
                       "preserveAspectRatio": "xMidYMid meet"})
    return svg


def spare_box(frame, label, font):
    """Use only demonstrably vacant space in a node, never move its text."""
    x, y, w, h = box(frame)
    margin = min(w, h) * 0.1
    if not w or not h or "transform" in label.attrib or "transform" in frame.attrib:
        return
    tx, ty = number(label.get("x")), number(label.get("y"))
    if not (x <= tx <= x + w and y <= ty <= y + h):
        return
    width = sum(1 if ord(c) > 255 else .66 for c in "".join(label.itertext())) * font
    anchor = label.get("text-anchor", declarations(label.get("style")).get("text-anchor", "start"))
    left = tx - width * {"end": 1, "middle": .5}.get(anchor, 0)
    above = min(w - 2 * margin, ty - font * 1.15 - y - margin * 2)
    before = min(h - 2 * margin, left - x - margin * 2)
    side = min(h * .8, max(above, before))
    if side >= max(8, font * .75):
        if above > before:
            return x + (w - side) / 2, y + margin, side, side
        return x + margin, y + (h - side) / 2, side, side


def apply_assets(root, amap, style, source, notes):
    stages = amap["stage_to_asset"]
    if not stages:
        return []
    lookup = {}
    for stage, ref in stages.items():
        for token in (Path(ref).stem, stage):
            key = norm(token)
            lookup[key] = stage if lookup.get(key, stage) == stage else None
    for name, target in amap["aliases"].items():
        if isinstance(target, str) and target in stages:
            lookup[norm(name)] = target
    lookup.update({norm(s): s for s in stages})
    parents = {c: p for p in root.iter() for c in p}
    used, applications = set(), []

    def stage_of(e):
        names = role_keys(e) + [e.get("data-stage-id"), e.get("data-node-id"), e.get("data-icon")]
        if kind(e) == "text":
            s = "".join(e.itertext()).strip()
            names.extend((s, style["terms"].get(s)))
        if kind(e) in ("image", "use"):
            names.append(Path(e.get("href", e.get(XL, ""))).stem.lstrip("#"))
        for key in filter(None, names):
            for k in (key, re.sub(r"^(?:icon|stage|node|asset)[\s_-]+|[\s_-]+icon$", "", key, flags=re.I)):
                if lookup.get(norm(k)):
                    return lookup[norm(k)]

    def place(stage, slot, bounds, decoration=False):
        if slot in used or slot not in parents or not bounds or min(bounds[2:]) <= 0:
            return False
        ref = stages[stage]
        data = amap["assets"].get(ref)
        if not data:
            return False
        parent = parents[slot]
        icon = icon_instance(data, stage, ref, len(applications), bounds)
        i = list(parent).index(slot)
        if decoration:
            icon.set("data-g01-decoration", "true")
            parent.insert(i + 1, icon)
        else:
            for key, value in slot.items():
                if key in ("transform", "id", "class", "opacity", "clip-path", "role") or key.startswith(("data-", "aria-")):
                    icon.set(key, value)
            icon.tail = slot.tail
            parent.remove(slot)
            parent.insert(i, icon)
        used.add(slot)
        applications.append({"figure": source, "stage": stage, "asset": ref, "sha256": data["sha256"]})
        return True

    def visit(e, inherited=None):
        t = kind(e)
        if t in ("defs", "marker", "symbol", "clipPath", "mask", "pattern"):
            return
        stage = stage_of(e) or inherited
        if not stage and t == "g":
            hits = {stage_of(c) for c in e if kind(c) == "text"} - {None}
            if len(hits) == 1:
                stage = next(iter(hits))
        icon_shape = any(re.search(r"(?:^|[-_])(icon|asset|placeholder)(?:[-_]|$)", n, re.I) for n in role_keys(e))
        if stage and (t in ("image", "use") or t in GEOMETRY and (icon_shape or e.get("data-asset"))):
            bounds = box(e)
            if t == "use" and min(bounds[2:]) <= 0:
                target = e.get("href", e.get(XL, "")).lstrip("#")
                symbol = next((s for s in root.iter() if s.get("id") == target), None)
                if symbol is not None:
                    bounds = bounds[:2] + viewport(symbol)[2:]
            if not place(stage, e, bounds):
                notes.append(f"{source}: check icon bounds for {stage}")
            return
        start = len(applications)
        for child in list(e):
            visit(child, stage)
        if t in ("svg", "g") and (len(applications) == start or not stage):
            frames = [f for f in e if kind(f) in ("rect", "circle", "ellipse") and f not in used
                      and not f.get("data-g01-background") and box(f) != viewport(root)]
            labels = [c for c in e if kind(c) == "text"]
            for label in labels:
                tx, ty = number(label.get("x")), number(label.get("y"))
                marked = [f for f in frames if stage_of(f) and box(f)[0] <= tx <= box(f)[0]+box(f)[2]
                          and box(f)[1] <= ty <= box(f)[1]+box(f)[3]]
                key = stage_of(label) or (stage if len(labels) == 1 else None)
                if not key and len(marked) == 1:
                    key = stage_of(marked[0])
                if not key:
                    continue
                free = [(frame, spare_box(frame, label, number(style["font_size"], 16))) for frame in frames]
                matches = [(f, b) for f, b in free if b and f not in used]
                if len(matches) == 1:
                    place(key, *matches[0], decoration=True)
                elif not any(a["stage"] == key for a in applications[start:]):
                    notes.append(f"{source}: locate a free icon slot for {key}")
            for frame in frames:
                key = stage_of(frame) or (stage if len(frames) == 1 else None)
                if not key or frame in used or frame.get("transform"):
                    continue
                x, y, w, h = box(frame)
                if min(w, h) < 12 or any(x <= number(c.get("x")) <= x+w and
                                        y <= number(c.get("y")) <= y+h for c in labels):
                    continue
                if any(c is not frame and kind(c) in ("image", "use", "svg", "g", "path") and
                       (stage_of(c) == key or c.get("data-g01-asset") == key or stage == key) for c in e):
                    continue
                side = .72 * min(w, h)
                place(key, frame, (x+(w-side)/2, y+(h-side)/2, side, side), decoration=True)
    visit(root)
    amap["applications"].extend(applications)
    return [a["stage"] for a in applications]


def local_images(svg, source, root, notes):
    """Embed local dependencies so moving an output doesn't break the figure."""
    parents = {c: p for p in svg.iter() for c in p}
    for i, e in enumerate(parents):
        if kind(e) not in ("use", "image"):
            continue
        href = e.get("href", e.get(XL, ""))
        if not href or href.startswith(("#", "data:")):
            continue
        path = (source.parent / href).resolve()
        mime = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".svg": "svg+xml"}.get(path.suffix.lower())
        if kind(e) == "image" and mime == "svg+xml" and below(path, root) and path.is_file():
            data = {"svg": path.read_text(encoding="utf-8-sig")}
            nested = icon_instance(data, path.stem, path.name, f"local_{i}", box(e))
            for key, value in e.items():
                if key not in ("href", XL):
                    nested.set(key, value)
            nested.tail = e.tail
            parent = parents[e]
            parent.insert(list(parent).index(e), nested)
            parent.remove(e)
        elif kind(e) == "image" and mime and below(path, root) and path.is_file():
            value = "data:image/" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode("ascii")
            e.set(XL, value)
            e.attrib.pop("href", None)
        else:
            notes.append(f"{source.name}: unresolved external {kind(e)}")


def native_objects(svg, source):
    """Index original node drawings when a case provides no external icon library."""
    entries = []
    for el in svg.iter():
        names = role_keys(el)
        if not names or not (kind(el) == "g" or kind(el) in GEOMETRY):
            continue
        stage = pick(el.attrib, "data-stage", "data-stage-id", "data-node", "data-object")
        if not stage and not any(re.match(r"^(stage|node|object)(\b|[_0-9])", n, re.I) for n in names):
            continue
        shapes = [s for s in el.iter() if kind(s) in GEOMETRY and kind(s) not in ("line", "polyline")]
        if not shapes:
            continue
        frame = shapes[0]
        entries.append({"stage": stage or el.get("id") or names[0], "source": source,
                        "id": el.get("id"), "geometry": kind(frame),
                        "style": {k: frame.get(k) for k in ("fill", "stroke", "stroke-width") if frame.get(k)}})
    return entries


def choose_figures(svgs, skip, selected, root, case):
    candidates = [p for p in svgs if p not in skip]
    if selected:
        return [p for p in candidates if p.relative_to(root).as_posix() in selected or p.name in selected]
    declared = pick(case, "series", "figures", "source_figures", "input_figures", default=[])
    if isinstance(declared, list):
        names = [s if isinstance(s, str) else scalar(s, "file", "source", "path", "input") for s in declared]
        matches = [p for p in candidates if p.name in names or p.relative_to(root).as_posix() in names]
        if matches and len(matches) == len(declared):
            return matches
    ignored = {"assets", "icons", "references", "reference", "refs", "templates", "logos"}
    candidates = [p for p in candidates if not ignored.intersection(q.lower() for q in p.relative_to(root).parts[:-1])
                  and not re.match(r"^(?:ref(?:erence)?|style|icon|logo|asset)(?:[-_]|$)",
                                   p.stem, re.I)]
    return candidates


def output_path(value, out):
    rel = value.replace("\\", "/")
    if rel.startswith("/app/output/"):
        rel = rel[len("/app/output/"):]
    path = (out / rel).resolve()
    if below(path, out):
        return path
    raise ValueError("outside output")


def target_paths(contract, out, figures, notes):
    groups = {".svg": [], ".png": [], ".json": []}
    for file in required_files(contract):
        try:
            p = output_path(file, out)
        except ValueError:
            notes.append("Check requested output location")
            continue
        if p.suffix.lower() in groups and p.name != "result.json" and p not in groups[p.suffix.lower()]:
            groups[p.suffix.lower()].append(p)
    paths = {".svg": {}, ".png": {}}
    for ext, table in paths.items():
        remaining = groups[ext].copy()
        for index, figure in enumerate(figures):
            matched = [p for p in remaining if norm(figure.stem) in norm(p.stem)]
            if len(matched) == 1:
                table[figure] = matched[0]
                remaining.remove(matched[0])
        rest = [p for p in figures if p not in table]
        if remaining and len(remaining) == len(rest):
            table.update(zip(rest, remaining))
        elif remaining:
            notes.append("Review unmatched filenames in contract: " + str([p.name for p in remaining]))
        for i, source in enumerate(rest, 1):
            if source not in table:
                path = out / (source.stem + ext)
                if path in table.values():
                    path = out / (source.stem + "_" + str(i) + ext)
                table[source] = path
    for key, default in [("style", "style_config.json"), ("asset", "assets_map.json")]:
        paths[key] = next((p for p in groups[".json"] if key in p.stem.lower()), out / default)
    return paths


def render_preview(svg_path, png_path, scale=2.0):
    """Render a self-contained SVG in memory, saving only a complete preview."""
    import io
    import re
    import shutil
    import struct
    import subprocess

    try:
        root = ET.parse(svg_path).getroot()
        for el in root.iter():
            if el.tag.split("}")[-1] in {"script", "foreignObject"}:
                raise ValueError("active content")
            for key, val in el.attrib.items():
                if key.split("}")[-1] in {"href", "src", "base"} and not re.match(
                        r"^(?:#|data:image/(?:png|jpeg|gif|webp);base64,)", val.strip(), re.I):
                    raise ValueError("external resource")
            for css in [*el.attrib.values(), el.text if el.tag.endswith("style") else ""]:
                if re.search(r"@import|url\s*\((?!\s*['\"]?#)", css or "", re.I):
                    raise ValueError("external CSS")
        box = [float(x) for x in root.get("viewBox", "").replace(",", " ").split()]

        def length(name, default):
            value = re.fullmatch(r"\s*([0-9.]+)(px|mm|cm|in|pt|pc)?\s*", root.get(name, ""))
            units = {"mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "pt": 4 / 3, "pc": 16}
            return float(value[1]) * units.get(value[2], 1) if value else default

        w = length("width", box[2] if box else 300)
        h = length("height", box[3] if box else 150)
        if not box:
            root.set("viewBox", f"0 0 {w} {h}")
        root.set("width", str(w))
        root.set("height", str(h))
        zoom = min(max(scale, 1200 / max(w, h)), 8192 / max(w, h), (24000000 / (w*h))**0.5)
        width, height = (max(1, round(v * zoom)) for v in (w, h))
        data = ET.tostring(root, encoding="utf-8")
    except Exception as exc:
        return "", [f"Cannot safely rasterize {Path(svg_path).name} ({type(exc).__name__})"]

    def cli(*cmd):
        if not shutil.which(cmd[0]):
            raise ImportError
        return subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True, timeout=35).stdout

    def convert(name, notes):
        if name == "cairosvg":
            import cairosvg
            return cairosvg.svg2png(bytestring=data, output_width=width, output_height=height)
        if name == "rsvg-convert":
            return cli(name, "-w", str(width), "-h", str(height))
        if name == "inkscape":
            return cli(name, "--pipe", "--export-type=png", "--export-filename=-",
                       f"--export-width={width}", f"--export-height={height}")
        if name == "resvg_py":
            import resvg_py
            return resvg_py.svg_to_bytes(svg_string=data.decode(), width=width, height=height)
        if name == "Pillow":
            return _render_pillow(root, width, height, notes)
        import pymupdf
        notes.add("MuPDF preview: check nested icons, text and arrowheads.")
        with pymupdf.open(stream=data, filetype="svg") as doc:
            page = doc[0]
            m = pymupdf.Matrix(width / page.rect.width, height / page.rect.height)
            return page.get_pixmap(matrix=m, alpha=True).tobytes("png")

    failures = []
    for renderer in ("cairosvg", "rsvg-convert", "inkscape", "resvg_py", "Pillow", "pymupdf"):
        notes = set()
        try:
            png = convert(renderer, notes)
            if not png.startswith(b"\x89PNG\r\n\x1a\n") or png[-8:-4] != b"IEND":
                raise ValueError("incomplete PNG")
            if any(abs(a-b) > 1 for a, b in zip(struct.unpack(">II", png[16:24]), (width, height))):
                raise ValueError("wrong size")
            try:
                from PIL import Image
                with Image.open(io.BytesIO(png)) as im:
                    if not im.getbbox() or im.convert("RGBA").getcolors(1):
                        raise ValueError("empty render")
            except ImportError:
                pass
            Path(png_path).parent.mkdir(parents=True, exist_ok=True)
            Path(png_path).write_bytes(png)
            return renderer, sorted(notes)
        except ImportError:
            continue
        except Exception as exc:
            failures.append(f"{renderer}: {type(exc).__name__}")
    return "", ["No usable PNG renderer", *failures]


def _render_pillow(root, width, height, notes):
    """Offline fallback for flow diagrams with inline presentation attributes."""
    import base64
    import io
    import math
    import re
    from functools import lru_cache
    from PIL import Image, ImageColor, ImageDraw, ImageFont

    ss = 2 if width * height < 4000000 else 1
    canvas = Image.new("RGBA", (width * ss, height * ss))
    draw = ImageDraw.Draw(canvas)
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}
    rules = css_rules(root)
    number = r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?"

    def nums(value):
        return [float(n) for n in re.findall(number, str(value))]

    def compose(m, n):
        a, b, c, d, e, f = m
        p, q, r, s, t, u = n
        return a*p+c*q, b*p+d*q, a*r+c*s, b*r+d*s, a*t+c*u+e, b*t+d*u+f

    def shift(x=0, y=0):
        return 1, 0, 0, 1, x, y

    def rotate(angle, x=0, y=0):
        c, s = math.cos(angle), math.sin(angle)
        return c, s, -s, c, x-c*x+s*y, y-s*x-c*y

    def viewport(e, w, h):
        x, y, a, b = nums(e.get("viewBox")) or [0, 0, w, h]
        sx, sy = w/a, h/b
        rule = e.get("preserveAspectRatio", "xMidYMid meet")
        if rule != "none":
            sx = sy = (max if "slice" in rule else min)(sx, sy)
        dx = 0 if "xMin" in rule else 1 if "xMax" in rule else .5
        dy = 0 if "YMin" in rule else 1 if "YMax" in rule else .5
        return sx, 0, 0, sy, (w-a*sx)*dx-x*sx, (h-b*sy)*dy-y*sy

    @lru_cache(maxsize=128)
    def font(family, size, bold, cjk):
        family = family.split(",")[0].strip(" '\"")
        aliases = {"arial": "arial", "times new roman": "times", "calibri": "calibri",
                   "sans-serif": "arial", "courier new": "cour", "serif": "times"}
        stem = aliases.get(family.lower())
        choices = ["msyhbd.ttc" if bold else "msyh.ttc", "NotoSansCJK-Regular.ttc",
                   "simsun.ttc", "wqy-zenhei.ttc"] if cjk else []
        if stem:
            choices.append(stem + ("bd" if bold else "") + ".ttf")
        elif re.fullmatch(r"[\w -]+", family):
            choices.append(family.replace(" ", "") + ("-Bold" if bold else "") + ".ttf")
        for name in choices:
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                pass
        try:
            from matplotlib.font_manager import findfont, FontProperties
            prop = FontProperties(family=[family], weight="bold" if bold else "normal")
            return ImageFont.truetype(findfont(prop, fallback_to_default=False), size)
        except Exception:
            for name in ["DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", "arial.ttf"]:
                try:
                    return ImageFont.truetype(name, size)
                except OSError:
                    pass
            return ImageFont.load_default()

    def paths(d):
        """Flatten curves in local coordinates before applying the element transform."""
        try:
            from fontTools.svgLib.path import parse_path
            from fontTools.pens.recordingPen import RecordingPen
            pen = RecordingPen()
            parse_path(d, pen)
            points = []
            for op, args in pen.value:
                if op in ("moveTo", "lineTo"):
                    points.append(args[0])
                elif op in ("curveTo", "qCurveTo"):
                    controls = [points[-1], *args]
                    for i in range(1, 21):
                        row = controls
                        while len(row) > 1:
                            row = [tuple(a + (b-a)*i/20 for a, b in zip(p, q))
                                   for p, q in zip(row, row[1:])]
                        points.append(row[0])
                elif points:
                    yield points
                    points = []
        except ImportError:
            parts = iter(re.findall(r"[A-Za-z]|" + number, d))
            x = y = 0
            cmd, points = "", []
            for part in parts:
                if part.isalpha():
                    cmd = part
                    if cmd.upper() == "Z":
                        if points:
                            x, y = points[0]
                            points.append((x, y))
                        continue
                    part = next(parts)
                if cmd.upper() not in {"M", "L", "H", "V"}:
                    raise ValueError("complex path needs fontTools")
                if cmd.upper() == "M":
                    if points:
                        yield points
                    points, cmd = [], "l" if cmd == "m" else "L"
                if cmd.upper() != "V":
                    x = (x if cmd.islower() else 0) + float(part)
                if cmd.upper() != "H":
                    y = (y if cmd.islower() else 0) + float(part if cmd.upper() == "V" else next(parts))
                points.append((x, y))
            if points:
                yield points

    def paint(e, m, parent, depth=0, ref=False):
        tag = e.tag.split("}")[-1]
        if depth > 48:
            raise ValueError("cyclic reference")
        if tag in {"defs", "style", "title", "desc", "metadata"} or (
                tag in {"marker", "symbol", "clipPath", "mask", "pattern"} and not ref):
            return
        s = computed(e, parent, rules)
        if s.get("display") == "none" or s.get("visibility") == "hidden":
            return
        if any(s.get(key, "none") != "none" for key in ("mask", "filter", "clip-path")):
            notes.add("Pillow preview approximates masking or effects.")

        def n(key, default=0):
            raw = str(s.get(key, ""))
            value = (nums(raw) or [default])[0]
            if raw.endswith("%"):
                vw, vh = parent.get("_size", (100, 100))
                base = (vw if key in {"x", "cx", "width", "x1", "x2", "rx", "dx"} else
                        vh if key in {"y", "cy", "height", "y1", "y2", "ry", "dy"} else
                        math.hypot(vw, vh)/math.sqrt(2) if key in {"r", "stroke-width"} else 1)
                return value*base/100
            if raw.endswith("em") and key != "font-size":
                return value*n("font-size", 16)
            return value*4/3 if raw.endswith("pt") else value

        def color(key, default):
            v = s.get(key, default)
            if v in ("none", "transparent"):
                return None
            if v == "currentColor":
                v = s.get("color", "black")
            if v.startswith("url("):
                notes.add("Pillow preview approximates gradient and pattern fills.")
                v = s.get("color", "#888888")
            r, g, b, a = ImageColor.getcolor(v, "RGBA")
            return r, g, b, round(a*n("opacity", 1)*n(key+"-opacity", 1))

        x, y, w, h = map(n, ("x", "y", "width", "height"))
        for op, seq in re.findall(r"(\w+)\(([^)]*)\)", e.get("transform", "")):
            v = nums(seq)
            if op == "translate":
                t = shift(*v)
            elif op == "scale":
                t = v[0], 0, 0, v[-1], 0, 0
            elif op == "rotate":
                t = rotate(math.radians(v[0]), *v[1:])
            elif op == "matrix":
                t = v
            else:
                raise ValueError("unsupported transformation")
            m = compose(m, t)
        inherit = {k: v for k, v in s.items() if k.startswith(("fill", "stroke", "font", "marker-", "text-"))
                   or k in ("color", "opacity", "dominant-baseline", "_size")}
        if tag in {"svg", "symbol", "g", "marker", "a", "switch"}:
            if tag in {"svg", "symbol", "marker"}:
                box = nums(e.get("viewBox"))
                inherit["_size"] = box[2:] if box else (w, h)
                if tag == "svg" and e is not root:
                    m = compose(m, shift(x, y))
                    if box:
                        m = compose(m, viewport(e, w or box[2], h or box[3]))
            for child in e:
                paint(child, m, inherit, depth+1)
            return
        href = e.get("href") or e.get("{http://www.w3.org/1999/xlink}href", "")
        if tag == "use":
            original = ids[href[1:]]
            m = compose(m, shift(x, y))
            if original.tag.endswith("symbol") and w and h:
                m = compose(m, viewport(original, w, h))
            paint(original, m, inherit, depth+1, True)
            return
        a, b, c, d, tx, ty = m

        def xy(x, y):
            return x*a+y*c+tx, x*b+y*d+ty

        factor = math.hypot(c, d)
        sw = n("stroke-width", 1)
        fill, stroke = color("fill", "black"), color("stroke", "none")
        if tag == "text":
            text = "".join(e.itertext())
            if len(e):
                notes.add("Pillow combines text spans on one baseline.")
            bold = s.get("font-weight") in {"bold", "600", "700", "800", "900"}
            font_size = max(1, min(2048, round(factor*n("font-size", 16))))
            f = font(s.get("font-family", "Arial"), font_size, bold, bool(re.search(r"[\u3000-\u9fff]", text)))
            anchor = {"middle": "m", "end": "r"}.get(s.get("text-anchor"), "l")
            anchor += "m" if s.get("dominant-baseline") in ("middle", "central") else "s"
            if fill:
                pos = xy(x+n("dx"), y+n("dy"))
                layer = canvas if not b else Image.new("RGBA", canvas.size)
                ImageDraw.Draw(layer).text(pos, text, font=f, fill=fill, anchor=anchor)
                if b:
                    canvas.alpha_composite(layer.rotate(-math.degrees(math.atan2(b, a)), center=pos))
            return
        if tag == "image" and href.startswith("data:image/"):
            with Image.open(io.BytesIO(base64.b64decode(href.split(",", 1)[1]))) as img:
                thumb = img.convert("RGBA").resize((round(w*math.hypot(a, b)), round(h*factor)))
                canvas.alpha_composite(thumb, tuple(map(round, xy(x, y))))
            return
        if tag == "path":
            groups = paths(e.get("d", ""))
        elif tag == "line":
            groups = [[(n("x1"), n("y1")), (n("x2"), n("y2"))]]
            fill = None
        elif tag in {"polyline", "polygon"}:
            coords = iter(nums(e.get("points")))
            pts = list(zip(coords, coords))
            groups = [pts + pts[:1] if tag == "polygon" else pts]
        elif tag in {"rect", "circle", "ellipse"}:
            if tag == "rect":
                rx, ry = min(w/2, n("rx", n("ry"))), min(h/2, n("ry", n("rx")))
            else:
                rx, ry = n("rx", n("r")), n("ry", n("r"))
                x, y, w, h = n("cx")-rx, n("cy")-ry, 2*rx, 2*ry
            pts = []
            centers = [(x+w-rx, y+h-ry), (x+rx, y+h-ry), (x+rx, y+ry), (x+w-rx, y+ry)]
            for j, (cx, cy) in enumerate(centers):
                for i in range(17 if rx and ry else 1):
                    t = math.pi*(j/2+i/32)
                    pts.append((cx+rx*math.cos(t), cy+ry*math.sin(t)))
            groups = [pts + pts[:1]]
        else:
            if tag not in {"linearGradient", "radialGradient"}:
                notes.add("Pillow preview skipped unsupported SVG element " + tag)
            return
        for points in groups:
            if len(points) < 2:
                continue
            line = [xy(*p) for p in points]
            if fill and len(line) > 2:
                draw.polygon(line, fill)
            if stroke and sw > 0:
                thickness = max(1, round(sw*factor))
                dash = [max(.25, i*factor) for i in nums(s.get("stroke-dasharray"))]
                if not dash:
                    draw.line(line, stroke, thickness, joint="curve")
                else:
                    if len(dash) % 2:
                        dash *= 2
                    phase, offset = 0, n("stroke-dashoffset")*factor % sum(dash)
                    while offset >= dash[phase]:
                        offset -= dash[phase]
                        phase = (phase + 1) % len(dash)
                    budget = 100000
                    for (x0, y0), (x1, y1) in zip(line, line[1:]):
                        dx, dy = x1-x0, y1-y0
                        length, pos = math.hypot(dx, dy), 0
                        while pos < length:
                            budget -= 1
                            if not budget:
                                raise ValueError("dash complexity")
                            end = min(length, pos+dash[phase]-offset)
                            if phase % 2 == 0:
                                draw.line([(x0+dx*u/length, y0+dy*u/length) for u in (pos, end)],
                                          stroke, thickness)
                            offset += end-pos
                            if offset >= dash[phase]-1e-9:
                                offset, phase = 0, (phase+1) % len(dash)
                            pos = end
            for side, pos, p, q in (("end", -1, -2, -1), ("start", 0, 0, 1)):
                match = re.search(r"#([^\s)'\"]+)", s.get("marker-"+side, ""))
                if not match:
                    continue
                marker = ids[match[1]]
                mw, mh = float(marker.get("markerWidth", 3)), float(marker.get("markerHeight", 3))
                angle = marker.get("orient", "0")
                radians = (math.atan2(points[q][1]-points[p][1], points[q][0]-points[p][0])
                           if angle.startswith("auto") else math.radians(float(angle)))
                if side == "start" and angle == "auto-start-reverse":
                    radians += math.pi
                mult = sw if marker.get("markerUnits") != "userSpaceOnUse" else 1
                mx, my, bw, bh = nums(marker.get("viewBox")) or [0, 0, mw, mh]
                k = mult*min(mw/bw, mh/bh)
                mat = compose(m, shift(*points[pos]))
                for t in [rotate(radians), (k, 0, 0, k, 0, 0),
                          shift(-float(marker.get("refX", 0)), -float(marker.get("refY", 0)))]:
                    mat = compose(mat, t)
                paint(marker, mat, {}, depth+1, True)

    paint(root, viewport(root, *canvas.size), {})
    out = io.BytesIO()
    if ss > 1:
        canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    canvas.save(out, "PNG")
    return out.getvalue()


def contract_result(case, figures, paths, style, amap, changes, notes, incomplete):
    """Populate known output fields from real artifacts, flag case-specific semantics for review."""
    from verify_delivery import field_specs
    contract = case.get("output_contract", {})
    result = {"case_id": case.get("case_id"), "status": "partial" if incomplete else "success",
              "figures": figures, "style_config": paths["style"].as_posix(),
              "assets_map": paths["asset"].as_posix(), "changes": changes,
              "limitations": list(dict.fromkeys(notes)), "uncertainties": []}
    specs = dict(field_specs(contract))
    status_spec = obj(specs.get("status"))
    choices = status_spec.get("enum")
    if isinstance(choices, list) and choices:
        allowed = ("partial", "incomplete", "failed", "error") if incomplete else ("success", "ok", "completed", "complete")
        result["status"] = next((s for s in choices if str(s).lower() in allowed), result["status"])
    files = [r[ext] for r in figures for ext in ("svg", "png") if r.get(ext)]
    checks = [{"id": r["id"], **r["checks"]} for r in figures]
    aliases = {"outputfiles": files + [result["style_config"], result["assets_map"]],
               "files": files + [result["style_config"], result["assets_map"]],
               "figurecount": len(figures), "seriescount": len(figures), "numfigures": len(figures),
               "warnings": notes, "notes": notes, "sources": [r["source"] for r in figures],
               "terms": style["terms"], "termmap": style["terms"], "palette": style["palette"],
               "assetusage": amap["applications"], "stagetoasset": amap["stage_to_asset"],
               "checks": checks, "validation": checks, "preservationchecks": checks,
               "nodecounts": {r["id"]: r["node_count"] for r in figures},
               "orientations": {r["id"]: r["orientation"] for r in figures},
               "renderers": sorted({r["renderer"] for r in figures if r["renderer"]}),
               "summary": f"Styled {len(figures)} SVGs, rendered {sum(bool(r.get('png')) for r in figures)} PNGs."}
    pending = set()

    def resolve(name, spec, rows):
        k = norm(name)
        typ = obj(spec).get("type", spec if isinstance(spec, str) else None)
        if k in aliases:
            return aliases[k]
        if k in ("resultfile", "resultpath", "resultjson"):
            return "result.json"
        if "asset" in k or "mapping" in k or "iconmap" in k:
            if typ == "array":
                return amap["applications"] or amap.get("source_objects", [])
            return amap if typ == "object" else result["assets_map"]
        if "style" in k and not any(w in k for w in ("figure", "svg", "image", "series")):
            return style if typ == "object" else result["style_config"]
        if "change" in k or "editlog" in k:
            return changes
        if "limit" in k or "issue" in k:
            return notes
        if "uncertain" in k:
            return result["uncertainties"]
        for ext, keys in [("png", ("png", "preview")), ("svg", ("svg", "editable", "vector"))]:
            if any(key in k for key in keys):
                values = [r[ext] for r in rows if r.get(ext)]
                if typ == "object":
                    return {r["id"]: r[ext] for r in rows if r.get(ext)}
                if typ == "string" or k.endswith(("path", "file")):
                    return values[0] if len(values) == 1 else values
                return values
        if any(part in k for part in ("series", "figure", "output", "artifact", "image", "deliverable")):
            if obj(obj(spec).get("items")).get("type") == "string":
                return files
            if typ == "object":
                return {r["id"]: r for r in rows}
            return rows
        pending.add(name)
        return None

    for name in required_fields(contract):
        spec = specs.get(name, {})
        if name not in result or (name in ("style_config", "assets_map", "figures")
                                   and obj(spec).get("type") in ("object", "array")):
            result[name] = resolve(name, spec, figures)
        if result[name] is figures:
            item = obj(spec).get("items", {})
            keys = required_fields(item) + [f.split(".", 1)[1] for f in specs
                                            if f.startswith((name + "[].", name + "."))]
            for r in figures:
                for key in keys:
                    if key in r:
                        continue
                    k = norm(key)
                    if k in ("figureid", "name", "key", "panelid"):
                        r[key] = r["id"]
                    elif k.startswith(("input", "source", "original")):
                        r[key] = r["source"]
                    elif k in ("file", "path", "outputpath") or "svg" in k:
                        r[key] = r["svg"]
                    elif "png" in k or "preview" in k:
                        r[key] = r.get("png")
                    elif "asset" in k:
                        r[key] = r["stages"]
                    else:
                        pending.add(name + "[]." + key)
    if pending:
        result["uncertainties"].append("Review case-specific fields: " + ", ".join(sorted(pending)))
    return result


def run(args):
    root, out, work = args.input.resolve(), args.out.resolve(), args.work.resolve()
    if out == root or work == root or below(out, root) or below(work, root) or not root.is_dir():
        raise ValueError("Use an existing input and a separate output directory")
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    all_files = sorted((p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and below(p, root)),
                       key=lambda p: (len(p.parts), p.as_posix()))

    def find(*names):
        return next((p for name in names for p in all_files if p.name.lower() == name), None)

    notes, changes, figures = [], [], []
    case = obj(read_json(root / "case.json", notes))
    style_file = args.style or find("style_config.json", "style.json")
    map_file = args.assets_map or find("assets_map.json")
    style = make_style(obj(read_json(style_file, notes)) or obj(case.get("style")))
    style["terms"].update(terms_table(args.terms or find("terms.csv"), notes))
    svgs = [p for p in all_files if p.suffix.lower() == ".svg"]
    amap, skip = build_assets(read_json(map_file, notes) or case.get("assets_map", {}),
                              map_file, root, svgs, notes)
    selected = choose_figures(svgs, skip, args.figure, root, case)
    paths = target_paths(case.get("output_contract", {}), out, selected, notes)
    write_json(paths["style"], style)
    for source in selected:
        rel = source.relative_to(root).as_posix()
        change = {"source": rel, "terms": []}
        try:
            svg = xml_root(source.read_bytes())
            before = svg_info(source)
            stages = apply_assets(svg, amap, style, rel, notes)
            local_images(svg, source, root, notes)
            restyle(svg, style, change, notes)
            if not amap["stage_to_asset"]:
                amap.setdefault("source_objects", []).extend(native_objects(svg, rel))
            path, preview = paths[".svg"][source], paths[".png"][source]
            path.parent.mkdir(parents=True, exist_ok=True)
            if not below(path, out) or not below(preview, out):
                raise ValueError("outside output")
            ET.ElementTree(svg).write(path, encoding="utf-8", xml_declaration=True)
            after = svg_info(path)
            change["stages"] = stages
            checks = {k: before[k] == after[k] for k in ("node_count", "orientation", "viewBox")}
            checks["label_numbers"] = ([re.findall(NUM, s) for s in before["texts"]] ==
                                       [re.findall(NUM, s) for s in after["texts"]])
            if not checks["label_numbers"]:
                notes.append(f"{rel}: inspect label count and numeric values")
            for k in ("node_count", "orientation", "viewBox"):
                if before[k] != after[k]:
                    notes.append(f"{rel}: check {k} ({before[k]} -> {after[k]})")
            renderer, issues = render_preview(path, preview)
            notes.extend(f"{rel}: {w}" for w in issues)
            row = {"id": source.stem, "source": rel, "svg": path.as_posix(),
                   "renderer": renderer, "node_count": after["node_count"], "node_basis": after["node_basis"],
                   "orientation": after["orientation"], "stages": stages, "checks": checks}
            if renderer:
                row["png"] = preview.as_posix()
            figures.append(row)
            changes.append(change)
        except Exception as exc:
            notes.append(f"{rel}: {type(exc).__name__} when processing figure")
    if not selected:
        notes.append("No source SVG selected. Check figure paths and the raster/model workflow.")
    if not amap["stage_to_asset"]:
        amap["reuse"] = "No external assets assigned. Preserve source geometry and use style_config roles."
    for stage in amap["stage_to_asset"]:
        if not any(a["stage"] == stage for a in amap["applications"]):
            notes.append("No matched slot in this batch: " + stage)
    write_json(paths["asset"], amap)
    incomplete = not figures or len(figures) < len(selected) or any(not f.get("png") for f in figures)
    result = contract_result(case, figures, paths, style, amap, changes, notes, incomplete)
    write_json(out / "result.json", result)
    print(json.dumps({"figures": len(figures), "previews": sum("png" in f for f in figures),
                      "notes": len(notes), "review": result["uncertainties"]}, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "out", "work"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("style", "assets-map", "terms"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--figure", action="append", help="Repeat with paths relative to input")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
