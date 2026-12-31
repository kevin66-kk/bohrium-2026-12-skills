"""Apply an explicit page plan to a real PowerPoint package. Never create a blank deck."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

EMU = 914400
FOOT = {"FOOTER", "DATE", "SLIDE_NUMBER", "HEADER"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def dump(path, data):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def pdf_lib():
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    return fitz


def source(root, name):
    if not name:
        raise ValueError("Specify an actual input file")
    p = (root / name).resolve()
    p.relative_to(root)
    if not p.is_file():
        raise FileNotFoundError(p)
    return p


def ph(shape):
    if not shape.is_placeholder:
        return ""
    t = shape.placeholder_format.type
    return getattr(t, "name", str(t).split()[0])


def box(shape):
    coords = (shape.left, shape.top, shape.width, shape.height)
    if any(v is None for v in coords):
        return None
    return tuple(v / EMU for v in coords)


def units(b):
    if len(b) != 4 or min(b[2:]) <= 0:
        raise ValueError(f"Invalid box [x,y,w,h] inches: {b}")
    return [round(x * EMU) for x in b]


def fit(b, ratio):
    x, y, w, h = b
    a, d = min(w, h * ratio), min(h, w / ratio)
    return (x + (w-a)/2, y + (h-d)/2, a, d)


def write_text(tf, lines, pt=None):
    """Retain paragraph properties, first run styling and theme inheritance."""
    old = list(tf.paragraphs)
    for i, line in enumerate(lines or [""]):
        p = old[i] if i < len(old) else tf.add_paragraph()
        if p.text != str(line):
            if p.runs and not p._p.xpath("./a:fld|./a:br") and "\n" not in str(line):
                p.runs[0].text = str(line)
                for r in p.runs[1:]:
                    p._p.remove(r._r)
            else:
                p.text = str(line)
        if pt:
            p.font.size = Pt(pt)
            for r in p.runs:
                r.font.size = Pt(pt)
    for p in old[max(1, len(lines)):]:
        tf._txBody.remove(p._p)


def add_text(slide, b, lines, pt, name):
    shape = slide.shapes.add_textbox(*units(b))
    shape.name = name
    tf = shape.text_frame
    tf.word_wrap = True
    tf.auto_size = NoneSize
    tf.margin_top = tf.margin_bottom = Pt(1)
    write_text(tf, lines, pt)
    return shape


def data_rows(path, item):
    if path.suffix.lower() not in (".csv", ".tsv"):
        raise ValueError("Native tables and redraws require CSV or TSV source")
    with path.open(encoding="utf-8-sig", newline="") as f:
        data = list(csv.reader(f, delimiter="\t" if path.suffix.lower() == ".tsv" else ","))
    if len(data) < 2 or not data[0] or any(len(r) != len(data[0]) for r in data):
        raise ValueError("Need rectangular data with a header and at least one row")
    if len(set(data[0])) != len(data[0]):
        raise ValueError("Ambiguous column names")
    cols = [data[0].index(c) for c in item.get("columns", data[0])]
    rows = item.get("rows", list(range(1, len(data))))
    if not rows or not cols or any(i <= 0 or i >= len(data) for i in rows):
        raise ValueError("rows are 1-based data records, excluding the header")
    return [[data[i][j] for j in cols] for i in [0, *rows]]


def series(path, item, record):
    if not record["redraw_allowed"]:
        raise ValueError("Confirm redraw permission in the task before setting allow_redraw")
    rows = data_rows(path, item)
    x, y = (rows[0].index(item[k]) for k in ("x", "y"))
    xs = [r[x] for r in rows[1:]]
    ys = [float(r[y]) for r in rows[1:]]
    if any(not (-float("inf") < v < float("inf")) for v in ys):
        raise ValueError("Non-finite observation")
    record["data"] = rows
    return xs, ys


def figure(path, item, record):
    from PIL import Image
    ext = path.suffix.lower()
    buf = io.BytesIO()
    if ext == ".pdf":
        fitz = pdf_lib()
        with fitz.open(path) as doc:
            n = item["page"]
            if not 1 <= n <= len(doc):
                raise ValueError("PDF page numbers start at 1")
            page = doc[n-1]
            page.set_rotation(0)
            if "xref" in item:
                if not any(i[0] == item["xref"] for i in page.get_images(full=True)):
                    raise ValueError("Image xref does not belong to this page")
                buf.write(doc.extract_image(item["xref"])["image"])
            else:
                rect = fitz.Rect(item["clip"])
                if rect.is_empty or not page.rect.contains(rect):
                    raise ValueError(f"Bad PDF crop {rect} vs {page.rect}")
                buf.write(page.get_pixmap(clip=rect, dpi=item.get("dpi", 240),
                                          colorspace=fitz.csRGB, alpha=False).tobytes("png"))
    elif ext in (".csv", ".tsv"):
        xs, ys = series(path, item, record)
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
        chart, ax = plt.subplots(figsize=(6, 3.6), layout="constrained")
        if item["kind"] == "bar":
            ax.bar(range(len(xs)), ys)
            ax.set_xticks(range(len(xs)), xs)
        elif item["kind"] == "line":
            ax.plot([float(x) for x in xs], ys, "o-")
        else:
            raise ValueError("Expected bar or line")
        ax.set(xlabel=item["x"], ylabel=item["y"])
        chart.savefig(buf, dpi=240, format="png")
        plt.close(chart)
    else:
        buf.write(path.read_bytes())
    with Image.open(buf) as im:
        im.verify()
        ratio = im.width / im.height
    buf.seek(0)
    record["image_sha256"] = hashlib.sha256(buf.getvalue()).hexdigest()
    return buf, ratio


def put_visual(slide, item, area, table, root, record, target):
    path = source(root, item["source"])
    record.update(spec=item, source_sha256=digest(path))
    b = item.get("box") or (box(target) if target is not None else area)
    x, y, w, h = b
    caption = item.get("caption")
    if not caption and not target:
        raise ValueError("Supply an editable figure/table caption with source locator")
    reserve = item.get("caption_height", .48) if caption and "caption_box" not in item else 0
    slot = (x, y, w, h-reserve)
    if slot[3] <= 0:
        raise ValueError("Insufficient height for visual and caption")
    if target is not None and target.has_chart:
        from pptx.chart.data import CategoryChartData
        xs, ys = series(path, item, record)
        if len(target.chart.series) != 1:
            raise ValueError("Only single-series category chart replacement supported")
        chart = CategoryChartData()
        chart.categories = xs
        chart.add_series(item["y"], ys)
        target.chart.replace_data(chart)
        shape = target
    elif table:
        rows = data_rows(path, item)
        record["data"] = rows
        nr, nc = len(rows), len(rows[0])
        shape = target
        if shape is None:
            shape = slide.shapes.add_table(nr, nc, *units(slot))
        if not shape.has_table or (len(shape.table.rows), len(shape.table.columns)) != (nr, nc):
            raise ValueError("Existing table dimensions differ")
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                write_text(shape.table.cell(r, c).text_frame, [value], item.get("pt", 14))
    else:
        buf, ratio = figure(path, item, record)
        coords = units(fit(slot, ratio))
        if target is None:
            shape = slide.shapes.add_picture(buf, *coords)
        else:
            from pptx.oxml.ns import qn
            if target.shape_type != PIC:
                raise ValueError("shape_id must refer to an existing picture")
            shape = target
            _, rid = slide.part.get_or_add_image_part(buf)
            shape._element.blipFill.blip.set(qn("r:embed"), rid)
            shape.crop_left = shape.crop_right = shape.crop_top = shape.crop_bottom = 0
            shape.left, shape.top, shape.width, shape.height = coords
    record["shape_id"] = shape.shape_id
    if caption:
        cb = item.get("caption_box", (x, y+h-reserve, w, reserve))
        record["caption_id"] = add_text(slide, cb, caption.splitlines(), item.get("caption_pt", 12),
                                        f"Source {shape.shape_id}").shape_id


def copy_footers(slide, example):
    """Use actual footer fields where present. Leave disabled date/number fields latent."""
    existing = {ph(s): s for s in example.placeholders} if example is not None else {}
    for place in slide.slide_layout.placeholders:
        kind = ph(place)
        if kind not in FOOT:
            continue
        src = existing.get(kind, place)
        if kind not in existing and (kind != "FOOTER" or not src.text.strip()):
            continue
        if src.element.xpath(".//@r:id | .//@r:embed | .//@r:link"):
            continue
        clone = deepcopy(src.element)
        clone.xpath("./p:nvSpPr/p:cNvPr")[0].set("id", str(slide.shapes._next_shape_id))
        slide.shapes._spTree.insert_element_before(clone, "p:extLst")


def populate(prs, slide, row, root, manifest, page):
    width, height = prs.slide_width/EMU, prs.slide_height/EMU
    master = slide.slide_layout.slide_master
    bottom = height - .35
    for layer in (master, slide.slide_layout, slide):
        for s in layer.shapes:
            b = box(s)
            if b and b[1] > .70*height and (ph(s) in FOOT or layer != slide and b[3] < .9):
                bottom = min(bottom, b[1] - .08)
    shapes = {s.shape_id: s for s in slide.shapes}

    def placeholder(key, kinds):
        idx = row.get(key + "_idx")
        if idx is not None:
            obj = slide.placeholders[idx]
            if ph(obj) in FOOT:
                raise ValueError("Protected placeholder")
            return obj
        return next((s for s in slide.placeholders if ph(s) in kinds), None)

    title = placeholder("title", {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"})
    body = placeholder("body", {"BODY", "OBJECT", "SUBTITLE", "VERTICAL_BODY", "VERTICAL_OBJECT"})
    tb = row.get("title_box") or (box(title) if title is not None else None) or (.42, .22, width-.84, 1)
    if "title" in row:
        if title is None:
            add_text(slide, tb, [row["title"]], row.get("title_pt", 30), "Claim")
        else:
            if "title_box" in row:
                title.left, title.top, title.width, title.height = units(tb)
            if title.text != row["title"] or "title_pt" in row:
                write_text(title.text_frame, [row["title"]], row.get("title_pt"))
    top = tb[1]+tb[3]+.1
    area = box(body) if body is not None else None
    x, y, w, h = area or (.45, top, width-.9, bottom-top)
    if y < top and row["op"] == "insert" and top < y+h-.4:
        h, y = h-(top-y), top
    h = min(h, bottom-y)
    visuals = [(v, False) for v in row.get("figures", [])] + [(v, True) for v in row.get("tables", [])]
    auto = [v for v, _ in visuals if "box" not in v and "shape_id" not in v]
    bullets = row.get("bullets")
    body_box = (x, y, w, h)
    if auto and bullets:
        other = next((s for s in slide.placeholders if ph(s) in {"OBJECT", "PICTURE", "BODY", "TABLE"}
                      and s.shape_id != getattr(body, "shape_id", None) and box(s)), None)
        if other is not None:
            x, y, w, h = box(other)
            h = min(h, bottom-y)
        else:
            left = w*row.get("split", .39)
            body_box = (x, y, left-.12, h)
            x, w = x+left+.08, w-left-.08
    if bullets is not None and (bullets or body is not None and body.text):
        bb = row.get("body_box", body_box)
        if body is None:
            add_text(slide, bb, bullets, row.get("body_pt", 20), "Argument")
        else:
            if "body_box" in row or row["op"] == "insert" or auto:
                body.left, body.top, body.width, body.height = units(bb)
            if body.text != "\n".join(bullets) or "body_pt" in row:
                size = row.get("body_pt", 19 if auto and row["op"] == "insert" else None)
                write_text(body.text_frame, bullets, size)
    for rep in row.get("replacements", []):
        s = shapes[rep["shape_id"]]
        if ph(s) in FOOT or not s.has_text_frame:
            raise ValueError(f"Protected or non-text shape {s.name}")
        if "find" in rep:
            matches = [r for p in s.text_frame.paragraphs for r in p.runs if rep["find"] in r.text]
            if len(matches) != 1 or matches[0].text.count(rep["find"]) != 1:
                raise ValueError("find must match once within a single run")
            matches[0].text = matches[0].text.replace(rep["find"], rep["text"])
        else:
            write_text(s.text_frame, rep["text"].split("\n"), rep.get("pt"))
    i = 0
    for v, table in visuals:
        target = shapes[v["shape_id"]] if "shape_id" in v else None
        rh = (h+.12)/max(1, len(auto))
        record = {"slide": page, "redraw_allowed": manifest["allow_redraw"]}
        put_visual(slide, v, (x, y+i*rh, w, rh-.12), table, root, record, target)
        manifest["bindings"].append(record)
        i += int(target is None and "box" not in v)
    if "speaker_notes" in row:
        tf = slide.notes_slide.notes_text_frame
        if tf is None:
            raise ValueError("Notes master lacks a body placeholder")
        if tf.text != row["speaker_notes"]:
            write_text(tf, row["speaker_notes"].split("\n"))


def build(spec, pptx, manifest):
    global Pt, NoneSize, PIC
    from pptx import Presentation
    from pptx.util import Pt
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    NoneSize, PIC = MSO_AUTO_SIZE.NONE, MSO_SHAPE_TYPE.PICTURE
    root = Path(spec.get("input_dir", "/input")).resolve()
    edit = {"create": False, "edit": True}[spec["mode"]]
    base = source(root, spec["start"] if edit else spec["template"])
    if any(pptx.resolve() == (root / spec[key]).resolve() for key in ("template", "start") if spec.get(key)):
        raise ValueError("Output would overwrite input")
    case = read(root/"case.json") if (root/"case.json").exists() else {}
    if case.get("allow_redraw") is False and spec.get("allow_redraw"):
        raise ValueError("case.json forbids redrawing")
    if case.get("mode") in ("edit", "adapt") and not edit:
        raise ValueError("Use the actual starting deck for this case")
    manifest.update(base=str(base), base_sha256=digest(base), bindings=[],
                    allow_redraw=spec.get("allow_redraw") is True)
    prs = Presentation(str(base))
    # Accessing prs.slides may renumber non-contiguous part names.
    names = {part: str(part.partname).lstrip("/") for part in prs.part.package.iter_parts()}
    preserve = {}
    old = list(prs.slides)
    ids = prs.slides._sldIdLst
    originals = list(ids)
    refs = [row["source_slide"] for row in spec["slides"] if row["op"] != "insert"]
    if sorted(refs) != (list(range(1, len(old)+1)) if edit else []):
        raise ValueError("Account for each original page exactly once including explicit delete")
    order = []
    for row in spec["slides"]:
        op = row["op"]
        if op == "delete":
            continue
        if op == "insert":
            mi, li = row.get("master_index", 0), row["layout_index"]
            if mi < 0 or li < 0:
                raise ValueError("Master/layout indices must be non-negative")
            layout = prs.slide_masters[mi].slide_layouts[li]
            slide = prs.slides.add_slide(layout)
            copy_footers(slide, next((s for s in old if s.slide_layout == layout), None))
            order.append(ids[-1])
        elif op in {"keep", "update", "reorder"}:
            n = row["source_slide"]-1
            slide = old[n]
            order.append(originals[n])
            if op != "update":
                parts = [slide.part]
                if slide.has_notes_slide:
                    parts.append(slide.notes_slide.part)
                for part in parts:
                    preserve[str(part.partname).lstrip("/")] = names[part]
        else:
            raise ValueError(f"Unknown operation {op}")
        if op in {"insert", "update"}:
            populate(prs, slide, row, root, manifest, len(order))
    if not order:
        raise ValueError("An empty presentation cannot be delivered")
    # Allocate all new slide parts before removing any to avoid part-name collisions.
    removed = [s for s in originals if s not in order]
    for s in list(ids):
        ids.remove(s)
    for s in order:
        ids.append(s)
    for s in removed:
        prs.part.drop_rel(s.rId)
    tmp = pptx.with_suffix(".tmp")
    prs.save(str(tmp))
    # Preserve exact source XML, but let python-pptx resolve renamed slide relationships.
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(tmp) as dest:
        with zipfile.ZipFile(pptx.with_suffix(".new"), "w", zipfile.ZIP_DEFLATED) as out:
            for part in dest.namelist():
                if (part in src.NameToInfo and part.endswith(".xml") and
                        part.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/"))):
                    preserve[part] = part
                out.writestr(part, src.read(preserve[part]) if part in preserve else dest.read(part))
    tmp.unlink()
    Presentation(str(pptx.with_suffix(".new")))
    pptx.with_suffix(".new").replace(pptx)
    manifest.update(slide_count=len(order), pptx_sha256=digest(pptx))
    explicit = set()
    for slide in prs.slides:
        explicit.update(f for f in slide._element.xpath(".//@typeface") if f and not f.startswith("+"))
    manifest["explicit_fonts"] = sorted(explicit)


def office_path():
    for name in ("soffice", "libreoffice"):
        if shutil.which(name):
            return shutil.which(name)
    for folder in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(folder):
            p = Path(os.environ[folder]) / "LibreOffice/program/soffice.exe"
            if p.exists():
                return str(p)
    return None


def run(args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=120, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exit {proc.returncode}: {proc.stdout}")
    return proc.stdout.strip()


def export_pages(pdf, previews, manifest):
    try:
        fitz = pdf_lib()
    except ImportError:
        manifest["tools"]["pdftoppm"] = run(["pdftoppm", "-v"])
        run(["pdftoppm", "-png", "-r", "120", str(pdf), str(previews/"tmp")])
        images = sorted(previews.glob("tmp-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        for n, file in enumerate(images, 1):
            dest = previews / f"slide_{n:02d}.png"
            file.replace(dest)
            manifest["pages"].append(dict(page=n, path="previews/"+dest.name, sha256=digest(dest)))
        manifest["warnings"].append("PDF text and embedded fonts unavailable via pdftoppm")
        return
    manifest["tools"]["pymupdf"] = fitz.VersionBind
    with fitz.open(pdf) as doc:
        for n, page in enumerate(doc, 1):
            dest = previews / f"slide_{n:02d}.png"
            page.get_pixmap(dpi=120, alpha=False).save(dest)
            fonts = sorted({f[3].split("+")[-1] for f in page.get_fonts()})
            manifest["pages"].append(dict(page=n, path="previews/"+dest.name,
                                          sha256=digest(dest), fonts=fonts, text=page.get_text()))


def render(pptx, work, m):
    out = pptx.parent
    for pic in (out/"previews").glob("slide_*.png"):
        if re.fullmatch(r"slide_\d+\.png", pic.name):
            pic.unlink()
    pdf = pptx.with_suffix(".pdf")
    pdf.unlink(missing_ok=True)
    tool = office_path()
    if not tool:
        m["status"] = "unavailable"
        m["warnings"].append("LibreOffice (soffice/libreoffice) unavailable. No PDF/PNG generated.")
        return
    with tempfile.TemporaryDirectory(dir=work) as temp:
        profile = (Path(temp)/"lo").as_uri()
        args = [tool, "-env:UserInstallation="+profile, "--headless"]
        m["tools"]["LibreOffice"] = run([*args, "--version"])
        m["log"] = run([*args, "--convert-to", "pdf:impress_pdf_Export",
                        "--outdir", str(out), str(pptx)])
        if not pdf.is_file() or pdf.stat().st_size == 0:
            raise RuntimeError("LibreOffice did not produce a PDF")
        m.update(status="partial", pdf=pdf.name, pdf_sha256=digest(pdf))
        m["font_warnings"] = [s for s in m["log"].splitlines() if re.search(
            r"font|substitut|glyph|字体", s, flags=re.I)]
        if m["explicit_fonts"] and shutil.which("fc-list"):
            try:
                installed = {v.strip().casefold() for line in run(["fc-list", ":",
                             "family"]).splitlines() for v in line.split(",")}
                for font in m["explicit_fonts"]:
                    if font.casefold() not in installed:
                        m["font_warnings"].append(f"Fontconfig could not find {font}, check PDF substitution")
            except Exception as exc:
                m["font_warnings"].append(str(exc))
        previews = out/"previews"
        previews.mkdir(exist_ok=True)
        export_pages(pdf, previews, m)
        for page in m["pages"]:
            if "\ufffd" in page.get("text", ""):
                m["font_warnings"].append(f"p{page['page']} replacement glyph in PDF text")
        if len(m["pages"]) == m["slide_count"]:
            m["status"] = "rendered"
        else:
            m["warnings"].append("PDF page count differs from PPTX, check hidden slides")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--spec", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    spec = read(args.spec)
    work = args.spec.resolve().parent
    os.environ.setdefault("MPLCONFIGDIR", str(work/"mpl"))
    pptx = out/"deck.pptx"
    m = dict(status="failed", pdf=None, pages=[], tools={"python": sys.version.split()[0],
             "LibreOffice": None}, warnings=[], font_warnings=[],
             spec_sha256=digest(args.spec), version=spec.get("version"))
    from importlib.metadata import version, PackageNotFoundError
    for lib in ("python-pptx", "Pillow", "PyMuPDF", "matplotlib"):
        try:
            m["tools"][lib] = version(lib)
        except PackageNotFoundError:
            pass
    result = out/"result.json"
    case_file = Path(spec.get("input_dir", "/input"))/"case.json"
    from inspect_deck_and_sources import contract_keys
    case = read(case_file) if case_file.is_file() else {}
    partial = dict.fromkeys(contract_keys(case))
    partial.update(spec.get("contract", {}))
    partial.update(case_id=case.get("case_id", spec.get("case_id")), status="partial", evidence=[],
                   uncertainties=[*spec.get("uncertainties", []), "Audit pending"], change_log=[])
    try:
        build(spec, pptx, m)
        partial.update(pptx=pptx.name, pptx_sha256=m["pptx_sha256"])
        dump(result, partial)
        dump(out/"render_manifest.json", m)
        render(pptx, work, m)
    except Exception as e:
        m["warnings"].append(f"{type(e).__name__}: {e}")
    partial["uncertainties"] = [*spec.get("uncertainties", []), "Audit pending", *m["warnings"]]
    dump(result, partial)
    dump(out/"render_manifest.json", m)
    print(json.dumps({k: m.get(k) for k in ("slide_count", "status", "warnings", "font_warnings")},
                     ensure_ascii=False))
    return 0 if m.get("pptx_sha256") else 2


if __name__ == "__main__":
    sys.exit(main())
