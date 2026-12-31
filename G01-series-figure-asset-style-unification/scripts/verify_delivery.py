"""Read the delivery without mutating it. Only write diagnostics in the work directory."""

import argparse
import json
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path


FIELD_KEYS = ("required", "required_fields", "required_result_fields", "required_result_keys",
              "required_result_json_fields", "required_result_json_keys", "result_json_required_keys",
              "result_required_fields", "result_json_required_fields", "required_keys",
              "required_output_fields", "result_fields", "result_json_fields", "fields")
SCHEMAS = ("result", "result_json", "result.json", "result_schema", "result_json_schema",
           "schema", "output_schema")
FILES = ("files", "required_files", "output_files", "required_output_files", "required_outputs",
         "required_artifacts", "required_paths", "artifacts", "outputs", "deliverables",
         "filenames", "paths")
SCHEMA_META = ("type", "properties", "description", "title", "additionalProperties",
               "optional", "optional_fields", "examples", "example", "items", "enum",
               "version", "format", "notes", "instructions", "optional_files", "output_dir",
               "result_path", "result_json_path", "result_file", "allowed_formats")


def is_file(value):
    return (isinstance(value, str) and not re.search(r"[\n\r*?{}<>\[\]]|://|%\w", value)
            and not re.match(r"(?i)(?:path to|list of|e\.g\.)\s", value)
            and bool(re.search(r"\.(svg|png|jpe?g|webp|json|ya?ml|md|txt|pdf|csv|tsv|zip|tiff?|eps)$",
                               value, re.I)))


def optional(spec):
    return isinstance(spec, dict) and (spec.get("required") is False or spec.get("optional") is True)


def field_specs(obj):
    """Yield mandatory (field, schema) pairs, including nested result schema wrappers."""
    if isinstance(obj, str):
        if not is_file(obj) and re.fullmatch(r"[\w.\[\]-]+", obj):
            yield obj, {}
    elif isinstance(obj, list):
        for row in obj:
            if isinstance(row, dict) and not optional(row):
                name = row.get("field") or row.get("key") or row.get("name")
                if isinstance(name, str) and not is_file(name):
                    yield name, row
            elif isinstance(row, str):
                yield from field_specs(row)
    elif isinstance(obj, dict):
        wrappers = [k for k in SCHEMAS if isinstance(obj.get(k), (dict, list))]
        for key in wrappers:
            yield from field_specs(obj[key])
        keys = [k for k in FIELD_KEYS if isinstance(obj.get(k), (dict, list, str))]
        props = obj.get("properties") or {}
        # A field table accompanying an explicit required list can include optional fields.
        if "fields" in keys and len(keys) > 1 and isinstance(obj["fields"], dict):
            props = props or obj["fields"]
            keys.remove("fields")
        for key in keys:
            data = obj[key]
            if isinstance(data, dict):
                for name, spec in data.items():
                    if not optional(spec) and spec is not False:
                        yield name, spec
            else:
                for name, spec in field_specs(data):
                    yield name, props.get(name, spec) if isinstance(props, dict) else spec
        if not keys and not wrappers:
            if isinstance(props, dict):
                for name, spec in props.items():
                    if isinstance(spec, dict) and spec.get("required") is True:
                        yield name, spec
            if not props and "type" not in obj and "required" not in obj:
                explicit = any(k in obj for k in FILES) and not {"case_id", "status"}.intersection(obj)
                for name, spec in obj.items():
                    if (name in SCHEMAS + SCHEMA_META or name.startswith("$") or is_file(name)
                            or optional(spec)):
                        continue
                    if isinstance(spec, dict) and spec.get("required") is True:
                        yield name, spec
                    elif not explicit and (name not in FILES or name in ("outputs", "artifacts", "files")):
                        yield name, spec


def required_fields(contract):
    return list(dict.fromkeys(re.split(r"[.\[]", name)[0] for name, _ in field_specs(contract)))


def required_files(contract):
    """Keep literal output names. Never turn example paths or patterns into obligations."""
    def paths(value, explicit=False):
        if isinstance(value, list):
            for row in value:
                yield from paths(row, explicit)
        elif isinstance(value, dict) and not optional(value):
            for key, row in value.items():
                if key in SCHEMA_META and key not in ("properties", "result_path", "result_json_path", "result_file"):
                    continue
                if key in ("optional_files", "input", "source", "inputs", "reference", "default"):
                    continue
                if is_file(key) and key not in SCHEMAS and not optional(row):
                    yield key
                if key == "properties" or (key == "fields" and isinstance(row, dict)):
                    for name in required_fields(value):
                        if isinstance(row, dict) and name in row:
                            yield from paths(row[name])
                elif (explicit or key in FILES + FIELD_KEYS + SCHEMAS
                      or key in ("path", "filename", "file", "const", "output_path", "result_path")
                      or is_file(row)):
                    yield from paths(row, True)
        elif is_file(value):
            yield value

    return list(dict.fromkeys(paths(contract)))


def missing_fields(data, schema, prefix=""):
    if isinstance(data, list):
        if isinstance(schema, dict) and "items" in schema:
            for i, row in enumerate(data):
                yield from missing_fields(row, schema["items"], f"{prefix.rstrip('.')}[{i}].")
        return
    for key, spec in field_specs(schema):
        name, sep, rest = key.replace("[]", "").partition(".")
        if not isinstance(data, dict) or name not in data:
            yield prefix + name
            continue
        value = data[name]
        if sep:
            spec = {"items": [rest]} if isinstance(value, list) else [rest]
        if isinstance(spec, dict) and any(x in spec for x in ("name", "field", "key")):
            spec = {k: v for k, v in spec.items() if k in FIELD_KEYS + SCHEMAS + ("items", "properties")}
        if isinstance(spec, (dict, list)) and isinstance(value, (dict, list)):
            yield from missing_fields(value, spec, prefix + name + ".")


def scanlines(width, height, bits, interlaced):
    passes = [(0, 0, 1, 1)] if not interlaced else [
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
    for x, y, dx, dy in passes:
        cols = len(range(x, width, dx))
        if cols:
            for _ in range(y, height, dy):
                yield 1 + (bits * cols + 7) // 8


def png_valid(path):
    """Check chunk order, CRCs, IHDR, zlib stream, filters and row sizes without Pillow."""
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    lines = None
    palette = started = ended = False
    offset = 0
    inflater = zlib.decompressobj()
    try:
        with Path(path).open("rb") as stream:
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                return False
            while True:
                size, tag = struct.unpack(">I4s", stream.read(8))
                if size > 0x7FFFFFFF or not tag.isalpha():
                    return False
                crc = zlib.crc32(tag)
                if lines is None and tag != b"IHDR":
                    return False
                if tag == b"IHDR":
                    if size != 13 or lines is not None:
                        return False
                    data = stream.read(13)
                    crc = zlib.crc32(data, crc)
                    w, h, depth, mode, comp, filt, adam = struct.unpack(">IIBBBBB", data)
                    if (not 0 < min(w, h) <= max(w, h) < 2**31 or depth not in depths.get(mode, ())
                            or comp or filt or adam > 1):
                        return False
                    lines = scanlines(w, h, depth * (1, 0, 3, 1, 2, 0, 4)[mode], adam)
                    size = 0
                elif tag == b"PLTE":
                    if palette or started or mode in (0, 4) or not 0 < size <= 768 or size % 3:
                        return False
                    palette = True
                elif tag == b"IDAT":
                    if ended or (mode == 3 and not palette):
                        return False
                    started = True
                elif tag == b"IEND":
                    if size or not inflater.eof or offset or next(lines, None):
                        return False
                elif tag[:1].isupper():
                    return False
                elif started:
                    ended = True
                while size:
                    chunk = stream.read(min(size, 65536))
                    if not chunk:
                        return False
                    size -= len(chunk)
                    crc = zlib.crc32(chunk, crc)
                    while tag == b"IDAT" and chunk:
                        data = inflater.decompress(chunk, 1 << 20)
                        if inflater.unused_data:
                            return False
                        chunk = inflater.unconsumed_tail
                        while offset < len(data):
                            if data[offset] > 4:
                                return False
                            offset += next(lines)
                        offset -= len(data)
                if struct.unpack(">I", stream.read(4))[0] != crc:
                    return False
                if tag == b"IEND":
                    return not stream.read(1)
    except (OSError, ValueError, struct.error, zlib.error, StopIteration):
        return False


def references(value, source=""):
    """Distinguish deliverables from provenance, descriptions and inline asset libraries."""
    if isinstance(value, list):
        for row in value:
            yield from references(row, source)
    elif isinstance(value, dict):
        for key in ("source", "source_path", "input", "input_path", "original", "id"):
            if isinstance(value.get(key), str):
                source = value[key]
                break
        for key, row in value.items():
            field = re.sub(r"[-_]", "", key.lower())
            if field.startswith(("source", "input", "original", "reference")) or field in (
                    "id", "caseid", "name", "description", "title", "change", "changes", "changelog",
                    "note", "notes", "limitation", "limitations", "uncertainties", "warnings", "summary",
                    "provenance", "metadata", "tool", "evidence", "assetfile", "assetfiles", "asset",
                    "icon", "assetsource", "assetsources", "assetusage", "stagetoasset", "stages",
                    "applications", "schema", "terms", "termmap"):
                continue
            if re.fullmatch(r"assets?(map|mapping|config)?|style(config)?", field):
                if isinstance(row, list):
                    continue
                if isinstance(row, dict):
                    row = {k: v for k, v in row.items() if k in ("path", "file", "output_path", "config_path")}
            yield from references(row, source)
    elif is_file(value):
        yield value, source


def parse_json(path, problems):
    def invalid(_):
        raise ValueError("non-finite JSON number")

    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid)
    except (OSError, ValueError, RecursionError):
        problems.append(f"Missing or invalid JSON: {path.name}")
        return {}


def stem(value):
    return re.sub(r"^(unified|styled)_|_(unified|styled|preview)$", "",
                  Path(value.replace("\\", "/")).stem.lower())


def review(out, case_path, work):
    from inspect_series import svg_info, raster_info

    errors, warnings, stats = [], [], {}
    case = parse_json(case_path, errors)
    result = parse_json(out / "result.json", errors)
    if not isinstance(case, dict):
        case = {}
    if not isinstance(result, dict):
        result = {}
    if result.get("case_id") is None or not str(result["case_id"]).strip():
        errors.append("Missing case_id")
    elif case.get("case_id") and result["case_id"] != case["case_id"]:
        warnings.append("case_id differs from case.json")
    contract = case.get("output_contract", {})
    errors.extend(f"Missing required field: {name}" for name in missing_fields(result, contract)
                  if name != "case_id")

    refs = {}
    for raw, source in [(s, "") for s in required_files(contract)] + list(references(result)):
        try:
            path = (out / re.sub("^/app/output/", "", raw.replace("\\", "/"))).resolve()
            path.relative_to(out)
        except (ValueError, RuntimeError, OSError):
            warnings.append(f"Reference outside output directory skipped: {raw}")
            continue
        if not refs.get(path):
            refs[path] = source

    valid = []
    for path in refs:
        label = path.relative_to(out).as_posix()
        kind = path.suffix.lower()
        try:
            if not path.is_file() or not path.stat().st_size:
                errors.append(f"Missing or empty output: {label}")
            elif kind == ".png" and not png_valid(path):
                errors.append(f"Invalid PNG: {label}")
            elif kind == ".svg" and ET.parse(path).getroot().tag not in (
                    "svg", "{http://www.w3.org/2000/svg}svg"):
                errors.append(f"Invalid SVG: {label}")
            else:
                if kind == ".json" and path != out / "result.json":
                    parse_json(path, errors)
                valid.append(path)
        except (ET.ParseError, LookupError, ValueError, OSError, OverflowError):
            errors.append(f"Invalid {kind.lstrip('.').upper()}: {label}")

    delivered = [p for p in out.rglob("*") if p.is_file() and out in p.resolve().parents]
    for name, pattern in (("style_config", "style|theme"), ("assets_map", "asset|mapping|^map$")):
        if not any(p.stat().st_size and p.suffix.lower() in (".json", ".yaml", ".yml", ".csv")
                   and re.search(pattern, p.stem, re.I) for p in delivered):
            warnings.append(f"No reusable {name} file found")
    pictures = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"}
    figures = [p for p in valid if p.suffix.lower() in pictures]
    if not figures:
        figures = [p for p in delivered if p.suffix.lower() in pictures]
        warnings.append("No readable figure referenced in result or contract")

    originals = []
    manifest = work / "series_inventory.json"
    if manifest.is_file():
        inventory = parse_json(manifest, warnings)
        if isinstance(inventory, dict):
            for key in ("svg", "raster"):
                items = inventory.get(key)
                if isinstance(items, list):
                    originals.extend(d for d in items if isinstance(d, dict) and isinstance(d.get("path"), str))

    def original(path):
        src = refs.get(path) or path.name
        exact = [d for d in originals if ("/" + src.replace("\\", "/")).endswith("/" + d["path"])]
        matches = exact or [d for d in originals if stem(src) == stem(d["path"])]
        if len(matches) == 1:
            return matches[0]
        if not originals:
            candidate = (case_path.parent / src).resolve()
            if case_path.parent in candidate.parents and candidate.is_file():
                return (svg_info if candidate.suffix.lower() == ".svg" else raster_info)(candidate)
        return {}

    previews = [p for p in figures if p.suffix.lower() == ".png"]
    for path in figures:
        label = path.relative_to(out).as_posix()
        vector = path.suffix.lower() == ".svg"
        if vector and not any(stem(path.name) == stem(p.name) or
                              (refs.get(path) and refs.get(path) == refs.get(p)) for p in previews):
            warnings.append(f"Missing matching PNG preview: {label}")
        try:
            info = (svg_info if vector else raster_info)(path)
            stats[label] = {k: info[k] for k in ("orientation", "node_count", "fonts", "font_sizes", "colors")
                            if k in info}
            before = original(path)
            for prop in ("orientation", "node_count"):
                if (prop in info and before.get(prop) not in (None, "unknown")
                        and info[prop] != before[prop]):
                    warnings.append(f"{label} {prop}: {before[prop]} -> {info[prop]}")
        except Exception as exc:
            warnings.append(f"Could not compare {label}: {type(exc).__name__}")
    for key, message in (("fonts", "font families"), ("font_sizes", "font sizes"), ("colors", "color palettes")):
        values = {tuple(sorted(str(v).lower() for v in item[key])) for item in stats.values() if key in item}
        if len(values) > 1:
            warnings.append(f"Different {message} across SVG figures. Check role-specific exceptions.")
    return {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings)), "figures": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "case", "work"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    report = review(out, args.case.resolve(), work)
    report["ok"] = not report["errors"]
    if out == work or out in work.parents:
        report["warnings"].append("Skipped diagnostics file because --work overlaps --out")
    else:
        try:
            work.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=work, delete=False) as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
            Path(stream.name).replace(work / "delivery_check.json")
        except OSError:
            report["warnings"].append("Cannot write diagnostics in --work")
    print(json.dumps({k: report[k] for k in ("ok", "errors", "warnings")}))
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
