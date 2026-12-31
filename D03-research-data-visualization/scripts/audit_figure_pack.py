"""Read exported files back from disk, check the case contract and recompute plotted values."""
import argparse
import hashlib
import json
import math
import re
import statistics
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops


from profile_for_viz import contract_fields


def read_json(path):
    def reject(value):
        raise ValueError("non-finite JSON value " + value)
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate JSON keys")
        return result
    obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def png_check(path, spec, errors):
    with Image.open(path) as im:
        im.load()
        dpi = list(im.info.get("dpi", (0, 0)))
        frames = getattr(im, "n_frames", 1)
        if im.format != "PNG" or frames != 1:
            errors.append("PNG format / frame count invalid")
        if "A" in im.getbands() or "transparency" in im.info:
            errors.append("PNG alpha / transparency is not allowed")
        if min(dpi) < 300 or any(abs(d - spec["dpi"]) > .02541 for d in dpi):
            errors.append("PNG DPI below 300, absent or different from spec")
        mm = [px * 25.4 / d if d > 0 else None for px, d in zip(im.size, dpi)]
        for k, actual in zip(("width_mm", "height_mm"), mm):
            if actual is None or abs(actual - spec[k]) > .12:
                errors.append("PNG physical " + k + " mismatch")
        gray = im.convert("L")
        if min(gray.getpixel((x, y)) for x in (0, im.width-1) for y in (0, im.height-1)) < 254:
            errors.append("PNG edge pixels lack white background")
        ink = np.asarray(gray) < 248
        yy = np.flatnonzero(ink.any(axis=1))
        xx = np.flatnonzero(ink.any(axis=0))
        if not len(xx) or ink.mean() < .0003 or ink.all():
            errors.append("PNG blank, solid or nearly empty")
        margins = []
        if len(xx):
            margins = [int(v) for v in (xx[0], yy[0], im.width-1-xx[-1], im.height-1-yy[-1])]
            if min(margins) < max(2, round(spec["dpi"] * .2 / 25.4)):
                errors.append(f"PNG edge ink / crop risk (left, top, right, bottom) px {margins}")
        return dict(format=im.format, mode=im.mode, frames=frames, dpi=dpi,
                    width_mm=mm[0], height_mm=mm[1], pixels=im.size, margin_px=margins,
                    ink_ratio=float(ink.mean()))


def pdf_check(path, spec, errors, warnings):
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None
    if fitz is None or not hasattr(fitz, "open"):
        # Only for plain Matplotlib PDFs. Fail closed for compressed object dictionaries.
        warnings.append("PDF structure only, no PyMuPDF for raster comparison or font extraction")
        raw = path.read_bytes()
        if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw or b"/ObjStm" in raw:
            raise ValueError("invalid or unsupported PDF, install PyMuPDF for object streams")
        pages = len(re.findall(rb"/Type\s*/Page\b", raw))
        box = re.search(rb"/MediaBox\s*\[([0-9.\s+-]+)\]", raw)
        x, y, a, b = map(float, box[1].split())
        width, height = a - x, b - y
        type3 = len(re.findall(rb"/Subtype\s*/Type3\b", raw))
        fonts = re.findall(rb"/Type\s*/FontDescriptor\b", raw)
        embedded = len(re.findall(rb"/FontFile[23]?\s+\d+\s+\d+\s+R", raw))
        mode = "structure"
    else:
        mode = "PyMuPDF"
        with fitz.open(path) as doc:
            if not doc.is_pdf or doc.is_repaired:
                errors.append("PDF malformed or repaired")
            pages = len(doc)
            page = doc[0]
            width, height = page.rect.width, page.rect.height
            fonts = page.get_fonts(full=True)
            type3 = sum(f[2].replace(" ", "") == "Type3" for f in fonts)
            embedded = sum(bool(doc.extract_font(f[0])[-1]) for f in fonts if f[0] > 0)
            spans = [span for block in page.get_text("dict", flags=0)["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]]
            if any("\ufffd" in s["text"] or "\x00" in s["text"] for s in spans):
                errors.append("PDF missing or undecodable glyph")
            if any(s["size"] < 5.99 for s in spans):
                errors.append("PDF text below 6 pt")
            # Blur away rasterizer differences. Catch unrelated previews and blank vector pages.
            pix = page.get_pixmap(colorspace=fitz.csGRAY, alpha=False)
            image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            def thumbnail(im):
                return 255.0 - np.asarray(im.convert("L").resize((32, 32), getattr(Image, "Resampling", Image).BOX))
            if image.getextrema()[0] > 230:
                errors.append("PDF blank")
            with Image.open(path.with_suffix(".png")) as png:
                a, b = thumbnail(image), thumbnail(png)
            if np.abs(a-b).sum() > .38 * (a+b).sum():
                errors.append("PDF / PNG visual mismatch")
    stats = dict(pages=pages, fonts=len(fonts), embedded=embedded, type3=type3, mode=mode,
                 width_mm=width * 25.4/72, height_mm=height * 25.4/72)
    if pages != 1:
        errors.append("PDF must contain one page")
    if type3:
        errors.append("PDF Type 3 font")
    if not fonts or embedded != len(fonts):
        errors.append("PDF fonts missing or not embedded")
    for k in ("width_mm", "height_mm"):
        if abs(stats[k] - spec[k]) > .05:
            errors.append("PDF " + k + " mismatch")
    return stats


def svg_check(path, spec, errors):
    root = ET.parse(path).getroot()
    if root.tag.split("}")[-1] != "svg":
        raise ValueError("invalid SVG root")
    _, _, w, h = map(float, root.attrib["viewBox"].replace(",", " ").split())
    result = {}
    for axis, extent in (("width", w), ("height", h)):
        measure = root.attrib[axis]
        if not measure.endswith("pt"):
            raise ValueError("expected SVG dimensions in pt")
        mm = float(measure[:-2]) * 25.4 / 72
        if abs(mm - spec[axis + "_mm"]) > .05 or abs(mm - extent*25.4/72) > .05:
            errors.append("SVG physical size or viewBox mismatch")
        result[axis+"_mm"] = mm
    vectors, colors = 0, set()
    for node in root.iter():
        tag = node.tag.split("}")[-1]
        if tag in ("path", "text", "line", "use", "polygon", "rect", "circle"):
            vectors += 1
        for name, value in node.attrib.items():
            if name == "style":
                colors.update(re.findall(r"(?:stroke|fill)\s*:\s*(#[a-f0-9]{6})\b", value.lower()))
            elif name in ("stroke", "fill") and value.startswith("#"):
                colors.add(value.lower())
            if name.split("}")[-1] == "href" and not value.startswith(("#", "data:")):
                errors.append("SVG depends on external references")
    if vectors < 3:
        errors.append("SVG lacks vector marks")
    return dict(result, vectors=vectors, colors=sorted(colors))


def color_check(panel, index, errors, warnings):
    """Heuristic screening on assigned colors in D65 CIELAB, not a diagnosis of readability."""
    from matplotlib import colormaps
    from matplotlib.colors import to_rgb, to_hex
    colors = panel["colors"]
    continuous = panel.get("cmap")
    if continuous:
        if continuous not in ("viridis", "cividis"):
            errors.append(f"panel {index} unsupported sequential colormap {continuous}")
        colors = [to_hex(c) for c in colormaps[continuous](np.linspace(0, 1, 5))]
    result = dict(panel=index, colors=colors, gray_L=None, deuteranopia_dE=None, protanopia_dE=None)
    if len(colors) < 2:
        return result
    if len(colors) > 32:
        raise ValueError("too many discrete colors, use facets")
    srgb = np.array([to_rgb(c) for c in colors])
    rgb = np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055)**2.4)
    # Machado et al. (2009), linear sRGB, severity 1.0. CIE76 distance after simulation.
    transforms = {
        "gray_L": np.eye(3),
        "deuteranopia_dE": [[.367322, .860646, -.227968], [.280085, .672501, .047413],
                            [-.011820, .042940, .968881]],
        "protanopia_dE": [[.152286, 1.052583, -.204868], [.114503, .786281, .099216],
                          [-.003882, -.048116, 1.051998]],
    }
    if len(np.unique(rgb, axis=0)) != len(colors):
        errors.append(f"panel {index} duplicate colors")
    for key, mat in transforms.items():
        simulated = np.clip(rgb @ np.asarray(mat).T, 0, 1)
        xyz = simulated @ np.array([[.4124564, .3575761, .1804375], [.2126729, .7151522, .072175],
                                    [.0193339, .119192, .9503041]]).T / [.95047, 1, 1.08883]
        X, Y, Z = np.where(xyz > (6/29)**3, np.cbrt(xyz), xyz / (3*(6/29)**2) + 4/29).T
        lab = np.column_stack((116*Y - 16, 500*(X-Y), 200*(Y-Z)))
        if key == "gray_L":
            lab = lab[:, :1]
            if continuous and not np.all(np.diff(lab[:, 0]) > 0):
                errors.append(f"panel {index} nonmonotone color scale")
        i, j = np.triu_indices(len(lab), 1)
        dist = float(np.linalg.norm(lab[i] - lab[j], axis=1).min())
        result[key] = round(dist, 3)
        limit = 10 if key == "gray_L" else 15
        if dist < limit:
            target = warnings if panel.get("redundancy") and not continuous else errors
            target.append(f"panel {index} color {key} {dist:.2f} below {limit}, verify redundant marks")
    return result


def difference(a, b, path="panels"):
    """Return the first differing key, including nested groups and per-point data."""
    if isinstance(a, (dict, list)) and type(a) is type(b):
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return f"{path} keys {sorted(a.keys() ^ b.keys())}"
        elif len(a) != len(b):
            return f"{path} length"
        for k in (a if isinstance(a, dict) else range(len(a))):
            change = difference(a[k], b[k], f"{path}.{k}")
            if change:
                return change
    elif type(a) is type(b) is float:
        if not math.isclose(a, b, abs_tol=1e-12, rel_tol=1e-10):
            return path
    elif type(a) is not type(b) or a != b:
        return path
    return None


def pixel_check(engine, panels, spec, root, errors):
    """Rebuild from the recomputed data with the installed engine, never execute output scripts."""
    with tempfile.TemporaryDirectory(dir=root, prefix="recheck-") as tmp:
        engine.draw(panels, spec, Path(tmp))
        with Image.open(root/"figure.png") as delivered, Image.open(Path(tmp)/"figure.png") as rerun:
            if delivered.size != rerun.size:
                raise ValueError("PNG pixel dimensions changed")
            diff = ImageChops.difference(delivered.convert("RGB"), rerun.convert("RGB"))
            changed = int(np.count_nonzero(np.asarray(diff).any(axis=2)))
            if changed:
                errors.append(f"rerender PNG mismatch on {changed} pixels. Check software, fonts and seed")
            return dict(different_pixels=changed, total_pixels=delivered.width*delivered.height)


def reconcile(summary, profile, result, errors):
    """Check invariants without invoking the renderer or copying its aggregation logic."""
    source, panels = summary["source"], summary["panels"]
    total = profile["rows"]
    if source["rows"] != total or source.get("table") != profile["meta"].get("table"):
        errors.append("summary source and profile disagree on row count or table")
    for p in panels:
        label = "summary " + p["panel"]
        included = [row for g in p["groups"] for row in g["rows"]]
        omitted = [row for indices in p["excluded"].values() for row in indices]
        if len(included) != p["n"] or sorted(included + omitted) != list(range(1, total+1)):
            errors.append(label + " source row partition mismatch")
        for g in p["groups"]:
            n = len(g["rows"])
            if not n or n != g["n"] or g.get("count", n) != n or sum(g.get("counts", [n])) != n:
                errors.append(label + " group n / count mismatch")
            if "points" in g and sum(t["n"] for t in g["points"]) != n:
                errors.append(label + " time-point n mismatch")
            if "values" in g:
                if len(g["values"]) != n or not math.isclose(statistics.fmean(g["values"]), g["mean"],
                                                             rel_tol=1e-10, abs_tol=1e-12):
                    errors.append(label + " group mean mismatch")
                if g["lo"] is not None and not g["lo"] <= g["mean"] <= g["hi"]:
                    errors.append(label + " reversed uncertainty limits")
            if "r2" in g and not math.isclose(g["r"]**2, g["r2"], rel_tol=1e-10, abs_tol=1e-12):
                errors.append(label + " OLS r squared mismatch")
    # Check generated references when retained. Permit additional figures and custom case schemas.
    sources = result.get("sources")
    if isinstance(sources, list):
        for src in sources:
            if isinstance(src, dict) and src.get("file") == source["file"] and "sha256" in src:
                if src["sha256"] != source["sha256"]:
                    errors.append("result source hash is stale")
    findings = result.get("findings")
    keys = {"panel", "kind", "n", "error"}
    if isinstance(findings, list) and len(findings) == len(panels) and all(
            isinstance(item, dict) and set(item) == keys for item in findings):
        if findings != [{k: p[k] for k in keys} for p in panels]:
            errors.append("result findings differ from summary")
    return dict(rows=total, panels=len(panels))


def audit(root, case_path=None, original=None, rerender=False):
    errors, warnings, checks = [], [], {}

    def attempt(label, action, default=None):
        try:
            return action()
        except Exception as exc:
            errors.append(f"{label} {type(exc).__name__} {exc}")
            return default

    def local(name):
        path = (root / name).resolve()
        path.relative_to(root.resolve())
        if not path.is_file():
            raise FileNotFoundError(name)
        return path

    summary = attempt("summary", lambda: read_json(root/"plot_data_summary.json"), {})
    spec = attempt("spec", lambda: read_json(root/"chart_spec.json"), {})
    result = attempt("result", lambda: read_json(root/"result.json"), {})
    case = attempt("case", lambda: read_json(case_path), {}) if case_path else {}
    fields = contract_fields(case)
    checks["contract_fields"] = fields
    if not str(result.get("case_id", "")).strip() or result.get("case_id") is None or (
            "case_id" in case and result.get("case_id") != case["case_id"]):
        errors.append("result case_id missing or differs from input")
    if not result.get("status"):
        errors.append("result status missing")
    required = fields if case_path else ["sources", "uncertainty", "changes", "artifacts", "findings"]
    for key in required:
        if key not in result:
            errors.append(f"result output_contract missing field {key}")
        elif result[key] is None or result[key] == "":
            errors.append(f"result output_contract empty field {key}")
    if case.get("output_contract") and not fields:
        errors.append("output_contract has no recognizable fields")
    for key in ("width_mm", "height_mm", "dpi"):
        if key not in spec or summary.get(key) != spec[key]:
            errors.append(f"summary / spec {key} mismatch")
    for suffix, func in (("png", png_check), ("pdf", pdf_check), ("svg", svg_check)):
        args = [root/f"figure.{suffix}", spec, errors]
        if suffix == "pdf":
            args.append(warnings)
        checks[suffix] = attempt(suffix.upper(), lambda: func(*args))
    panels = summary.get("panels")
    if not isinstance(panels, list) or not panels:
        errors.append("summary panels missing")
        panels = []
    checks["color"] = [attempt("color", lambda: color_check(p, i, errors, warnings))
                       for i, p in enumerate(panels, 1)]
    if checks["svg"]:
        actual_colors = set(checks["svg"].pop("colors"))
        checks["svg"]["color_count"] = len(actual_colors)
        for i, p in enumerate(panels, 1):
            if isinstance(p, dict) and not p.get("cmap"):
                for color in p.get("colors") or []:
                    if str(color).lower() not in actual_colors:
                        errors.append(f"panel {i} assigned color {color} missing from SVG")

    def files():
        manifest = summary["files"]
        for name in {"figure.png", "figure.pdf", "figure.svg", "figure_caption.md",
                     "chart_spec.json", "profile.json", "reproduce_plot.py", "profile_for_viz.py"} - manifest.keys():
            errors.append("summary missing hash " + name)
        for name, expected in manifest.items():
            if name == "figure_caption.md":
                attempt(name, lambda: local(name))
                continue
            if attempt(name, lambda: digest(local(name))) != expected:
                errors.append(f"file hash mismatch {name}")
    attempt("summary files", files)
    checks["reconciled"] = attempt("summary", lambda: reconcile(summary, read_json(root/"profile.json"),
                                                             result, errors))

    def recompute():
        import render_pub_figure as engine
        source = summary["source"]
        snapshot = local(source["file"])
        if local(spec["source"]) != snapshot:
            errors.append("source path mismatch")
            return
        checks["source_sha256"] = digest(snapshot)
        if checks["source_sha256"] != source["sha256"]:
            errors.append("source hash mismatch on snapshot")
        if original and digest(original) != source["sha256"]:
            errors.append("source hash mismatch on original")
        expected = engine.compute(spec, snapshot)
        checks["recomputed_panels"] = len(expected)
        mismatch = difference(panels, json.loads(json.dumps(expected, allow_nan=False)))
        if mismatch:
            errors.append("summary / source mismatch at " + mismatch)
        actual = (root/"figure_caption.md").read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
        wanted = engine.caption(panels, spec).replace("\r\n", "\n").strip()
        def sample_sizes(text):
            return [int(x) for x in re.findall(r"(?<![A-Za-z_])[nN]\s*[=＝]\s*(\d+)", text)]
        core_part = actual[:len(wanted)] if actual.startswith(wanted) else actual
        sizes = sample_sizes(core_part)
        caption_intact = (actual == wanted) or (wanted and wanted in actual)
        checks["caption"] = dict(exact=actual == wanted, intact=caption_intact, panel_n=[p["n"] for p in panels],
                                 group_counts=[len(p["groups"]) for p in panels],
                                 errors_defined=[p["error"] for p in panels])
        if any(p["n"] not in sizes for p in panels) or sizes != sample_sizes(wanted):
            errors.append("caption n mismatch")
        elif not caption_intact:
            errors.append("caption / summary mismatch (groups, errors, values or wording)")
        if rerender:
            checks["rerender"] = attempt("rerender", lambda: pixel_check(engine, expected, spec, root, errors))
    attempt("summary / source / caption", recompute)
    return dict(status="FAIL" if errors else "PASS", errors=errors, warnings=warnings, checks=checks)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", type=Path, default=Path("/app/output"))
    ap.add_argument("--case", type=Path)
    ap.add_argument("--source", type=Path, help="also compare original file with snapshot")
    ap.add_argument("--rerender", action="store_true", help="compare rebuilt PNG pixels in the same environment")
    args = ap.parse_args()
    default = Path("/input/case.json")
    case = args.case or (default if default.is_file() else None)
    try:
        report = audit(args.dir, case, args.source, args.rerender)
        (args.dir/"audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                      allow_nan=False) + "\n", encoding="utf-8")
    except Exception as exc:
        report = dict(status="FAIL", errors=[f"{type(exc).__name__} {exc}"], warnings=[])
    print(json.dumps({k: v for k, v in report.items() if k != "checks"}, ensure_ascii=False))
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.exit(main())
