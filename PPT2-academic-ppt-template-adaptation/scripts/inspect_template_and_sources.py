"""Read a case and its source files. All derived files stay in the work directory."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def case_links(value, label=""):
    """A filename may be under e.g. materials[].path alongside a role."""
    if isinstance(value, dict):
        role = " ".join(str(value.get(k, "")) for k in ("role", "kind", "type", "label"))
        for key, child in value.items():
            if key != "output_contract":
                yield from case_links(child, f"{label} {key} {role}")
    elif isinstance(value, list):
        for child in value:
            yield from case_links(child, label)
    elif isinstance(value, str) and value.lower().endswith(".pptx"):
        yield label.lower(), value.replace("\\", "/").lower()


def identify(case, decks, warnings):
    roles = {"template": r"template|master|target|模板|母版|目标",
             "starting": r"start|original|draft|legacy|old|before|source[_ -]?(deck|ppt)|起始|旧稿|原稿|初稿|待改"}
    links = list(case_links(case))
    found = {}
    for role, pattern in roles.items():
        refs = [ref for label, ref in links if re.search(pattern, label)]
        direct = [p for p in decks if any(p.as_posix().lower().endswith("/" + r.lstrip("/"))
                                          or p.as_posix().lower() == r for r in refs)]
        names = [p for p in decks if p.name.lower() in {r.split("/")[-1] for r in refs}]
        choices = direct or names or [p for p in decks if re.search(pattern, p.stem.lower())]
        if refs and not (direct or names):
            warnings.append(f"Missing {role} reference: {refs}. Verify paths against case.")
            choices = []
        if len(choices) == 1:
            found[role] = choices[0]
        elif choices:
            warnings.append(f"Ambiguous {role}: {[p.name for p in choices]}")
    if found.get("template") and found.get("template") == found.get("starting"):
        warnings.append("Ambiguous slide roles. Choose the files explicitly.")
        found.clear()
    if not found.get("template") and len(decks) == 1 and not found and not links:
        found["template"] = decks[0]
        warnings.append("Only one PPTX. Confirm it is the template.")
    if "template" not in found:
        warnings.append("Target template unresolved. Check original files before building.")
    elif len(decks) == 2 and "starting" not in found:
        warnings.append("Second PPTX unassigned. Check whether migration is required.")
    return {role: str(found[role]) if role in found else None for role in roles}


def tag(node):
    return node.tag.rsplit("}", 1)[-1]


def theme(master):
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    part = master.part.part_related_by(RT.THEME)
    root = ET.fromstring(part.blob)
    scheme = root.find(".//{*}clrScheme")
    colors = {tag(e): e[0].get("lastClr", e[0].get("val")) for e in scheme if len(e)}
    fonts = {}
    for family in ("major", "minor"):
        group = root.find(".//{*}" + family + "Font")
        if group is not None:
            fonts[family] = {e.get("script", tag(e)): e.get("typeface") for e in group
                             if "typeface" in e.attrib}
    return dict(name=root.get("name"), part=str(part.partname), colors=colors, fonts=fonts)


def run_style(node):
    style = {}
    if node.get("sz"):
        style["pt"] = int(node.get("sz")) / 100
    if node.get("b"):
        style["bold"] = node.get("b")
    for child in node:
        if tag(child) in ("latin", "ea", "cs"):
            style[tag(child)] = child.get("typeface")
        if tag(child) == "solidFill" and len(child):
            style[tag(child[0])] = child[0].get("val")
    return style


def enum_name(value):
    return str(value).split(" (")[0]


def pt(value):
    return round(value / 12700, 2) if value is not None else None


def shapes(items, warnings):
    result = []
    for shape in items:
        item = dict(id=shape.shape_id, name=shape.name)
        result.append(item)
        try:
            item["kind"] = enum_name(shape.shape_type)
            if shape.is_placeholder:
                ph = shape.placeholder_format
                item.update(idx=ph.idx, type=enum_name(ph.type),
                            own_transform=bool(shape._element.xpath("./p:spPr/a:xfrm")))
            item["box"] = [pt(v) for v in (shape.left, shape.top, shape.width, shape.height)]
            if shape.has_text_frame:
                item["text"] = shape.text
                styles = []
                for node in shape._element.xpath(".//a:rPr|.//a:defRPr"):
                    style = run_style(node)
                    if style and style not in styles:
                        styles.append(style)
                if styles:
                    item["explicit_styles"] = styles
                fields = [f.get("type") for f in shape._element.xpath(".//a:fld")]
                if fields:
                    item["fields"] = fields
            if shape.has_table:
                item["table"] = [[cell.text for cell in row.cells] for row in shape.table.rows]
            if shape.has_chart:
                chart = shape.chart
                item["chart"] = dict(type=enum_name(chart.chart_type),
                                     title=chart.chart_title.text_frame.text
                                     if chart.has_title and chart.chart_title.has_text_frame else "",
                                     series=[dict(name=s.name, values=list(s.values)) for s in chart.series])
                if len(chart.plots):
                    item["chart"]["categories"] = [c.label for c in chart.plots[0].categories]
            if hasattr(shape, "shapes"):
                item["children"] = shapes(shape.shapes, warnings)
            if shape._element.tag.endswith("}pic"):
                item["pixels"] = shape.image.size
                item["crop_ltrb"] = [shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom]
        except Exception as exc:
            item["unresolved"] = str(exc)
            warnings.append(f"Check shape {shape.name}: {exc}")
    return result


def plane(obj, i, warnings):
    records = shapes(obj.shapes, warnings)
    hf = obj._element.xpath("./p:hf")
    colors = obj._element.xpath("./p:clrMap|./p:clrMapOvr/a:overrideClrMapping")
    return dict(index=i, name=obj.name, part=str(obj.part.partname), kind=obj._element.get("type"),
                showMasterSp=obj._element.get("showMasterSp", "1"),
                header_footer=dict(hf[0].attrib) if hf else None,
                color_map=dict(colors[0].attrib) if colors else None,
                placeholders=[s for s in records if "idx" in s],
                decorations=[s for s in records if "idx" not in s])


def presentation(path, warnings):
    from pptx import Presentation
    prs = Presentation(str(path))
    masters, lookup, slides = [], {}, []
    for mi, master in enumerate(prs.slide_masters):
        data = plane(master, mi, warnings)
        masters.append(data)
        try:
            data["theme"] = theme(master)
        except Exception as exc:
            warnings.append(f"{path.name} M{mi} theme: {exc}")
        data["styles"] = {tag(node): {tag(level): run_style(prop) for level in node
                                       for prop in level.findall("./{*}defRPr")}
                          for node in master._element.xpath("./p:txStyles/*")}
        data["layouts"] = []
        for li, layout in enumerate(master.slide_layouts):
            lookup[str(layout.part.partname)] = (mi, li)
            data["layouts"].append(plane(layout, li, warnings))
    for number, slide in enumerate(prs.slides, 1):
        page = dict(page=number, title="", notes="", hidden=slide._element.get("show") in ("0", "false"),
                    master=None, layout=None, shapes=shapes(slide.shapes, warnings))
        slides.append(page)
        try:
            page["master"], page["layout"] = lookup[str(slide.slide_layout.part.partname)]
            title = slide.shapes.title
            page["title"] = title.text if title is not None and title.has_text_frame else ""
            if slide.has_notes_slide:
                frame = slide.notes_slide.notes_text_frame
                page["notes"] = frame.text if frame else ""
        except Exception as exc:
            warnings.append(f"{path.name} slide {number}: {exc}")
    return dict(path=str(path), width=pt(prs.slide_width), height=pt(prs.slide_height),
                masters=masters, slides=slides)


CAPTION = re.compile(r"^\s*(?:supplementary\s+|extended data\s+)?"
                     r"(?:fig(?:ure)?\.?|tab(?:le)?\.?|图|表)\s*(?:[A-Z]?\d+|[IVX]+|[一二三四五六七八九十]+)",
                     re.I | re.M)


def pdf_page(doc, page, stem, assets, warnings):
    def box(rect):
        return [round(v, 2) for v in rect]

    result = dict(page=page.number + 1, width=page.cropbox.width, height=page.cropbox.height,
                  rotation=page.rotation, images=[], blocks=[], captions=[])
    for block in page.get_text("blocks", sort=True):
        if block[6] == 0:
            result["blocks"].append(dict(box=box(block[:4]), text=block[4]))
    try:
        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref", 0)
            entry = dict(box=box(info["bbox"]), xref=xref, width=info["width"], height=info["height"])
            result["images"].append(entry)
            if not xref:
                continue
            if xref not in assets:
                asset = doc.extract_image(xref)
                if not asset:
                    continue
                dest = stem.with_name(f"{stem.name}_x{xref}.{asset['ext']}")
                dest.write_bytes(asset["image"])
                assets[xref] = str(dest)
            entry["path"] = assets[xref]
    except Exception as exc:
        warnings.append(f"{doc.name} p{page.number+1}: image index incomplete ({exc}). Inspect original.")
    return result


def text_only(path):
    if shutil.which("pdftotext"):
        data = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                              check=True, capture_output=True, timeout=60)
        pages = data.stdout.decode("utf-8", "replace").removesuffix("\f").split("\f")
    else:
        from pypdf import PdfReader
        pages = [p.extract_text() or "" for p in PdfReader(str(path)).pages]
    return [dict(page=n, images=[], captions=[], blocks=[dict(box=None, text=s)])
            for n, s in enumerate(pages, 1)]


def pdf(path, stem, warnings):
    pages, assets = [], {}
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(str(path)) as doc:
            for page in doc:
                pages.append(pdf_page(doc, page, stem, assets, warnings))
    except Exception as exc:
        warnings.append(f"{path.name}: PyMuPDF failed ({exc}). Trying text-only extraction.")
        pages = text_only(path)
    txt = stem.with_suffix(".txt")
    with txt.open("w", encoding="utf-8") as stream:
        for p in pages:
            stream.write(f"\n[page {p['page']}]\n")
            for block in p["blocks"]:
                stream.write(block["text"] + "\n")
                for m in CAPTION.finditer(block["text"]):
                    p["captions"].append(dict(box=block["box"], label=m.group().strip(),
                                              text=block["text"][m.start():].strip()))
            if not any(b["text"].strip() for b in p["blocks"]):
                warnings.append(f"{path.name} p{p['page']}: no text layer. Inspect page image manually.")
    return dict(path=str(path), text_file=str(txt), pages=pages)


def summary(audit):
    case = audit["case"]
    lines = [f"# {case.get('case_id', '?')} — source audit",
             "Use the original task and case for all constraints. Check candidate roles and captions.",
             f"Template: {audit['template']}", f"Starting: {audit['starting']}",
             "Output contract: " + json.dumps(audit["output_contract"], ensure_ascii=False)]
    for key, value in case.items():
        if re.search("constraint|requirement|audience|slide_count|duration|time_limit|受众|时长|页数", key, re.I):
            lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    lines += ["", "## Files"] + [f"- {f['path']} ({f['size']} bytes)" +
                                  (f" → {f['text_file']}" if f.get("text_file") else "") for f in audit["files"]]
    for deck in audit["presentations"]:
        lines += ["", f"## {deck['path']} — {deck['width']} × {deck['height']} pt",
                  "Zero-based master/layout. Placeholder idx:type [x,y,w,h] pt. Slide numbers start at 1."]
        for m in deck["masters"]:
            t = m.get("theme", {})
            lines.append(f"- M{m['index']} {t.get('name')} {t.get('colors')}")
            for k, fonts in t.get("fonts", {}).items():
                lines.append(f"  - {k}: {fonts.get('latin')} / {fonts.get('ea') or fonts.get('Hans')}")
            for l in m["layouts"]:
                boxes = " ".join(f"{s['idx']}:{s['type']}{s.get('box')}" for s in l["placeholders"])
                lines.append(f"  - L{l['index']} {l['name']} {boxes}")
        for s in deck["slides"]:
            title = s["title"].replace("\n", " ")
            lines.append(f"- p{s['page']} M{s['master']}/L{s['layout']} {title} "
                         f"({len(s['shapes'])} shapes, {len(s['notes'])} note chars)")
    for doc in audit["pdfs"]:
        lines += ["", f"## {doc['path']} — {len(doc['pages'])} pages", f"Full text: {doc['text_file']}",
                  "Unrotated PDF points [x0,y0,x1,y1]. Confirm panels, axes and legends visually. "
                  "Caption hits may be mentions. Raster objects may omit labels or vector content."]
        for p in doc["pages"]:
            for c in p["captions"]:
                short = " ".join(c["text"].split())[:145]
                lines.append(f"- p{p['page']} {c['box']} {short}")
            for im in p["images"]:
                lines.append(f"- p{p['page']} xref={im['xref']} {im['box']} {im.get('path','inline image')}")
    if audit["warnings"]:
        lines += ["", "## Review"] + ["- " + w for w in audit["warnings"]]
    return "\n".join(lines) + "\n"


def inspect(root, out):
    warnings, files, decks, pdfs = [], [], [], []
    try:
        case = json.loads((root / "case.json").read_text(encoding="utf-8-sig"))
        if not isinstance(case, dict):
            raise ValueError("expected a JSON object")
    except Exception as exc:
        warnings.append(f"case.json: {exc}")
        case = {}
    sources = out / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    paths = sorted(p for p in root.rglob("*") if p.is_file() and out not in p.parents
                   and not p.name.startswith("~$"))
    pp = [p for p in paths if p.suffix.lower() == ".pptx"]
    roles = identify(case, pp, warnings)
    for p in paths:
        try:
            file = dict(path=str(p), size=p.stat().st_size, sha256=digest(p))
            files.append(file)
            if p in pp:
                decks.append(presentation(p, warnings))
            elif p.suffix.lower() == ".pdf":
                pdfs.append(pdf(p, sources / f"{len(pdfs)+1:02d}", warnings))
            elif p.suffix.lower() == ".docx":
                with ZipFile(p) as z:
                    doc = ET.fromstring(z.read("word/document.xml"))
                text = "\n".join("".join(t.text or "" for t in para.iterfind(".//{*}t"))
                                 for para in doc.iterfind(".//{*}p"))
                txt = sources / f"doc{len(files)}.txt"
                txt.write_text(text, encoding="utf-8")
                file["text_file"] = str(txt)
        except Exception as exc:
            warnings.append(f"{p}: {exc}")
    audit = dict(case=case, output_contract=case.get("output_contract"), files=files, **roles,
                 presentations=decks, pdfs=pdfs, warnings=warnings)
    report = out / "template_audit.json"
    report.write_text(json.dumps(audit, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    brief = out / "audit_summary.md"
    brief.write_text(summary(audit), encoding="utf-8")
    print(f"{len(decks)} PPTX, {len(pdfs)} PDF, {len(warnings)} warnings. Read {brief} and {report}")
    for warning in warnings[:5]:
        print(warning)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    inspect(args.input.resolve(), args.out.resolve())
