"""Inspect a delivery without rewriting any artifact. Only write work/delivery_check.json."""
import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import unicodedata


def read(path):
    def invalid(value):
        raise ValueError(f"invalid JSON constant {value}")
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid)


def required_fields(contract):
    """Resolve explicit requirements first. Avoid treating instructions as field names."""
    def keys(items):
        if isinstance(items, dict):
            return [k for k, v in items.items() if v is not False and (not isinstance(v, dict)
                    or (v.get("required") is not False and not v.get("optional")))]
        result = []
        if isinstance(items, str):
            items = re.split(r"\s*[,，]\s*", items.strip())
        for item in items or []:
            if isinstance(item, dict):
                if item.get("required") is False or item.get("optional"):
                    continue
                item = item.get("name", item.get("field", item.get("key")))
            if isinstance(item, str) and re.fullmatch(r"[\w.-]+", item):
                result.append(item)
        return result

    if isinstance(contract, list):
        return keys(contract)
    if not isinstance(contract, dict):
        return []
    for name in ("required_fields", "required", "required_keys", "mandatory_fields",
                 "required_top_level_fields", "required_result_fields", "result_json_fields",
                 "required_json_fields", "必填字段"):
        if isinstance(contract.get(name), (list, dict, str)):
            return keys(contract[name])
    for name in ("result.json", "result_json", "schema", "json_schema", "result_schema",
                 "result_json_schema"):
        if isinstance(contract.get(name), (dict, list)):
            return required_fields(contract[name])
    if "properties" in contract:
        props = contract["properties"]
        return [k for k, v in props.items() if isinstance(v, dict) and v.get("required") is True]
    if "fields" in contract:
        return keys(contract["fields"])
    # In a direct mapping even "files" and "notes" can be actual result keys.
    if any(name in contract for name in ("case_id", "status", "uncertainties", "page_evidence")):
        return keys(contract)
    meta = {"type", "format", "filename", "path", "description", "optional_fields", "instructions",
            "notes", "example", "additionalProperties", "required_files", "files", "required_artifacts",
            "required_outputs", "$schema"}
    return [key for key in keys(contract) if key not in meta]


def slide_bounds(case):
    """Only structured, explicit count limits. No inference from talk length or prose."""
    limits = [None, None]

    def update(side, value):
        s = str(value).strip()
        if re.fullmatch(r"\d+(?:\.0+)?(?:\s*(?:slides?|页|张))?", s, re.I):
            n = int(re.match(r"\d+", s).group())
            prior = limits[side]
            limits[side] = n if prior is None else (max if side == 0 else min)(n, prior)

    def scan(obj, count=False):
        if not isinstance(obj, dict):
            return
        if obj.get("hard") is False or obj.get("strict") is False or obj.get("soft") is True:
            return
        if str(obj.get("mode", "")).lower() in {"soft", "recommended", "suggested", "approximate"}:
            return
        for key, value in obj.items():
            k = re.sub(r"[-_\s]", "", key.lower())
            if k in {"example", "examples", "outputcontract", "artifacts", "materials", "sources",
                     "startingdeck", "template", "suggestions", "recommendations", "rubric"}:
                continue
            count_key = k in {"slidecount", "slides", "numslides", "nslides", "numberofslides", "exactslides",
                              "fixedslides", "targetslides", "requiredslides", "targetslidecount",
                              "fixedslidecount", "exactslidecount", "requiredslidecount", "hardslidecount", "sliderange",
                              "slidecountrange", "页数", "幻灯片页数", "幻灯片数量", "固定页数"}
            if count_key or (count and k in {"exact", "fixed", "count", "value", "range", "hard"}):
                if isinstance(value, dict):
                    scan(value, True)
                elif isinstance(value, list) and len(value) == 2 and ("range" in k or "count" in k):
                    update(0, value[0])
                    update(1, value[1])
                else:
                    pair = re.fullmatch(r"\s*(\d+)\s*(?:[-~–—至]|to)\s*(\d+)\s*(?:slides?|页)?",
                                        str(value), re.I)
                    for i in range(2):
                        update(i, pair[i+1] if pair else value)
            elif k in {"minslides", "minimumslides", "minslidecount", "slidesmin", "slidecountmin", "最少页数"} or (
                    count and k in {"min", "minimum", "lower", "atleast"}):
                update(0, value)
            elif k in {"maxslides", "maximumslides", "maxslidecount", "slidesmax", "slidecountmax", "最多页数"} or (
                    count and k in {"max", "maximum", "upper", "atmost"}):
                update(1, value)
            elif isinstance(value, dict) and not re.search(
                    r"soft|suggest|recommend|source|original|starting|legacy|draft|^inputs?$", k):
                scan(value)

    scan(case)
    return limits


def sha(data):
    return hashlib.sha256(data).hexdigest()


def norm(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def signature(plane):
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    data = [sha(plane.part.blob)]
    for rel in plane.part.rels.values():
        if rel.reltype in (RT.THEME, RT.IMAGE) and not rel.is_external:
            data.append(sha(rel.target_part.blob))
    return tuple(sorted(data))


def templates(deck):
    return {(signature(m), signature(l)): (i, j)
            for i, m in enumerate(deck.slide_masters) for j, l in enumerate(m.slide_layouts)}


def flatten(shapes, transform=(1, 1, 0, 0)):
    sx, sy, dx, dy = transform
    for shape in shapes:
        if hasattr(shape, "shapes"):
            tr = shape._element.grpSpPr.xfrm
            if tr is not None and tr.chExt is not None and tr.chExt.cx and tr.chExt.cy:
                rx, ry = sx * tr.ext.cx / tr.chExt.cx, sy * tr.ext.cy / tr.chExt.cy
                sub = (rx, ry, dx + sx*tr.off.x - rx*tr.chOff.x, dy + sy*tr.off.y - ry*tr.chOff.y)
                yield from flatten(shape.shapes, sub)
            else:
                yield from flatten(shape.shapes, transform)
            continue
        pos = shape.left, shape.top, shape.width, shape.height
        box = None
        if None not in pos:
            x, y, w, h = pos
            box = [round(v/12700, 2) for v in (dx + sx*x, dy + sy*y, sx*w, sy*h)]
        yield shape, box


def fonts(shape):
    styles = set()
    for r in shape._element.xpath(".//a:rPr|.//a:defRPr"):
        face = [n.get("typeface", "") for n in r if n.tag.endswith(("}latin", "}ea"))]
        if face or "sz" in r.attrib:
            styles.add((int(r.get("sz", 0))/100, *face))
    return tuple(sorted(styles))


def role(shape):
    from pptx.enum.shapes import PP_PLACEHOLDER as P
    ph = shape.placeholder_format.type if shape.is_placeholder else None
    if ph in (P.CENTER_TITLE, P.TITLE, P.VERTICAL_TITLE) or shape.name == "ppt2-title":
        return "title"
    if ph == P.FOOTER or shape.name == "ppt2-footer":
        return "footer"
    if ph == P.SLIDE_NUMBER or shape.name == "ppt2-number":
        return "number"
    if ph in (P.BODY, P.OBJECT, P.SUBTITLE, P.VERTICAL_BODY) or shape.name == "ppt2-body":
        return "body"
    return "text"


def inspect_slide(slide, p, dims, warn):
    page = {"page": p, "text": [], "pictures": 0, "tables": 0, "charts": 0}
    occupied = []
    for shape, box in flatten(slide.shapes):
        name = shape.name
        if box:
            x, y, w, h = box
            if min(x, y, dims[0]-x-w, dims[1]-y-h) < -0.75:
                warn("out_of_bounds", f"{name} box {box} pt on {dims} pt", p)
        text = shape.text.strip() if shape.has_text_frame else ""
        if text:
            key = role(shape)
            page["text"].append(dict(role=key, text=text, box=box, fonts=fonts(shape)))
            if key == "title" and shape.is_placeholder and box:
                idx = shape.placeholder_format.idx
                parent = next((ph for ph in slide.slide_layout.placeholders
                               if ph.placeholder_format.idx == idx), None)
                if parent is not None:
                    inherited = [parent.left, parent.top, parent.width, parent.height]
                    if None not in inherited and any(abs(a/12700-b) > 1 for a, b in zip(inherited, box)):
                        warn("title_drift", f"{name} changed the layout's idx={idx} geometry.", p)
                else:
                    warn("layout_drift", f"{name} has no matching idx={idx} in its layout.", p)
        is_pic = shape._element.tag.endswith("}pic")
        page["pictures"] += int(is_pic)
        page["tables"] += int(shape.has_table)
        page["charts"] += int(shape.has_chart)
        if not box or min(w, h) <= 0:
            if text or is_pic:
                warn("geometry_unknown", name, p)
            continue
        if is_pic:
            try:
                iw, ih = shape.image.size
                a = iw * (1 - shape.crop_left - shape.crop_right)
                b = ih * (1 - shape.crop_top - shape.crop_bottom)
                drift = w*b/(h*a)-1
                if abs(drift) > 0.080001:
                    warn("image_stretch", f"{name} aspect change {drift:+.1%} after crop", p)
            except Exception as exc:
                warn("image_unchecked", f"{name}: {exc}", p)
        if text or is_pic or shape.has_table or shape.has_chart:
            for other, (u, v, a, b) in occupied:
                dx = min(x+w, u+a) - max(x, u)
                dy = min(y+h, v+b) - max(y, v)
                if min(dx, dy) > 2 and dx*dy > 0.05 * min(w*h, a*b):
                    warn("overlap", f"{name} and {other} overlap {dx:.1f} × {dy:.1f} pt", p)
            occupied.append((name, box))
    frame = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    notes = norm(frame.text) if frame else ""
    page["notes_length"] = len(notes)
    body = [norm(s["text"]) for s in page["text"] if s["role"] not in ("footer", "number")]
    if not notes:
        warn("notes_missing", "No speaker notes found.", p)
    elif any(notes == s or SequenceMatcher(None, notes[:3000], s[:3000], autojunk=False).ratio() >= .9
             for s in body + ["".join(body), "".join(body[1:])]):
        warn("notes_repeat", "Speaker notes duplicate the visible text.", p)
    return page, notes


def compare(pages, warn):
    groups = defaultdict(list)
    for page in pages:
        by_role = defaultdict(list)
        for item in page["text"]:
            by_role[item["role"]].append(item)
        p = page["page"]
        layout = page["master"], page["layout"]
        title = by_role["title"]
        if not title:
            warn("title_missing", "No populated title placeholder or named fallback.", p)
        elif title[0]["box"]:
            groups[("title_drift", layout, "title box")].append((p, tuple(title[0]["box"])))
        for key in ("title", "body", "footer", "number"):
            entries = by_role[key]
            if entries:
                styles = tuple(sorted({style for item in entries for style in item["fonts"]}))
                family = (page["master"], page["title_style"]) if key == "title" else layout
                groups[("font_drift", family, key)].append((p, styles))
            if key in ("footer", "number"):
                stamp = tuple((re.sub(r"\d+", "#", t["text"]), tuple(t["box"] or [])) for t in entries)
                groups[("footer_drift", "deck", key)].append((p, stamp))
                if key == "number" and stamp and entries[0]["text"].isdecimal():
                    if int(entries[0]["text"]) != p:
                        warn("page_number", f"Cached page number {entries[0]['text']} differs.", p)
    for (code, group, field), values in groups.items():
        usual = Counter(x for _, x in values).most_common(1)[0][0]
        for p, value in values:
            if value != usual:
                warn(code, f"{field} in {group}: {value}, common value {usual}", p)


def check_pages(deck, reference, manifest, report, warn):
    from pptx import Presentation
    dims = [round(v/12700, 2) for v in (deck.slide_width, deck.slide_height)]
    report["slide_size_pt"] = dims
    available, expected = templates(deck), {}
    if reference:
        try:
            target = Presentation(str(reference))
            if (deck.slide_width, deck.slide_height) != (target.slide_width, target.slide_height):
                warn("size_drift", f"Slide size differs from {reference}")
            expected = templates(target)
            if available.keys() != expected.keys():
                warn("master_drift", "Master/layout/theme set differs from template.")
        except Exception as exc:
            warn("template_unchecked", str(exc))
    else:
        warn("template_unchecked", "No identified target in audit or manifest.")
    report["template"] = str(reference) if reference else None
    seen = {}
    plans = {entry.get("page"): entry for entry in manifest.get("slides", []) if isinstance(entry, dict)}
    for p in range(1, len(deck.slides)+1):
        try:
            slide = deck.slides[p-1]
            layout = slide.slide_layout
            pair = signature(layout.slide_master), signature(layout)
            mi, li = available.get(pair, (None, None))
            if mi is None or (expected and pair not in expected):
                warn("master_drift", f"Unrecognized master/theme or layout {layout.name}", p)
            plan = plans.get(p, {})
            if any(k in plan and plan[k] != i for k, i in [("master", mi), ("layout", li)]):
                warn("layout_drift", f"Manifest differs from M{mi}/L{li}", p)
            page, notes = inspect_slide(slide, p, dims, warn)
            if notes in seen and notes:
                warn("notes_repeat", f"Same notes as page {seen[notes]}.", p)
            seen.setdefault(notes, p)
            title = slide.shapes.title
            style = str(title.placeholder_format.type) if title is not None else "fallback"
            if plan.get("role") in ("cover", "section"):
                style = plan["role"]
            page.update(master=mi, layout=li, layout_name=layout.name, master_sha256=pair[0],
                        layout_sha256=pair[1], role=plan.get("role"), title_style=style)
            report["slides"].append(page)
        except Exception as exc:
            warn("slide_unchecked", str(exc), p)
    compare(report["slides"], warn)


def check_render(out, manifest, report, warn):
    from PIL import Image
    n = report.get("slide_count", 0)
    if not manifest:
        warn("manifest_missing", "No readable render_manifest.json.")
    elif manifest.get("status") != "ok":
        warn("render_missing", f"Render status: {manifest.get('status')}. Inspect render_manifest.json.")
    if manifest.get("pptx_sha256") and manifest["pptx_sha256"] != report.get("pptx_sha256"):
        warn("render_stale", "PPTX hash differs from the last export.")
    for message in manifest.get("warnings") or []:
        warn("build_warning", str(message))
    pdf = out / "deck.pdf"
    if not pdf.is_file():
        warn("render_missing", "Missing deck.pdf.")
    else:
        try:
            if manifest.get("pdf_sha256") and sha(pdf.read_bytes()) != manifest["pdf_sha256"]:
                warn("render_stale", "PDF differs from the last export.")
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            with fitz.open(str(pdf)) as doc:
                if not doc.is_pdf or len(doc) != n:
                    warn("render_page_count", f"PDF has {len(doc)} pages, expected {n}.")
                for slide in report["slides"]:
                    p = slide["page"]
                    if p > len(doc):
                        continue
                    page = doc[p-1]
                    title = next((s["text"] for s in slide["text"] if s["role"] == "title"), "")
                    if norm(title) and norm(title) not in norm(page.get_text()):
                        warn("render_title", "Verify PDF title, clipping and font substitution.", p)
                    if slide["pictures"] and not page.get_images():
                        warn("render_images", "No raster image found in PDF. Check figure.", p)
        except Exception as exc:
            warn("pdf_unchecked", str(exc))
    previews = out / "previews"
    for p in range(1, n+1):
        png = previews / f"slide_{p:02d}.png"
        try:
            expected = manifest.get("preview_sha256", {}).get(png.name)
            if expected and sha(png.read_bytes()) != expected:
                warn("render_stale", f"{png.name} differs from the last export.", p)
            with Image.open(png) as im:
                if im.format != "PNG":
                    raise ValueError("Unexpected image format")
                w, h = report.get("slide_size_pt", im.size)
                if abs(im.width*h / (im.height*w) - 1) > .015:
                    warn("preview_ratio", f"Unexpected preview size {im.size}.", p)
                im.verify()
        except Exception as exc:
            warn("render_missing", f"{png.name}: {exc}", p)
    if len(list(previews.glob("slide_*.png"))) > n:
        warn("render_stale", "Extra PNGs present. Check page mapping.")


def verify(args):
    errors, warnings = [], []
    report = dict(errors=errors, warnings=warnings, slides=[])

    def warn(code, detail, page=None):
        if code == "title_drift" and any(w.get("page") == page and w["code"] == code for w in warnings):
            return
        item = dict(code=code, detail=detail)
        if page is not None:
            item["page"] = page
        warnings.append(item)

    def metadata(path):
        try:
            data = read(path)
            if isinstance(data, dict):
                return data
            raise ValueError("not a JSON object")
        except Exception as exc:
            warn("metadata_unavailable", f"{path.name}: {exc}")
            return {}

    case = metadata(args.case)
    audit = metadata(args.work / "template_audit.json")
    manifest = metadata(args.out / "render_manifest.json")
    try:
        fields = required_fields(case.get("output_contract"))
        low, high = slide_bounds(case)
    except Exception as exc:
        warn("contract_unchecked", str(exc))
        fields, low, high = [], None, None
    report.update(required_fields=fields, hard_bounds=[low, high])
    try:
        result = read(args.out / "result.json")
        if not isinstance(result, dict):
            errors.append("result.json: expected object with case_id and required fields")
        else:
            if "case_id" not in result or ("case_id" in case and case["case_id"] != result["case_id"]):
                errors.append("result.json: missing or mismatched case_id")
            missing = [key for key in fields if key not in result]
            if missing:
                errors.append("result.json: missing required fields " + ", ".join(missing))
    except Exception as exc:
        errors.append(f"result.json: {exc}")
    try:
        from pptx import Presentation
    except ImportError as exc:
        warn("pptx_unchecked", f"Install python-pptx for slide checks: {exc}")
        if not args.pptx.is_file():
            errors.append("PPTX missing")
    else:
        try:
            deck = Presentation(str(args.pptx))
            n = len(deck.slides)
            report.update(slide_count=n, pptx_sha256=sha(args.pptx.read_bytes()))
        except Exception as exc:
            errors.append(f"PPTX missing or unreadable: {exc}")
        else:
            if (low is not None and n < low) or (high is not None and n > high):
                errors.append(f"Slide count {n} outside required bounds [{low}, {high}]")
            ref = audit.get("template") or manifest.get("template")
            try:
                check_pages(deck, ref, manifest, report, warn)
            except Exception as exc:
                warn("layout_unchecked", str(exc))
    try:
        check_render(args.out, manifest, report, warn)
    except Exception as exc:
        warn("render_unchecked", str(exc))
    path = args.work / "delivery_check.json"
    args.work.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(errors)} errors, {len(warnings)} warnings. Inspect {path}")
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ("pptx", "out", "case", "work"):
        ap.add_argument("--" + flag, required=True, type=Path)
    raise SystemExit(verify(ap.parse_args()))
