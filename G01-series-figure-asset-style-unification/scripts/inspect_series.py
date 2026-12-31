"""Read-only inventory of a figure series. Importable measurements for delivery checks."""

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import re
import shutil
import struct
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def orientation(w, h):
    if not w or not h:
        return 'unknown'
    return 'landscape' if w > h else 'portrait' if w < h else 'square'


def length(raw, base=None):
    units = {'': 1, 'px': 1, 'pt': 96/72, 'in': 96, 'pc': 16, 'mm': 96/25.4, 'cm': 96/2.54}
    if base is not None:
        units['%'] = base / 100
    m = re.fullmatch(r'([+-]?[.\d]+(?:e[+-]?\d+)?)\s*([a-z%]*)', raw.strip().lower())
    if m and m[2] in units:
        try:
            n = float(m[1]) * units[m[2]]
            if math.isfinite(n):
                return n
        except ValueError:
            pass


def tag(el):
    return el.tag.rsplit('}', 1)[-1]


def declarations(raw):
    items = {}
    for part in raw.split(';'):
        key, _, val = part.partition(':')
        if val.strip():
            key = key.strip()
            items[key] = re.sub(r'\s*!important\s*$', '', val.strip())
            if key == 'font':
                match = re.search(r'([\d.]+(?:px|pt|em|%|rem))(?:/\S+)?\s+(.+)', items[key])
                if match:
                    items['font-size'], items['font-family'] = match.groups()
    return items


def rules(root):
    """Common SVG tag, class and ID rules. Complex CSS still needs visual inspection."""
    result = []
    for el in root.iter():
        if tag(el) == 'style':
            css = re.sub(r'/\*.*?\*/', '', el.text or '', flags=re.S)
            for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', css):
                for selector in selectors.split(','):
                    sel = selector.strip()
                    if re.fullmatch(r'(?:\*|[\w-]+)?(?:[.#][\w-]+)*', sel):
                        score = (sel.count('#'), sel.count('.'), int(sel[:1].isalpha()))
                        result.append((score, re.findall(r'[.#]?[\w-]+', sel), declarations(body)))
    return sorted(result, key=lambda r: r[0])


def svg_info(path):
    root = ET.parse(path).getroot()
    if tag(root) != 'svg':
        raise ValueError('SVG root expected')
    box = root.get('viewBox', '')
    dims = [length(v) for v in re.split(r'[,\s]+', box.strip())]
    if len(dims) != 4 or None in dims:
        dims = [0, 0, None, None]
    x, y, vw, vh = dims
    style = declarations(root.get('style', ''))
    w = length(style.get('width', root.get('width', '')), vw) or vw
    h = length(style.get('height', root.get('height', '')), vh) or vh
    css = rules(root)
    texts, nodes, shapes = [], [], []
    colors, fonts, sizes, strokes = set(), set(), set(), set()
    keys = ('fill', 'stroke', 'stroke-width', 'color', 'font-family', 'font-size', 'visibility')

    def background(el, name):
        if 'data-g01-background' in el.attrib or re.search(r'\b(bg|background|canvas)\b', name):
            return True
        if tag(el) == 'rect' and (vw or w) and (vh or h):
            for k, base, expected in (('x', vw or w, x), ('y', vh or h, y),
                                      ('width', vw or w, vw or w), ('height', vh or h, vh or h)):
                actual = length(el.get(k, '0'), base)
                if actual is None or not math.isclose(actual, expected):
                    return False
            return True
        return False

    def walk(el, parent, grouped=False, asset=False):
        kind = tag(el)
        if kind in ('defs', 'marker', 'symbol', 'metadata', 'mask', 'clipPath', 'pattern', 'style'):
            return
        ident = el.get('id', '')
        classes = el.get('class', '').split()
        selectors = {kind, '#' + ident, *('.' + key for key in classes)}
        local = {k: el.get(k) for k in keys + ('display', 'opacity') if k in el.attrib}
        for _, tests, props in css:
            if all(key in selectors for key in tests):
                local.update(props)
        local.update(declarations(el.get('style', '')))
        computed = {k: parent.get(k, '') if local.get(k, 'inherit') == 'inherit' else local[k] for k in keys}
        if local.get('display') == 'none' or computed['visibility'] in ('hidden', 'collapse') or local.get('opacity') == '0':
            return
        name = ' '.join([ident, el.get('data-role', ''), *classes]).lower()
        icon = 'data-g01-asset' in el.attrib
        asset = asset or el.get('data-g01-decoration') == 'true' or (kind == 'g' and background(el, name))
        if kind in ('text', 'tspan', 'textPath'):
            if kind == 'text' and not asset:
                texts.append(''.join(el.itertext()).strip())
            if computed['font-family']:
                fonts.add(computed['font-family'].replace('"', '').replace("'", ''))
            if computed['font-size']:
                sizes.add(computed['font-size'])
        if kind in ('text', 'tspan', 'textPath', 'circle', 'ellipse', 'rect', 'line',
                    'path', 'polygon', 'polyline', 'use'):
            if computed['stroke'].lower() not in ('', 'none', 'transparent'):
                strokes.add(computed['stroke-width'] or '1')
            for k in (('stroke',) if kind == 'line' else ('fill', 'stroke')):
                value = computed[k].lower()
                if value == 'currentcolor':
                    value = computed['color'].lower()
                if value and value not in ('none', 'transparent') and not value.startswith('url('):
                    colors.add(value)
        if not asset and not background(el, name):
            marked = any(k in el.attrib for k in ('data-node', 'data-node-id', 'data-stage',
                                                  'data-stage-id', 'data-object', 'data-object-id'))
            named = re.search(r'(?:^|\s)(?:node|stage|object)(?:$|\s|[-_0-9])', name)
            if not grouped and (marked or (named and kind not in ('text', 'tspan', 'textPath'))):
                nodes.append(ident or el.get('data-stage') or el.get('data-node') or kind)
                grouped = True
            geometry = kind in ('rect', 'ellipse', 'circle', 'polygon', 'path', 'use', 'image')
            edge = 'marker-end' in el.attrib or re.search(r'\b(arrow|edge|connector)\b', name)
            if icon or (geometry and not edge):
                shapes.append(kind)
        for child in el:
            walk(child, computed, grouped, asset or icon)

    walk(root, {})
    return dict(viewBox=box, width=w, height=h, orientation=orientation(w, h),
                colors=sorted(colors), fonts=sorted(fonts), font_sizes=sorted(sizes), texts=texts,
                node_count=len(nodes or shapes), node_basis='explicit' if nodes else 'geometry estimate',
                nodes=nodes, shape_count=len(shapes), stroke_widths=sorted(strokes), sha256=sha256(path))


def raster_header(path):
    """PNG and JPEG dimensions and pixel modes even without an image library."""
    with path.open('rb') as f:
        b = f.read(32)
        if b.startswith(b'\x89PNG\r\n\x1a\n') and b[12:16] == b'IHDR':
            w, h, depth, color = struct.unpack('>IIBB', b[16:26])
            modes = {0: {1: '1', 16: 'I;16'}.get(depth, 'L'), 2: 'RGB', 3: 'P', 4: 'LA', 6: 'RGBA'}
            return w, h, modes[color]
        if b.startswith(b'\xff\xd8'):
            f.seek(2)
            while f.read(1) == b'\xff':
                marker = f.read(1)
                while marker == b'\xff':
                    marker = f.read(1)
                if not marker or marker[0] in (0xda, 0xd9):
                    break
                if marker[0] == 1 or 0xd0 <= marker[0] <= 0xd8:
                    continue
                n = int.from_bytes(f.read(2), 'big')
                if n < 2:
                    break
                if 0xc0 <= marker[0] <= 0xcf and marker[0] not in (0xc4, 0xc8, 0xcc):
                    h, w, channels = struct.unpack('>xHHB', f.read(6))
                    return w, h, {1: 'L', 3: 'RGB', 4: 'CMYK'}.get(channels, 'unknown')
                f.seek(n - 2, 1)
        if b.startswith((b'GIF87a', b'GIF89a')):
            return (*struct.unpack('<HH', b[6:10]), 'P')
        if b.startswith(b'BM'):
            w, h, depth = struct.unpack('<ii2xH', b[18:28])
            return w, abs(h), {8: 'P', 24: 'RGB', 32: 'RGBA'}.get(depth, 'unknown')
    raise ValueError('Unknown image header')


def raster_info(path):
    path = Path(path)
    try:
        from PIL import Image
        with Image.open(path) as im:
            w, h, mode = im.width, im.height, im.mode
    except (ImportError, OSError, ValueError):
        w, h, mode = raster_header(path)
    return dict(width=w, height=h, mode=mode, orientation=orientation(w, h), sha256=sha256(path))


def tools():
    def packages(names):
        return {name: importlib.util.find_spec(name) is not None for name in names}

    def commands(names):
        return {name: bool(shutil.which(name)) for name in names}

    renderers = packages(['cairosvg', 'resvg_py', 'matplotlib', 'PIL', 'fontTools', 'pymupdf', 'fitz'])
    renderers.update(commands(['rsvg-convert', 'inkscape', 'resvg']))
    generators = {'cli': commands(['imagegen', 'image_gen', 'image-gen', 'image-edit',
                                   'generate-image', 'generate_image', 'edit-image', 'edit_image', 'comfy']),
                  'modules': packages(['diffusers', 'comfy', 'openai', 'image_gen']),
                  'scope_note': 'Discovery only. Verify permission and actual tools in the runtime.'}
    return renderers, generators


PRIVATE = re.compile(r'api[-_ ]?key|access[-_ ]?key|secret|password|passwd|token|authorization|'
                     r'credential|private[-_ ]?key|密钥|密码|令牌', re.I)


def redact(value):
    if isinstance(value, dict):
        return {k: '[redacted]' if PRIVATE.search(k) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return '\n'.join('[redacted]' if re.search(
            rf'(?i)(?:{PRIVATE.pattern})["\s]*[:=]|\bbearer\s+\S+|://[^/\s]+:[^/\s]+@', line)
            else line for line in value.split('\n'))
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def inventory(source):
    renderers, generators = tools()
    report = dict(svg=[], raster=[], files=[], warnings=[], renderers=renderers,
                  generation_tools=generators)
    names = {'case.json', 'style.json', 'style_config.json', 'assets_map.json', 'capability_scope.json',
             'terms.csv', 'task.md'}
    for path in sorted(source.rglob('*'), key=lambda p: (len(p.parts), p.as_posix())):
        if path.is_symlink() or not path.is_file() or source not in path.resolve().parents:
            continue
        rel = path.relative_to(source).as_posix()
        suffix, name = path.suffix.lower(), path.name.lower()
        report['files'].append(rel)
        group = 'svg' if suffix == '.svg' else 'raster' if suffix in (
            '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff', '.avif') else None
        try:
            if group:
                info = (svg_info if group == 'svg' else raster_info)(path)
                report[group].append(dict(path=rel, **info))
            elif name in names:
                with path.open(encoding='utf-8-sig', newline='') as f:
                    if suffix == '.json':
                        data = json.load(f)
                    elif suffix == '.csv':
                        data = list(csv.reader(f))
                    else:
                        data = f.read()
                key = path.stem.lower()
                if key in report:
                    report.setdefault('additional', {})[rel] = data
                else:
                    report[key] = data
        except Exception as exc:
            error = type(exc).__name__
            report['warnings'].append(f'{rel} ({error})')
            if group:
                entry = dict(path=rel, error=error)
                try:
                    entry['sha256'] = sha256(path)
                except OSError:
                    pass
                report[group].append(entry)
    return redact(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    source, work = args.input.resolve(), args.out.resolve()
    target = work / 'series_inventory.json'
    if not source.is_dir() or work == source or source in work.parents or target.is_symlink():
        parser.error('Use an existing input and a separate work directory')
    report = inventory(source)
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=work, delete=False) as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write('\n')
    Path(f.name).replace(target)
    print('SVG:', len(report['svg']), 'raster:', len(report['raster']), 'warnings:', len(report['warnings']))


if __name__ == '__main__':
    main()
