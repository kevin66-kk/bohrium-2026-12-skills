"""Populate a supplied PowerPoint design, then export the saved presentation."""
import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import uuid
from copy import deepcopy
from pathlib import Path

import pptx
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.parts.chart import ChartPart
from pptx.util import Pt

TITLES = (PH.TITLE, PH.CENTER_TITLE, PH.VERTICAL_TITLE)
TEXT = (PH.BODY, PH.OBJECT, PH.SUBTITLE, PH.VERTICAL_BODY, PH.VERTICAL_OBJECT)
VISUAL = (PH.PICTURE, PH.CHART, PH.TABLE, PH.BITMAP)
LATENT = (PH.DATE, PH.FOOTER, PH.SLIDE_NUMBER, PH.HEADER)


def pdf_lib():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def digest(path):
    with Path(path).open("rb") as f:
        h = hashlib.sha256()
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
        return h.hexdigest()


def items(value):
    return value if isinstance(value, list) else ([] if value is None else [value])


def lines(value):
    return [s.strip() for v in items(value) for s in str(v).splitlines() if s.strip()]


def resolve(name, work):
    path = Path(name)
    if path.is_absolute():
        return path
    return next((p.resolve() for p in (work / path, Path("/input") / path, path)
                 if p.is_file()), work / path)


def kind(shape):
    return shape.placeholder_format.type if shape is not None and shape.is_placeholder else None


def box(shape):
    return tuple((v or 0) / 12700 for v in (shape.left, shape.top, shape.width, shape.height))


def choose(deck, row, role, warn):
    masters = deck.slide_masters
    try:
        mi = int(row.get("master", 0))
    except (TypeError, ValueError):
        mi = -1
    if not 0 <= mi < len(masters) or not len(masters[mi].slide_layouts):
        mi = next(i for i, m in enumerate(masters) if len(m.slide_layouts))
        warn(f"Missing master, using M{mi}")
    layouts = masters[mi].slide_layouts
    requested = row.get("layout")
    if requested is not None:
        for i, layout in enumerate(layouts):
            if str(requested) == str(i) or requested == layout.name:
                return mi, i, layout
        warn(f"Unknown layout {requested!r}, selecting by placeholder types")

    def score(layout):
        ph = [kind(p) for p in layout.placeholders]
        cover = PH.CENTER_TITLE in ph or PH.SUBTITLE in ph
        desired = 2 if row.get("body") and row["figures"] else 1
        slots = sum(t in TEXT + VISUAL for t in ph)
        return (12 * (cover == (role == "cover")) + 8 * any(t in TITLES for t in ph)
                + 5 * any(t in TEXT for t in ph) - 3 * abs(slots - desired)
                + 2 * (PH.OBJECT in ph) - 5 * (layout._element.get("type") in
                                               ("vertTx", "vertTitleAndTx", "secHead")))

    li = max(range(len(layouts)), key=lambda i: score(layouts[i]))
    return mi, li, layouts[li]


def read_slide(slide, n, warnings):
    """Reflow content only. Never import a source layout or flatten the slide."""
    body, figures, title, notes = [], [], "", ""

    def visit(shapes):
        nonlocal title
        for s in shapes:
            try:
                if kind(s) in LATENT or s.name in ("ppt2-number", "ppt2-footer"):
                    continue
                if hasattr(s, "shapes"):
                    warnings.append(f"Source p{n}: check grouping and reading order of {s.name}")
                    visit(s.shapes)
                elif s.has_chart or s.has_table or s._element.tag == qn("p:pic"):
                    figures.append({"original": s})
                elif s.has_text_frame and s.text.strip():
                    if not title and (kind(s) in TITLES or s.name == "ppt2-title"):
                        title = s.text
                    else:
                        body.extend(lines(s.text))
                elif not s.is_placeholder:
                    warnings.append(f"Source p{n}: review omitted non-text object {s.name}")
            except Exception as exc:
                warnings.append(f"Source p{n}: object {s.name} needs review ({exc})")
    visit(slide.shapes)
    if not title and body:
        title = body.pop(0)
        warnings.append(f"Source p{n}: first text used as title, verify reading order")
    if slide.has_notes_slide:
        frame = slide.notes_slide.notes_text_frame
        notes = frame.text if frame is not None else ""
    if slide._element.get("show") in ("0", "false"):
        warnings.append(f"Source p{n} was hidden, check inclusion and count")
    return dict(source_slide=n, title=title, body=body, notes=notes, figures=figures)


def merge_rows(spec, old, warnings):
    """Default is a sparse patch of the whole starting deck, in original order."""
    rows = [read_slide(sl, n, warnings) for n, sl in enumerate(old.slides, 1)] if old else []
    source = list(rows)
    ordered = spec.get("order") == "spec"
    if ordered:
        rows = []
    for i, edit in enumerate(spec.get("slides") or [], 1):
        if isinstance(edit, str):
            edit = {"title": edit}
        n = int(edit.get("source_slide", i if i <= len(source) else 0) or 0)
        valid = 1 <= n <= len(source)
        if n and not valid:
            warnings.append(f"Edit {i}: missing source slide {n}, using supplied content only")
        base = (source if ordered else rows)[n - 1] if valid else {}
        row = {**base, **edit}
        if "figures" not in edit and any(k in edit for k in ("figure", "chart", "table")):
            row["figures"] = items(edit.get("figure")) + [{k: edit[k]} for k in ("chart", "table") if k in edit]
        if valid and not ordered:
            rows[n - 1] = row
        else:
            rows.append(row)
    for row in rows:
        row["figures"] = items(row.get("figures"))
        row["body"] = lines(row.get("body"))
    return rows


def clear_samples(deck):
    # Custom shows and sections refer to the old slide IDs.
    for el in deck._element.xpath("./p:custShowLst|.//*[local-name()='sectionLst']"):
        el.getparent().remove(el)
    ids = deck.slides._sldIdLst
    for sid in list(ids):
        deck.part.drop_rel(sid.rId)
        ids.remove(sid)


def position(shape, rect):
    shape.left, shape.top, shape.width, shape.height = map(Pt, rect)


def frame(slide, ph, rect, label):
    if ph is None:
        ph = slide.shapes.add_textbox(*map(Pt, rect))
        ph.name = "ppt2-" + label
    elif any(abs(a - b) > .05 for a, b in zip(box(ph), rect)):
        position(ph, rect)
    return ph.text_frame


def font_run(run, style, size, label, inherit=True):
    run.font.size = Pt(size)
    if style.get("latin"):
        run.font.name = style["latin"]
    if style.get("ea"):
        pr = run._r.get_or_add_rPr()
        ea = pr.find(qn("a:ea"))
        if ea is None:
            ea = OxmlElement("a:ea")
            pr.insert_element_before(ea, "a:cs", "a:sym", "a:hlinkClick", "a:hlinkMouseOver")
        ea.set("typeface", style["ea"])
    if not inherit:
        run.font.color.theme_color = MSO_THEME_COLOR.TEXT_1
        if label == "title":
            run.font.bold = True


def fit(text, width, height, size, floor, gap):
    # Estimate weighted line lengths. The exported pages remain the authority.
    lengths = [sum(1 if unicodedata.east_asian_width(c) in ("F", "W") else
                   .32 if c.isspace() else .56 for c in line) for line in text]
    while True:
        count = sum(max(1, math.ceil(s * size / max(1, width))) for s in lengths)
        if count * size * 1.23 + gap * (len(text) - 1) <= height:
            return size, True
        if size <= floor:
            return size, False
        size = max(floor, size - 1)


def write(slide, ph, rect, label, text, style, record, warn, cover=False):
    text = lines(text)
    if not text:
        return
    tf = frame(slide, ph, rect, label)
    tf.clear()
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = Pt(4)
    tf.margin_top = tf.margin_bottom = Pt(2)
    tf.vertical_anchor = MSO_ANCHOR.TOP if label == "body" and not cover else MSO_ANCHOR.MIDDLE
    base, floor = {"title": (36 if cover else 30, 22), "body": (21, 16),
                   "caption": (13, 11), "footer": (11, 9), "number": (11, 9)}[label]
    requested = float(style.get("footer" if label == "number" else label, base))
    base = max(floor, min(400, requested))
    if requested != base:
        warn(f"{label}: requested {requested:g} pt outside safe range, using {base:g} pt")
    gap = 8 if label == "body" else 0
    width = rect[2] - (32 if label == "body" and ph is not None else 8)
    size, fits = fit(text, width, rect[3] - 4, base, floor, gap)
    if not fits or size < base:
        warn(f"{label}: {base:g}→{size:g} pt. " + ("Shorten or move detail to notes, overflow risk."
                                                  if not fits else "Review line breaks."))
    for i, line in enumerate(text):
        p = tf.add_paragraph() if i else tf.paragraphs[0]
        p.space_before, p.space_after, p.line_spacing = Pt(0), Pt(gap if i < len(text)-1 else 0), 1.0
        if label in ("caption", "footer", "number"):
            p.alignment = PP_ALIGN.RIGHT if label == "number" else PP_ALIGN.CENTER
        run = p.add_run()
        run.text = line
        font_run(run, style, size, label, ph is not None)
        if label == "number":
            run._r.tag = qn("a:fld")
            run._r.set("type", "slidenum")
            run._r.set("id", "{" + str(uuid.uuid4()).upper() + "}")
    record["text"].append(dict(role=label, pt=size, box=[round(v, 2) for v in rect],
                               idx=ph.placeholder_format.idx if ph is not None else None))


def content_boxes(slide, width, height, row, spec, record, warn):
    """Use the selected layout's actual rectangles. Repair only missing or invalid slots."""
    layout = slide.slide_layout
    style = spec.get("font", {})
    cover = record["role"] == "cover"
    margin = width * .05
    bottom = height * .915

    def valid(ph, fallback, label):
        if ph is not None:
            x, y, w, h = box(ph)
            if min(x, y) >= -.1 and w > 5 and h > 5 and x+w <= width+.1 and y+h <= height+.1:
                return x, y, w, h
        warn(f"{label}: missing or unusable geometry, using safe area")
        return fallback

    for label, typ, text, default in [
        ("footer", PH.FOOTER, spec.get("footer"), (margin, height*.93, width*.7, height*.055)),
        ("number", PH.SLIDE_NUMBER, record["page"] if spec.get("numbers", True) else None,
         (width*.84, height*.93, width*.11, height*.055))
    ]:
        if not text:
            continue
        parent = next((p for p in layout.placeholders if kind(p) == typ), None)
        ph = None
        if parent is not None:
            slide.shapes.clone_placeholder(parent)
            ph = slide.placeholders[parent.placeholder_format.idx]
        rect = valid(ph, default, label)
        write(slide, ph, rect, label, text, style, record, warn)
        if rect[1] > .7 * height:
            bottom = min(bottom, rect[1] - 6)

    phs = list(slide.placeholders)
    title = next((s for s in phs if kind(s) in TITLES), None)
    head = valid(title, (margin, height*.035, width*.9, height*.15), "title")
    if not row.get("title"):
        warn("Missing title")
    write(slide, title, head, "title", row.get("title"), style, record, warn, cover)
    top = head[1] + head[3] + 10
    if top >= bottom - 50:
        top = height*.05
        bottom = max(top + 50, head[1] - 10)
    area = (margin, top, width*.9, bottom-top)
    slots = [p for p in phs if kind(p) in TEXT + VISUAL]
    # Caption layouts often list the large object before the dedicated text slot.
    body = next((s for s in slots if kind(s) in (PH.BODY, PH.SUBTITLE)), None)
    if body is None:
        body = next((s for s in slots if kind(s) in TEXT), None)
    obj = next((s for s in slots if kind(s) in VISUAL), None)
    if obj is None:
        obj = next((s for s in slots if s is not body), None)
    if not row["body"] and obj is None:
        obj = body
    graphic = valid(obj, area, "figure") if obj is not None and row["figures"] else None
    if row["body"]:
        main = valid(body, area, "body")
        x, y, w, h = main
        if y < bottom-30 and y+h > bottom:
            h = bottom-y
            main = (x, y, w, h)
        if graphic and row["figures"]:
            gx, gy, gw, gh = graphic
            if min(x+w, gx+gw)-max(x, gx) > 2 and min(y+h, gy+gh)-max(y, gy) > 2:
                warn("Overlapping body and figure slots. Splitting the content area.")
                graphic = None
        if row["figures"] and graphic is None:
            if w > h*1.25:
                main = (x, y, w*.37, h)
                graphic = (x+w*.40, y, w*.60, h)
            else:
                main = (x, y, w, h*.32)
                graphic = (x, y+h*.35, w, h*.65)
            record["split"] = "shared content placeholder"
        write(slide, body, main, "body", row["body"], style, record, warn, cover)
    return graphic or area, obj


def crop_pdf(pic, work):
    path = resolve(pic["pdf"], work)
    number = int(pic.get("page", 1))
    if number < 1:
        raise ValueError("PDF page numbers start at 1")
    fitz = pdf_lib()
    with fitz.open(str(path)) as doc:
        page = doc[number - 1]
        area = page.rect
        if pic.get("clip"):
            # The audit reports unrotated page coordinates, including on landscape scans.
            clip = fitz.Rect(pic["clip"]) * page.rotation_matrix
            if clip.is_empty or not area.contains(clip):
                raise ValueError(f"PDF clip outside p{number}: {clip} vs {area}")
            area = clip
        scale = min(4, 2600 / max(area.width, area.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=area, alpha=False)
        return pix.tobytes("png")


def picture(slide, rect, pic, work, log):
    orig = pic.get("original")
    crop = (0, 0, 0, 0)
    if orig is not None:
        blob = orig.image.blob
        crop = (orig.crop_left, orig.crop_top, orig.crop_right, orig.crop_bottom)
    elif "pdf" in pic:
        blob = crop_pdf(pic, work)
    else:
        blob = resolve(pic["path"], work).read_bytes()
    with Image.open(io.BytesIO(blob)) as image:
        iw, ih = image.size
    x, y, w, h = rect
    l, t, r, b = crop
    iw, ih = iw * (1-l-r), ih * (1-t-b)
    if min(iw, ih) <= 0:
        raise ValueError("invalid picture crop")
    scale = min(w/iw, h/ih)
    pw, ph = iw*scale, ih*scale
    bounds = (x+(w-pw)/2, y+(h-ph)/2, pw, ph)
    shape = slide.shapes.add_picture(io.BytesIO(blob), *map(Pt, bounds))
    if any(crop):
        shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom = crop
    log.update(kind="picture", sha256=hashlib.sha256(blob).hexdigest(),
               box=[round(v, 2) for v in bounds], crop=list(crop))
    return shape


def transfer_chart(slide, rect, chart, warn):
    """Preserve chart XML and its embedded workbook, with destination-local part names."""
    src = chart.part
    package = slide.part.package
    dest = ChartPart.load(package.next_partname(ChartPart.partname_template),
                          src.content_type, package, src.blob)
    rid = slide.part.relate_to(dest, RT.CHART)
    mapping = {}
    for rel in src.rels.values():
        if rel.is_external or rel.target_part.rels:
            warn("Chart has external or nested dependencies. Check workbook and links manually.")
            for tag in dest._element.xpath(".//*[@r:id]"):
                if tag.get(qn("r:id")) == rel.rId:
                    tag.getparent().remove(tag)
            continue
        part = rel.target_part
        name = re.sub(r"\d*$", "%d", str(part.partname).rsplit(".", 1)[0], count=1)
        name += "." + str(part.partname).rsplit(".", 1)[1]
        copy = type(part).load(package.next_partname(name), part.content_type, package, part.blob)
        mapping[rel.rId] = dest.relate_to(copy, rel.reltype)
    for node in dest._element.iter():
        for attr, value in list(node.attrib.items()):
            if attr.startswith("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"):
                node.set(attr, mapping.get(value, value))
    elm = slide.shapes._add_chart_graphicFrame(rid, *map(Pt, rect))
    return slide.shapes._shape_factory(elm)


def chart_frame(slide, rect, cfg):
    types = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
             "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE}
    data = CategoryChartData()
    data.categories = cfg["categories"]
    series = cfg["series"]
    if isinstance(series, dict):
        series = [dict(name=k, values=v) for k, v in series.items()]
    for s in series:
        if len(s["values"]) != len(cfg["categories"]):
            raise ValueError("category and series lengths differ")
        data.add_series(s["name"], s["values"], s.get("format"))
    frame = slide.shapes.add_chart(types[cfg.get("type", "column")], *map(Pt, rect), data)
    chart = frame.chart
    chart.has_legend = len(series) > 1 or cfg.get("type") == "pie"
    if cfg.get("title"):
        chart.has_title = True
        chart.chart_title.text_frame.text = cfg["title"]
    for attr, name in (("value_axis", "y_title"), ("category_axis", "x_title")):
        if cfg.get(name) and cfg.get("type") != "pie":
            axis = getattr(chart, attr)
            axis.has_title = True
            axis.axis_title.text_frame.text = cfg[name]
    return frame


def table_frame(slide, rect, pic, style, warn):
    old = pic.get("original")
    if old is not None:
        rows = [[cell.text for cell in row.cells] for row in old.table.rows]
    else:
        rows = pic["table"]
    nr, nc = len(rows), max(len(row) for row in rows)
    x, y, w, h = rect
    height = min(h, nr * 42)
    if height/nr < 22 or w/nc < 50:
        warn("Dense table. Check units, cell wrapping and font size.")
    frame = slide.shapes.add_table(nr, nc, *map(Pt, (x, y+(h-height)/2, w, height)))
    table = frame.table
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            if old is not None:
                source = old.table.cell(i, j)
                if source.is_spanned:
                    continue
                if source.is_merge_origin:
                    cell.merge(table.cell(i+source.span_height-1, j+source.span_width-1))
            cell.text = "" if value is None else str(value)
            for p in cell.text_frame.paragraphs:
                for run in p.runs:
                    font_run(run, style, style.get("table", 14), "table")
    return frame


def visuals(slide, area, ph, row, style, work, record, warn):
    figs = row["figures"]
    if not figs:
        return
    left, top, width, height = area
    cols = min(len(figs), max(1, int(row.get("columns") or
                                   (2 if len(figs) > 1 and width >= height else 1))))
    rows = math.ceil(len(figs) / cols)
    w, h = (width - (cols-1)*12)/cols, (height - (rows-1)*10)/rows
    for i, pic in enumerate(figs):
        if isinstance(pic, str):
            pic = {"path": pic}
        if not isinstance(pic, dict):
            warn(f"Figure {i+1}: expected a source path or object, skipped")
            continue
        orig = pic.get("original")
        x, y = left + (w+12)*(i % cols), top + (h+10)*(i // cols)
        log = {k: pic[k] for k in ("pdf", "path", "page", "clip", "caption", "source") if k in pic}
        record["figures"].append(log)
        if orig is not None:
            log["source_object"] = orig.name
        cap = 36 if pic.get("caption") else 0
        rect = (x, y, w, h-cap)
        try:
            if min(w, h-cap) < 12:
                raise ValueError("insufficient figure area")
            if "table" in pic or (orig is not None and orig.has_table):
                shape = table_frame(slide, rect, pic, style, warn)
                log["kind"] = "table"
            elif "chart" in pic or (orig is not None and orig.has_chart):
                shape = (transfer_chart(slide, rect, orig.chart, warn) if orig is not None
                         else chart_frame(slide, rect, pic["chart"]))
                shape.chart.font.size = Pt(style.get("chart", 13))
                if style.get("latin"):
                    shape.chart.font.name = style["latin"]
                log["kind"] = "chart"
            else:
                shape = picture(slide, rect, pic, work, log)
                record["pictures"] += 1
            if cap:
                write(slide, None, (x, y+h-cap, w, cap), "caption", pic["caption"], style, record, warn)
            compatible = {"picture": (PH.PICTURE, PH.BITMAP), "table": (PH.TABLE,), "chart": (PH.CHART,)}
            if len(figs) == 1 and kind(ph) in compatible[log["kind"]] + (PH.OBJECT,):
                # Retain idx even when fitting a smaller image within an object placeholder.
                nv = shape._element.xpath("./*/p:nvPr")[0]
                nv.insert(0, deepcopy(ph._element.xpath(".//p:ph")[0]))
                ph._element.getparent().remove(ph._element)
                log["idx"] = ph.placeholder_format.idx
        except Exception as exc:
            log["error"] = str(exc)
            warn(f"Figure {i+1} incomplete: {exc}. Inspect the original and repair.")


def build(spec, work, path, manifest):
    template = resolve(spec["template"], work)
    deck = Presentation(str(template))
    # Reuse unambiguous authored footer text, never the master's sample prompt.
    if "footer" not in spec:
        footers = {s.text.strip() for slide in deck.slides for s in slide.placeholders
                   if kind(s) == PH.FOOTER and s.has_text_frame and s.text.strip()}
        if len(footers) == 1 and next(iter(footers)).casefold() not in ("footer", "页脚"):
            spec["footer"] = next(iter(footers))
            manifest["warnings"].append("Reused the template slide footer. Confirm its wording.")
        elif len(footers) > 1:
            manifest["warnings"].append("Multiple template footers. Set footer explicitly if needed.")
    manifest.update(template=str(template), template_sha256=digest(template),
                    font=spec.get("font", {}), footer=spec.get("footer"), python_pptx=pptx.__version__)
    old = None
    if spec.get("starting"):
        start = resolve(spec["starting"], work)
        old = Presentation(str(start))
        manifest.update(starting=str(start), starting_sha256=digest(start), source_count=len(old.slides))
    rows = merge_rows(spec, old, manifest["warnings"])
    if not rows:
        raise ValueError("Provide slides or an actual starting deck")
    clear_samples(deck)
    for n, row in enumerate(rows, 1):
        def warn(message):
            manifest["warnings"].append(f"p{n}: {message}")
        role = row.get("role") or ("cover" if n == 1 else "content")
        mi, li, layout = choose(deck, row, role, warn)
        slide = deck.slides.add_slide(layout)
        record = dict(page=n, master=mi, layout=li, layout_name=layout.name, role=role,
                      title=row.get("title", ""), source_slide=row.get("source_slide"),
                      evidence=row.get("evidence"), text=[], figures=[], pictures=0)
        manifest["slides"].append(record)
        area, ph = content_boxes(slide, deck.slide_width.pt, deck.slide_height.pt, row,
                                 spec, record, warn)
        visuals(slide, area, ph, row, spec.get("font", {}), work, record, warn)
        if row.get("notes"):
            notes = slide.notes_slide.notes_text_frame
            if notes is not None:
                notes.text = "\n".join(str(s) for s in items(row["notes"]))
            else:
                warn("Notes master lacks a body placeholder. Add notes manually.")
        else:
            warn("Add original speaker notes explaining evidence and transition.")
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        stage = Path(tmp) / path.name
        deck.save(str(stage))
        Presentation(str(stage))
        shutil.move(str(stage), str(path))


def _rasterize(pdf, scratch, manifest):
    """Return numbered PNGs made from this export. Keep a good PDF on raster failure."""
    warnings = manifest["warnings"]
    pages = {}
    try:
        fitz = pdf_lib()
        with fitz.open(str(pdf)) as doc:
            manifest.update(rasterizer="PyMuPDF " + str(getattr(fitz, "VersionBind", "")),
                            pdf_pages=len(doc), pdf_inspection=[])
            for number, page in enumerate(doc, 1):
                path = scratch / f"page-{number}.png"
                scale = 1600 / max(page.rect.width, page.rect.height)
                page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(str(path))
                pages[number] = path
                try:
                    text = page.get_text()
                    fonts = sorted({f[3].split("+")[-1] for f in page.get_fonts()})
                    images = len(page.get_image_info())
                    info = dict(page=number, fonts=fonts, images=images, text_chars=len(text))
                    manifest["pdf_inspection"].append(info)
                    if number <= len(manifest["slides"]):
                        slide = manifest["slides"][number - 1]
                        title = str(slide.get("title") or "")
                        if title and "".join(title.split()) not in "".join(text.split()):
                            warnings.append(f"p{number}: title not found intact in PDF text. Check clipping, fonts or outlines.")
                        if slide.get("pictures") and not images:
                            warnings.append(f"p{number}: no raster images detected in PDF. Compare figures visually.")
                        faces = [re.sub(r"[^\w]", "", f.casefold()) for f in fonts]
                        for script, pattern in (("latin", "[a-zA-Z]"), ("ea", "[一-鿿]")):
                            requested = manifest.get("font", {}).get(script)
                            if requested and re.search(pattern, text):
                                key = re.sub(r"[^\w]", "", requested.casefold())
                                if key and not any(key in name for name in faces):
                                    warnings.append(f"p{number}: verify possible substitution of {requested} in PDF.")
                    if "\ufffd" in text:
                        warnings.append(f"p{number}: replacement character in PDF text. Check glyphs.")
                except Exception as exc:
                    warnings.append(f"p{number}: PDF text/font inspection incomplete: {exc}")
            return pages
    except Exception as exc:
        warnings.append(f"PyMuPDF rasterization incomplete: {exc}")
    tool = shutil.which("pdftoppm")
    if not tool:
        warnings.append("pdftoppm unavailable. Check PNG coverage.")
        return pages
    cmd = [tool, "-png", "-scale-to", "1600", str(pdf), str(scratch / "poppler")]
    proc = subprocess.run(cmd, capture_output=True, timeout=90)
    if proc.returncode:
        warnings.append("pdftoppm failed: " + proc.stderr.decode("utf-8", "replace")[-500:])
        return pages
    manifest.update(rasterizer="pdftoppm", pdf_inspection=[])
    pages = {int(p.stem.split("-")[-1]): p for p in scratch.glob("poppler-*.png")}
    manifest["pdf_pages"] = len(pages)
    return pages


def render(deck, work, manifest):
    """Convert the saved deck in a new LO profile and publish only this run's files."""
    deck, work = deck.resolve(), work.resolve()
    pdf = deck.with_suffix(".pdf")
    previews = deck.parent / "previews"
    warnings = manifest["warnings"]
    manifest.update(status="failed", pdf=None, previews=[], pptx_sha256=digest(deck))
    try:
        work.mkdir(parents=True, exist_ok=True)
        if previews.is_symlink():
            raise ValueError("Refusing to write through linked preview directory")
        previous = [p for p in [pdf, *previews.glob("slide_*.png")]
                    if p.is_file() and (p == pdf or re.fullmatch(r"slide_\d+\.png", p.name))]
        if previous:
            archive = Path(tempfile.mkdtemp(dir=work, prefix="prior-render-"))
            manifest["archived_derivatives"] = str(archive)
            for path in previous:
                shutil.move(str(path), str(archive / path.name))
        office = shutil.which("soffice") or shutil.which("libreoffice")
        if not office:
            manifest["status"] = "unavailable"
            warnings.append("LibreOffice (soffice/libreoffice) unavailable on PATH. No PDF or PNG previews generated.")
            return
        with tempfile.TemporaryDirectory(dir=work, prefix="render-") as tmp:
            scratch = Path(tmp)
            opts = dict(cwd=tmp, capture_output=True, encoding="utf-8", errors="replace",
                        env=dict(os.environ, TMPDIR=tmp, TEMP=tmp, TMP=tmp))
            command = [office, "-env:UserInstallation=" + (scratch / "profile").as_uri(),
                       "--headless", "--nologo", "--nodefault", "--nofirststartwizard"]
            manifest["renderer"] = office
            try:
                version = subprocess.run(command + ["--version"], timeout=12, **opts)
                manifest["renderer_version"] = (version.stdout or version.stderr).strip()[:250]
            except Exception as exc:
                warnings.append(f"LibreOffice version query failed: {exc}")
            proc = subprocess.run(command + ["--convert-to", "pdf:impress_pdf_Export",
                                              "--outdir", tmp, str(deck)], timeout=120, **opts)
            manifest.update(render_log=(proc.stdout + proc.stderr).strip()[-1500:], exit_code=proc.returncode)
            fresh = scratch / pdf.name
            if proc.returncode or not fresh.is_file():
                raise RuntimeError("LibreOffice did not complete export. Inspect render_log.")
            with fresh.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise ValueError("LibreOffice output missing PDF signature")
            shutil.move(str(fresh), str(pdf))
            manifest.update(status="partial", pdf=str(pdf), pdf_sha256=digest(pdf))
            pages = _rasterize(pdf, scratch, manifest)
            previews.mkdir(exist_ok=True)
            manifest["preview_sha256"] = {}
            saved = set()
            for number, source in sorted(pages.items()):
                with source.open("rb") as stream:
                    if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                        warnings.append(f"p{number}: invalid PNG")
                        continue
                dest = previews / f"slide_{number:02d}.png"
                shutil.move(str(source), str(dest))
                manifest["previews"].append(str(dest))
                manifest["preview_sha256"][dest.name] = digest(dest)
                saved.add(number)
            count = len(manifest["slides"])
            if count and saved == set(range(1, count + 1)) and manifest.get("pdf_pages") == count:
                manifest["status"] = "ok"
            else:
                warnings.append(f"Render count mismatch: slides={count}, PDF={manifest.get('pdf_pages')}, PNG={len(saved)}")
    except Exception as exc:
        warnings.append(f"Render incomplete: {exc}")


def load(path, default):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return default


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=Path("/app/work/adapt_spec.json"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--render-only", action="store_true", help="Export the current deck.pptx unchanged")
    args = parser.parse_args()
    work, out = args.spec.resolve().parent, args.out.resolve()
    work.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(work)
    out.mkdir(parents=True, exist_ok=True)
    deck = out / "deck.pptx"
    report = out / "render_manifest.json"
    manifest = dict(pptx=str(deck), slides=[], warnings=[])
    try:
        audit = load(work / "template_audit.json", {})
    except (OSError, ValueError) as exc:
        manifest["warnings"].append(f"Read audit manually: {exc}")
        audit = {}
    if args.render_only:
        prs = Presentation(str(deck))
        manifest.update(template=audit.get("template"), render_only=True)
        lookup = {l.part.partname: (mi, li) for mi, m in enumerate(prs.slide_masters)
                  for li, l in enumerate(m.slide_layouts)}
        for n, slide in enumerate(prs.slides, 1):
            mi, li = lookup[slide.slide_layout.part.partname]
            t = slide.shapes.title
            manifest["slides"].append(dict(page=n, master=mi, layout=li, title=t.text if t is not None else "",
                pictures=sum(s._element.tag == qn("p:pic") for s in slide.shapes)))
        if report.is_file():
            backup = Path(tempfile.mkdtemp(dir=work, prefix="prior-manifest-")) / report.name
            shutil.copyfile(report, backup)
            manifest["prior_manifest"] = str(backup)
            try:
                previous = load(backup, {})
                for key in ("template", "template_sha256", "starting", "starting_sha256", "source_count"):
                    if previous.get(key):
                        manifest[key] = previous[key]
                # Keep prior provenance separate from actual post-edit layout measurements.
                manifest["original_build"] = previous.get("original_build") or {
                    key: previous.get(key) for key in ("slides", "font", "footer", "warnings", "pptx_sha256")}
            except (OSError, ValueError, AttributeError) as exc:
                manifest["warnings"].append(f"Prior manifest unreadable: {exc}")
    else:
        spec = load(args.spec, {})
        if isinstance(spec, list):
            spec = {"slides": spec}
        spec.setdefault("template", audit.get("template"))
        if not spec.get("slides"):
            spec.setdefault("starting", audit.get("starting"))
        if not spec.get("template"):
            parser.error("Set template to the actual PPTX path after checking the source audit.")
        build(spec, work, deck, manifest)
    render(deck, work, manifest)
    report.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{deck} ({len(manifest['slides'])} slides), render={manifest['status']}. Read {report}")
    for warning in manifest["warnings"][:10]:
        print(warning)


if __name__ == "__main__":
    main()
