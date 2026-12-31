"""Render literal label edits inside half-open rectangles on the original pixel grid."""
import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont
from inspect_text_case import discover_fonts, supports as has_glyphs


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def color(value):
    if isinstance(value, str):
        return ImageColor.getcolor(value, "RGBA")
    return tuple(value) + ((255,) if len(value) == 3 else ())


def distance(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


def sample(tile):
    """Use the edge mode on a flat label, reject an edge dominated by a frame."""
    w, h = tile.size
    edge = [tile.getpixel((x, y)) for y in (0, h-1) for x in range(w)]
    edge += [tile.getpixel((x, y)) for x in (0, w-1) for y in range(h)]
    common = Counter(tile.getdata() if not hasattr(tile, 'get_flattened_data')
                     else tile.get_flattened_data())
    bg = Counter(edge).most_common(1)[0][0]
    mode, count = common.most_common(1)[0]
    if common[bg] < count / 3:
        bg = mode
    contrast = lambda c: distance(c, bg) if c[3] else 0
    threshold = max(28, max(map(contrast, common)) * .70)
    ink = [c for c in common if contrast(c) >= threshold]
    fallback = (0, 0, 0, 255) if not bg[3] or sum(bg[:3]) > 384 else (255,) * 4
    fg = max(ink, key=lambda c: (common[c], contrast(c)), default=fallback)
    return bg, fg, round(sum(n for c, n in common.items() if distance(c, bg) <= 8)/(w*h), 4)


@lru_cache(maxsize=180)
def face(path, index, size):
    return ImageFont.truetype(path, size, index=index)


@lru_cache(maxsize=24000)
def supports(path, index, ch):
    try:
        return has_glyphs(face(path, index, 34), ch)
    except (OSError, ValueError, UnicodeError):
        return False


def east(ch):
    return unicodedata.east_asian_width(ch) in ("W", "F")


def ranking(item, cjk):
    name = (item['name'] + Path(item['path']).stem).lower().replace(' ', '')
    preferred = (('notosanscjksc', 'notosanssc', 'msyh', 'wqy', 'sourcehansanssc', 'deng', 'simhei')
                 if cjk else ('arial', 'liberationsans', 'dejavusans', 'notosans', 'freesans'))
    unusual = bool(re.search('bold|black|thin|italic|oblique|condensed|narrow|light|symbol|emoji', name))
    return (unusual, next((i for i, s in enumerate(preferred) if s in name), 99), len(name), name)


class Fonts:
    def __init__(self, items, op):
        self.options = {}
        self.substitutions = set()
        for cjk, key in ((True, 'cjk_font'), (False, 'font')):
            choices = []
            if op.get(key):
                choices.append((op[key], int(op.get(key + '_index', 0))))
            if cjk and op.get('font'):
                choices.append((op['font'], int(op.get('font_index', 0))))
            pool = [i for i in items if i.get('cjk' if cjk else 'latin')]
            choices += [(i['path'], i.get('index', 0)) for i in sorted(
                pool, key=lambda i: ranking(i, cjk))]
            self.options[cjk] = list(dict.fromkeys(choices))
        self.cache = {}

    def pick(self, ch):
        if ch in self.cache:
            return self.cache[ch]
        choices = self.options[east(ch)]
        for option in choices + self.options[not east(ch)]:
            if supports(*option, ch):
                if choices and option != choices[0]:
                    self.substitutions.add(ch)
                self.cache[ch] = option
                return option
        raise ValueError(f"No usable glyph for {ch!r} U+{ord(ch):04X}. Supply font or cjk_font.")


SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾"
SUB = "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎"
NORMAL = "0123456789+−=()"
OPEN = "（《【“‘([{"
CLOSE = "，。！？；：、）》】”’)]},.!?;:%％°"


def glyphs(text, markup, fonts):
    # Scripts are opt-in for ASCII. Never reinterpret ordinary identifiers like gene_id.
    parts = re.split(r"([_^]\{[^{}\n]+\})", text) if markup else [text]
    if markup and any(re.search(r"[_^]\{", s) for s in parts[::2]):
        raise ValueError("Unbalanced or nested script. Use simple ^{...} and _{...}.")
    for i, part in enumerate(parts):
        offset = (1 if part.startswith("^") else -1) if i % 2 else 0
        for ch in (part[2:-1] if offset else part):
            pos, visible = offset, ch
            if not offset and (ch in SUP or ch in SUB):
                pos = 1 if ch in SUP else -1
                visible = NORMAL[(SUP if pos == 1 else SUB).index(ch)]
            font = fonts.pick(visible) if not visible.isspace() else None
            yield ch, visible, pos, font


def chunks(items):
    """Allowed word breaks. Bind punctuation, formula runs and common unit pairs."""
    result = []
    for g in items:
        ch = g[0]
        if result:
            prev = result[-1][-1][0]
            if (ch in CLOSE or prev in OPEN or g[2] or unicodedata.combining(ch)
                    or (ch != ' ' and prev != ' ' and not east(ch) and not east(prev))):
                result[-1].append(g)
                continue
        result.append([g])
    for i in range(len(result)-2, 0, -1):
        if i + 1 >= len(result) or result[i][0][0] != ' ':
            continue
        left = result[i-1][-1][0]
        right = ''.join(g[0] for g in result[i+1])
        if (left.isdigit() and re.match(
                r"^(?:[fpnμµumckMG]?(?:g|m|s|L|l|V|A|W|N|Pa|Hz|mol|M|J|K)|°C|%|℃|min|h|ppm)(?:$|[²³⁻/·.,])", right)
                or left in "=<>±×≤≥−" or right[0] in "=<>±×≤≥−"):
            result[i-1:i+2] = [result[i-1] + result[i] + result[i+1]]
    return result


def measure(items, size):
    runs = []
    last = None
    for raw, ch, pos, font in items:
        if font is None:
            font = last or next((i[3] for i in items if i[3]), None)
            if not font:
                continue
        last = font
        if not runs or runs[-1][:2] != [font, pos]:
            runs.append([font, pos, ''])
        runs[-1][2] += ch
    x = 0
    left = top = right = bottom = 0
    draws = []
    for (path, idx), pos, word in runs:
        f = face(path, idx, max(1, round(size * (.69 if pos else 1))))
        y = round(size * {-1: .19, 0: 0, 1: -.42}[pos])
        a, b, c, d = f.getbbox(word, anchor='ls')
        left, top = min(left, round(x)+a), min(top, y+b)
        right, bottom = max(right, round(x)+c), max(bottom, y+d)
        draws.append((round(x), y, f, word))
        x += f.getlength(word)
    return (right-left, bottom-top, left, top, draws, ''.join(g[0] for g in items))


def wrap(tokens, size, width, balance=True):
    lines, active, spaces = [], [], []
    for token in tokens:
        if all(t[0] == ' ' for t in token):
            spaces += token
            continue
        trial = active + spaces + token if active else token
        if measure(trial, size)[0] > width:
            if not active or measure(token, size)[0] > width:
                return None
            lines.append(measure(active, size))
            active = token
        else:
            active = trial
        spaces = []
    if active:
        lines.append(measure(active, size))
    if balance and len(lines) > 1 and lines[-1][0] < .72 * width:
        target = sum(row[0] for row in lines) / len(lines)
        for fraction in (.15, .45, .72):
            trial = wrap(tokens, size, target + (width-target)*fraction, False)
            if trial and len(trial) <= len(lines):
                return trial
    return lines


def compose(text, region, op, fonts):
    pad = int(op.get('padding', 1))
    w, h = [n-2*pad for n in region]
    scales = op.get('line_scales', [])
    parts = [chunks(list(glyphs(s, op.get('markup'), fonts))) for s in text.splitlines()]
    gap_ratio = float(op.get("gap", .20))
    if pad < 0 or gap_ratio < 0 or min(w, h) < 1 or any(s <= 0 for s in scales):
        raise ValueError("Check padding, gap, line_scales and bbox.")
    start = int(op.get("font_size", max(1, round(h * .95))))
    lower = int(op.get("min_size", min(8, start)))
    if not 1 <= lower <= start:
        raise ValueError("Require 1 <= min_size <= font_size.")

    def fit(px):
        lines, sizes = [], []
        for i, tokens in enumerate(parts):
            size = max(lower, round(px * (scales[i] if i < len(scales) else 1)))
            rows = wrap(tokens, size, w)
            if not rows:
                return None
            lines.extend(rows)
            sizes.extend([size] * len(rows))
        gap = round(px * gap_ratio)
        total = sum(row[1] for row in lines) + gap*(len(lines)-1)
        if not lines or total > h:
            return None
        return lines, sizes, total, gap

    best = None
    low, high = lower, start
    while low <= high:
        mid = (low + high) // 2
        fitted = fit(mid)
        if fitted is None:
            high = mid-1
        else:
            best = (mid, *fitted)
            low = mid+1
    if not best:
        raise ValueError(f"No fit at {lower}px. Enlarge safe area or insert line breaks.")
    px, lines, sizes, total, gap = best
    mask = Image.new("L", region)
    pen = ImageDraw.Draw(mask)
    y = pad + {'top': 0, 'center': (h-total)//2, 'bottom': h-total}[op.get('valign','center')]
    for width, height, left, top, runs, _ in lines:
        x = pad + {'left': 0, 'center': (w-width)//2, 'right': w-width}[op.get('align','center')]
        for dx, dy, font, word in runs:
            pen.text((x+dx-left, y+dy-top), word, font=font, fill=255, anchor='ls')
        y += height + gap
    if not mask.getbbox():
        raise ValueError("No visible glyphs. To erase use action=delete.")
    return mask, dict(font_size=px, line_sizes=sizes, lines=[row[-1] for row in lines],
                      ink_bbox_local=mask.getbbox(), fallback_chars=sorted(fonts.substitutions),
                      fonts=[dict(path=p, index=i) for p, i in sorted(set(fonts.cache.values()))])


def rectangle(box, bounds):
    l, t, r, b = box
    x, y, u, v = bounds
    if not (all(type(n) is int for n in box) and x <= l < r <= u and y <= t < b <= v):
        raise ValueError(f"Unsafe box {box} within {bounds}")
    return (l-x, t-y, r-x, b-y)


def edit(canvas, op, items):
    box = op['bbox']
    rectangle(box, (0, 0, *canvas.size))
    action = op.get("action", "replace")
    text = op.get('text', op.get("expected_text", ""))
    record = dict(id=op.get('id'), action=action, bbox=box, text=text)
    if action == "keep":
        return record
    if action not in ("delete", "replace", "translate"):
        raise ValueError("Unknown action " + action)
    if (action == "delete") != (not text.strip()):
        raise ValueError("Only delete accepts empty text.")
    tile = canvas.crop(box)
    erase = rectangle(op.get('erase_bbox', box), box)
    bg, fg, share = sample(tile.crop(erase))
    bg = color(op['bg']) if op.get('bg', 'auto') != 'auto' else bg
    fg = color(op['color']) if op.get('color', 'auto') != 'auto' else fg
    record.update(bg=bg, color=fg, background_fraction=share)
    before = tile.copy()
    tile.paste(bg, erase)
    mask = None
    if action != "delete":
        if not fg[3] or fg == bg:
            raise ValueError("Set a contrasting color.")
        mask, metrics = compose(text, tile.size, op, Fonts(items, op))
        record.update(metrics)
        ink = Image.new("RGBA", tile.size, fg)
        if fg[3] != 255:
            mask = mask.point(lambda a: a*fg[3]/255)
        ink.putalpha(mask)
        tile = Image.alpha_composite(tile, ink)
    for area in op.get('protect', []):
        local = rectangle(area, box)
        if mask is not None and mask.crop(local).getbbox():
            raise ValueError(f"Text overlaps protected region {area}. Reposition bbox.")
        tile.paste(before.crop(local), local)
    canvas.paste(tile, box)
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("base", "ops", "out", "work"):
        p.add_argument("--"+k, type=Path, required=True)
    a = p.parse_args()
    if a.base.resolve() == a.out.resolve():
        p.error("Choose a separate output, never overwrite the original.")
    data = json.loads(a.ops.read_text(encoding="utf-8-sig"))
    ops = data if isinstance(data, list) else data['ops']
    defaults = {} if isinstance(data, list) else data.get("defaults", {})
    try:
        items = json.loads((a.work/"text_inventory.json").read_text(encoding="utf-8"))['fonts']
        items = [f for f in items if Path(f['path']).is_file()]
    except (OSError, KeyError, ValueError, TypeError):
        items = []
    if not items and any(op.get('action') not in ('delete', 'keep') for op in ops):
        items = discover_fonts()
    with Image.open(a.base) as base:
        original = base.convert("RGBA")
        meta = {k: base.info[k] for k in ('icc_profile', 'dpi') if base.info.get(k)}
        alpha = 'A' in base.getbands() or 'transparency' in base.info
    canvas = original.copy()
    records, boxes, warnings = [], [], []
    for i, op in enumerate(ops, 1):
        spec = {**defaults, "id": str(i), **op}
        try:
            record = edit(canvas, spec, items)
        except (ValueError, KeyError, OSError, TypeError) as e:
            p.error(f"op {spec['id']}: {e}")
        records.append(record)
        if record['action'] == 'keep':
            continue
        l, t, r, b = record['bbox']
        if any(l < u and t < v and x < r and y < b for x,y,u,v in boxes):
            warnings.append(f"{spec['id']}: overlapping edits. Check previous text.")
        if record['background_fraction'] < .55:
            warnings.append(f"{spec['id']}: nonuniform area. Check fill and preserved features.")
        if record.get('fallback_chars'):
            warnings.append(f"{spec['id']}: check fallback glyphs against font rules.")
        boxes.append(record['bbox'])
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.work.mkdir(parents=True, exist_ok=True)
    if not alpha and canvas.getchannel("A").getextrema() == (255, 255):
        canvas = canvas.convert("RGB")
    canvas.save(a.out, format='PNG', **meta)
    with Image.open(a.out) as result:
        bands = ImageChops.difference(original, result.convert('RGBA')).split()
    diff = Image.new("L", original.size)
    for band in bands:
        diff = ImageChops.lighter(diff, band)
    n = original.width * original.height
    changed = n-diff.histogram()[0]
    allowed = Image.new("L", original.size)
    for box in boxes:
        diff.paste(0, box)
        allowed.paste(255, box)
    outside, drift = allowed.histogram()[0], n-diff.histogram()[0]
    sha = dict(source_sha256=digest(a.base), output_sha256=digest(a.out))
    fidelity = dict(**sha, changed_pixels=changed, total_pixels=n, box_count=len(boxes),
                    outside_pixels=outside, outside_changed_pixels=drift,
                    outside_changed_ratio=drift/outside if outside else None)
    report = dict(**sha, edits=records,
                  non_target_fidelity=fidelity, warnings=warnings)
    (a.work/"patch_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                            encoding="utf-8")
    print(json.dumps(dict(output=str(a.out), **fidelity, warnings=warnings)))


if __name__ == '__main__':
    main()
