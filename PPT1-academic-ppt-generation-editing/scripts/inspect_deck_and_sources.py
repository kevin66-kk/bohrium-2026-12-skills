"""Index local inputs without modifying them. Also shared by audit_deck."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET


def contract_keys(case):
    """Accept a field map, list of names/descriptors, or JSON schema."""
    def names(obj):
        if isinstance(obj, str):
            return [k.strip(" `") for k in re.split(r"[,，\n]", obj) if k.strip()]
        if isinstance(obj, list):
            return [k for item in obj for k in names(item)]
        if not isinstance(obj, dict):
            return []
        for key in ("field", "name", "key", "field_name"):
            if isinstance(obj.get(key), str) and set(obj) <= {
                key, "type", "description", "required", "example", "format", "notes"
            }:
                return [obj[key]]
        if isinstance(obj.get("properties"), dict):
            return list(obj["properties"]) + names(obj.get("required"))
        wrappers = ("fields", "required_fields", "optional_fields", "required",
                    "output_fields", "result_fields", "result.json", "result_json")
        sub = [k for k in wrappers if isinstance(obj.get(k), (dict, list))]
        if sub:
            return [k for key in sub for k in names(obj[key])] + [
                k for k in obj if k not in sub and k not in ("type", "description", "title", "$schema")]
        return list(obj)
    return list(dict.fromkeys(names(case.get("output_contract"))))


def fields(record):
    """Visit explicit keys before nested constraints. Ignore output descriptions."""
    if isinstance(record, dict):
        for k, v in record.items():
            if k != "output_contract":
                yield re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", k.lower()), v
        for k, v in record.items():
            if k != "output_contract":
                yield from fields(v)
    if isinstance(record, list):
        for item in record:
            yield from fields(item)


def slide_limits(case):
    """Only interpret structured counts. A page number in an edit is not a limit."""
    low = high = None
    count = r"(?:slides|slides?count|slidenumber|pagecount|页数|幻灯片数)"
    for key, val in fields(case):
        if not re.search(r"slide|pagecount|页数|幻灯片数", key):
            continue
        if isinstance(val, dict):
            if key in ("slides", "slidecount", "sliderange", "slidecountrange", "页数", "pagecount"):
                lo, hi = slide_limits({"slides" + k: v for k, v in val.items()
                                       if k in ("min", "max", "exact", "minimum", "maximum", "range")})
                low, high = low or lo, high or hi
            continue
        if isinstance(val, list) and (len(val) != 2 or any(not str(x).isdigit() for x in val)):
            continue
        nums = [int(x) for x in re.findall(r"\d+", str(val))]
        if not nums:
            continue
        if re.fullmatch(fr"(?:min(?:imum)?|lower|最少|最低){count}|{count}(?:min(?:imum)?|lower|下限)", key):
            low = low or nums[0]
        elif re.fullmatch(fr"(?:max(?:imum)?|upper|最多|最高){count}|{count}(?:max(?:imum)?|upper|上限)|slides?limit", key):
            high = high or nums[0]
        elif re.fullmatch(fr"(?:required|target|exact|total|fixed|num|numberof|n)?{count}(?:range|exact|target|要求)?|sliderange", key):
            if len(nums) == 2 and "±" in str(val):
                low, high = low or nums[0] - nums[1], high or nums[0] + nums[1]
            elif len(nums) == 2 and nums[0] <= nums[1]:
                low, high = low or nums[0], high or nums[1]
            elif len(nums) == 1:
                if not re.search(r"at most|max|≤|<=|不超过|最多", str(val), re.I):
                    low = low or nums[0]
                if not re.search(r"at least|min|≥|>=|至少", str(val), re.I):
                    high = high or nums[0]
    return low, high


def slide_hash(slide):
    """Fingerprint slide XML, notes, layout, media and chart workbooks.

    Don't follow navigation into siblings or cycles via master and note backlinks.
    Slide part filenames can change on reorder, so compare navigation by ID.
    """
    def digest(part, seen):
        h = hashlib.sha256(part.blob)
        for rel in sorted(part.rels.values(), key=lambda r: r.rId):
            kind = rel.reltype.rsplit("/", 1)[-1]
            target = rel.target_ref
            if not rel.is_external:
                child = rel.target_part
                if kind == "slide":
                    try:
                        target = str(child.slide_id)
                    except (ValueError, KeyError):
                        pass
                elif child not in seen and kind not in ("slideMaster", "notesMaster"):
                    target = digest(child, seen | {child})
            h.update(json.dumps([rel.rId, rel.reltype, rel.is_external, target]).encode())
        return h.hexdigest()
    return digest(slide.part, {slide.part})


def shape_text(shape):
    if shape.has_table:
        return "\n".join("\t".join(c.text for c in r.cells) for r in shape.table.rows)
    if shape.has_chart:
        return "\n".join(el.text or "" for el in shape.chart._chartSpace.xpath(".//c:pt/c:v|.//a:t"))
    if hasattr(shape, "shapes"):
        return "\n".join(shape_text(s) for s in shape.shapes)
    return shape.text if shape.has_text_frame else ""


def slide_text(slide):
    return "\n".join(filter(None, (shape_text(s) for s in slide.shapes)))


def enum_name(obj):
    return str(obj).split(" ")[0]


def shape_info(s):
    try:
        box = [s.left, s.top, s.width, s.height]
    except (AttributeError, KeyError, ValueError):
        box = [None] * 4
    row = dict(shape_id=s.shape_id, name=s.name, type=enum_name(s.shape_type),
               box_emu=box, text=shape_text(s))
    if s.is_placeholder:
        row.update(idx=s.placeholder_format.idx, placeholder_type=enum_name(s.placeholder_format.type))
    if hasattr(s, "shapes"):
        row["children"] = list(map(shape_info, s.shapes))
    x = s._element
    if x.xpath(".//a:fld"):
        row["fields"] = x.xpath(".//a:fld/@type")
    row["style"] = dict(fonts=sorted(set(x.xpath(".//@typeface"))),
                        sizes_pt=sorted({int(n) / 100 for n in x.xpath(".//a:rPr/@sz|.//a:defRPr/@sz")}),
                        colors=sorted(set(x.xpath(".//a:srgbClr/@val|.//a:schemeClr/@val"))))
    return row


def theme_info(master):
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    theme = ET.fromstring(master.part.part_related_by(RT.THEME).blob)
    def name(node):
        return node.tag.split("}")[-1]
    fonts = {name(g): {n.get("script", name(n)): n.get("typeface")
                       for n in g if n.get("typeface")} for g in theme.find(".//{*}fontScheme")}
    colors = {name(c): c[0].get("lastClr") or c[0].get("val") for c in theme.find(".//{*}clrScheme") if len(c)}
    styles = {name(s): [int(e.get("sz")) / 100 for e in s.findall(".//{*}defRPr[@sz]")]
              for s in master._element.xpath("./p:txStyles/*")}
    return dict(name=theme.get("name"), fonts=fonts, colors=colors, sizes_pt=styles)


def deck_info(path, item, warn):
    from pptx import Presentation
    prs = Presentation(str(path))
    item.update(size_emu=[prs.slide_width, prs.slide_height], masters=[], slides=[])
    layouts = {}

    def info(obj):
        shapes = []
        for s in obj.shapes:
            try:
                shapes.append(shape_info(s))
            except Exception as exc:
                warn(f"{obj.name} shape {s.shape_id}: {exc}")
        return dict(name=obj.name, shapes=shapes, placeholders=[s for s in shapes if "idx" in s],
                    header_footer=[dict(node.attrib) for node in obj._element.xpath("./p:hf")])

    for mi, master in enumerate(prs.slide_masters):
        entry = dict(info(master), master_index=mi, layouts=[])
        item["masters"].append(entry)
        try:
            entry["theme"] = theme_info(master)
        except Exception as exc:
            warn(f"master {mi} theme: {exc}")
        for li, layout in enumerate(master.slide_layouts):
            layouts[layout.part] = mi, li
            entry["layouts"].append(dict(info(layout), layout_index=li))
    for page, slide in enumerate(prs.slides, 1):
        try:
            sha = slide_hash(slide)
            mi, li = layouts[slide.slide_layout.part]
            tf = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
            title = slide.shapes.title
            entry = dict(info(slide), page=page, sha256=sha, master_index=mi, layout_index=li,
                         title=title.text if title is not None else "", notes=tf.text if tf is not None else "",
                         text=slide_text(slide))
        except Exception as exc:
            entry = dict(page=page, error=str(exc))
            warn(f"slide {page}: {exc}")
        item["slides"].append(entry)


def pdf_pages(path, warn):
    doc = fallback = None
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        doc = fitz.open(str(path))
    except Exception as exc:
        warn(f"PyMuPDF unavailable or unreadable ({exc}), trying pypdf")
    try:
        if doc is None:
            from pypdf import PdfReader
            fallback = PdfReader(str(path))
        for i in range(len(doc) if doc is not None else len(fallback.pages)):
            row = dict(page=i + 1, text="", images=[])
            if doc is not None:
                try:
                    page = doc[i]
                    row.update(size_pt=[page.rect.width, page.rect.height], rotation=page.rotation,
                               text=page.get_text("text"), parser="PyMuPDF")
                    row["images"] = [{key: im.get(key) for key in ("xref", "bbox", "width", "height")}
                                     for im in page.get_image_info(xrefs=True)]
                    row["embedded_xrefs"] = [im[0] for im in page.get_images(full=True)]
                except Exception as exc:
                    warn(f"p.{i+1} PyMuPDF: {exc}")
            if not row["text"].strip():
                try:
                    if fallback is None:
                        from pypdf import PdfReader
                        fallback = PdfReader(str(path))
                    page = fallback.pages[i]
                    row.update(text=page.extract_text() or "", parser="pypdf")
                    if "size_pt" not in row:
                        row.update(size_pt=[float(page.mediabox.width), float(page.mediabox.height)],
                                   rotation=page.rotation, images=[{"name": im.name} for im in page.images])
                except Exception as exc:
                    warn(f"p.{i+1} pypdf: {exc}")
                if not row["text"].strip():
                    warn(f"p.{i+1} no extractable text; inspect visually")
            row["captions"] = [s for s in row["text"].splitlines() if re.match(
                r"^\s*(?:supplementary\s+)?(?:fig(?:ure)?|table|scheme|图|表)\s*[.:：]?\s*S?[\d一二三四五六七八九十]", s, re.I)]
            yield row
    finally:
        if doc is not None:
            doc.close()


def index(root, out):
    data = dict(input_dir=str(root), case={}, sources=[], decks=[], warnings=[])
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink() or (root in out.parents and out in p.parents):
            continue
        name, ext = p.relative_to(root).as_posix(), p.suffix.lower()
        item = {"path": name}
        warn = lambda message: data["warnings"].append(f"{name}: {message}")
        data["decks" if ext == ".pptx" else "sources"].append(item)
        try:
            h = hashlib.sha256()
            with p.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(block)
            item["sha256"] = h.hexdigest()
            if ext == ".pptx":
                deck_info(p, item, warn)
            elif ext == ".pdf":
                item["pages"] = []
                item["pages"].extend(pdf_pages(p, warn))
            elif ext == ".xlsx":
                from openpyxl import load_workbook
                book = load_workbook(p, read_only=True, data_only=False, keep_links=False)
                item["pages"] = []
                try:
                    for page, sheet in enumerate(book, 1):
                        content = "\n".join("\t".join("" if c is None else str(c) for c in row)
                                            for row in sheet.values)
                        item["pages"].append(dict(page=page, sheet=sheet.title, text=content))
                finally:
                    book.close()
            elif ext in (".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml"):
                raw = p.read_bytes()
                enc = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
                try:
                    content = raw.decode(enc)
                except UnicodeDecodeError:
                    enc, content = "gb18030", raw.decode("gb18030")
                    warn("encoding inferred GB18030, verify text")
                item.update(encoding=enc, pages=[{"page": 1, "text": content}])
                if name == "case.json":
                    case = json.loads(content)
                    if not isinstance(case, dict):
                        raise ValueError("case.json must contain an object")
                    data["case"] = case
            else:
                item["pages"] = []
                warn("hash only, inspect file directly")
        except Exception as exc:
            item["error"] = str(exc)
            warn(f"{type(exc).__name__}: {exc}")
    if not data["case"]:
        data["warnings"].append("missing or unreadable case.json")
    return data


def make_spec(data):
    case = data["case"]
    paths = {d["path"]: d for d in data["decks"]}
    def first(pattern):
        return next((v for k, v in fields(case) if re.fullmatch(pattern, k)
                     and isinstance(v, (str, int, float))), None)

    def pick(pattern):
        def matches(value, role=""):
            if isinstance(value, dict):
                label = " ".join(str(value.get(k, "")) for k in ("role", "kind", "type"))
                for key, sub in value.items():
                    if key != "output_contract":
                        yield from matches(sub, " ".join((role, label, key)))
            elif isinstance(value, list):
                for sub in value:
                    yield from matches(sub, role)
            elif isinstance(value, str) and re.search(pattern, role, re.I):
                val = value.replace("\\", "/").lower()
                for path in paths:
                    if val == path.lower() or val.endswith("/" + path.lower()) or (
                            "/" not in val and Path(path).name.lower() == val):
                        yield path
        choices = set(matches(case)) or {p for p in paths if re.search(pattern, Path(p).stem, re.I)}
        return next(iter(choices)) if len(choices) == 1 else None

    template = pick(r"template|模板|母版")
    start = pick(r"start|baseline|existing|initial|original|source.?deck|input.?deck|before|起始|原稿|底稿|初稿|待改")
    requested = str(first(r"mode|taskmode|tasktype|operation|任务类型") or "")
    edit = bool(re.search(r"edit|adapt|revise|update|改|编辑|适配", requested, re.I))
    create = bool(re.search(r"create|generate|生成|新建", requested, re.I))
    if start == template and not edit:
        start = None
    if not create and not start and edit and len(set(paths) - {template}) == 1:
        start = next(iter(set(paths) - {template}))
    if not template and len(set(paths) - {start}) == 1:
        template = next(iter(set(paths) - {start}))
    mode = "edit" if edit or (start and not create) else "create"
    if mode == "create":
        start = None
    if not template or (mode == "edit" and (not start or template == start)):
        data["warnings"].append("verify template/start paths and mode against instructions before building")
    lo, hi = slide_limits(case)
    minutes = first(r"(?:talk|talktime|target|time|presentation|duration|timelimit|timebudget)(?:min|mins|minutes)|minutes|时长分钟")
    result = dict(mode=mode, input_dir=data["input_dir"], template=template, start=start,
                  audience=first(r"(?:target|intended)?audience|受众|听众"), minutes=minutes,
                  min_slides=lo, max_slides=hi, version="v1", contract=dict.fromkeys(contract_keys(case)),
                  uncertainties=[], slides=[])
    for old in ([{}] if mode == "create" else paths.get(start, {}).get("slides", [])):
        body = next((s["text"] for s in old.get("placeholders", []) if s["placeholder_type"] in
                     ("BODY", "OBJECT", "SUBTITLE") and s["text"]), "")
        slide = dict(op="keep" if old else "insert", master_index=old.get("master_index", 0),
                     layout_index=old.get("layout_index", 0), narrative_role="", title=old.get("title", ""),
                     bullets=body.splitlines(), figures=[], tables=[], speaker_notes=old.get("notes", ""),
                     evidence_anchors=[dict(source="", page=1, quote="", locator="")], reason="")
        if old:
            slide["source_slide"] = old["page"]
        result["slides"].append(slide)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--init", type=Path, help="spec path; existing plans are preserved")
    args = parser.parse_args()
    root, out = args.input.resolve(), args.out.resolve()
    if not root.is_dir():
        parser.error(f"missing input directory: {root}")
    out.mkdir(parents=True, exist_ok=True)
    data = index(root, out)
    plan = make_spec(data)
    spec_path = args.init or out / "deck_spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    def save(path, obj):
        path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    save(out / "deck_inputs.json", data)
    if spec_path.exists():
        print("Kept existing plan:", spec_path)
    else:
        save(spec_path, plan)
    print(json.dumps(dict(spec=str(spec_path), mode=plan["mode"], template=plan["template"],
                          start=plan["start"], decks=len(data["decks"]), sources=len(data["sources"]),
                          warnings=len(data["warnings"])), ensure_ascii=False))
    if not data["case"] or not any(d.get("masters") for d in data["decks"]):
        raise SystemExit("Partial index saved. Check deck_inputs.json warnings.")


if __name__ == "__main__":
    main()
