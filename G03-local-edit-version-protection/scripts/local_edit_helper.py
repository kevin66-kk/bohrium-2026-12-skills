"""Composite into a locked PNG and make a before/after plate. Pixel coordinates are half-open."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, PngImagePlugin


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def warn(msg):
    print("Warning:", msg, file=sys.stderr)


def rect(spec):
    x0, y0, x1, y1 = map(int, spec.split(","))
    if x0 < 0 or y0 < 0 or x1 <= x0 or y1 <= y0:
        raise argparse.ArgumentTypeError("Use non-empty x0,y0,x1,y1 in source coordinates.")
    return x0, y0, x1, y1


def scope(args, size):
    """Nonzero edit support, minus exclusions. Never soften across that boundary."""
    def read_mask(path):
        with Image.open(path) as m:
            if m.size != size or m.mode not in ("1", "L"):
                raise ValueError("Use a full-size grayscale mask (white = selected).")
            return m.convert("L")

    if not (args.mask or args.roi):
        raise ValueError("Specify --roi x0,y0,x1,y1 or --mask PATH.")
    for _, _, x1, y1 in args.roi + args.protect:
        if x1 > size[0] or y1 > size[1]:
            raise ValueError("Rectangle outside base image.")
    weight = Image.new("L", size, 0 if args.roi else 255)
    for box in args.roi:
        weight.paste(255, box)
    if args.mask:
        weight = ImageChops.multiply(weight, read_mask(args.mask))
    for box in args.protect:
        weight.paste(0, box)
    if args.protect_mask:
        weight.paste(0, (0, 0, *size), read_mask(args.protect_mask).point(lambda v: 255 if v else 0))
    if not weight.getbbox():
        raise ValueError("Empty editable area after exclusions.")
    return weight


def feather(weight, radius):
    if not 0 <= radius <= max(weight.size):
        raise ValueError("Invalid feather radius.")
    if radius == 0:
        return weight
    # Count inward pixel layers, including around protected holes, then use smoothstep.
    layer = weight.point(lambda v: 255 if v else 0)
    ramp = layer.copy()
    for distance in range(1, math.ceil(radius) + 1):
        inner = layer.filter(ImageFilter.MinFilter(3))
        edge = ImageChops.subtract(layer, inner)
        if not edge.getbbox():
            break
        t = distance / (radius + 1)
        ramp.paste(round(255 * t * t * (3 - 2 * t)), (0, 0, *weight.size), edge)
        layer = inner
    return ImageChops.multiply(weight, ramp)


def replace_pixels(base, candidate, weight):
    """Avoid dark fringes where soft mask boundaries cross varying transparency."""
    result = Image.composite(candidate, base, weight)
    alpha_diff = ImageChops.difference(base.getchannel("A"), candidate.getchannel("A"))
    partial = ImageChops.multiply(alpha_diff, weight.point(lambda v: 255 if 0 < v < 255 else 0))
    box = partial.getbbox()
    if box:
        selected = np.asarray(partial.crop(box)) > 0
        w = np.asarray(weight.crop(box))[selected, None].astype("uint32")
        a = np.asarray(base.crop(box))[selected]
        b = np.asarray(candidate.crop(box))[selected]
        aw, bw = a[:, 3:] * (255 - w), b[:, 3:] * w
        denom = aw + bw
        pixels = np.array(result.crop(box))
        pixels[selected, :3] = (a[:, :3] * aw + b[:, :3] * bw + denom // 2) // denom
        result.paste(Image.fromarray(pixels), box)
    return result


def blend(args, base, candidate, base_sha, keep_alpha):
    area = scope(args, base.size)
    weight = feather(area, args.feather)
    if candidate.size != base.size:
        if len(args.roi) != 1 or candidate.size != base.crop(args.roi[0]).size:
            raise ValueError("Align candidate to base, or pass a patch matching one --roi exactly.")
        full = base.copy()
        full.paste(candidate, args.roi[0])
        candidate = full
    if args.overlay:
        candidate.putalpha(ImageChops.multiply(candidate.getchannel("A"), weight))
        result = Image.alpha_composite(base, candidate)
    else:
        result = replace_pixels(base, candidate, weight)
    if base.info.get("icc_profile"):
        result.info["icc_profile"] = base.info["icc_profile"]
    if not keep_alpha and result.getchannel("A").getextrema() == (255, 255):
        result = result.convert("RGB")
    result.save(args.out, "PNG", dpi=base.info.get("dpi"))
    # Optional scope cache only. Its identity follows the actual pair, never a filename.
    info = PngImagePlugin.PngInfo()
    info.add_text("base_sha256", base_sha)
    info.add_text("edited_sha256", sha(args.out))
    area.save(args.work / "blend_scope.png", pnginfo=info)


def get_scope(args, size, base_sha, edited_sha):
    if args.roi or args.mask or args.protect or args.protect_mask:
        return scope(args, size), "explicit"
    try:
        with Image.open(args.work / "blend_scope.png") as image:
            if (image.size == size and image.mode == "L" and
                    image.info.get("base_sha256") == base_sha and
                    image.info.get("edited_sha256") == edited_sha):
                return image.copy(), "blend_scope.png"
    except (OSError, ValueError):
        pass
    warn("No matching scope. To measure preservation, supply the planned --roi or --mask.")
    return None, None


def measure(base, edited, area):
    """Bound peak memory by accumulating exact counts in strips."""
    total = np.zeros(3, dtype=np.int64)
    inside = np.zeros_like(total)
    heat = Image.new("L", base.size)
    for y in range(0, base.height, 256):
        box = (0, y, base.width, min(y + 256, base.height))
        delta = np.asarray(ImageChops.difference(base.crop(box), edited.crop(box)))
        diff = delta.any(axis=2)
        total += (diff.size, diff.sum(), int(delta.sum()))
        if area is not None:
            roi = np.asarray(area.crop(box)) > 0
            inside += (roi.sum(), (roi & diff).sum(), int(delta[roi].sum()))
        heat.paste(Image.fromarray(diff.astype("uint8") * 255), box)

    def summary(row):
        count, changed, absolute = map(int, row)
        if count:
            return dict(pixels=count, changed_pixels=changed, changed_rate=changed / count,
                        fidelity=(count - changed) / count, mad=absolute / (4 * count))

    metrics = {"global": summary(total), "roi": summary(inside),
               "protected": summary(total - inside) if area is not None else None,
               "definition": "RGBA8, changed if any channel differs, rates 0-1, MAD per channel 0-255. "
                             "Protected = complement of nonzero edit support.",
               "changed_bbox": heat.getbbox(), "roi_bbox": area.getbbox() if area else None}
    return metrics, heat


def font(size, bold=False, cjk=False):
    style = "-Bold" if bold else ""
    asian = ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "msyh.ttc", "simsun.ttc")
    latin = (f"DejaVuSans{style}.ttf", "arialbd.ttf" if bold else "arial.ttf",
             "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf")
    for path in (asian if cjk else latin + asian):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    if cjk:
        return None
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def focus(size, audit):
    """Leave context on each side of the change and use identical crops."""
    roi = audit["roi_bbox"]
    x, y, r, b = audit["changed_bbox"] or roi or (0, 0, *size)
    if roi:
        a, t, c, d = roi
        if (a <= x and t <= y and c >= r and d >= b and
                c - a <= max(2 * (r - x), 96) and d - t <= max(2 * (b - y), 48)):
            x, y, r, b = roi
    unit = max(24, math.ceil((r - x) * 0.61), math.ceil((b - y) * 1.07))
    w, h = min(size[0], 2 * unit), min(size[1], round(unit * 1.14))
    left = min(max(0, (x + r - w) // 2), size[0] - w)
    top = min(max(0, (y + b - h) // 2), size[1] - h)
    return left, top, left + w, top + h


def plate(base, edited, heat, audit):
    scale = min(1.5, max(1, base.width / 760))

    def u(v):
        return round(v * scale)

    photo_h = max(216, min(820, round(760 * base.height / base.width)))
    row = 98 + photo_h
    board = Image.new("RGB", (u(1608), u(row + 324)), "#f1f5f9")
    draw = ImageDraw.Draw(board)
    ink, muted, accent = "#122c49", "#4d637b", "#007765"
    title, heading, regular, small = font(u(28), True), font(u(20), True), font(u(19)), font(u(16))

    def text(x, y, value, face=regular, color=ink, limit=740):
        if not value.isascii():
            cjk = font(u(19), cjk=True)
            if cjk:
                face = cjk
            else:
                value = value.encode("ascii", "ignore").decode().strip(" /")
                if not value or value.startswith("."):
                    value = "PNG" + (value[value.index(" / "):] if " / " in value else "")
        value = value[:160]
        if draw.textlength(value, font=face) > u(limit):
            while value and draw.textlength(value + "...", font=face) > u(limit):
                value = value[:-1]
            value += "..."
        draw.text((u(x), u(y)), value, font=face, fill=color)

    def photo(img, x, y, w, h):
        ratio = min(u(w) / img.width, u(h) / img.height)
        dims = tuple(max(1, round(a * ratio)) for a in img.size)
        img = img.resize(dims, Image.Resampling.LANCZOS)
        frame = (u(x), u(y), u(x + w), u(y + h))
        draw.rectangle(frame, "white")
        pos = (u(x) + (u(w) - dims[0]) // 2, u(y) + (u(h) - dims[1]) // 2)
        board.paste(img, pos, img.getchannel("A"))
        draw.rectangle(frame, outline="#ccd7e3")

    for x, img, name, label, digest, color in (
        (32, base, "Before", audit["base_label"], audit["base_sha256"], ink),
        (816, edited, "After", audit["edited_file"], audit["edited_sha256"], accent),
    ):
        text(x, 18, name, title, color)
        text(x, 57, label, regular, muted, 475)
        text(x + 506, 58, "SHA-256  " + digest[:14], small, muted, 254)
        photo(img, x, 92, 760, photo_h)

    crop = focus(base.size, audit)
    before, after = base.crop(crop), edited.crop(crop)
    contrast = Image.new("RGBA", before.size, "white")
    contrast.alpha_composite(before)
    context = contrast.convert("L").point(lambda a: 138 + a * 0.45).convert("RGBA")
    context.paste("#ed510c", (0, 0, *context.size), heat.crop(crop))
    for x, label, img in ((32, "Detail   /   Before", before),
                          (406, "Detail   /   After", after),
                          (780, "Changed pixels", context)):
        text(x, row + 22, label, heading)
        photo(img, x, row + 58, 352, 200)
    text(32, row + 275, f"Detail bounds (px)   {crop}      |      Source   {base.width} x {base.height}", small, muted)
    text(780, row + 275, "Orange = any RGBA change", small, "#a44210", 352)

    text(1160, row + 22, "Pixel audit", heading)
    for i, (label, key, rate) in enumerate((("Overall change", "global", "changed_rate"),
                                            ("ROI change", "roi", "changed_rate"),
                                            ("Outside ROI intact", "protected", "fidelity"),
                                            ("Outside ROI MAD", "protected", "mad"))):
        item, y = audit[key], row + 67 + i * 48
        value = "n/a"
        color = ink
        if item:
            v = item[rate]
            if rate == "mad":
                value = f"{v:.4g}"
            else:
                value = f"{v:.3%}"
                if 0 < v < .000005:
                    value = "<0.001%"
                elif .999995 < v < 1:
                    value = ">99.999%"
            if key == "protected":
                color = accent if not item["changed_pixels"] else "#a44210"
        text(1160, y, label, regular, muted, 232)
        text(1404, y, value, heading, color, 170)
    text(1160, row + 275, "MAD per channel   /   RGBA   0-255", small, muted, 416)
    return board


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    children = parser.add_subparsers(dest="action", required=True)
    for name in ("blend-roi", "make-comparison"):
        sub = children.add_parser(name)
        sub.add_argument("--base", required=True, type=Path)
        sub.add_argument("--edited", "--patch", "--candidate", required=True, type=Path)
        sub.add_argument("--out", required=True, type=Path)
        sub.add_argument("--work", type=Path, default=Path("/app/work"))
        sub.add_argument("--roi", type=rect, action="append", default=[], metavar="X0,Y0,X1,Y1")
        sub.add_argument("--protect", type=rect, action="append", default=[], metavar="X0,Y0,X1,Y1")
        sub.add_argument("--mask", type=Path, help="full-size gray weights, intersected with ROI")
        sub.add_argument("--protect-mask", type=Path, help="full-size gray, nonzero excludes")
        if name == "blend-roi":
            sub.add_argument("--feather", type=float, default=0, help="inward width in pixels")
            sub.add_argument("--overlay", action="store_true", help="alpha-over instead of replacing")
        else:
            sub.add_argument("--label", help="version ID for the before panel")
    args = parser.parse_args()
    inputs = [p.resolve() for p in (args.base, args.edited, args.mask, args.protect_mask) if p]
    extra = args.work / ("blend_scope.png" if args.action == "blend-roi" else "pixel_audit.json")
    if args.out.resolve() in inputs or extra.resolve() in inputs or args.out.resolve() == extra.resolve():
        parser.error("Use distinct source and destination files.")
    args.work.mkdir(parents=True, exist_ok=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(args.base) as a, Image.open(args.edited) as b:
        keep_alpha = "A" in a.getbands() or "transparency" in a.info
        base, edited = a.convert("RGBA"), b.convert("RGBA")
    base_sha = sha(args.base)
    version = ""
    try:
        lock = json.loads((args.work / "version_inventory.json").read_text("utf-8")).get("locked_base")
        if lock and lock.get("sha256") != base_sha:
            warn("BASE HASH DIFFERS FROM INVENTORY. Recheck version. Using the supplied --base.")
        elif lock:
            version = lock.get("version") or ""
    except (OSError, ValueError, AttributeError):
        pass
    if args.action == "blend-roi":
        blend(args, base, edited, base_sha, keep_alpha)
        print(args.out)
        return
    if base.size != edited.size:
        parser.error("Aligned, equal-size images required for pixel measurement.")
    edited_sha = sha(args.edited)
    area, source = get_scope(args, base.size, base_sha, edited_sha)
    audit, heat = measure(base, edited, area)
    label = str(args.label or version)
    audit.update(base_sha256=base_sha, edited_sha256=edited_sha, scope=source,
                 base_label=args.base.name + ("  /  " + label if label and label != args.base.name else ""),
                 edited_file=args.edited.name, size=base.size)
    plate(base, edited, heat, audit).save(args.out, "PNG")
    report = json.dumps(audit, indent=2, ensure_ascii=False)
    extra.write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
