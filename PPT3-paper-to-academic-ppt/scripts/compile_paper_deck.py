"""Compile an evidence storyboard inside the supplied presentation, then render it."""
import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from copy import deepcopy
from importlib.metadata import version, PackageNotFoundError

sys.dont_write_bytecode = True
try:
    from pptx import Presentation
    from pptx.enum.shapes import PP_PLACEHOLDER as PH
    from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN, MSO_ANCHOR
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.util import Pt
    from PIL import Image
except ImportError as exc:
    DEPS = str(exc)
else:
    DEPS = None


def pymupdf():
    try:
        import pymupdf as pdf
    except ImportError:
        import fitz as pdf
    return pdf


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def resolve(base, value):
    require(value, "missing input file path")
    path = Path(value)
    return (base / path if (base / path).exists() else path).resolve(strict=True)


def pdf_figure(v, row, base):
    """Resolve only a unique caption and image. Never take the first image on a page."""
    source, page = v.get("source"), v.get("page")
    xref, crop = v.get("xref"), v.get("crop")
    require(not (xref and crop), "choose xref OR crop")
    if not (source and page and (xref or crop)):
        from extract_paper_and_template import canonical_ref
        refs = read(base / "paper_and_template.json")["references"]
        ref = canonical_ref(row.get("figure_or_table_ref", ""))
        choices = {(r["source"], r["page"]) for r in refs if r["ref"] == ref and
                   (not source or Path(r["source"]) == resolve(base, source)) and
                   (not page or r["page"] == page)}
        require(len(choices) == 1, "ambiguous/missing caption; set visual.source and page")
        source, page = choices.pop()
        if not (xref or crop):
            labels = {r["ref"] for r in refs if (r["source"], r["page"]) == (source, page)
                      and r["ref"].startswith("Fig.")}
            require(len(labels) == 1 and ref.startswith("Fig."), "specify visual.crop or xref")
    path = resolve(base, source)
    pdf = pymupdf()
    with pdf.open(str(path)) as doc:
        require(not doc.needs_pass and 1 <= int(page) <= len(doc), "locked PDF or bad page")
        p = doc[int(page) - 1]
        clip = pdf.Rect(*crop) if crop else None
        if not crop:
            images = p.get_image_info(xrefs=True)
            ids = [i["xref"] for i in images if i["xref"] > 0]
            if not xref:
                require(len(images) == len(ids) == 1, "image ambiguous or vector; set visual.crop")
                xref = ids[0]
            require(int(xref) in ids, "xref not shown on chosen page")
            shown = [im for im in images if im["xref"] == int(xref)]
            a, b, c, d, _, _ = shown[0]["transform"]
            if p.rotation or b or c or a < 0 or d < 0:
                require(len(shown) == 1, "rotated image appears multiple times; use crop")
                clip = pdf.Rect(shown[0]["bbox"])
            else:
                obj = doc.extract_image(int(xref))
                data = obj["image"]
                if obj.get("smask"):
                    pix = pdf.Pixmap(pdf.Pixmap(doc, int(xref)), pdf.Pixmap(doc, obj["smask"]))
                    data = pix.tobytes("png")
        if clip is not None:
            # Extracted bboxes use unrotated coordinates; get_pixmap follows display rotation.
            clip = clip * p.rotation_matrix
            require(not clip.is_empty and p.rect.contains(clip), "crop outside PDF page (pt)")
            zoom = min(3.5, 4200 / max(clip.width, clip.height))
            data = p.get_pixmap(matrix=pdf.Matrix(zoom, zoom), clip=clip, alpha=False).tobytes("png")
    return data, dict(source=str(path), page=int(page), crop=crop, xref=xref)


def inherited_pt(slide, shape, level=0):
    """Approximate text size in points from the actual layout and master."""
    if not shape.is_placeholder:
        return 18
    layout = slide.slide_layout
    ph = shape.placeholder_format
    role = "title" if ph.type in (PH.TITLE, PH.CENTER_TITLE) else "body"
    local = next((p for p in layout.placeholders if p.placeholder_format.idx == ph.idx), None)
    for node, path in ((shape, "./p:txBody/a:lstStyle"), (local, "./p:txBody/a:lstStyle"),
                       (layout.slide_master, f"./p:txStyles/p:{role}Style")):
        if node is not None:
            sizes = node._element.xpath(path + f"/a:lvl{level+1}pPr/a:defRPr/@sz")
            if sizes:
                return float(sizes[0]) / 100
    return 32 if role == "title" else 22


def put(shape, items, pt=None):
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap, frame.auto_size = True, MSO_AUTO_SIZE.NONE
    for i, item in enumerate(items):
        para = frame.add_paragraph() if i else frame.paragraphs[0]
        item = item if isinstance(item, dict) else {"text": str(item)}
        para.level, para.text = int(item.get("level", 0)), item["text"]
        if pt:
            para.font.size = Pt(max(1, float(pt) - 2 * para.level))


def bounds(obj):
    return (obj.left, obj.top, obj.width, obj.height)


def box(slide, rect, label):
    shape = slide.shapes.add_textbox(*map(int, rect))
    shape.name = "Paper " + label
    return shape


def footer(slide, seeds):
    # add_slide skips latent footer placeholders, including live page-number fields.
    for ph in slide.slide_layout.placeholders:
        kind = ph.placeholder_format.type
        seed = seeds.get((slide.slide_layout.name, kind), seeds.get((None, kind)))
        if not seed and kind == PH.FOOTER and ph.text.strip():
            seed = ph
        if seed is None:
            continue
        slide.shapes.clone_placeholder(ph)
        target = slide.placeholders[ph.placeholder_format.idx]._element
        if seed._element.txBody is not None:
            target.replace(target.get_or_add_txBody(), deepcopy(seed._element.txBody))


def legend(row, chinese):
    ref, k, a = (row.get(key, "") for key in ("figure_or_table_ref", "figure_kind", "attribution"))
    labels = {"experimental_data": ("实验数据", "Experimental data"),
              "schematic_diagram": ("示意图", "Schematic"), "table_summary": ("数据表", "Table"),
              "equation": ("公式", "Equation"), "simulation": ("模拟", "Simulation"),
              "photograph": ("照片", "Photograph"), "other": ("其他", "Other"),
              "mixed": ("混合来源", "Mixed sources"),
              "prior_work": ("前人工作", "Prior work"), "this_paper": ("本文", "This study")}
    return " · ".join(labels.get(x, (x, x))[not chinese] for x in (ref, k, a, row.get("caption")) if x)


def insert_asset(slide, row, rect, base, record, label, slot):
    x, y, w, h = map(int, rect)
    v = row.get("visual") or {}
    cap = Pt(42 if len(label) > 40 or row.get("caption") else 25) if label else 0
    h -= cap
    require(min(h, w) > Pt(24), "evidence slot too small; choose a different layout")
    if "table" in v:
        data = [[str(val) for val in r] for r in v["table"]]
        require(data and data[0] and all(len(r) == len(data[0]) for r in data), "ragged table")
        height = min(h, Pt(43) * len(data))
        y += (h - height) // 2
        obj = slide.shapes.add_table(len(data), len(data[0]), x, y, w, height)
        for r, values in enumerate(data):
            for c, val in enumerate(values):
                cell = obj.table.cell(r, c)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = cell.margin_right = Pt(4)
                put(cell, [val], v.get("pt", 16))
                cell.text_frame.paragraphs[0].alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER
        meta = dict(table=True, sha256=digest(json.dumps(data, ensure_ascii=False).encode()))
    else:
        if v.get("path"):
            path = resolve(base, v["path"])
            data, meta = path.read_bytes(), {"path": str(path)}
        else:
            data, meta = pdf_figure(v, row, base)
        with Image.open(BytesIO(data)) as im:
            scale = min(w / im.width, h / im.height)
            width, height = round(im.width * scale), round(im.height * scale)
            if im.format not in ("PNG", "JPEG", "GIF", "BMP", "TIFF"):
                buf = BytesIO()
                im.save(buf, format="PNG")
                data = buf.getvalue()
        y += (h - height) // 2
        obj = slide.shapes.add_picture(BytesIO(data), x + (w-width)//2, y, width, height)
        meta["sha256"] = digest(data)
    if slot is not None:
        # Keep the native placeholder binding even when a picture must be letterboxed.
        nv = obj._element.xpath("./*/p:nvPr")[0]
        nv.append(deepcopy(slot._element.xpath("./*/p:nvPr/p:ph")[0]))
        slot._element.getparent().remove(slot._element)
    obj.name = "Paper evidence"
    record["visual"] = meta
    if label:
        add_legend(slide, (x, y + height, w, cap), label)


def add_legend(slide, rect, text):
    shape = box(slide, rect, "legend")
    put(shape, [text], 13)
    tf = shape.text_frame
    tf.margin_bottom = tf.margin_top = Pt(2)
    tf.paragraphs[0].alignment = PP_ALIGN.CENTER


def compose(slide, row, prs, base, record, warnings, chinese):
    w, h = prs.slide_width, prs.slide_height
    pool = list(slide.placeholders)

    def take(role, types):
        idx = row.get(role + "_idx")
        eligible = [p for p in pool if (p.placeholder_format.idx == idx if idx is not None
                    else p.placeholder_format.type in types) and all(x is not None for x in bounds(p))]
        require(idx is None or eligible, f"unavailable {role}_idx={idx}")
        if eligible:
            ph = max(eligible, key=lambda p: p.width * p.height)
            pool.remove(ph)
            record[role + "_idx"] = ph.placeholder_format.idx
            return ph

    def fallback(rect, name):
        warnings.append(f"slide {record['slide']}: no {name} placeholder, using editable box")
        return box(slide, rect, name)

    title = take("title", (PH.TITLE, PH.CENTER_TITLE)) or fallback((.05*w, .04*h, .9*w, .16*h), "title")
    put(title, [row["slide_claim"]], row.get("title_pt") or (None if title.is_placeholder else 32))
    record["title_pt"] = row.get("title_pt") or inherited_pt(slide, title)
    items = row.get("bullets", [])
    content = (PH.BODY, PH.OBJECT, PH.SUBTITLE)
    top = max(title.top + title.height + Pt(10), .2*h)
    default = (int(.05*w), int(top), int(.90*w), int(.88*h - top))
    label = legend(row, chinese)
    visual = row.get("visual", {}) is not None and (bool(row.get("visual")) or bool(row.get("figure_or_table_ref")))
    slot = take("visual", (PH.PICTURE, PH.TABLE)) if visual else None
    body = take("body", content) if items else None
    if visual and slot is None:
        slot = take("visual", content)
    if items and body is None:
        body = fallback(default, "points")
    if visual:
        rect = bounds(slot) if slot is not None else default
        if slot is None and body is not None:
            x, y, width, height = bounds(body)
            # Writing only cx would implicitly zero inherited cy in a new a:xfrm.
            body.left, body.top, body.width, body.height = x, y, int(.40 * width), height
            rect = (x + int(.44 * width), y, int(.56 * width), height)
        elif body is not None and not body.is_placeholder:
            # Leave the native graphic placeholder in place; text takes the wider side.
            lo, hi = int(.05*w), int(.95*w)
            if slot.left - lo >= hi - slot.left - slot.width:
                hi = slot.left - Pt(10)
            else:
                lo = slot.left + slot.width + Pt(10)
            require(hi - lo > Pt(60), "no space beside visual; use two-content layout")
            body.left, body.width = lo, hi-lo
    elif label:
        x, y, width, height = bounds(body) if body is not None else default
        if body is not None:
            body.left, body.top, body.width, body.height = x, y, width, height - Pt(33)
        add_legend(slide, (x, y+height-Pt(33), width, Pt(33)), label)
    if body is not None:
        put(body, items, row.get("body_pt") or (None if body.is_placeholder else 22))
        record["body_pt"] = row.get("body_pt") or inherited_pt(slide, body)
    if visual:
        insert_asset(slide, row, rect, base, record, label, slot)


def text_shapes(shapes):
    for shape in shapes:
        if hasattr(shape, "shapes"):
            yield from text_shapes(shape.shapes)
        elif shape.has_text_frame:
            yield shape


def edit(slide, row):
    replacements = row.get("replacements")
    if replacements:
        for name, text in replacements.items():
            found = [s for s in text_shapes(slide.shapes) if s.name == name]
            require(len(found) == 1, "missing or ambiguous shape name: " + name)
            frame = found[0].text_frame
            runs = frame.paragraphs[0].runs
            if runs:
                runs[0].text = text
                for run in runs[1:]:
                    run.text = ""
                for p in frame.paragraphs[1:]:
                    p.clear()
            else:
                frame.text = text
        return
    title = slide.shapes.title
    require(title is not None, "no starter title; supply replacements")
    put(title, [row["slide_claim"]], row.get("title_pt"))
    if "bullets" in row:
        options = [s for s in slide.placeholders if s.has_text_frame and
                   s.placeholder_format.type in (PH.BODY, PH.OBJECT, PH.SUBTITLE) and
                   row.get("body_idx", s.placeholder_format.idx) == s.placeholder_format.idx]
        require(len(options) == 1, "set body_idx or named replacements for starter")
        put(options[0], row["bullets"], row.get("body_pt"))


def signature(prs):
    # Notes can add a separate theme. Only compare the themes used by slide masters.
    parts = []
    for master in prs.slide_masters:
        parts.append(master.part.blob)
        parts.extend(rel.target_part.blob for rel in master.part.rels.values() if rel.reltype == RT.THEME)
        parts.extend(layout.part.blob for layout in master.slide_layouts)
    return prs.slide_width, prs.slide_height, parts


def compile_deck(file, out, manifest):
    require(not DEPS, f"python-pptx/Pillow unavailable: {DEPS}")
    base, story = file.parent, read(file)
    rows = story["slides"]
    require(rows, "empty storyboard")
    path = resolve(base, story.get("template"))
    prs = Presentation(str(path))
    manifest.update(template=str(path), template_sha256=digest(path.read_bytes()),
                    storyboard_sha256=digest(file.read_bytes()))
    starter = None
    modes = [r.get("mode") or ("edit" if r.get("start_slide") else "new") for r in rows]
    if story.get("starting_deck"):
        src = resolve(base, story["starting_deck"])
        starter = Presentation(str(src))
        manifest.update(starting_deck=str(src), starting_sha256=digest(src.read_bytes()))
        if set(modes) & {"keep", "edit"}:
            require(signature(prs) == signature(starter),
                    "starter differs from template; choose mode=adapt to rebuild on target layout")
            prs = starter
        elif set(modes) == {"new"}:
            manifest["warnings"].append("starting deck supplied but no start_slide was selected")
    require(out / "deck.pptx" not in (path, Path(manifest.get("starting_deck", "."))), "refuse source overwrite")
    original = list(prs.slides)
    seeds = {}
    for slide in original:
        for ph in slide.placeholders:
            k = ph.placeholder_format.type
            if k in (PH.DATE, PH.FOOTER, PH.SLIDE_NUMBER):
                seeds.setdefault((slide.slide_layout.name, k), ph)
                seeds.setdefault((None, k), ph)

    # Keep genuine slide parts (including charts and media) intact during reordering.
    ids = prs.slides._sldIdLst
    chosen = []
    for i, (row, mode) in enumerate(zip(rows, modes), 1):
        record = {"slide": i, "mode": mode}
        manifest["slides"].append(record)
        try:
            require(mode in {"new", "keep", "edit", "adapt"}, "unknown slide mode")
            if mode != "new":
                n = int(row["start_slide"])
                require(starter is not None and 1 <= n <= len(starter.slides), "invalid start_slide")
                record["start_slide"] = n
            chinese = bool(re.search(r"[\u3400-\u9fff]", row.get("slide_claim", "")))
            if mode in ("keep", "edit"):
                slide = original[n-1]
                require(ids[n-1] not in chosen, "duplicate starter slide; choose adapt")
                chosen.append(ids[n-1])
                if mode == "edit":
                    edit(slide, row)
                record["layout_name"] = slide.slide_layout.name
                if row.get("visual") is not None:
                    if row["visual"].get("table"):
                        tables = [s.table for s in slide.shapes if s.has_table]
                        if len(tables) == 1:
                            cells = [[c.text for c in r.cells] for r in tables[0].rows]
                            record["visual"] = dict(table=True, retained=True,
                                sha256=digest(json.dumps(cells, ensure_ascii=False).encode()))
                    else:
                        pics = [s for s in slide.shapes if hasattr(type(s), "image")]
                        chosen_pic = [s for s in pics if s.name == row.get("image_name", "Paper evidence")]
                        if len(chosen_pic or pics) == 1:
                            record["visual"] = dict(retained=True, sha256=digest((chosen_pic or pics)[0].image.blob))
                        else:
                            manifest["warnings"].append(f"slide {i}: identify retained picture with image_name")
            else:
                if mode == "adapt":
                    old = starter.slides[n-1]
                    row = dict(row)
                    if not row.get("slide_claim") and old.shapes.title is not None:
                        row["slide_claim"] = old.shapes.title.text
                    if "bullets" not in row:
                        row["bullets"] = [p.text for ph in old.placeholders if ph.has_text_frame and
                                          ph.placeholder_format.type in (PH.BODY, PH.OBJECT, PH.SUBTITLE)
                                          for p in ph.text_frame.paragraphs if p.text.strip()]
                    record["adapted_from"] = old.slide_layout.name
                m, index = int(row.get("master", 0)), int(row.get("layout", 1))
                require(m >= 0 and index >= 0, "negative layout or master index")
                layout = prs.slide_masters[m].slide_layouts[index]
                slide = prs.slides.add_slide(layout)
                chosen.append(ids[-1])
                record.update(master=m, layout=index, layout_name=layout.name)
                footer(slide, seeds)
                try:
                    compose(slide, row, prs, base, record, manifest["warnings"], chinese)
                except Exception as exc:
                    manifest["errors"].append(f"slide {i}: {exc}")
            notes = row.get("speaker_notes")
            if notes:
                labels = ("过渡", "强调", "追问") if chinese else ("Transition", "Emphasis", "Backup")
                text = "\n".join(f"{label} | {notes.get(key, '')}" for label, key in
                                 zip(labels, ("transition", "emphasis", "backup"))) if isinstance(notes, dict) else str(notes)
                frame = slide.notes_slide.notes_text_frame
                require(frame is not None, "missing notes body placeholder")
                frame.text = text
        except Exception as exc:
            manifest["errors"].append(f"slide {i}: {exc}")
    require(chosen, "no usable slides")
    for node in list(ids):
        ids.remove(node)
        if node not in chosen:
            prs.part.drop_rel(node.rId)
    for node in chosen:
        ids.append(node)
    dst = out / "deck.pptx"
    temp = dst.with_suffix(".building")
    prs.save(str(temp))
    require(len(Presentation(str(temp)).slides) == len(chosen), "deck read-back failed")
    temp.replace(dst)
    manifest["deck_sha256"] = digest(dst.read_bytes())
    manifest["deck"] = dst.name
    return dst


def rasterize(pdf_path, previews, count, manifest):
    try:
        pdf = pymupdf()
    except ImportError:
        exe = shutil.which("pdftoppm")
        require(exe, "need PyMuPDF or pdftoppm")
        subprocess.run([exe, "-r", "144", "-png", str(pdf_path), str(previews / "page")],
                       capture_output=True, timeout=80, check=True)
        pages = sorted(previews.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        require(len(pages) == count, "preview page count mismatch")
        for i, f in enumerate(pages, 1):
            f.replace(previews / f"slide_{i:02d}.png")
        manifest["rasterizer"] = "pdftoppm"
    else:
        with pdf.open(str(pdf_path)) as doc:
            require(len(doc) == count, "PDF page count mismatch; inspect hidden slides/notes")
            manifest["rasterizer"] = "PyMuPDF"
            manifest["pdf_fonts"] = sorted({f[3] for p in doc for f in p.get_fonts()})
            for i, page in enumerate(doc, 1):
                page.get_pixmap(matrix=pdf.Matrix(2, 2), alpha=False).save(str(previews / f"slide_{i:02d}.png"))


def render(deck, base, manifest, skip):
    out = deck.parent
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe and os.name == "nt":
        for root in ("ProgramFiles", "ProgramFiles(x86)"):
            path = Path(os.environ.get(root, "")) / "LibreOffice/program/soffice.com"
            if path.is_file():
                exe = str(path)
                break
    if not exe or skip:
        manifest["status"] = "unavailable"
        manifest["warnings"].append("render skipped by --no-render" if skip else "LibreOffice unavailable")
        return
    with TemporaryDirectory(dir=base) as tmp:
        tmp = Path(tmp)
        env = dict(os.environ, TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp))
        command = [exe, "-env:UserInstallation=" + (tmp / "profile").as_uri(), "--headless"]
        info = subprocess.run(command + ["--version"], capture_output=True, timeout=15, env=env)
        manifest["versions"]["LibreOffice"] = info.stdout.decode(errors="replace").strip() or "unknown"
        proc = subprocess.run(command + ["--convert-to", "pdf:impress_pdf_Export", "--outdir", str(tmp),
                                         str(deck)], env=env, capture_output=True, timeout=105)
        pdf = tmp / "deck.pdf"
        require(proc.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 0,
                "LibreOffice export failed: " + (proc.stderr + proc.stdout).decode(errors="replace")[-500:])
        require(not (out / pdf.name).exists(), "untracked deck.pdf present; choose a fresh output folder")
        shutil.copyfile(pdf, out / pdf.name)
        manifest.update(pdf=pdf.name, pdf_sha256=digest(pdf.read_bytes()))
        rasterize(pdf, tmp, len(manifest["slides"]), manifest)
        (out / "previews").mkdir(exist_ok=True)
        require((out / "previews").resolve().parent == out, "unsafe previews directory")
        for i in range(1, len(manifest["slides"]) + 1):
            name = f"slide_{i:02d}.png"
            rel = "previews/" + name
            require(not (out / rel).exists(), f"untracked {rel} present; choose a fresh output folder")
            shutil.copyfile(tmp / name, out / rel)
            manifest["previews"].append(rel)
            manifest["preview_sha256"][rel] = digest((tmp / name).read_bytes())
        manifest["status"] = "rendered"


def clear_stale(out):
    """Only retire files produced and fingerprinted by a previous compile in this folder."""
    path = out / "render_manifest.json"
    if not path.is_file():
        return
    prior = read(path)
    for rel, checksum in [("deck.pdf", prior.get("pdf_sha256")), *prior.get("preview_sha256", {}).items()]:
        if not checksum or not re.fullmatch(r"deck\.pdf|previews/slide_[0-9]+\.png", rel):
            continue
        f = out / rel
        if f.is_file() and f.resolve().is_relative_to(out) and digest(f.read_bytes()) == checksum:
            f.unlink()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--storyboard", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--no-render", action="store_true", help="draft only; leaves delivery incomplete")
    args = cli.parse_args()
    story, out = args.storyboard.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    m = dict(status="failed", errors=[], warnings=[], slides=[], previews=[], preview_sha256={}, pdf=None,
             versions={"python": sys.version.split()[0]})
    for lib in ("python-pptx", "PyMuPDF", "Pillow"):
        try:
            m["versions"][lib] = version(lib)
        except PackageNotFoundError:
            m["versions"][lib] = None
    try:
        deck = compile_deck(story, out, m)
        clear_stale(out)
        render(deck, story.parent, m, args.no_render)
    except Exception as exc:
        m["errors"].append(f"{type(exc).__name__}: {exc}")
    (out / "render_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: m[k] for k in ("status", "warnings", "errors")}, ensure_ascii=False))
    return int(bool(m["errors"]))


if __name__ == "__main__":
    sys.exit(main())
