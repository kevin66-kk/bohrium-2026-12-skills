"""Read-only G04 delivery audit. Only the work directory receives diagnostics."""
import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops

sys.dont_write_bytecode = True
from inspect_text_case import instruction_pairs, normalize_language, target_language, term_pairs


def invalid_number(value):
    raise ValueError("non-finite JSON number " + value)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def boxes(rows, size):
    for row in rows:
        if not isinstance(row, dict) or row.get("action") == "keep":
            continue
        box = row.get("bbox", row.get("box"))
        if isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box):
            x, y, r, b = box
            if 0 <= x < r <= size[0] and 0 <= y < b <= size[1]:
                yield tuple(box)


def compare(original, figure, rows, work, warn):
    """Measure decoded RGBA differences. Never count an unknown mask as verified."""
    src, dst = digest(original), digest(figure)
    stats = dict(source_sha256=src, output_sha256=dst)
    if src == dst:
        warn("unchanged: figure.png is byte-identical to original.png")
    with Image.open(original) as a, Image.open(figure) as b:
        if a.size != b.size:
            warn(f"pixel_drift: dimensions changed from {a.size} to {b.size}")
            return stats
        size = a.size
        diff = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA"))
    delta = diff.getchannel(0)
    for channel in range(1, 4):
        delta = ImageChops.lighter(delta, diff.getchannel(channel))
    total = size[0] * size[1]
    changed = total - delta.histogram()[0]
    stats.update(total_pixels=total, changed_pixels=changed)
    if not changed and src != dst:
        warn("unchanged: decoded RGBA pixels are identical")
    regions = list(boxes(rows, size))
    if not regions:
        # A report from another attempt must never exempt any pixels.
        try:
            log = read_json(work / "patch_report.json")
            if log.get("source_sha256") == src and log.get("output_sha256") == dst:
                regions = list(boxes(log.get("edits", []), size))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    stats["box_count"] = len(regions)
    if not regions:
        warn("no_boxes: non-target pixels cannot be isolated")
        if changed / total > 0.08:
            warn(f"pixel_drift: {changed/total:.2%} globally changed, inspect non-text areas")
        return stats
    outside = Image.new("L", size, 255)
    for box in regions:
        outside.paste(0, box)
    count = outside.histogram()[255]
    drift = total - ImageChops.multiply(delta, outside).histogram()[0]
    stats.update(outside_pixels=count, outside_changed_pixels=drift,
                 outside_changed_ratio=drift / count if count else None)
    if not count:
        warn("no_boxes: target masks cover the whole image")
    elif drift:
        warn(f"pixel_drift: {drift}/{count} pixels changed outside label boxes")
    return stats


def literal(value):
    # Keep punctuation, case and internal spaces (including spaces before units).
    return str(value if value is not None else "").strip()


def audit_text(rows, ledger, case, inp, warn):
    def optional(name):
        path = inp / name
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8-sig") if name.endswith(".md") else read_json(path)
            except (OSError, ValueError) as exc:
                warn(f"input_unreadable: {name} {exc}")
        return "" if name.endswith(".md") else {}

    terms = optional("terms.json")
    task = optional("task.md")
    required = target_language(case, task, optional("font_rules.json"),
                               terms, optional("capability_scope.json"))
    declared = normalize_language(ledger.get("target_language"))
    fixed = ("en", "zh", "bilingual")
    if required in fixed and declared in fixed and required != declared:
        warn(f"language_conflict: required {required}, ledger declares {declared}")
    lang = required if required in fixed else declared
    for key in ("target_language", "font_rules", "non_target_fidelity"):
        if key not in ledger:
            warn("ledger_field: missing " + key)
    fields = "id action old_text expected_text language symbols_units_ok no_qualifier_dropped verification_method status".split()
    pairs = []
    visible = []
    for i, row in enumerate(rows):
        name = str(row.get("id", i + 1))
        missing = [key for key in fields if key not in row]
        if missing:
            warn(f"ledger_field: {name} missing {', '.join(missing)}")
        action = row.get("action")
        if action not in ("replace", "translate", "delete", "keep"):
            warn("ledger_field: check action for " + name)
        old = literal(row.get("old_text", row.get("source")))
        new = literal(row.get("expected_text", row.get("target")))
        pairs.append((old, new))
        if row.get("symbols_units_ok") is False:
            warn("symbols_units: " + name)
        observed = next((row[k] for k in ("observed_text", "actual_text", "rendered_text", "ocr_text")
                         if isinstance(row.get(k), str)), None)
        shown = literal(observed) if observed is not None else new
        if action == "delete":
            if new or shown:
                warn("literal_mismatch: deletion has nonempty text " + name)
            continue
        visible.append(shown)
        if shown != new or (action == "keep" and old != new):
            warn("literal_mismatch: " + name)
        if (row.get("no_qualifier_dropped") is False or not new
                or shown.endswith(("...", "…")) or len(shown) < len(new)
                or (action == "replace" and len(old) >= 8 and len(new) < len(old) * 0.55)):
            warn("qualifier_loss: review " + name)
        if action == "keep":
            continue
        row_lang = normalize_language(row.get("language"))
        cjk = re.search(r"[\u3400-\u9fff]", shown)
        if (lang in ("en", "zh") and row_lang in fixed and row_lang != lang
                or lang == "en" and cjk
                or lang == "zh" and not cjk and re.search(r"[a-z]{4}", shown)
                or required == "preserve" and (action == "translate" or
                    cjk and re.search(r"[A-Za-z]{2}", old) and not re.search(r"[\u3400-\u9fff]", old))):
            warn("language_conflict: review " + name)
    if lang == "bilingual" and visible:
        text = "".join(visible)
        if not re.search(r"[\u3400-\u9fff]", text) or not re.search(r"[A-Za-z]", text):
            warn("language_conflict: bilingual ledger appears to lack one language")
    for source, target in term_pairs(terms):
        matching = [new for old, new in pairs if literal(source) in old]
        if not any(literal(target) in new if target else not new for new in matching):
            warn(f"terms_missing: {source!r} -> {target!r}")
            if any(new and new in literal(target) for new in matching):
                warn(f"qualifier_loss: check full target {target!r}")
    # Quoted edits may contain a longer confirmed target than either ledger string.
    # Treat heuristically extracted instructions as review hints only.
    for source, target in dict.fromkeys(instruction_pairs(task)):
        if source == target:
            continue
        matches = [new for old, new in pairs if old == literal(source)]
        if not any(literal(target) == s or (lang == "bilingual" and literal(target) in s.splitlines())
                   for s in matches):
            warn(f"literal_mismatch: check instruction {source!r} -> {target!r}")
            if any(s and len(s) < len(literal(target)) for s in matches):
                warn(f"qualifier_loss: compare with instruction {target!r}")
    return required


def audit(out, case_path, work):
    errors, warnings = [], []
    report = dict(errors=errors, warnings=warnings)

    def document(path):
        try:
            value = read_json(path)
            if not isinstance(value, dict):
                raise ValueError("expected JSON object")
            if not literal(value.get("case_id")):
                errors.append("missing_case_id: " + path.name)
            return value
        except (OSError, ValueError) as exc:
            code = "invalid_labels" if path.name == "labels_check.json" else "invalid_json"
            errors.append(f"{code}: {path.name} {exc}")
            return {}

    case = document(case_path)
    result = document(out / "result.json")
    ledger = document(out / "labels_check.json")
    report["case_id"] = case.get("case_id")
    for filename, doc in (("result.json", result), ("labels_check.json", ledger)):
        if doc.get("case_id") and doc["case_id"] != case.get("case_id"):
            warnings.append("case_id_mismatch: " + filename)
    contract = case.get("output_contract") or {}
    for key, spec in contract.items() if isinstance(contract, dict) else ():
        if not isinstance(spec, dict):
            spec = {}
        if spec.get("required", True) and key not in result:
            errors.append("missing_key: " + key)
        elif key in result and "value" in spec and result[key] != spec["value"]:
            warnings.append(f"contract_value: {key} expected {spec['value']!r}")
    rows = next((ledger[k] for k in ("labels", "changes", "label_changes", "items", "checks",
                                     "edits", "label_checks", "entries") if k in ledger), None)
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) and row for row in rows):
        errors.append("invalid_labels: expected a nonempty list of label records")
        rows = []
    try:
        report["target_language"] = audit_text(rows, ledger, case, case_path.parent, warnings.append)
    except Exception as exc:
        warnings.append("text_audit_unavailable: " + str(exc))
    figure = out / "figure.png"
    try:
        with Image.open(figure) as image:
            if image.format != "PNG":
                raise ValueError("not PNG")
            image.verify()
        with Image.open(figure) as image:
            image.load()
    except Exception as exc:
        errors.append("invalid_figure: " + str(exc))
    else:
        try:
            report["non_target_fidelity"] = compare(case_path.parent / "original.png",
                                                     figure, rows, work, warnings.append)
        except Exception as exc:
            warnings.append("comparison_unavailable: " + str(exc))
    report["ok"] = not errors
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--out", "--case", "--work"):
        parser.add_argument(arg, type=Path, required=True)
    args = parser.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    if work == out or out in work.parents:
        parser.error("--work must be outside --out")
    report = audit(out, args.case, work)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    work.mkdir(parents=True, exist_ok=True)
    # Replace only our own diagnostic, even if an older one was linked to a deliverable.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=work, delete=False) as f:
        f.write(text + "\n")
    Path(f.name).replace(work / "delivery_check.json")
    print(json.dumps(report))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
