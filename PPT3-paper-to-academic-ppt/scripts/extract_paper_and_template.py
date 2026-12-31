"""Inventory actual paper pages and Office parts. Never infer slide claims from metadata."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def constraints(case):
    """Read explicit case settings only. Descriptions in the output schema are not inputs."""
    keys = {
        'slide_count': 'slide_count fixed_slide_count required_slide_count target_slide_count exact_slide_count number_of_slides num_slides total_slides slides exact_slides fixed_slides required_slides target_slides 页数 固定页数',
        'min_slides': 'min_slides minimum_slides min_slide_count 最少页数',
        'max_slides': 'max_slides maximum_slides max_slide_count slide_limit slide_cap slide_count_limit 页数上限 最多页数',
        'duration_minutes': 'duration_minutes duration_min time_minutes time_limit_minutes talk_minutes presentation_minutes minutes duration time_limit time 时长 汇报时长',
        'audience': 'audience target_audience intended_audience 受众 听众',
    }
    found = dict.fromkeys(keys)

    def read(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                k = re.sub(r'[- ]', '_', str(key).lower())
                if k in ('output_contract', 'outputs', 'examples'):
                    continue
                if isinstance(value, (dict, list)):
                    if isinstance(value, dict) and k in ('slide_count', 'slides'):
                        read({str(label) + '_slides': v for label, v in value.items()})
                    read(value)
                    continue
                for dest, group in keys.items():
                    if k not in group.split() or found[dest] is not None or not value:
                        continue
                    if dest == 'audience':
                        found[dest] = str(value)
                    elif dest == 'duration_minutes':
                        m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:min(?:ute)?s?|分钟|分)?\s*', str(value), re.I)
                        if m:
                            found[dest] = float(m[1])
                    else:
                        m = re.fullmatch(r'\s*(\d+)\s*(?:slides?|页|张)?\s*', str(value), re.I)
                        if m:
                            found[dest] = int(m[1])
        elif isinstance(obj, list):
            for child in obj:
                read(child)
    read(case)
    return found


# Normalize labels only, preserving digits, supplements, decimals and panel IDs.
ID = r'(?:(?:[A-Z]\.?)?\d+(?:[.-]\d+)*(?:[a-z]|\([a-z]\))?|[IVXLCDM]+)'
REF = re.compile(r'((?<![a-z])(?:fig(?:ure)?|table|tab|eq(?:uation)?)|图|表|公式|式)\.?\s*'
                 r'(?:[（(]\s*)?(' + ID + r')(?![\da-z])(?:\s*[）)])?', re.I)
SECTION = re.compile(
    r'^(?:#{1,6}\s+|(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+[A-Z\u4e00-\u9fff]|'
    r'(?:abstract|background|introduction|related work|(?:materials? and )?methods?|methodology|'
    r'experiments?|results?|discussion|limitations?|conclusions?|references|appendix|supplementary)\b|'
    r'摘要|引言|背景|方法|实验|结果|讨论|局限|结论|参考文献|附录)', re.I)
QUANTITY = re.compile(
    r'(?<![A-Za-z0-9])[+−-]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?'
    r'(?:\s*±\s*\d+(?:\.\d+)?)?(?:[ \u00a0]*(?:%|‰|°[CF]?|℃|倍|秒|分钟|小时|天|'
    r'(?:[fpnuµμmcdkMGT]?(?:s|m|g|h|A|eV|V|W|J|Ω|F|N|Hz|K|Pa|bar|mol|M|L|l|B|bps|Da|Ah)|'
    r'Å|min|days?|hours?|ppm|ppb|rpm|dB|px|fps)(?:[²³]|[·/^-][A-Za-zµμΩÅ0-9−⁻¹²³]+)*)'
    r'(?![A-Za-z]))?')
VERB = re.compile(r'^(?:shows?|presents?|reports?|depicts?|illustrates?|lists?|summarizes?|provides?|'
                  r'displays?|compares?|demonstrates?|gives?|is|are|was|were|will|has|can|and|in|of|from)\b'
                  r'|^(?:所示|显示|展示|给出|中|可见|表明)', re.I)


def canonical_ref(text):
    m = REF.search(str(text))
    if not m:
        return ''
    prefix = m[1][0].lower()
    label = 'Fig.' if prefix in 'f图' else 'Table' if prefix in 't表' else 'Eq.'
    return label + ' ' + m[2]


def hints(label, caption):
    kind, owner = 'unknown', 'unknown'
    if label.startswith('Table'):
        kind = 'table_summary'
    elif label.startswith('Fig.'):
        if re.search(r'schemat|illustration|conceptual diagram|flowchart|workflow|示意|原理图|流程图', caption, re.I):
            kind = 'schematic_diagram'
        elif re.search(r'experimental (?:data|results?|curves?)|measured|measurement|实验数据|实测|实验结果', caption, re.I):
            kind = 'experimental_data'
    prior = re.search(r'(?:adapted|reprinted|reproduced|taken|modified) from|prior work|et al\.|改编自|引自|转载自|他人|前人', caption, re.I)
    own = re.search(r'\bour\b|this (?:work|paper|study)|本文|本研究|我们', caption, re.I)
    if prior and not own:
        owner = 'prior_work'
    elif own and not prior:
        owner = 'this_paper'
    return kind, owner


def inventory(doc, page, blocks, ctx):
    """Keep bare mentions separate from possible caption anchors."""
    loc = dict(source=doc['path'], page=page['page'])
    page['quantities'] = list(dict.fromkeys(QUANTITY.findall(page['text'])))
    for j, (block, bbox) in enumerate(blocks):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            s = line.strip().lstrip('#*| ').strip()
            if not s:
                continue
            if len(s) <= 180 and SECTION.match(line.strip()) and not QUANTITY.fullmatch(s):
                doc['sections'].append(dict(page=page['page'], heading=s))
            for m in REF.finditer(s):
                label = canonical_ref(m[0])
                tail = s[m.end():].strip()
                if m.start() or VERB.match(tail):
                    doc['mentions'].append(dict(page=page['page'], ref=label))
                    continue
                caption = s
                for rest in lines[i + 1:]:
                    if not rest.strip() or REF.match(rest.strip()) or SECTION.match(rest.strip()):
                        break
                    caption += ' ' + rest.strip()
                if not caption[m.end():].strip(' \t.。:：|*') and j+1 < len(blocks):
                    nxt, other = blocks[j+1]
                    close = not bbox or (-4 < other[1]-bbox[3] < 28 and abs(other[0]-bbox[0]) < 120)
                    if close and not (REF.match(nxt.strip()) or SECTION.match(nxt.strip())):
                        caption += ' ' + nxt.strip()
                kind, attr = hints(label, caption)
                ctx['references'].append(dict(**loc, ref=label, caption=caption, bbox=bbox,
                                              figure_kind=kind, attribution=attr))
            eq = re.search(r'[（(](' + ID + r')[）)]\s*$', s)
            if eq and (not eq.start() or re.search(r'[=<>≈≡±∑∫∝]', s[:eq.start()])) and not REF.match(s):
                ctx['references'].append(dict(**loc, ref='Eq. ' + eq[1], caption=s, bbox=bbox,
                                              figure_kind='unknown', attribution='unknown'))


def pdf_pages(path, warnings):
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        result = []
        with fitz.open(str(path)) as pdf:
            if pdf.needs_pass:
                raise PermissionError('encrypted PDF requires authorized readable copy')
            for p in pdf:
                blocks = [(b[4], list(b[:4])) for b in p.get_text('blocks') if b[6] == 0]
                images = []
                try:
                    for im in p.get_image_info(xrefs=True):
                        images.append({k: im[k] for k in ('xref', 'bbox', 'width', 'height')})
                except Exception as exc:
                    warnings.append(f'{path.name} p.{p.number+1}: image index incomplete ({exc})')
                result.append((dict(page=p.number + 1, text=p.get_text(), width=p.cropbox.width,
                                    height=p.cropbox.height, rotation=p.rotation, images=images), blocks))
        return 'pymupdf', result
    except PermissionError:
        raise
    except Exception as exc:
        warnings.append(f'{path.name}: PyMuPDF unavailable/failed ({exc}), pypdf text only, inspect figures manually')
    from pypdf import PdfReader
    pdf = PdfReader(str(path))
    if pdf.is_encrypted and not pdf.decrypt(''):
        raise PermissionError('encrypted PDF requires authorized readable copy')
    return 'pypdf', [text_page(p.extract_text() or '', i, width=float(p.cropbox.width),
                               height=float(p.cropbox.height)) for i, p in enumerate(pdf.pages, 1)]


def text_page(text, i, **extra):
    return dict(page=i, text=text, images=[], **extra), [(s, None) for s in text.splitlines()]


def sheet_pages(path):
    """Each worksheet is one source page. Keep cell addresses, cached values and formulas."""
    with ZipFile(path) as z:
        def root(name):
            return ET.fromstring(z.read(name))

        strings = [''.join(t.text or '' for t in item.iterfind('.//{*}t'))
                   for item in root('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
        rels = {r.get('Id'): r.get('Target') for r in root('xl/_rels/workbook.xml.rels')}
        for i, sheet in enumerate(root('xl/workbook.xml').findall('.//{*}sheet'), 1):
            rel = next(v for k, v in sheet.attrib.items() if k.endswith('}id'))
            target = rels[rel]
            name = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            lines = []
            for row in root(name).iterfind('.//{*}row'):
                cells = []
                for c in row.findall('{*}c'):
                    val = c.findtext('{*}v', '')
                    if c.get('t') == 's':
                        val = strings[int(val)]
                    if c.get('t') == 'inlineStr':
                        val = ''.join(t.text or '' for t in c.iterfind('.//{*}t'))
                    f = c.findtext('{*}f')
                    cells.append(f"{c.get('r')} {val}" + (' =' + f if f else ''))
                lines.append('\t'.join(cells))
            yield text_page('\n'.join(lines), i, sheet=sheet.get('name'))


def read_source(path, ctx, checksum):
    if path.suffix.lower() == '.pdf':
        parser, pages = pdf_pages(path, ctx['warnings'])
    elif path.suffix.lower() == '.xlsx':
        parser, pages = 'xlsx', sheet_pages(path)
        ctx['warnings'].append(f'{path.name}: cached cells only, verify number formats and formulas')
    else:
        raw = path.read_bytes()
        parser = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        try:
            text = raw.decode(parser)
        except UnicodeDecodeError:
            parser, text = 'gb18030', raw.decode('gb18030')
            ctx['warnings'].append(f'{path.name}: inferred encoding {parser}, verify')
        pages = [text_page(s, i) for i, s in enumerate(text.split('\f'), 1)]
    doc = dict(path=str(path), sha256=checksum, parser=parser, pages=[], sections=[], mentions=[])
    ctx['sources'].append(doc)
    for page, blocks in pages:
        doc['pages'].append(page)
        inventory(doc, page, blocks, ctx)
        if not page['text'].strip():
            ctx['warnings'].append(f"{path.name} p.{page['page']}: no searchable text, inspect scan/image")
        elif len(page['text'].strip()) < 80 and any(
                (x1-x0)*(y1-y0) > .6 * page['width'] * page['height']
                for x0, y0, x1, y1 in (im['bbox'] for im in page['images'])):
            ctx['warnings'].append(f"{path.name} p.{page['page']}: possible scan, verify image manually")
    if not any(p['text'].strip() for p in doc['pages']):
        raise ValueError('no searchable text, inspect page images or obtain OCR')


def shape_info(s):
    item = dict(name=s.name, type=str(s.shape_type), left=s.left, top=s.top, width=s.width, height=s.height)
    if s.is_placeholder:
        item.update(idx=s.placeholder_format.idx, type=str(s.placeholder_format.type))
    if s.has_text_frame:
        item['text'] = s.text
    if s.has_table:
        item['table'] = [[c.text for c in row.cells] for row in s.table.rows]
    return item


def layout_info(layout, i):
    placeholders = [shape_info(s) for s in layout.placeholders]
    return dict(index=i, name=layout.name, part=str(layout.part.partname), placeholders=placeholders,
                footers=[p['idx'] for p in placeholders if p['type'].startswith(('FOOTER', 'DATE', 'SLIDE_NUMBER'))],
                fixed_shapes=[shape_info(s) for s in layout.shapes if not s.is_placeholder])


def template_info(path):
    import collections.abc
    from pptx import Presentation
    prs = Presentation(str(path))
    masters = []
    for i, m in enumerate(prs.slide_masters):
        info = layout_info(m, i)
        info['layouts'] = [layout_info(layout, j) for j, layout in enumerate(m.slide_layouts)]
        info['theme_fonts'] = {}
        for item in m.part.rels:
            rel = m.part.rels[item] if isinstance(item, str) else item
            if rel.reltype.endswith('/theme') and not rel.is_external:
                theme = ET.fromstring(rel.target_part.blob)
                for group in ('majorFont', 'minorFont'):
                    info['theme_fonts'][group] = {el.get('script', el.tag.split('}')[-1]): el.get('typeface')
                                                  for el in theme.findall('.//{*}' + group + '/*')
                                                  if el.get('typeface')}
        info['font_sizes_pt'] = {tag: [int(e.get('sz')) / 100 for e in
                                       m._element.xpath('./p:txStyles/p:' + tag + '//a:defRPr[@sz]')]
                                 for tag in ('titleStyle', 'bodyStyle', 'otherStyle')}
        masters.append(info)
    slides = [dict(page=i, layout_part=str(s.slide_layout.part.partname), shapes=[shape_info(sh) for sh in s.shapes],
                   notes=s.notes_slide.notes_text_frame.text if s.has_notes_slide and s.notes_slide.notes_text_frame else '')
              for i, s in enumerate(prs.slides, 1)]
    return dict(path=str(path), width=prs.slide_width, height=prs.slide_height, masters=masters, slides=slides)


def select_deck(case, decks, start):
    pattern = r'start|draft|original|existing|initial|起始|初稿|原稿|待改' if start else r'template|模板|母版'
    def values(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if re.search(pattern, k, re.I):
                    yield str(v)
                if k != 'output_contract':
                    yield from values(v)
        if isinstance(obj, list):
            for v in obj:
                yield from values(v)
    named = '\n'.join(values(case))
    for d in decks:
        if Path(d['path']).name in named:
            return d
    for d in decks:
        if re.search(pattern, Path(d['path']).stem, re.I):
            return d
    return {} if start or not decks else decks[0]


def skeleton(case, ctx):
    template = select_deck(case, ctx['templates'], False)
    start = select_deck(case, ctx['templates'], True)
    limits = ctx['constraints']
    count = limits['slide_count'] or max(limits['min_slides'] or 1, min(limits['max_slides'] or 5, 5))
    board = dict(case_id=case.get('case_id'), template=template.get('path'), starting_deck=start.get('path'),
                 audience=limits['audience'], duration_minutes=limits['duration_minutes'], slide_count=count,
                 changes=[], uncertainties=[], contract_values={}, slides=[])
    layout = int(bool(template and template['masters'] and len(template['masters'][0]['layouts']) > 1))
    for _ in range(count):
        board['slides'].append(dict(master=0, layout=layout, narrative_stage='', slide_claim='', bullets=[],
                                    seconds=0, figure_or_table_ref='', figure_kind='', attribution='', visual=None,
                                    quantities=[], methods=[], speaker_notes=dict(transition='', emphasis='', backup=''),
                                    paper_anchors=[dict(source='', page=None, quote='')]))
    return board


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--init', type=Path, help='Create storyboard only if missing')
    args = ap.parse_args()
    root = args.input.resolve()
    ctx = dict(sources=[], references=[], templates=[], warnings=[], errors=[], files=[])
    try:
        case = json.loads((root / 'case.json').read_text(encoding='utf-8-sig'))
        if not isinstance(case, dict):
            raise ValueError('case must be an object')
    except Exception as exc:
        ctx['errors'].append(f'case.json: {exc}')
        case = {}
    ctx.update(case_id=case.get('case_id'), constraints=constraints(case))
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.name.startswith('~$') or args.out.resolve() in path.parents:
            continue
        try:
            digest = hashlib.sha256()
            with path.open('rb') as f:
                for chunk in iter(lambda: f.read(1 << 20), b''):
                    digest.update(chunk)
            ctx['files'].append(dict(path=str(path), sha256=digest.hexdigest()))
            ext = path.suffix.lower()
            if path.name.lower() in ('case.json', 'task.md'):
                continue
            if ext in ('.pdf', '.txt', '.md', '.markdown', '.csv', '.tsv', '.xlsx', '.tex'):
                read_source(path, ctx, digest.hexdigest())
            elif ext == '.pptx':
                ctx['templates'].append(dict(template_info(path), sha256=digest.hexdigest()))
            else:
                ctx['warnings'].append(f'{path.name}: inspect separately, unsupported format')
        except Exception as exc:
            msg = f'{path.name}: {exc}'
            ctx['errors'].append(msg)
            ctx['warnings'].append(msg)
    if not ctx['sources']:
        ctx['errors'].append('missing readable paper source')
    if not ctx['templates']:
        ctx['errors'].append('missing readable PPTX template')
    write(args.out / 'paper_and_template.json', ctx)
    if args.init and not args.init.exists():
        write(args.init, skeleton(case, ctx))
    print(json.dumps(dict(pages=sum(len(d['pages']) for d in ctx['sources']), references=len(ctx['references']),
                          decks=len(ctx['templates']), constraints=ctx['constraints'],
                          warnings=len(ctx['warnings']), errors=ctx['errors']), ensure_ascii=False))
    return 2 if ctx['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
