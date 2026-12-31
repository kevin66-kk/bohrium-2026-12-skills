"""Check the saved deck against inputs, not just its plan. Exit 2 on hard failures."""
import argparse
import hashlib
import math
import re
import shutil
import sys
import unicodedata
import zipfile
from pathlib import Path

from build_and_render_deck import EMU, FOOT, digest, dump, ph, read, source
from inspect_deck_and_sources import (contract_keys, shape_text, slide_hash,
                                      slide_limits, slide_text)


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s)).replace("\xad", ""))


def words(s):
    return re.findall(r"[\u3400-\u9fff]|[^\W_]+", re.sub(
        r"([\u3400-\u9fff])", r" \1 ", s.casefold()), re.UNICODE)


def overlap(text, notes):
    a, b = words(text), words(notes)
    if not a or not b:
        return 0
    # Contiguous word pairs also work as bigrams for Chinese.
    def pairs(seq):
        return set(zip(seq, seq[1:])) or set(seq)
    x, y = pairs(a), pairs(b)
    if len(a) >= 3 and " ".join(a) in " ".join(b):
        return 1
    return len(x & y) / max(1, len(x | y))


def fonts(shape, frame, slide):
    """Resolve run, paragraph, list-style, layout placeholder and master defaults."""
    style = "titleStyle" if "TITLE" in ph(shape) and ph(shape) != "SUBTITLE" else (
        "bodyStyle" if ph(shape) in {"BODY", "OBJECT", "VERTICAL_BODY"} else "otherStyle")
    layout = slide.slide_layout
    parent = None
    if shape.is_placeholder:
        parent = layout.placeholders.get(shape.placeholder_format.idx)
    sizes = []
    for p in frame.paragraphs:
        if not p.text.strip():
            continue
        level = p.level+1
        local = f"./a:lstStyle/a:lvl{level}pPr/a:defRPr/@sz"
        defaults = p._p.xpath("./a:pPr/a:defRPr/@sz") + frame._txBody.xpath(local)
        if parent is not None:
            defaults += parent.element.xpath("./p:txBody/" + local[2:])
        defaults += layout.slide_master._element.xpath(
            f"./p:txStyles/p:{style}/a:lvl{level}pPr/a:defRPr/@sz")
        for r in p.runs or [None]:
            value = r._r.xpath("./a:rPr/@sz") if r is not None else []
            if value or defaults:
                sizes.append(int((value or defaults)[0]) / 100)
    return sizes


def flatten(shapes, origin=(0, 0), scale=(1, 1)):
    """Map nested group child coordinates to slide EMUs."""
    for s in shapes:
        if hasattr(s, "shapes"):
            xf = s.element.grpSpPr.xfrm
            if xf is not None and xf.chExt is not None and xf.chExt.cx and xf.chExt.cy:
                sx, sy = scale[0]*s.width/xf.chExt.cx, scale[1]*s.height/xf.chExt.cy
                off = (origin[0]+scale[0]*s.left-sx*xf.chOff.x,
                       origin[1]+scale[1]*s.top-sy*xf.chOff.y)
                yield from flatten(s.shapes, off, (sx, sy))
            else:
                yield from flatten(s.shapes, origin, scale)
            continue
        if any(x is None for x in (s.left, s.top, s.width, s.height)):
            yield s, None
        else:
            yield s, (origin[0]+s.left*scale[0], origin[1]+s.top*scale[1],
                      s.width*scale[0], s.height*scale[1])


def geometry(prs, slide, issue):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    width, height = prs.slide_width, prs.slide_height
    boxes, metrics = [], []
    for s, coords in flatten(slide.shapes):
        pic = s.shape_type == MSO_SHAPE_TYPE.PICTURE
        txt = shape_text(s)
        if not (pic or txt.strip() or s.has_chart or s.has_table or
                (s.has_text_frame and not s.is_placeholder)):
            continue
        sid = s.shape_id
        if coords is None:
            issue("geometry_unknown", s.name, sid, True)
            continue
        x, y, w, h = coords
        info = dict(shape_id=sid, name=s.name, box_emu=list(map(round, coords)))
        metrics.append(info)
        if w <= 0 or h <= 0:
            issue("bounds", "Non-positive dimension", sid)
            continue
        if pic:
            try:
                iw, ih = s.image.size
                ratio = iw * (1-s.crop_left-s.crop_right) / (ih * (1-s.crop_top-s.crop_bottom))
                err = abs(w/h/ratio-1)
                info["aspect_error"] = round(err, 5)
                if err > .08 + 1e-6:
                    issue("aspect", f"Image distortion {err:.1%}", sid)
            except Exception as e:
                issue("image_unverified", str(e), sid, True)
        frames = ([s.text_frame] if s.has_text_frame else
                  [c.text_frame for c in s.table.iter_cells()] if s.has_table else [])
        if frames and txt.strip() and ph(s) not in FOOT:
            pts = [v for tf in frames for v in fonts(s, tf, slide)]
            if pts:
                info["min_pt"] = min(pts)
                if min(pts) < 12:
                    issue("font_size", f"Minimum {min(pts):g} pt", sid)
                if s.has_text_frame:
                    available = max(w/EMU*72 - 12, 1)
                    est = sum(max(1, math.ceil(sum(1 if unicodedata.east_asian_width(c) in
                              ("F", "W") else .5 for c in line) * min(pts)/available))
                              for line in txt.splitlines())
                    if est*min(pts)*1.1 > h/EMU*72+2:
                        issue("text_fit", f"Check fit of about {est} lines", sid, True)
            else:
                issue("font_unknown", "Inspect inherited size", sid, True)
        angle = math.radians(s.rotation or 0)
        rw = abs(w*math.cos(angle)) + abs(h*math.sin(angle))
        rh = abs(w*math.sin(angle)) + abs(h*math.cos(angle))
        x, y, w, h = x+(w-rw)/2, y+(h-rh)/2, rw, rh
        if min(x, y, width-x-w, height-y-h) < -1270:
            issue("bounds", f"{s.name} outside canvas", sid)
        background = pic and w*h > .82*width*height
        if not background:
            for oid, (a, b, c, d) in boxes:
                inter = max(0, min(x+w, a+c)-max(x, a)) * max(0, min(y+h, b+d)-max(y, b))
                share = inter/min(c*d, w*h)
                if share > .20:
                    issue("overlap", f"Overlaps shape {oid} by {share:.0%} of smaller box", sid)
            boxes.append((sid, (x, y, w, h)))
    return metrics


def signatures(path):
    from lxml import etree
    with zipfile.ZipFile(path) as z:
        def fp(n):
            blob = z.read(n)
            if n.endswith(".xml"):
                blob = etree.tostring(etree.fromstring(blob), method="c14n")
            return hashlib.sha256(blob).hexdigest()
        return {n: fp(n) for n in z.namelist() if n.startswith(
            ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")) and n.endswith(".xml")}


def notes(slide):
    tf = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
    return tf.text if tf is not None else ""


def snapshot(slide):
    if slide is None:
        return None
    return dict(id=slide.slide_id, sha256=slide_hash(slide), summary=slide_text(slide)[:240],
                notes=notes(slide)[:180], layout=slide.slide_layout.name)


def changed_shapes(old, new):
    def shape_map(slide):
        return {s.shape_id: (s.element.xml, s.chart.part.blob if s.has_chart else None)
                for s in slide.shapes} if slide is not None else {}
    a, b = shape_map(old), shape_map(new)
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def check_intent(row, old, slide, changed, issue):
    """Resolve overlapping shorthand and shape-specific edits against the source slide."""
    op = row["op"]
    edits = row.get("replacements", [])
    visuals = row.get("figures", []) + row.get("tables", [])
    target = {e["shape_id"] for e in edits+visuals if "shape_id" in e}
    expected = [r["text"] for r in edits]
    for key, kinds, values in [
            ("title", {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"}, [row.get("title")]),
            ("body", {"BODY", "SUBTITLE", "OBJECT", "VERTICAL_BODY", "VERTICAL_OBJECT"}, row.get("bullets", []))]:
        slot = next((s for s in (old or slide).placeholders if ph(s) in kinds and
                     row.get(key+"_idx", s.placeholder_format.idx) == s.placeholder_format.idx), None)
        sid = slot.shape_id if slot is not None else None
        if sid not in target:
            expected.extend(values)
        if any(k in row for k in (key+"_box", key+"_pt", "title" if key == "title" else "bullets")):
            target.add(sid)
    if op in ("keep", "reorder"):
        if edits or visuals:
            issue("keep_intent", "Set op=update to edit content")
    elif old is not None:
        unintended = set(changed) & {s.shape_id for s in old.shapes} - target
        if unintended:
            issue("unplanned_change", f"Unexpected edits to shapes {sorted(unintended)}")
    code = "keep_intent" if op in ("keep", "reorder") else "content"
    text = norm(slide_text(slide))
    for t in expected:
        if t and norm(t) not in text:
            issue(code, f"Planned text missing: {t[:60]}")
    if "speaker_notes" in row and norm(notes(slide)) != norm(row["speaker_notes"]):
        issue(code if op in ("keep", "reorder") else "notes_changed", "Notes differ from plan")


def validate_bindings(slide, bindings, row, sources, issue):
    expected = row.get("figures", []) + row.get("tables", [])
    if expected != [r["spec"] for r in bindings]:
        issue("binding", "Expected assets differ from build record")
    lookup = {s.shape_id: s for s in slide.shapes}
    for r in bindings:
        spec, sid = r["spec"], r["shape_id"]
        obj = lookup.get(sid)
        if obj is None or sources.get(spec["source"], {}).get("sha256") != r.get("source_sha256"):
            issue("binding", "Missing shape or altered source", sid)
            continue
        if "image_sha256" in r:
            if not hasattr(obj, "image") or hashlib.sha256(obj.image.blob).hexdigest() != r["image_sha256"]:
                issue("binding", "Picture changed", sid)
        if obj.has_table and [[c.text for c in line.cells] for line in obj.table.rows] != r.get("data"):
            issue("binding", "Table values differ from source rows", sid)
        if obj.has_chart and "data" in r:
            rows = r["data"]
            j = rows[0].index(spec["y"])
            if list(obj.chart.series[0].values) != [float(line[j]) for line in rows[1:]]:
                issue("binding", "Chart values differ from source rows", sid)
        if spec.get("caption") and (r.get("caption_id") not in lookup or
                norm(lookup[r["caption_id"]].text) != norm(spec["caption"])):
            issue("caption", "Caption missing or changed", sid)


def verify_render(out, manifest, slides, sha, issue):
    if manifest.get("pptx_sha256") != sha:
        issue("stale_render", "No matching build hash, rebuild before delivery")
    if manifest.get("status") != "rendered":
        issue("render", " | ".join(manifest.get("warnings", [])) or "No complete render", warn=True)
        return False
    ok = True
    try:
        from PIL import Image
        pdf = source(out, manifest["pdf"])
        if digest(pdf) != manifest["pdf_sha256"] or pdf.read_bytes()[:5] != b"%PDF-":
            raise ValueError("PDF hash or header")
        if len(manifest["pages"]) != len(slides):
            raise ValueError("Page count")
        for n, (p, s) in enumerate(zip(manifest["pages"], slides), 1):
            pic = source(out, p["path"])
            if p["page"] != n or digest(pic) != p["sha256"]:
                raise ValueError(f"PNG p{n}")
            with Image.open(pic) as im:
                if im.format != "PNG" or len(set(im.convert("L").getextrema())) == 1:
                    raise ValueError(f"Blank or invalid PNG p{n}")
            if "text" in p:
                for shape in s.shapes:
                    if not shape.has_text_frame or ph(shape) in FOOT:
                        continue
                    for line in shape.text.splitlines():
                        if len(norm(line)) >= 5 and norm(line) not in norm(p["text"]):
                            issue("pdf_text", f"Recheck p{n}, shape {shape.shape_id} in preview", warn=True)
                            break
    except Exception as exc:
        ok = False
        issue("preview", str(exc))
    for note in manifest.get("font_warnings", []):
        issue("font_render", note, warn=True)
    return ok


def verify_anchor(anchor, sources, issue):
    src = sources.get(anchor.get("source"), {})
    page = anchor.get("page")
    entry = next((p for p in src.get("pages", src.get("slides", [])) if p["page"] == page), {})
    def literal(text):
        # Preserve significant symbols, spaces between numbers and case.
        text = unicodedata.normalize("NFC", text).replace("\xad", "")
        return re.sub(r"\s+", " ", text).strip()
    quote = literal(anchor.get("quote") or "")
    text = literal(entry.get("text", ""))
    hit = bool(quote and quote in text)
    if not hit:
        issue("anchor", f"No match in {anchor.get('source')} p{page}: {quote[:80]}")
    elif not anchor.get("locator") or len(quote) < 4:
        issue("anchor_weak", f"Add a section/figure/row and distinctive wording on p{page}", warn=True)
    return dict(anchor, matched=hit, sha256=src.get("sha256"))


def verify_values(row, anchors, text, issue):
    for fact in row.get("facts", []):
        value, index = str(fact["value"]), fact["anchor"]
        quote = anchors[index-1].get("quote", "") if 1 <= index <= len(anchors) else ""
        pattern = r"(?<![\d.+−-])" + re.escape(value) + r"(?!\d|\.\d)"
        if not value.strip() or not re.search(pattern, quote) or not re.search(pattern, text):
            issue("value", f"Check verbatim value {value} against anchor {index} and slide")
        for key, context in (("source_phrase", quote), ("slide_phrase", text)):
            phrase = fact.get(key)
            if phrase and (not re.search(pattern, phrase) or
                           " ".join(phrase.split()) not in " ".join(context.split())):
                issue("value_context", f"Group or unit mismatch in {key}: {phrase}")


def audit(args, case, spec, inventory):
    from pptx import Presentation
    out = args.out.resolve()
    root = Path(inventory["input_dir"]).resolve()
    spec_rows = spec["slides"]
    rows = [r for r in spec_rows if r["op"] != "delete"]
    manifest = read(out/"render_manifest.json") if (out/"render_manifest.json").exists() else {}
    baseline = args.baseline or (source(root, spec["start"]) if spec["mode"] == "edit" else None)
    template = source(root, spec["template"]) if spec.get("template") else baseline
    base = baseline or template
    orig = Presentation(str(baseline)) if baseline else None
    prs = Presentation(str(args.pptx))
    slides = list(prs.slides)
    deck_sha = digest(args.pptx)
    errors, warnings, evidence, pages, changes = [], [], [], [], []
    current = None

    def issue(code, detail, sid=None, warn=False):
        (warnings if warn else errors).append(dict(code=code, page=current, shape_id=sid, detail=detail))

    if case.get("case_id") is None:
        issue("case_id", "Missing case identifier")
    if case.get("case_id") != inventory["case"].get("case_id"):
        issue("case_id", "Index belongs to a different case")
    if not spec.get("version"):
        issue("version", "Supply a version label")
    sources = {s["path"]: s for s in inventory["sources"]+inventory["decks"]}
    for name, item in sources.items():
        if not (root/name).is_file() or item.get("sha256") != digest(root/name):
            issue("input_changed", f"Re-index {name}")
    for msg in inventory.get("warnings", []):
        issue("input_review", msg, warn=True)
    for field in ("audience", "minutes"):
        if case.get(field) and str(spec.get(field)) != str(case[field]):
            issue(field, f"Expected {case[field]}")
        if not spec.get(field):
            issue(field, "Verify against task.md", warn=True)
    times = [r.get("seconds") for r in rows]
    if times and all(isinstance(t, (int, float)) for t in times) and isinstance(spec.get("minutes"), (int, float)):
        if sum(times) > spec["minutes"]*60 or min(times) <= 0:
            issue("timing", f"Planned {sum(times)} seconds")
    n = len(slides)
    limits = [slide_limits(case), (spec.get("min_slides"), spec.get("max_slides"))]
    if len(rows) != n or any((lo is not None and n < int(lo)) or (hi is not None and n > int(hi))
                             for lo, hi in limits):
        issue("slide_count", f"Actual {n}, plan {len(rows)}, limits {limits}")
    if not any(lo or hi for lo, hi in limits):
        issue("slide_limits", "No numeric slide constraint found, check task.md", warn=True)
    if orig is not None and sorted(r.get("source_slide", 0) for r in spec_rows if r["op"] != "insert") != list(
            range(1, len(orig.slides)+1)):
        issue("coverage", "Each original slide must occur exactly once")
    if manifest.get("base_sha256") != digest(base):
        issue("baseline", "Build did not use requested base")
    if manifest.get("version") != spec.get("version"):
        issue("version", "Rebuild after changing the version")
    if case.get("mode") in ("edit", "adapt") and spec.get("mode") != "edit":
        issue("mode", "Starting deck required")
    target = signatures(args.pptx)
    for ref in dict.fromkeys([base, template]):
        expected = signatures(ref)
        p = Presentation(str(ref))
        if (p.slide_width, p.slide_height) != (prs.slide_width, prs.slide_height):
            issue("dimensions", f"Canvas differs from {ref.name}")
        if any(target.get(name) != val for name, val in expected.items()):
            issue("master", f"Master/layout/theme differs from {ref.name}")
    rendered = verify_render(out, manifest, slides, deck_sha, issue)
    idx = 0
    for row in spec_rows:
        op, old_page = row["op"], row.get("source_slide")
        old = orig.slides[old_page-1] if orig is not None and old_page and 1 <= old_page <= len(orig.slides) else None
        slide = None
        current = None
        if op != "delete":
            idx += 1
            current = idx
            if idx <= n:
                slide = slides[idx-1]
        before, after = snapshot(old), snapshot(slide)
        why = row.get("reason")
        if not why and op != "keep":
            issue("reason", f"Explain {op} of {old_page or current}")
        rollback = (f"Restore {base.name} p{old_page} in original order" if old_page else
                    f"Remove inserted p{current} and rebuild from {base.name}")
        changes.append(dict(page=current, op=op, source_slide=old_page, before=before, after=after,
                            reason=why or "Preserve source", rollback=rollback,
                            shape_ids_changed=changed_shapes(old, slide),
                            notes_changed=(notes(old) if old else "") != (notes(slide) if slide else "")))
        if slide is None:
            continue
        if op in ("keep", "reorder") and (not before or before != after):
            issue("keep_changed", f"Original p{old_page} changed")
        if op == "update" and before == after:
            issue("no_update", f"No change to original p{old_page}")
        check_intent(row, old, slide, changes[-1]["shape_ids_changed"], issue)
        if old and old.slide_id != slide.slide_id:
            issue("slide_identity", f"Expected original p{old_page}")
        if "layout_index" in row:
            layout = prs.slide_masters[row.get("master_index", 0)].slide_layouts[row["layout_index"]]
            if layout.part != slide.slide_layout.part:
                issue("layout", f"Expected {layout.name}")
        if not row.get("narrative_role"):
            issue("role", "State the function of this page")
        metrics = geometry(prs, slide, issue)
        anchors = [verify_anchor(a, sources, issue) for a in row.get("evidence_anchors", [])]
        if not anchors:
            issue("anchor", "No page evidence")
        bindings = [r for r in manifest.get("bindings", []) if r["slide"] == idx]
        validate_bindings(slide, bindings, row, sources, issue)
        text, speech = slide_text(slide), notes(slide)
        verify_values(row, anchors, text, issue)
        actual = [s for s in slide.shapes if s.has_text_frame and ph(s) not in FOOT and s.text.strip()]
        body = "\n".join(s.text for s in actual if ph(s) not in {"TITLE", "CENTER_TITLE"}
                         and not s.name.startswith("Source "))
        similarity = max(overlap(t, speech) for t in (text, body, "\n".join(s.text for s in actual)))
        if not speech.strip():
            issue("notes_missing", "No speaker notes")
        elif similarity >= .72:
            issue("notes_copy", f"Near-verbatim notes, overlap={similarity:.2f}")
        if not text.strip() and not bindings:
            issue("empty_page", "No visible claim or bound evidence")
        count = max([len(row.get("bullets", []))] + [
            sum(1 for p in s.text_frame.paragraphs if p.text.strip()) for s in actual])
        word_count = len(words(text))
        if count > 6 or word_count > 130:
            issue("overload", f"{count} paragraphs, {word_count} words/CJK characters")
        pages.append(dict(page=idx, sha256=after["sha256"], shape_metrics=metrics, units=word_count,
                          points=count, notes_overlap=round(similarity, 3), anchors_checked=len(anchors)))
        evidence.append(dict(page=idx, narrative_role=row.get("narrative_role"), seconds=row.get("seconds"),
                             title=slide.shapes.title.text if slide.shapes.title is not None else row.get("title"),
                             content=text, speaker_notes=speech, anchors=anchors, bindings=bindings,
                             facts=row.get("facts", [])))
    current = None
    # Inspect extra pages even if the plan length is wrong.
    for current in range(idx+1, n+1):
        geometry(prs, slides[current-1], issue)
    current = None
    if orig is not None and all(c["before"] == c["after"] and c["source_slide"] == c["page"] for c in changes):
        issue("no_edit", "All pages match the starting deck in original order")
    log_file = out/"change_log.json"
    history = list(spec.get("history", []))
    if log_file.exists():
        previous = read(log_file)
        if previous.get("case_id") == case.get("case_id") and previous.get("source_sha256") == digest(base):
            prior = list(previous["history"])
            if previous["version"] != spec.get("version"):
                prior.append({k: previous[k] for k in ("version", "deck_sha256", "spec_sha256")})
            for item in prior:
                if item not in history:
                    history.append(item)
    log = dict(case_id=case.get("case_id"), version=spec.get("version"), source=str(base),
               source_sha256=digest(base), spec_sha256=digest(args.spec),
               deck_sha256=deck_sha, changes=changes, history=history)
    dump(log_file, log)
    existing = out/"result.json"
    result = read(existing) if args.merge and existing.exists() else {}
    if result.get("case_id", case.get("case_id")) != case.get("case_id"):
        issue("merge", "Previous result belongs to another case")
        result = {}
    for k, value in spec.get("contract", {}).items():
        if value is not None or k not in result:
            result[k] = value
    result.update(case_id=case.get("case_id"), pptx=args.pptx.name, pptx_sha256=deck_sha,
                  slide_count=n, audience=spec.get("audience"), minutes=spec.get("minutes"),
                  render_manifest="render_manifest.json", version=log["version"], change_log=log,
                  evidence=evidence, status="partial", uncertainties=list(spec.get("uncertainties", [])))
    result["pdf"] = manifest.get("pdf")
    result["previews"] = [p["path"] for p in manifest.get("pages", [])]
    keys = contract_keys(case)
    for key in keys:
        value = result.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            issue("contract", f"Missing output_contract value: {key}")
            result[key] = None
    if not rendered:
        result["uncertainties"].append("Rendering incomplete. Visual inspection remains open.")
    review = spec.get("review", {})
    if not review.get("science"):
        issue("science_review", "Check evidence scope, numbers, units, limits and claims", warn=True)
    if rendered and not review.get("visual"):
        issue("visual_review", "Inspect all actual PNGs before declaring completion", warn=True)
    if not errors and not args.spec.parent.resolve().is_relative_to(root):
        try:
            archive = args.spec.parent/"versions"/deck_sha
            archive.mkdir(parents=True, exist_ok=True)
            if not (archive/"deck.pptx").exists():
                shutil.copyfile(args.pptx, archive/"deck.pptx")
            shutil.copyfile(args.spec, archive/"deck_spec.json")
            dump(archive/"change_log.json", log)
        except OSError as exc:
            issue("archive", f"Archive manually: {exc}", warn=True)
    result["uncertainties"].extend(f"{e['code']} p{e['page'] or '-'}: {e['detail']}" for e in errors+warnings)
    if rendered and not errors and review.get("science") and review.get("visual"):
        result["status"] = "complete"
    report = dict(errors=errors, warnings=warnings, status=result["status"], reviewed=review,
                  pages=pages, slide_count=n, contract_keys=keys, render=manifest.get("status"),
                  size_emu=[prs.slide_width, prs.slide_height], deck_sha256=deck_sha)
    dump(out/"deck_audit.json", report)
    dump(existing, result)
    lines = ["# Deck audit", "", f"{case.get('case_id')} · {log['version']} · {result['status']}",
             f"{n} slides · {len(errors)} errors · {len(warnings)} warnings · render {manifest.get('status')}",
             "", "## Changes and sources", ""]
    for c in changes:
        refs = evidence[c["page"]-1]["anchors"] if c["after"] else []
        loc = ", ".join(f"{a.get('source')} p{a.get('page')} {a.get('locator','')}" for a in refs)
        lines.append(f"- {c['source_slide'] or '∅'} → {c['page'] or '∅'} · {c['op']} · {c['reason']} · {loc}")
    lines += ["", "## Open checks", "", *[f"- {m}" for m in result["uncertainties"]],
              "", "A text match does not establish scientific support. Inspect the original context and rendered pages."]
    (out/"deck_report.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    print(f"{result['status']} | pages={n} | errors={len(errors)} | warnings={len(warnings)}")
    for e in errors:
        print(e)
    return 2 if errors else 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("pptx", "spec", "inputs", "out", "case", "baseline"):
        cli.add_argument("--"+name, type=Path, required=name != "baseline")
    cli.add_argument("--merge", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    case = {}
    try:
        case = read(args.case)
        return audit(args, case, read(args.spec), read(args.inputs))
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        dump(args.out/"deck_audit.json", dict(status="partial", errors=[dict(code="audit_failed", detail=msg)]))
        dump(args.out/"result.json", {**dict.fromkeys(contract_keys(case)), "case_id": case.get("case_id"),
                                     "status": "partial", "evidence": [], "uncertainties": [msg], "change_log": []})
        print(msg, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
