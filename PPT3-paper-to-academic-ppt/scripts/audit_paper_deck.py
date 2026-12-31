#!/usr/bin/env python3
"""Check a paper storyboard, or re-open its actual Office deliverable and trace every slide."""
import argparse
import collections
import difflib
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
from extract_paper_and_template import REF, canonical_ref, constraints


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value):
    data = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def flat(text):
    return " ".join(unicodedata.normalize("NFC", str(text or "")).split())


def compact(text):
    return re.sub(r"\s+", "", flat(text))


def folded(text):
    return re.sub(r"[\W_]", "", flat(text)).lower()


def same_file(a, b):
    return str(a) == str(b) or (Path(str(a)).name == str(b) or Path(str(b)).name == str(a))


# Preserve signs, decimal precision and case. Never infer a conversion or round a value.
PAGE = re.compile(r"(?i)(?:(?<![a-z])(?:p{1,2}\.|page[s]?)\s*\d+(?:[-–]\d+)?|第\s*\d+\s*页|\[\d+(?:[-, ]\d+)*\])")
NUM = re.compile(r"(?<![a-zA-Z\d.])[+\-−]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?"
                 r"(?:[ \u00a0]*(?:[%％‰℃℉Å]|°[CF]?|[fpnumcdkMGTµμ]?(?:s|m|g|L|l|V|A|W|J|Hz|h|Pa|mol|M|K|F|N|B|Ω|eV|Ah|Da|bar)|"
                 r"min|dB|rpm|ppm|ppb|px|fps|fold|倍|秒|分钟|毫秒|小时|天)"
                 r"(?:[²³]|[·/^-][A-Za-zµμΩÅ0-9−⁻¹²³]+)*(?![a-zA-Z]))?")
STAGES = {"problem": {"problem", "gap", "question", "motivation", "background", "问题", "背景"},
          "method": {"method", "methods", "approach", "mechanism", "方法", "机制"},
          "results": {"result", "results", "evidence", "findings", "comparison", "结果", "证据"},
          "limitations": {"limitation", "limitations", "boundary", "limitations_conclusion", "局限", "边界"}}


def contains_value(value, text):
    value = flat(value)
    pattern = r"\s*".join(re.escape(c) for c in value.split())
    # A match must not start inside a longer (possibly negative) number.
    suffix = r"(?!\d|\.\d|[a-zA-Z²³⁻]|[·/][a-zA-ZµμΩÅ])"
    return bool(value and re.search(r"(?<![\d.+−-])" + pattern + suffix, text))


def overlap(parts, notes):
    """Recall of slide trigrams plus a direct copy test, robust to inserted note labels."""
    note = folded(notes)
    def ratio(s):
        if not s or not note:
            return 0
        grams = [s[j:j + 3] for j in range(len(s) - 2)]
        return sum(g in note for g in grams) / max(len(grams), 1)
    body = "".join(folded(x) for x in parts)
    return round(max(ratio(body), difflib.SequenceMatcher(None, body, note, autojunk=False).ratio()), 3)


def points(s):
    return [p if isinstance(p, str) else p["text"] for p in s.get("bullets", [])]


class Audit:
    def __init__(self, case, board, ctx):
        self.case, self.board, self.ctx = case, board, ctx
        self.errors, self.warnings, self.limits, self.rows = [], [], [], []
        self.index = collections.defaultdict(list)
        self.pages = {}
        self.fonts = set()
        self.files = [s["path"] for s in ctx["sources"]]
        for src in ctx["sources"]:
            self.pages.update({(src["path"], p["page"]): p for p in src["pages"]})
        for obj in ctx["references"]:
            self.index[canonical_ref(obj["ref"])].append(obj)
        self.i = 0

    def issue(self, code, detail, severity="error"):
        item = dict(slide=self.i, code=code, detail=str(detail))
        bucket = self.errors if severity == "error" else self.warnings
        if item not in bucket:
            bucket.append(item)
        if severity == "limit":
            self.limits.append(f"S{self.i} {code} {detail}")

    def check_case(self):
        b = self.board
        limits = constraints(self.case)
        if not self.case.get("case_id") or self.case.get("case_id") != b.get("case_id"):
            self.issue("case_id", "Missing or inconsistent case_id")
        if self.ctx.get("case_id") != self.case.get("case_id"):
            self.issue("case_id", "Inventory belongs to another case")
        for attr in ("template", "starting_deck"):
            selected = self.case.get(attr)
            if isinstance(selected, str) and selected.lower().endswith(".pptx") and not same_file(b.get(attr), selected):
                self.issue(attr, f"Case specifies {selected}")
        for message in self.ctx.get("errors", []):
            self.issue("source", message)
        for message in self.ctx.get("warnings", []):
            self.issue("source", message, "limit")
        for item in self.ctx["sources"] + self.ctx.get("templates", []):
            if item.get("sha256") and (not Path(item["path"]).is_file() or digest(item["path"]) != item["sha256"]):
                self.issue("source_changed", item["path"])
        slides = b["slides"]
        n = len(slides)
        for obj in (limits, b):
            for key, fail in (("slide_count", int.__ne__), ("max_slides", int.__gt__), ("min_slides", int.__lt__)):
                if obj.get(key) is not None and fail(n, int(obj[key])):
                    self.issue("slide_count", f"{n} slides, {key}={obj[key]}")
        for k, group in STAGES.items():
            if not any(flat(s.get("narrative_stage")).lower() in group or k in s.get("also_covers", []) for s in slides):
                self.issue("narrative", "Missing " + k)
        claims = [folded(s.get("slide_claim")) for s in slides]
        if len(set(claims)) < n:
            self.issue("narrative", "Repeated claim; distinguish the contribution of each page")
        if limits.get("audience") and b.get("audience") != limits["audience"]:
            self.issue("audience", "Check audience against case")
        if limits.get("duration_minutes") and b.get("duration_minutes") and float(limits["duration_minutes"]) != float(b["duration_minutes"]):
            self.issue("timing", "Duration differs from case")
        budget = limits.get("duration_minutes") or b.get("duration_minutes")
        self.seconds = sum(float(s.get("seconds") or 0) for s in slides)
        if budget and self.seconds > float(budget) * 60:
            self.issue("timing", f"{self.seconds} s exceeds {budget} min")
        if budget and any(float(s.get("seconds") or 0) <= 0 for s in slides):
            self.issue("timing", "Allocate positive seconds for every slide", "limit")
        if b.get("starting_deck") and not any(s.get("start_slide") for s in slides):
            self.issue("starter", "No starting slide used; map edits explicitly")
        for template in self.ctx.get("templates", []):
            if not same_file(template["path"], b.get("template")):
                continue
            for master in template["masters"]:
                if not any(s.get("master", 0) == master["index"] for s in slides):
                    continue
                for family in master["theme_fonts"].values():
                    if family.get("latin"):
                        self.fonts.add(family["latin"])
                    if family.get("Hans") and any(re.search(r"[\u3400-\u9fff]", s.get("slide_claim", "")) for s in slides):
                        self.fonts.add(family["Hans"])

    def anchors(self, s):
        hits, texts = [], []
        for a in s.get("paper_anchors", []):
            src = a.get("source") or (self.files[0] if len(self.files) == 1 else "")
            choices = [p for p in self.files if same_file(p, src)]
            path = choices[0] if len(choices) == 1 else None
            pg = self.pages.get((path, a.get("page")), {})
            q = flat(a.get("quote"))
            hit = bool(q and q in flat(pg.get("text")))
            hits.append({**a, "source": path or src, "matched": hit})
            if not hit:
                self.issue("anchor", f"{src} p.{a.get('page')} quote absent or ambiguous: {q[:100]}")
            else:
                texts.append(flat(pg["text"]))
                if len(q) > 250:
                    self.issue("anchor_long", "Quote only the supporting clause or row", "warning")
                if len(compact(q)) < 6 and not NUM.search(q):
                    self.issue("anchor_short", q, "warning")
        if not hits:
            self.issue("anchor", "No paper_anchors")
        return hits, texts

    def reference(self, s, anchors, actual, report):
        raw = s.get("figure_or_table_ref", "")
        ref = canonical_ref(raw) if raw else ""
        vis = s.get("visual")
        meta = report.get("visual") or {}
        for inline in {m[0] for m in REF.finditer(actual)}:
            name = canonical_ref(inline)
            if name and name not in self.index:
                self.issue("ref_missing", inline)
            elif name and name != ref and not any(a["matched"] and any(
                    r["page"] == a["page"] and r["source"] == a["source"] for r in self.index[name]) for a in anchors):
                self.issue("ref_anchor", inline)
        if not raw:
            if vis or meta:
                self.issue("ref_missing", "Unlabelled visual")
            return {}
        entries = self.index.get(ref, [])
        if not entries or not ref:
            self.issue("ref_missing", raw)
            return {}
        located = [r for r in entries if any(a["matched"] and r["page"] == a["page"] and
                                           r["source"] == a["source"] for a in anchors)]
        if not located:
            self.issue("ref_anchor", f"{raw} needs a quote on its source page")
        rec = (located or entries)[0]
        if len(located) > 1:
            self.issue("ref_ambiguous", raw, "limit")
        for k, choices in (("figure_kind", {"experimental_data", "schematic_diagram", "table_summary",
                                             "equation", "simulation", "photograph", "other"}),
                           ("attribution", {"this_paper", "prior_work", "mixed"})):
            expected = rec.get(k)
            value = s.get(k)
            if value not in choices or (expected not in ("unknown", None, "") and value != expected):
                self.issue(k, f"{raw} {value!r}, source hint={expected}: {rec.get('caption','')[:140]}")
            elif expected in ("unknown", None, "") and not s.get("classification_basis"):
                self.issue(k, "Review caption, citation and methods; record classification_basis", "limit")
        for v in [vis or {}, meta]:
            if v.get("path") and not any(same_file(v["path"], item["path"]) for item in self.ctx["files"]):
                self.issue("visual_source", "External image is absent from the input inventory", "limit")
            if v.get("source") and not same_file(v["source"], rec["source"]):
                self.issue("visual_source", raw)
            if v.get("page") and v["page"] != rec["page"]:
                if not s.get("panel_basis") or not any(a["matched"] and a["page"] == v["page"]
                                                        and a["source"] == rec["source"] for a in anchors):
                    self.issue("visual_page", raw)
            pg = self.pages.get((rec["source"], v.get("page") or rec["page"]), {})
            if v.get("xref") and v["xref"] not in [im.get("xref") for im in pg.get("images", [])]:
                self.issue("visual_image", raw)
        if meta and vis and report.get("mode") not in ("keep", "edit"):
            for key in ("xref", "crop"):
                if vis.get(key) and meta.get(key) != vis[key]:
                    self.issue("visual_mismatch", f"{raw} {key}")
        return {k: rec.get(k) for k in ("ref", "page", "source", "caption", "bbox")}

    def compare_rows(self, s, art, phrases):
        """Cross-check ordered cells, then unambiguous label/value pairs in simple comparisons."""
        rows = (s.get("visual") or {}).get("table", [])
        if len(rows) < 2 or not art:
            return []
        page = self.pages[art["source"], art["page"]]
        def norm(t):
            return flat(re.sub(r"[|;，]|,(?!\d{3}\b)", " ", str(t)))
        source = norm(page["text"])
        check, linked = [], {}
        for row in rows[1:]:
            if len(row) < 2:
                continue
            label = norm(row[0])
            match = norm(" ".join(map(str, row))) in source
            check.append({"label": label, "ordered_cells": match})
            if not match:
                alternatives = [norm(" ".join(map(str, [row[0], *other[1:]]))) for other in rows[1:]
                                if other[1:] != row[1:]]
                if label and any(alt in source for alt in alternatives):
                    self.issue("quantity_binding", f"Source assigns another row's values to {label}")
                else:
                    self.issue("row_order", f"Check original row, units and column order for {label}", "warning")
            elif len(row) == 2 and len(label) >= 2 and NUM.fullmatch(flat(row[1])):
                linked.setdefault(label, set()).add(flat(row[1]))
        # A single group and a single value per clause avoid guessing about comparisons or deltas.
        if len(linked) >= 2:
            for line in phrases:
                for clause in re.split(r"[，；。;\n]|\.\s+|\b(?:and|while|versus|vs)\b", line, flags=re.I):
                    labels = [k for k in linked if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", clause, re.I)]
                    vals = [q for q in {v for vs in linked.values() for v in vs} if contains_value(q, clause)]
                    if len(labels) == len(vals) == 1 and vals[0] not in linked[labels[0]]:
                        self.issue("quantity_binding", f"Check {labels[0]} and {vals[0]} against source row")
        return check

    def content(self, s, texts, notes, report):
        claim, bullets = flat(s.get("slide_claim")), points(s)
        spec = s.get("speaker_notes", {})
        if not isinstance(spec, dict):
            spec = {}
        spoken = [flat(spec.get(k)) for k in ("transition", "emphasis", "backup")]
        if texts is None:
            texts = [claim] + bullets + [s.get("caption", "")]
            texts += [v for row in (s.get("visual") or {}).get("table", []) for v in row]
            notes = "\n".join(spoken)
        visible = "\n".join(str(t) for t in texts)
        if not claim or any(not flat(p) or compact(p) not in compact(visible) for p in [claim] + bullets):
            self.issue("slide_text", "Blank or missing title/bullets in presentation")
        if not flat(notes) or any(not phrase or compact(phrase) not in compact(notes) for phrase in spoken):
            self.issue("notes", "Transition, emphasis or backup missing in speaker notes")
        similarity = max(overlap([claim] + bullets, notes), overlap(bullets, notes) if bullets else 0)
        if similarity >= .75 or any(len(folded(p)) >= 26 and folded(p) in folded(notes) for p in bullets):
            self.issue("notes_overlap", similarity)
        hits, texts_src = self.anchors(s)
        art = self.reference(s, hits, visible + "\n" + notes, report)
        rows = self.compare_rows(s, art, [claim, *bullets, *spoken])
        size = lambda t: sum(1 if unicodedata.east_asian_width(c) in "WF" else .5 for c in flat(t))
        run = " ".join(bullets)
        if (len(bullets) > 5 or size(claim) > 52 or size(visible) > 230
                or (len(bullets) > 1 and size(run) >= 45 and any(folded(run) in folded(t) for t in texts_src))
                or any(size(p) > 56 for p in bullets)
                or any(size(line) > 75 for line in visible.splitlines())
                or any(size(p) >= 39 and flat(p) in t for p in [claim] + bullets for t in texts_src)):
            self.issue("density", "Shorten prose, split comparisons, move detail into backup")
        values = s.get("quantities", [])
        for v in values:
            if not isinstance(v, str) or not any(contains_value(v, t) for t in texts_src):
                self.issue("quantity", f"Unverified literal value/unit {v!r}")
            elif not any(h["matched"] and contains_value(v, flat(h["quote"])) for h in hits):
                self.issue("quantity_quote", f"Quote the row or sentence supporting {v}", "limit")
        for method in s.get("methods", []):
            if not method or not any(method in t for t in texts_src):
                self.issue("method", str(method))
        observed = []
        for phrase in (visible, notes):
            line = PAGE.sub(" ", REF.sub(" ", phrase))
            for m in NUM.finditer(line):
                val = flat(m.group())
                if val in observed:
                    continue
                observed.append(val)
                if not any(contains_value(val, t) for t in texts_src):
                    self.issue("quantity", f"Untraced number/unit in slide or notes: {val}")
        for v in observed:
            if not any(contains_value(v, str(q)) for q in values):
                self.issue("quantity_inventory", "List the exact quantity with its unit: " + v, "limit")
            if re.fullmatch(r"[+−-]?\d+(?:\.\d+)?", v) and not (s.get("visual") or {}).get("table"):
                candidates = {flat(m[0]) for h in hits if h["matched"] for m in NUM.finditer(flat(h["quote"]))
                              if contains_value(v, m[0])}
                if candidates and v not in candidates:
                    self.issue("quantity", f"Missing unit for {v}; quoted as {sorted(candidates)}")
        self.rows.append(dict(slide=self.i, narrative_stage=s.get("narrative_stage"), slide_claim=claim,
                              bullets=bullets, seconds=s.get("seconds"), anchors=hits, reference=art, table_checks=rows,
                              figure_or_table_ref=s.get("figure_or_table_ref"), figure_kind=s.get("figure_kind"),
                              attribution=s.get("attribution"), classification_basis=s.get("classification_basis"),
                              visual={**(s.get("visual") or {}), **{k:v for k,v in (report.get("visual") or {}).items()
                                      if k != "table"}}, quantities=values, observed=observed,
                              methods=s.get("methods", []), speaker_notes=spec, notes_overlap=similarity,
                              mode=report.get("mode", s.get("mode")), start_slide=s.get("start_slide"), layout=s.get("layout"),
                              master=s.get("master", 0), density=round(size(visible), 1)))


    def geometry(self, slide, W, H):
        from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
        from compile_paper_deck import inherited_pt
        boxes, texts, images, tables = [], [], [], []
        skip = {PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.SLIDE_NUMBER}

        def measure(tf, width, height, sh, table=False):
            if not flat(tf.text):
                return
            texts.append(tf.text)
            total = 0
            for p in tf.paragraphs:
                self.fonts.update(r.font.name for r in p.runs if r.font.name and not r.font.name.startswith("+"))
                pt = max((r.font.size.pt for r in p.runs if r.font.size), default=0)
                pt = pt or (p.font.size.pt if p.font.size else 0)
                pt = pt or (16 if table else inherited_pt(slide, sh, p.level)) or 18
                if pt < 12 or (pt < 14 and sh.name != "Paper legend"):
                    self.issue("font", f"{sh.name}: {pt:g} pt", "warning" if pt >= 12 else "error")
                avail = max(1, width / 12700 - (8 if table else 14) - p.level * pt)
                for line in p.text.splitlines() or [""]:
                    em = sum(1 if unicodedata.east_asian_width(c) in "WF" else
                             .28 if c in " ilI.,!|" else .55 for c in line)
                    total += max(1, math.ceil(em * pt / avail)) * pt * 1.12
            if total > height / 12700 * 1.12:
                self.issue("overflow", f"{sh.name}: ~{total:.0f} pt vs {height/12700:.0f} pt",
                           "error" if total > height / 12700 * 1.55 else "warning")

        def inspect(sh, grouped=False):
            if sh.is_placeholder and sh.placeholder_format.type in skip:
                return
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                for child in sh.shapes:
                    inspect(child, True)
                if grouped:
                    return
            pic = sh.shape_type == MSO_SHAPE_TYPE.PICTURE or hasattr(type(sh), "image")
            if not (pic or sh.has_table or sh.has_chart or sh.shape_type == MSO_SHAPE_TYPE.GROUP
                    or (sh.has_text_frame and flat(sh.text))):
                return
            x, y, w, h = sh.left, sh.top, sh.width, sh.height
            if None in (x, y, w, h) or min(w, h) <= 0:
                self.issue("geometry", sh.name)
                return
            if not grouped:
                if min(x, y, W-x-w, H-y-h) < -12700:
                    self.issue("bounds", sh.name)
                for label, a, b, c, d in boxes:
                    dx = min(a+c, x+w) - max(a, x)
                    dy = min(b+d, y+h) - max(b, y)
                    if min(dx, dy) > 2 * 12700 and dx * dy > min(w*h, c*d) * .06:
                        self.issue("overlap", f"{sh.name} / {label}")
                boxes.append((sh.name, x, y, w, h))
            if sh.has_table:
                table = sh.table
                rows = [[cell.text for cell in row.cells] for row in table.rows]
                tables.append(rows)
                for row in table.rows:
                    for col, cell in zip(table.columns, row.cells):
                        if not cell.is_spanned:
                            measure(cell.text_frame, col.width * cell.span_width, row.height * cell.span_height, sh, True)
            elif pic:
                try:
                    image = sh.image
                    images.append(hashlib.sha256(image.blob).hexdigest())
                    iw, ih = image.size
                    ratio = iw * (1-sh.crop_left-sh.crop_right) / (ih * (1-sh.crop_top-sh.crop_bottom))
                    if abs(w / h / ratio - 1) > .035:
                        self.issue("stretch", f"{sh.name} ({w/h:.3f} vs {ratio:.3f})")
                except Exception as exc:
                    self.issue("image", exc, "limit")
            elif sh.has_text_frame:
                measure(sh.text_frame, w, h, sh)

        for shape in slide.shapes:
            inspect(shape)
        return texts, images, tables

    def deck(self, path, manifest):
        import collections.abc
        from pptx import Presentation
        from compile_paper_deck import legend
        b = self.board
        deck = Presentation(str(path))
        template = Path(b["template"])
        base = Presentation(str(template))
        starter = None
        if b.get("starting_deck"):
            src = Path(b["starting_deck"])
            if digest(src) != manifest.get("starting_sha256"):
                self.issue("starter", "Starting deck differs from compile input")
            starter = Presentation(str(src))
        if (deck.slide_width, deck.slide_height) != (base.slide_width, base.slide_height):
            self.issue("template_size", template)
        if len(deck.slide_masters) != len(base.slide_masters):
            self.issue("master", "Master count changed")
        def style_parts(prs):
            return {str(p.partname): hashlib.sha256(p.blob).hexdigest() for p in prs.part.package.iter_parts()
                    if str(p.partname).startswith(("/ppt/slideMasters/", "/ppt/slideLayouts/", "/ppt/theme/"))}
        old, new = style_parts(base), style_parts(deck)
        for k in old:
            if old[k] != new.get(k):
                self.issue("master", k)
        if manifest.get("deck_sha256") != digest(path):
            self.issue("deck_changed", "Recompile and inspect previews again")
        if manifest.get("template_sha256") != digest(template):
            self.issue("template", "Template differs from compile input")
        if not any(same_file(t["path"], template) for t in self.ctx.get("templates", [])):
            self.issue("template", "Template absent from input inventory")
        self.n_slides = len(deck.slides)
        if self.n_slides != len(b["slides"]):
            self.issue("slide_count", f"PPTX has {self.n_slides} pages")
        for self.i, slide in enumerate(deck.slides, 1):
            if self.i > len(b["slides"]):
                self.issue("anchor", "Slide has no storyboard entry")
                continue
            s = b["slides"][self.i-1]
            report = next((r for r in manifest.get("slides", []) if r["slide"] == self.i), {})
            layout = slide.slide_layout
            preserved = report.get("mode") in ("edit", "keep")
            if not preserved:
                expected = base.slide_masters[s.get("master", 0)].slide_layouts[s["layout"]]
                if layout.part.partname != expected.part.partname:
                    self.issue("layout", layout.name)
            else:
                original = starter.slides[s["start_slide"] - 1]
                if original.slide_layout.part.partname != layout.part.partname:
                    self.issue("layout", "Changed starter layout")
                def contents(pg):
                    return [(sh.name, sh.left, sh.top, sh.width, sh.height,
                             sh.text if sh.has_text_frame and report["mode"] == "keep" else "",
                             hashlib.sha256(sh.image.blob).digest() if hasattr(sh, "image") else b"",
                             [[c.text for c in r.cells] for r in sh.table.rows] if sh.has_table else [])
                            for sh in pg.shapes]
                if contents(original) != contents(slide):
                    self.issue("starter", "Starter geometry, media, table or preserved text changed")
            texts, images, tables = self.geometry(slide, deck.slide_width, deck.slide_height)
            vis = s.get("visual")
            if vis or (vis == {} and s.get("figure_or_table_ref")):
                meta = report.get("visual") or {}
                if vis.get("table"):
                    if vis["table"] not in tables:
                        self.issue("table", "Native cells differ from storyboard")
                elif not images or (not preserved and meta.get("sha256") not in images):
                    self.issue("image", "Embedded image missing or differs from manifest")
            if s.get("figure_or_table_ref"):
                chinese = bool(re.search(r"[\u3400-\u9fff]", s.get("slide_claim", "")))
                label = legend(s, chinese)
                if not preserved and compact(label) not in compact(" ".join(texts)):
                    self.issue("legend", "Missing or changed number, caption, kind or attribution")
                elif preserved and not any(canonical_ref(m[0]) == canonical_ref(s["figure_or_table_ref"])
                                           for m in REF.finditer(" ".join(texts))):
                    self.issue("legend", "Check figure label on preserved slide", "limit")
            frame = slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
            self.content(s, texts, frame.text if frame is not None else "", report)
            self.rows[-1].update(layout_name=layout.name, image_count=len(images), table_count=len(tables))
        self.i = 0

    def render(self, folder, m):
        if self.fonts and shutil.which("fc-list"):
            try:
                families = subprocess.check_output(["fc-list", "--format=%{family}\n"], timeout=6).decode(errors="replace")
                avail = {folded(f) for f in re.split("[,\n]", families)}
                for name in sorted(self.fonts):
                    if folded(name) not in avail:
                        self.issue("font_missing", f"Inspect substitution: {name}", "warning")
            except (OSError, subprocess.SubprocessError) as exc:
                self.issue("font_probe", str(exc), "warning")
        for msg in m.get("errors", []):
            self.issue("compile", msg)
        for msg in m.get("warnings", []):
            self.issue("compile", msg, "warning")
        if m.get("status") != "rendered":
            self.issue("render", f"{m.get('status')}: PDF/PNG not verified. " + " ".join(m.get("warnings", [])), "limit")
            return
        pdf = folder / "deck.pdf"
        if not pdf.is_file() or not pdf.stat().st_size:
            self.issue("preview", "Missing PDF")
            return
        if digest(pdf) != m.get("pdf_sha256"):
            self.issue("preview", "PDF changed after render")
        for i in range(1, self.n_slides + 1):
            png = folder / "previews" / f"slide_{i:02d}.png"
            if not png.is_file() or not png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
                self.issue("preview", png)
            elif digest(png) != m.get("preview_sha256", {}).get("previews/" + png.name):
                self.issue("preview", f"PNG changed after render: {png.name}")
        try:
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            with fitz.open(str(pdf)) as doc:
                if len(doc) != self.n_slides:
                    self.issue("preview", f"PDF page count {len(doc)}")
                for row, page in zip(self.rows, doc):
                    row["render_fonts"] = sorted({f[3] for f in page.get_fonts()})
                    txt = folded(page.get_text())
                    for line in [row["slide_claim"]] + row["bullets"]:
                        if folded(line) not in txt:
                            self.issue("render_text", f"S{row['slide']} check clipping/font: {line[:65]}", "limit")
        except ImportError:
            self.issue("render_text", "Inspect preview fonts and clipping manually", "warning")
        except Exception as exc:
            self.issue("preview", exc)


def contract(spec):
    """Accept direct fields, field descriptors, lists and object schemas."""
    if isinstance(spec, list):
        fields = {}
        for item in spec:
            if isinstance(item, str):
                fields[item] = ""
            elif isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), "")
                if name:
                    fields[name] = item
                else:
                    fields.update(contract(item))
        return fields
    if isinstance(spec, dict):
        fields = {}
        for key in ("fields", "required_fields", "properties", "required"):
            if isinstance(spec.get(key), (list, dict)):
                for k, v in contract(spec[key]).items():
                    if k not in fields or v:
                        fields[k] = v
        if fields:
            return fields
        return spec
    return {spec: ""} if isinstance(spec, str) and spec else {}


def result(a, out, pptx, manifest):
    b = a.board
    path = out / "result.json"
    try:
        prev = read(path) if path.is_file() else {}
        if not isinstance(prev, dict):
            raise ValueError("Expected a result object")
    except ValueError as exc:
        a.issue("merge", f"Ignored broken prior result: {exc}", "warning")
        prev = {}
    cid = a.case.get("case_id")
    if prev.get("case_id", cid) != cid:
        prev = {}
    audit = out / "paper_deck_audit.json"
    if prev and audit.is_file():
        try:
            supplied = read(audit).get("contract_values", {})
            for k, old in supplied.items():
                if prev.get(k) == old:
                    prev.pop(k, None)
        except (ValueError, AttributeError):
            a.issue("merge", "Review prior contract fields manually", "limit")
    data = {**prev, **b.get("contract_values", {})}
    deck = pptx.name if pptx and pptx.is_file() else None
    pdf = "deck.pdf" if manifest.get("status") == "rendered" and (out / "deck.pdf").is_file() else None
    previews = [p for p in manifest.get("previews", []) if (out / p).is_file()] if pdf else []
    evidence = [{"slide": r["slide"], "anchors": r["anchors"]} for r in a.rows]
    changes = b.get("changes") or [f"S{r['slide']} {r.get('mode') or 'compose'} layout {r['layout']}" for r in a.rows]
    data.update(case_id=cid, editable_pptx=deck, slide_evidence_map=a.rows, evidence=evidence,
                change_log=changes, render_manifest="render_manifest.json" if manifest else None,
                audit_report="paper_deck_audit.json", evidence_trace_report="evidence_trace_report.md",
                speaker_notes=[r["speaker_notes"] for r in a.rows], pdf_preview=pdf, png_previews=previews,
                slide_count=a.n_slides)
    fields = contract(a.case.get("output_contract"))
    known = {"pptx": deck, "pptx_path": deck, "presentation_path": deck, "editable_deck": deck,
             "deck_path": deck, "deck_pptx": deck, "source_pptx": deck, "pdf": pdf, "pdf_path": pdf,
             "previews": previews, "preview_pdf": pdf, "slide_previews": previews, "slide_map": a.rows,
             "page_evidence_map": a.rows, "evidence_map": a.rows, "notes": data["speaker_notes"],
             "changes": changes, "slides": a.rows, "versions": manifest.get("versions"), "audience": b.get("audience"),
             "duration_minutes": b.get("duration_minutes"), "sources": a.ctx.get("files", [])}
    pending = []
    for key, hint in fields.items():
        if key in ("status", "uncertainties"):
            continue
        if key in known and key not in b.get("contract_values", {}):
            data[key] = known[key]
        value = data.setdefault(key, None)
        type_name = hint.get("type") if isinstance(hint, dict) else hint
        kind = {"array": list, "list": list, "object": dict, "string": str, "path": str,
                "integer": int, "boolean": bool, "number": (int, float)}.get(str(type_name).lower())
        if (value is None or value == "" or (kind and not isinstance(value, kind)) or
                (str(type_name).lower() == "path" and key != "audit_report" and key != "evidence_trace_report"
                 and not (out / value).is_file())):
            pending.append(key)
    if pending:
        a.issue("contract", "Complete or correct contract_values: " + ", ".join(pending), "limit")
    problems = [f"S{item['slide']} {item['code']} {item['detail']}" for item in a.errors]
    uncertainty = list(b.get("uncertainties", [])) + a.limits + problems
    data["uncertainties"] = uncertainty
    data["status"] = "failed" if not deck or not a.rows else ("partial" if uncertainty else "success")
    write(path, data)


def trace(a):
    zh = any(re.search(r"[\u3400-\u9fff]", r["slide_claim"]) for r in a.rows)
    lines = (["# 逐页证据与讲述顺序", "",
              f"共 {len(a.rows)} 页，计划 {a.seconds:g} 秒。页码从源文件第一页起算。短引命中仅验证文字定位。",
              "", "|页|环节与主张|图表和归属|来源与逐字短引|数值和方法|备注重合率|"] if zh else
             ["# Slide evidence and speaking order", "",
              f"{len(a.rows)} slides, {a.seconds:g} seconds. Source pages start at 1. A match confirms quote location only.",
              "", "|Slide|Stage and claim|Visual and credit|Source and exact quote|Values and methods|Notes overlap|"])
    lines.append("|---|---|---|---|---|---|")
    for r in a.rows:
        src = "<br>".join(f"{'✓' if h['matched'] else '✗'} {Path(h.get('source') or '?').name} "
                          f"p.{h.get('page')} “{flat(h.get('quote'))}”" for h in r["anchors"])
        vis = " · ".join(filter(None, (r["figure_or_table_ref"], r["figure_kind"], r["attribution"])))
        values = ", ".join(map(str, r["quantities"] + r["methods"]))
        cells = [r["slide"], f"{r['narrative_stage']} · {r['slide_claim']}", vis, src, values, r["notes_overlap"]]
        lines.append("|" + "|".join(str(c).replace("|", r"\|") for c in cells) + "|")
    lines.extend(["", "## 修改与待核事项" if zh else "## Changes and review items", ""])
    lines.extend(f"- {s}" for s in a.board.get("changes", []) + a.board.get("uncertainties", []))
    lines.extend(f"- S{x['slide']} {x['code']} {x['detail']}" for x in a.errors + a.warnings)
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("case", "context", "storyboard", "out", "pptx"):
        p.add_argument("--" + key, type=Path, required=key != "pptx")
    p.add_argument("--plan", action="store_true", help="Only preflight the filled storyboard")
    p.add_argument("--merge", action="store_true", help="Update result.json for this case")
    args = p.parse_args()
    if not args.plan and not args.pptx:
        p.error("--pptx is required unless --plan")
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    a = Audit(read(args.case), read(args.storyboard), read(args.context))
    a.seconds, a.n_slides, manifest = 0, 0, {}
    try:
        a.check_case()
        if args.plan:
            for a.i, s in enumerate(a.board["slides"], 1):
                a.content(s, None, "", {})
        else:
            if (out / "render_manifest.json").is_file():
                manifest = read(out / "render_manifest.json")
            if manifest.get("storyboard_sha256") != digest(args.storyboard):
                a.issue("storyboard_changed", "Recompile from current storyboard")
            a.deck(args.pptx, manifest)
            a.render(out, manifest)
    except Exception as exc:
        a.issue("execution", f"{type(exc).__name__}: {exc}")
    if not args.plan:
        if args.merge:
            result(a, out, args.pptx, manifest)
        (out / "evidence_trace_report.md").write_text(trace(a), encoding="utf-8")
    checks = dict(passed=not a.errors, errors=a.errors, warnings=a.warnings, slides=a.rows,
                  requested_fonts=sorted(a.fonts), contract_values=a.board.get("contract_values", {}),
                  seconds=a.seconds, sources=a.ctx.get("files"), render_status=manifest.get("status"),
                  storyboard_sha256=digest(args.storyboard))
    write(out / ("plan_audit.json" if args.plan else "paper_deck_audit.json"), checks)
    print(json.dumps(dict(checked=len(a.rows), errors=a.errors[:12], warnings=len(a.warnings),
                          render=checks["render_status"]), ensure_ascii=False))
    return 1 if a.errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        sys.exit(f"Audit input/output error: {type(exc).__name__}: {exc}")
