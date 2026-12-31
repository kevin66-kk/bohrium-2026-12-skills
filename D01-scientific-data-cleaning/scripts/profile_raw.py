"""Read-only CSV diagnostics. A candidate is never a cleaning decision."""

import argparse
import codecs
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, DecimalException, localcontext
from itertools import islice
from pathlib import Path
from statistics import median, quantiles


_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
)
_SEPS = ",\t;|，；｜、^\x1f"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_WIDTH = re.compile(r"[\u3000\uff01-\uff5e]")
_SMART = re.compile(r"[‘’“”„‟]")
_HYPHEN = re.compile(r"[\s\-‐‑‒–—−﹣]+")
_MINUS = str.maketrans("−﹣－", "---")
_GROUPED = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?(?:[eE][+-]?\d+)?")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_LOD = re.compile(r"(?:<|≤)\s*(?:lo[qd]|dl|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)", re.I)
_UNITS = re.compile(
    r"(?:%|‰|ppm|ppb|fraction|°[CF]|K|[kcmμun]?(?:g|m|mol|L|l|A|V|J|W|Pa|Hz|Wh)"
    r"|h|min|s|(?:[a-zA-ZμΩ°]{1,8})(?:\s*/\s*|\s*[·. ]\s*)[a-zA-Zμ]{1,5}[-\d]*)")
_UNIT_HEADER = re.compile(r"(?:^|[ _\-])units?(?:$|[ _\-])|单位", re.I)
_MARKERS = {
    "MISSING_ENTRY": {"", "na", "n/a", "n.a.", "null", "nan", "none", "-", "—", "–", "缺失"},
    "UNMEASURED": {"nd", "n.d.", "not detected", "not measured", "未检测", "未测"},
    "BELOW_LOD": {"bld", "below lod", "bdl", "低于检出限"},
    "INVALID_SOURCE": {"-999", "-9999", "#n/a", "#value!", "#div/0!", "inf", "-inf", "+inf", "infinity"},
}
_SAMPLE = 10


# Each fragment must map exactly back to its original byte sequence.
_BYTE_MAP = {chr(n): n for n in range(128, 256)}
for n in range(128, 160):
    try:
        _BYTE_MAP[bytes([n]).decode("cp1252")] = n
    except UnicodeError:
        pass
_TAIL = "[" + re.escape("".join(c for c, n in _BYTE_MAP.items() if n < 192)) + "]"
_MOJI = re.compile(r"[\xc2-\xdf]" + _TAIL + r"|[\xe0-\xef]" + _TAIL
                    + r"{2}|[\xf0-\xf4]" + _TAIL + r"{3}")


def repair_mojibake(text):
    """Reverse up to two UTF-8-as-Latin-1/Windows-1252 passes, even inside mixed text."""
    def decode_piece(match):
        raw = match.group()
        try:
            fixed = bytes(_BYTE_MAP[c] for c in raw).decode("utf-8")
        except UnicodeDecodeError:
            return raw
        return raw if _CONTROL.search(fixed) or "\ufffd" in fixed else fixed

    for _ in range(2):
        revised = _MOJI.sub(decode_piece, text)
        if revised == text:
            break
        text = revised
    return text


def normalize_key(text):
    """For review groups only. Case folding alone can conflate distinct SI units."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(_MINUS).strip()
    text = re.sub(r"(?<!\w)u(?=mol\b|[gml]\b)", "μ", text)
    text = re.sub(r"(?<=\w)\s*[·. ]\s*(m?l|kg|g|s|m)\s*\^?[-‐‑‒–—]1\b", r"/\1", text)
    return _HYPHEN.sub("", text)


def _decode(data, encoding, warnings):
    bom = next((name for prefix, name in _BOMS if data.startswith(prefix)), None)
    candidates = []
    if encoding and encoding.lower() != "auto":
        if encoding.lower().replace("_", "-") in ("utf8-bom", "utf-8-bom"):
            encoding = "utf-8-sig"
        codec = codecs.lookup(encoding).name
        if codec == "iso8859-1":
            codec = "latin-1"
        if codec == "utf-8" and bom == "utf-8-sig":
            codec = bom
        if bom and bom != codec:
            raise ValueError(f"BOM {bom} conflicts with requested {codec}")
        decoded = data.decode(codec, "strict")
        candidates.append(codec)
    elif bom:
        codec = bom
        decoded = data.decode(codec, "strict")
        candidates.append(codec)
    else:
        for codec in ("utf-8", "gb18030", "latin-1"):
            try:
                decoded = data.decode(codec, "strict")
                candidates.append(codec)
                break
            except UnicodeDecodeError:
                continue
        if codec != "utf-8":
            if codec == "gb18030":
                try:
                    if decoded == data.decode("gbk", "strict"):
                        candidates.append("gbk")
                except UnicodeDecodeError:
                    pass
                candidates.append("latin-1")
            warnings.append("Non-UTF-8 guess. Check source encoding and byte damage before cleaning.")
    return decoded, codec, bom, candidates


def _pick_delimiter(text, supplied, warnings):
    if supplied and supplied != "auto":
        sep = "\t" if supplied in (r"\t", "tab") else supplied
        if len(sep) != 1 or sep in '\r\n"\x00':
            raise ValueError("delimiter must be one non-quote character or tab")
        return sep
    first = next(io.StringIO(text, newline=""), "")
    choices = {}
    for sep in _SEPS:
        if sep not in first:
            continue
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
        width = len(next(reader, []))
        if width > 1:
            widths = [len(row) for row in islice(reader, 100) if row]
            choices[sep] = (widths.count(width) / max(len(widths), 1), width)
    if len(choices) > 1:
        warnings.append("Ambiguous delimiters in header. Check header and row widths.")
    if not choices:
        warnings.append("No delimiter found in header. Verify single-column schema.")
        return ","
    return max(choices, key=choices.get)


def _check_quotes(text, sep):
    """csv.reader(strict=True) still accepts bare quotes in an unquoted field."""
    inside = False
    for match in re.finditer('"', text):
        pos = match.start()
        if not inside and pos and text[pos - 1] not in (sep, "\n", "\r", '"'):
            line = len(text[:pos].splitlines())
            raise ValueError(f"CSV structure error near physical line {line}: quote in unquoted field")
        # An escaped quote toggles twice. The strict reader validates closing quotes.
        inside = not inside


def read_table(path, encoding="auto", delimiter="auto"):
    """Return (header, data rows, metadata). Preserve blank, short and long records."""
    data = Path(path).read_bytes()
    warnings = []
    text, codec, bom, candidates = _decode(data, encoding, warnings)
    # Older csv readers reject NUL. A temporary unique character keeps the evidence intact.
    sentinel = None
    if "\x00" in text:
        sentinel = next(chr(n) for n in range(0xe000, 0xf900)
                        if chr(n) not in text and chr(n) != delimiter)
        transported = text.replace("\x00", sentinel)
    else:
        transported = text
    csv.field_size_limit(max(csv.field_size_limit(), len(text)))
    sep = _pick_delimiter(transported, delimiter, warnings)
    _check_quotes(transported, sep)
    reader = csv.reader(io.StringIO(transported, newline=""), delimiter=sep, strict=True)
    rows = []
    try:
        for row in reader:
            if sentinel:
                row = [cell.replace(sentinel, "\x00") for cell in row]
            rows.append(row)
    except csv.Error as exc:
        raise ValueError(f"CSV structure error near physical line {reader.line_num}: {exc}") from exc
    header = rows.pop(0) if rows else []
    bad_width = sum(len(row) != len(header) for row in rows)
    meta = {
        "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
        "encoding": codec, "bom": bom, "encoding_candidates": candidates, "delimiter": sep,
        "nul_count": text.count("\x00"), "control_count": len(_CONTROL.findall(text)),
        "invisible_count": len(_INVISIBLE.findall(text)), "fullwidth_count": len(_WIDTH.findall(text)),
        "smart_quote_count": len(_SMART.findall(text)), "replacement_count": text.count("\ufffd"),
        "mojibake_count": sum(1 for m in _MOJI.finditer(text) if repair_mojibake(m[0]) != m[0]),
        "malformed_count": bad_width, "warnings": warnings,
    }
    if not header or any(not field.strip() for field in header) or len(set(header)) != len(header):
        warnings.append("Empty or duplicate header. Resolve names before mapping fields.")
    if not rows:
        warnings.append("No data records.")
    if sep not in ",\t;|":
        warnings.append("Nonstandard delimiter. Confirm against work order.")
    if bad_width:
        warnings.append(f"{bad_width} record(s) have the wrong field count. Do not pad or truncate.")
    for key in ("control_count", "invisible_count", "replacement_count", "mojibake_count"):
        if meta[key]:
            warnings.append(f"{key}={meta[key]}. Inspect source before repair.")
    return header, rows, meta


def _classify(text):
    for category, marks in _MARKERS.items():
        if text.casefold() in marks:
            return category
    if _LOD.fullmatch(text):
        return "BELOW_LOD"
    if _NUMBER.fullmatch(text) and set(re.split("[eE]", text)[0]) <= set("+-.0"):
        return "TRUE_ZERO"
    return None


def _date_format(text):
    if not re.match(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", text):
        return None
    if len(text) > 10:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return "ISO8601_offset" if dt.tzinfo else "ISO8601_naive"
        except ValueError:
            return "unresolved_datetime"
    formats = []
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y"):
        try:
            datetime.strptime(text, fmt)
            formats.append(fmt)
        except ValueError:
            continue
    return " or ".join(formats) or "invalid_or_unrecognized_date"


def _distribution(pairs):
    """Optional exploratory flags only for user-confirmed homogeneous numeric columns."""
    values = []
    for record, raw in pairs:
        text = unicodedata.normalize("NFKC", raw).strip().translate(_MINUS)
        if _classify(text) not in (None, "TRUE_ZERO"):
            continue
        if not _NUMBER.fullmatch(text):
            return {"skipped": "Mixed or locale-dependent values. Apply field rules first."}
        try:
            x = Decimal(text)
            if abs(x.adjusted()) > 1000 or len(text) > 1000:
                raise ValueError
        except (DecimalException, ValueError):
            return {"skipped": "Extreme exponent or precision. Inspect source."}
        values.append((record, x))
    result = {"eligible": len(values)}
    if len(values) < 5:
        result["skipped"] = "Fewer than five eligible values."
        return result
    with localcontext() as ctx:
        ctx.prec = 3050
        nums = [x for _, x in values]
        q1, mid, q3 = quantiles(nums, n=4, method="inclusive")
        iqr = q3 - q1
        mad = median(abs(x - mid) for x in nums)
        for label, spread, condition in (
            ("IQR", iqr, lambda x: x < q1 - Decimal("1.5") * iqr or x > q3 + Decimal("1.5") * iqr),
            ("MAD", mad, lambda x: Decimal("0.6745") * abs(x - mid) > Decimal("3.5") * mad),
        ):
            if label == "IQR" or spread:
                ids = [i for i, x in values if condition(x)]
                result[label] = {"count": len(ids), "examples": ids[:_SAMPLE]}
            else:
                result[label] = {"skipped": "zero spread"}
    return result


def _profile_column(name, pairs):
    categories, kinds, dates, units, markers = (Counter() for _ in range(5))
    examples = defaultdict(list)

    def sample(kind, record, raw):
        if len(examples[kind]) < _SAMPLE:
            examples[kind].append([record, raw[:120]])

    for record, raw in pairs:
        repaired = repair_mojibake(raw)
        if repaired != raw:
            sample("mojibake", record, raw)
        for label, pattern in (("control", _CONTROL), ("invisible", _INVISIBLE),
                               ("fullwidth", _WIDTH), ("smart_quote", _SMART)):
            if pattern.search(raw):
                sample(label, record, raw)
        if "\ufffd" in raw:
            sample("replacement_character", record, raw)
        text = unicodedata.normalize("NFKC", repaired).strip().translate(_MINUS)
        category = _classify(text)
        if category:
            categories[category] += 1
            markers[raw[:120]] += 1
            sample(category, record, raw)
            if category != "TRUE_ZERO":
                continue
        number = _NUMBER.fullmatch(text)
        if number or _GROUPED.fullmatch(text):
            kinds["numeric"] += 1
            if not number:
                sample("thousands_separator", record, raw)
                kinds["thousands_separator"] += 1
            if "e" in text.lower():
                sample("scientific_notation", record, raw)
                kinds["scientific_notation"] += 1
            continue
        date = _date_format(text)
        if date:
            kinds["date_like"] += 1
            dates[date] += 1
            if " or " in date or date.startswith(("invalid", "unresolved")):
                sample("check_date", record, raw)
            continue
        leading = _NUMBER.match(text)
        suffix = text[leading.end():].strip() if leading else text
        if _UNIT_HEADER.search(name) or _UNITS.fullmatch(suffix):
            units[raw[:120] if not leading else suffix[:120]] += 1
        if leading:
            kinds["mixed_numeric_text"] += 1
            sample("mixed_numeric_text", record, raw)
        else:
            kinds["text"] += 1
            sample("text", record, raw)
    missing = sum(categories.values()) - categories["TRUE_ZERO"]
    return {
        "n": len(pairs), "missing_candidates": dict(categories), "missing_count": missing,
        "all_missing_candidate": bool(pairs) and missing == len(pairs),
        "sentinel_examples": dict(markers.most_common(20)), "formats": dict(kinds),
        "date_formats": dict(dates), "unit_variants": dict(units.most_common(30)),
        "distinct_unit_variants": len(units), "mixed_units_candidate": len(units) > 1,
        "mixed_types_candidate": bool(kinds["mixed_numeric_text"] or
                                      (kinds["numeric"] and (kinds["text"] or kinds["date_like"]))),
        "examples": dict(examples),
    }


def _duplicate_groups(header, good, key):
    if any(header.count(k) != 1 for k in key) or len(set(key)) != len(key):
        raise ValueError("every --key name must occur exactly once in the header and key")
    indices = [header.index(k) for k in key]
    exact, normalized, repeated = defaultdict(list), defaultdict(list), defaultdict(list)
    empty = []
    for record, row in good:
        repeated[tuple(row)].append(record)
        if not key:
            continue
        plain = tuple(row[i] for i in indices)
        folded = tuple(normalize_key(x) for x in plain)
        if not all(folded):
            empty.append(record)
            continue
        exact[plain].append(record)
        normalized[folded].append(record)

    def summarize(groups):
        records = [v for v in groups.values() if len(v) > 1]
        return {"groups": len(records), "rows": sum(map(len, records)),
                "examples": [ids[:20] for ids in records[:_SAMPLE]]}

    return {"key": key, "blank_keys": len(empty), "blank_examples": empty[:_SAMPLE],
            "whole_row": summarize(repeated), "exact_key": summarize(exact),
            "normalized_key": summarize(normalized)}


def profile(path, encoding="auto", delimiter="auto", key=None, distribution=None):
    header, rows, result = read_table(path, encoding, delimiter)
    if any(header.count(name) != 1 for name in (distribution or [])):
        raise ValueError("unknown or ambiguous --distribution field")
    good, malformed = [], []
    for num, row in enumerate(rows, 1):
        if len(row) == len(header):
            good.append((num, row))
        elif len(malformed) < 30:
            malformed.append({"record": num, "fields": len(row),
                              "other_separators": [c for c in _SEPS if c != result["delimiter"]
                                                   and any(c in cell for cell in row)]})
    columns = {}
    for i, field in enumerate(header):
        name = field if field and header.count(field) == 1 else f"[{i + 1}] {field}"
        while name in columns:
            name += "#"
        pairs = [(num, row[i]) for num, row in good]
        columns[name] = _profile_column(field, pairs)
        if distribution and field in distribution:
            columns[name]["outlier_candidates"] = _distribution(pairs)
    result.update({
        "input": str(path), "raw_rows": len(rows), "header": header, "columns": columns,
        "malformed_rows": malformed, "duplicates": _duplicate_groups(header, good, key or []),
        "scope": "Logical CSV record 1 is first data row. Column diagnostics exclude width errors. "
                 "Bounded examples. ND, censored values, sentinels and units require dictionary review. "
                 "TRUE_ZERO is excluded from missing_count. Use per-metric rules for numeric QC.",
    })
    return result


def _write(path, source, payload):
    """Use a same-directory temporary file. Never replace the source, even via a link."""
    target = path.resolve()
    protected = Path("/input").resolve()
    if (target == protected or protected in target.parents or target == source.resolve()
            or Path("/input").absolute() in path.absolute().parents
            or (target.exists() and target.samefile(source)) or path.is_symlink()):
        raise ValueError("refusing to write to a protected input path")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(payload.encode("utf-8"))
            f.close()
            os.replace(temporary, target)
        finally:
            f.close()
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--encoding", default="auto")
    parser.add_argument("--delimiter", default="auto")
    parser.add_argument("--key", nargs="+", metavar="COLUMN")
    parser.add_argument("--distribution", nargs="+", metavar="COLUMN",
                        help="IQR/MAD flags only if each column is comparable, single-metric and single-unit")
    parser.add_argument("--output", type=Path, help="JSON path, default stdout")
    args = parser.parse_args()
    status = 0
    try:
        report = profile(args.input, args.encoding, args.delimiter, args.key, args.distribution)
    except (OSError, ValueError, LookupError, csv.Error) as exc:
        status = 1
        report = {"status": "error", "input": str(args.input), "error": str(exc)}
        print(json.dumps(report), file=sys.stderr)
        if isinstance(exc, OSError):
            return status
        try:
            data = args.input.read_bytes()
            report.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        except OSError:
            pass
    try:
        payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.output:
            _write(args.output, args.input, payload)
        else:
            sys.stdout.buffer.write(payload.encode("utf-8"))
    except (OSError, ValueError, LookupError, csv.Error) as exc:
        print(json.dumps({"status": "error", "error": str(exc)}), file=sys.stderr)
        return 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
