"""Layered, port-aware scientific diagram renderer. The source graph is immutable."""
import argparse
import json
import math
import re
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw

from inspect_diagram_case import FontBook, digest, inventory


NODE, EDGE, GROUP = 40, 31, 27
INK, STROKE, BAR = "#142e42", "#254b60", "#9e473d"


def blend(a, b, part):
    return tuple(round(x * (1-part) + y * part) for x, y in zip(a, b))


def swatches(source):
    colors = []
    for token in source + ["#c3def1", "#bbe5d6", "#f6d4ad", "#d9d0ee", "#f2c6cc"]:
        rgb = tuple(bytes.fromhex(token[1:]))
        if max(rgb)-min(rgb) < 12 or sum(rgb)/3 < 78:
            continue
        # Lighten saturated samples, keeping the hue of the source diagram.
        rgb = blend(rgb, (255,)*3, max(0, 1-55/(255-min(rgb))))
        if all(math.dist(rgb, c) > 24 for c in colors):
            colors.append(rgb)
    return colors


def wrap(book, text, size, limit):
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in re.findall(r"[a-zA-Z0-9_+/%.−&'‑₀-₉⁰¹²³⁴-⁹α-ωΑ-Ω-]+|\s+|.", paragraph):
            if line and book.width(line + word, size) > limit and word not in "、，。)）]":
                lines.append(line.rstrip())
                line = ""
            if line or word.strip():
                line += word
        lines.append(line.rstrip())
    return lines


def layers(nodes, edges):
    """Kahn ordering with deterministic cycle breaks for placement only."""
    prev, following = defaultdict(set), defaultdict(set)
    directed = {e[k] for e in edges if e["kind"] in ("arrow", "inhibit") for k in ("source", "target")}
    for e in edges:
        a, b = e["source"], e["target"]
        if e["kind"] in ("both", "line") and a in directed and b in directed:
            # A lateral interaction is not an extra causal step.
            continue
        if a != b:
            following[a].add(b)
            prev[b].add(a)
    left, rank = list(nodes), {}
    while left:
        ready = [v for v in left if prev[v] <= rank.keys()]
        if not ready:
            ready = [min(left, key=lambda v: (len(prev[v]-rank.keys()), -len(following[v])))]
        for v in ready:
            rank[v] = 1 + max((rank[u] for u in prev[v] if u in rank), default=-1)
            left.remove(v)
    explicit = [n["level"] for n in nodes.values() if n["level"] is not None]
    if explicit:
        names = list(dict.fromkeys(map(str, explicit)))
        for v, n in nodes.items():
            if n["level"] is not None:
                s = str(n["level"])
                rank[v] = float(s) if re.fullmatch(r"-?\d+(?:\.\d+)?", s) else names.index(s)
    rows = [[v for v in nodes if rank[v] == k] for k in sorted(set(rank.values()))]
    # Alternating barycentric sweeps keep fan-in and fan-out branches ordered.
    groups = list(dict.fromkeys(n["group"] for n in nodes.values()))
    for i in range(6):
        coords = {v: (j+.5)/len(row) for row in rows for j, v in enumerate(row)}
        neighbors = following if i % 2 else prev

        def order(v):
            adj = sorted(neighbors[v])
            mean = sum(coords[u] for u in adj)/len(adj) if adj else coords[v]
            return groups.index(nodes[v]["group"]), mean

        for row in (reversed(rows) if i % 2 else rows):
            row.sort(key=order)
            coords.update({v: (j+.5)/len(row) for j, v in enumerate(row)})
    return rows


def place(nodes, edges, rows, book, vertical, aspect):
    # Work in (cross-flow, flow) coordinates. Transpose geometry, never text.
    span = max(map(len, rows))
    gap = 64
    for e in edges:
        if any(e["source"] in row and e["target"] in row for row in rows):
            need = book.width(e["label"], EDGE) if vertical else (54 if e["label"] else 0)
            gap = max(gap, 112, min(300, need+48))
    degree = defaultdict(int)
    for edge in edges:
        for k in ("source", "target"):
            degree[edge[k]] += 1
    sizes, groups = [], defaultdict(list)
    for i, row in enumerate(rows):
        widths, heights = [], []
        for v in row:
            n = nodes[v]
            group = n["group"]
            groups[group].append(i)
            limit = (224 if len(row) >= 3 else 316 if len(row) == 2 else 480) if vertical else 340
            n["lines"] = wrap(book, n["label"], NODE, limit)
            n["heading"] = group if group and group != n["label"] else ""
            width = max([book.width(s, NODE) for s in n["lines"]] + [book.width(n["heading"], GROUP)])
            widths.append(max(190, width+76))
            heights.append(max(126, 62+len(n["lines"])*54) + (52 if n["heading"] else 0))
        cross, depth = (max(widths), max(heights)) if vertical else (max(heights), max(widths))
        cross = max(cross, 24 + 43*max(degree[v] for v in row))
        sizes.append((cross, depth))
    # Align repeated groups into lanes when each group occurs once per layer.
    lanes = list(groups) if ("" not in groups and len(groups) == span and
                             all(len(t) == len(set(t)) for t in groups.values())) else []
    breadth = max((c+gap)*len(row)-gap for row, (c, _) in zip(rows, sizes))
    if lanes:
        breadth = max(breadth, (max(c for c, _ in sizes)+gap)*len(lanes)-gap)
    gap_y = 172 if vertical else 195
    if any(e["label"] for e in edges):
        gap_y += 42
    if aspect:
        goal = (1/aspect if vertical else aspect)
    else:
        goal = 1.26 if span >= 3 else 1.38
    depth = sum(s[1] for s in sizes) + gap_y*(len(rows)-1)
    if len(rows) > 1 and breadth*goal > depth:
        extra = breadth*goal - depth
        # Give large fan-in diagrams some of the spare space inside the nodes.
        pad = min(extra*.42/len(rows), 110)
        sizes = [(c, d+pad) for c, d in sizes]
        gap_y += (extra-pad*len(rows))/(len(rows)-1)
    else:
        breadth = max(breadth, depth/(goal if aspect else 1.7))
    pos, y = {}, 0
    for row, (c, d) in zip(rows, sizes):
        stride = (breadth+gap)/(len(lanes) if lanes else len(row))
        for j, v in enumerate(row):
            k = lanes.index(nodes[v]["group"]) if lanes else j
            x = stride*(k+.5)-gap/2
            width = min(stride-gap, max(c, min(c*1.55, (stride-gap)*.85)))
            pos[v] = (x-width/2, y, x+width/2, y+d)
        y += d+gap_y
    return pos, gap_y


def midpoint(box):
    a, b, c, d = box
    return (a+c)/2, (b+d)/2


def bounds(p, q):
    return min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])


def intersects(a, b, pad=0):
    return a[0] < b[2]+pad and b[0] < a[2]+pad and a[1] < b[3]+pad and b[1] < a[3]+pad


def segments(path):
    return list(zip(path, path[1:]))


def compact(points):
    out = []
    for p in points:
        if out and p == out[-1]:
            continue
        if len(out) >= 2 and any(out[-2][i] == out[-1][i] == p[i] for i in (0, 1)):
            out.pop()
        out.append(p)
    return out


def ports(edges, pos):
    slots, ends = defaultdict(list), {}
    lateral = defaultdict(list)
    for i, e in enumerate(edges):
        a, b = e["source"], e["target"]
        ax, ay = midpoint(pos[a])
        bx, by = midpoint(pos[b])
        if ay == by and a != b and not any(ay == midpoint(p)[1] and
                min(ax, bx) < midpoint(p)[0] < max(ax, bx) for p in pos.values()):
            lateral[tuple(sorted((a, b)))].append(i)
            continue
        slots[a, 1 if ay <= by else -1].append((bx, i, 0))
        slots[b, -1 if ay < by else 1].append((ax, i, 1))
    for (v, side), items in slots.items():
        x1, y1, x2, y2 = pos[v]
        for j, (_, i, end) in enumerate(sorted(items)):
            x = (x1+x2)/2 + (j-(len(items)-1)/2)*(x2-x1-34)/len(items)
            y = (y1 if side < 0 else y2) + 4*side
            ends[i, end] = ((x, y), side)
    for indices in lateral.values():
        for j, i in enumerate(indices):
            a, b = pos[edges[i]["source"]], pos[edges[i]["target"]]
            side = 1 if a[0] < b[0] else -1
            y = midpoint(a)[1]+(j-(len(indices)-1)/2)*(a[3]-a[1]-32)/len(indices)
            ends[i, 0] = ((a[2 if side > 0 else 0]+4*side, y), 0)
            ends[i, 1] = ((b[0 if side > 0 else 2]-4*side, y), 0)
    return ends


def options(start, end, boxes, gap):
    """Try straight runs, offset elbows and multi-rank detours through clear gutters."""
    (s, sign), (t, back) = start, end
    x, y = s
    u, v = t
    if sign == 0:
        yield [s, t]
        return
    if sign != back and x == u:
        yield [s, t]
    if sign == back:
        for offset in (0.42, 0.66, 0.28, 0.8):
            row = y + gap*sign*offset
            yield [s, (x, row), (u, row), t]
        return
    if sign*(v-y) < gap+4:
        if x != u:
            for frac in (.5, .33, .67, .23, .77):
                row = y+(v-y)*frac
                yield [s, (x, row), (u, row), t]
        return
    lanes = {x, u, (x+u)/2}
    for l, top, r, bottom in boxes:
        if min(y, v) < top and bottom < max(y, v):
            lanes.update((l-32, r+32, l-74, r+74))
    for lane in sorted(lanes):
        for p, q in ((.5, .5), (.32, .32), (.68, .68), (.32, .68), (.68, .32)):
            ya, yb = y+sign*gap*p, v+back*gap*q
            yield compact([s, (x, ya), (lane, ya), (lane, yb), (u, yb), t])


def routing_cost(points, boxes, used):
    total = len(points)*38
    for a, b in segments(points):
        rect = bounds(a, b)
        flat = a[1] == b[1]
        total += math.dist(a, b)
        if any(intersects(rect, box, 16) for box in boxes):
            total += 1000000
        for old, parallel in used:
            if intersects(rect, old, 18):
                total += 16000 if flat == parallel else 430
    return round(total, 5)


def route(pos, edges, gap, warnings):
    ends = ports(edges, pos)
    used, paths = [], {}
    # Route the most constrained (short, adjacent) connections first.
    order = sorted(range(len(edges)), key=lambda i: math.dist(ends[i, 0][0], ends[i, 1][0]))
    for i in order:
        edge = edges[i]
        boxes = [b for v, b in pos.items() if v not in (edge["source"], edge["target"])]
        choices = options(ends[i, 0], ends[i, 1], boxes, gap)
        cost, path = min(((routing_cost(p, boxes, used), p) for p in choices), key=lambda item: item[0])
        if cost >= 1000000:
            warnings.append(f"复核第 {i+1} 条边的避障空间")
        elif cost >= 16000:
            warnings.append(f"复核第 {i+1} 条边是否靠近其他连线")
        paths[i] = path
        used.extend((bounds(a, b), a[1] == b[1]) for a, b in segments(path))
    return [paths[i] for i in range(len(edges))]


def edge_labels(edges, boxes, book, warnings):
    occupied = list(boxes)
    lines = [bounds(a, b) for e in edges for a, b in segments(e["points"])]
    aligned = defaultdict(list)
    for e in sorted(edges, key=lambda e: (-len(e["label"]), -len(e["points"]))):
        if not e["label"]:
            continue
        e["lines"] = wrap(book, e["label"], EDGE, 246)
        width = max(book.width(s, EDGE) for s in e["lines"])+16
        height = 42*len(e["lines"])+4
        candidates = []
        for j, (a, b) in enumerate(segments(e["points"])):
            flat = a[1] == b[1]
            length = math.dist(a, b)
            extra = length-(width if flat else height)
            axis = 0 if flat else 1
            key = (axis, a[axis])
            matched = [(z-a[axis])/(b[axis]-a[axis]) for z in aligned[key]]
            for f in [*matched, .5, .36, .64, .24, .76]:
                if not .18 <= f <= .82:
                    continue
                for side in ((-1, 1) if flat else (1, -1)):
                    x = (1-f)*a[0]+f*b[0] + (0 if flat else side*(width/2+14))
                    y = (1-f)*a[1]+f*b[1] + (side*(height/2+14) if flat else 0)
                    rect = (x-width/2, y-height/2, x+width/2, y+height/2)
                    cost = abs(f-.5)*100 - min(200, extra)*.18 + j*10 - (45 if f in matched else 0)
                    cost += 10000*sum(intersects(rect, b, 10) for b in occupied)
                    cost += 1000*sum(intersects(rect, b, 9) for b in lines)
                    candidates.append((cost, rect, key))
        cost, rect, key = min(candidates, key=lambda x: x[0])
        aligned[key].append(midpoint(rect)[key[0]])
        if cost >= 900:
            warnings.append(f"请核读边注「{e['label']}」间距")
        e["label_box"] = rect
        occupied.append(rect)
    return occupied + lines


def geometry(inv, book, warnings):
    nodes = {n["id"]: n.copy() for n in inv["nodes"]}
    edges = [e.copy() for e in inv["edges"]]
    layout = inv["layout"]
    orientation = layout["orientation"]
    if orientation == "unspecified":
        orientation = inv["original"].get("orientation", "portrait")
    vertical = orientation != "landscape"
    aspect = layout["aspect"]
    rows = layers(nodes, edges)
    pos, gap = place(nodes, edges, rows, book, vertical, aspect)
    paths = route(pos, edges, gap, warnings)

    def transpose(p):
        return p if vertical else (p[1], p[0])

    for i, row in enumerate(rows):
        for v in row:
            box = pos[v]
            nodes[v].update(box=(*transpose(box[:2]), *transpose(box[2:])), rank=i)
    for e, path in zip(edges, paths):
        e["points"] = [transpose(p) for p in path]
        e["heads"] = {"both": ["source", "target"], "line": []}.get(e["kind"], ["target"])
    extents = edge_labels(edges, [n["box"] for n in nodes.values()], book, warnings)
    x0, y0 = min(r[0] for r in extents), min(r[1] for r in extents)
    width = max(r[2] for r in extents)-x0
    height = max(r[3] for r in extents)-y0
    margin = max(48, min(width, height)*.059)
    w, h = width+2*margin, height+2*margin
    if not aspect:
        aspect = max(.55, min(.82, w/h)) if vertical else max(1.22, min(1.82, w/h))
    w, h = max(w, h*aspect), max(h, w/aspect)
    scale = min(4600/max(w, h), max(1.65, 1560/min(w, h)))
    output = layout["size"] or [round(w*scale), round(h*scale)]
    if layout["aspect"] and not layout["size"]:
        ratio = Fraction(layout["aspect"]).limit_denominator(100)
        if abs(float(ratio)-aspect) < 1e-8:
            unit = max(1, round(h*scale/ratio.denominator))
            output = [unit*ratio.numerator, unit*ratio.denominator]
    factor = min(output[0]/w, output[1]/h)
    ox, oy = (output[0]-width*factor)/2-x0*factor, (output[1]-height*factor)/2-y0*factor

    def transform(p):
        return round(p[0]*factor+ox), round(p[1]*factor+oy)

    for item in [*nodes.values(), *edges]:
        for name in ("box", "label_box"):
            if name in item:
                rect = item[name]
                item[name] = (*transform(rect[:2]), *transform(rect[2:]))
        if "points" in item:
            item["points"] = [transform(p) for p in item["points"]]
    return list(nodes.values()), edges, output, factor


def paint(inv, book, nodes, edges, size, scale):
    sample = 2 if math.prod(size) <= 12000000 else 1
    canvas = Image.new("RGB", tuple(t*sample for t in size), "white")
    draw = ImageDraw.Draw(canvas)
    palette = swatches(inv["original"].get("palette", []))
    groups = list(dict.fromkeys(n["group"] for n in nodes if n["group"]))

    def px(length):
        return max(1, round(length*scale*sample))

    def coords(values):
        return tuple(v*sample for v in values)

    def write(center, lines, font, spacing, color):
        x, y = center
        for i, text in enumerate(lines):
            book.draw(draw, (x, y+(i-(len(lines)-1)/2)*px(spacing)), text, px(font), color)

    def endpoint(tip, prev, color, flat):
        distance = math.dist(tip, prev)
        dx, dy = ((q-p)/distance for p, q in zip(tip, prev))
        width = px(16 if flat else 12)
        back = px(1 if flat else 26)
        wings = [(tip[0]+back*dx+sign*dy*width, tip[1]+back*dy-sign*dx*width) for sign in (-1, 1)]
        if flat:
            draw.line(wings, color, px(7))
        else:
            draw.polygon([tip, *wings], fill=color)

    def stroke(points, color, width, dashed):
        if not dashed:
            draw.line(points, fill=color, width=width, joint="curve")
            return
        for a, b in segments(points):
            length = math.dist(a, b)
            for i in range(0, math.ceil(length), px(24)):
                segment = [tuple(p+(q-p)*min(j/length, 1) for p, q in zip(a, b)) for j in (i, i+px(15))]
                draw.line(segment, fill=color, width=width)

    for e in edges:
        pts = [coords(p) for p in e["points"]]
        color = BAR if e["kind"] == "inhibit" else STROKE
        shaft = list(pts)
        for i, j, end in [(0, 1, "source"), (-1, -2, "target")]:
            if end in e["heads"] and e["kind"] != "inhibit":
                # Stop the shaft inside the triangle so the tip stays sharp.
                d = min(.42, px(13)/math.dist(pts[i], pts[j]))
                shaft[i] = tuple(p+(q-p)*d for p, q in zip(pts[i], pts[j]))
        # A small white knockout makes crossing wires distinguishable from junctions.
        stroke(pts, "white", px(12), False)
        stroke(shaft, color, px(4.8), re.search("dash|dotted|虚线|点线", e["style"]+e["type"], re.I))
        if "source" in e["heads"]:
            endpoint(pts[0], pts[1], color, False)
        if "target" in e["heads"]:
            endpoint(pts[-1], pts[-2], color, e["kind"] == "inhibit")
    for n in nodes:
        rect = coords(n["box"])
        base = palette[(groups.index(n["group"]) if n["group"] else n["rank"]) % len(palette)]
        fill = blend(base, (255,)*3, .38)
        outline = blend(base, (15, 43, 63), .57)
        draw.rounded_rectangle(rect, radius=px(18), fill=fill, outline=outline, width=px(2.6))
        x, y = midpoint(rect)
        if n["heading"]:
            top = y-px(27)*(len(n["lines"])-1)-px(37)
            write((x, top), [n["heading"]], GROUP, 38, outline)
            y += px(26)
        write((x, y), n["lines"], NODE, 54, INK)
    for e in edges:
        if e["label"]:
            color = BAR if e["kind"] == "inhibit" else STROKE
            write(midpoint(coords(e["label_box"])), e["lines"], EDGE, 42, color)
    return canvas.resize(size, Image.Resampling.LANCZOS) if sample > 1 else canvas


def render(inv, out, work):
    """An agent can also supply a checked in-memory interpretation of unusual fields."""
    out, work = Path(out), Path(work)
    if not inv["nodes"]:
        raise ValueError("No node labels found. Check the original relation schema before drawing.")
    text = "".join(n["label"]+n["group"] for n in inv["nodes"]) + "".join(e["label"] for e in inv["edges"])
    book = FontBook(text)
    warnings = inv["warnings"][:]
    if book.missing:
        warnings.append("系统字体缺字，请用支持相应字符的字体重绘或用可用模型修字")
    nodes, edges, size, scale = geometry(inv, book, warnings)
    im = paint(inv, book, nodes, edges, size, scale)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, format="PNG", dpi=(300, 300))
    summary = dict(size=size, font=book.paths, missing_glyphs=book.missing, warnings=warnings, sha256=digest(out))
    audit = dict(summary, nodes=nodes, edges=edges, engine="Pillow", mode="deterministic")
    work.mkdir(parents=True, exist_ok=True)
    (work/"render_audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("input", "out", "work"):
        cli.add_argument("--"+arg, type=Path, required=True)
    args = cli.parse_args()
    print(json.dumps(render(inventory(args.input), args.out, args.work), ensure_ascii=True))
