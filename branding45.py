"""Local, owner-operated .45branding workflow."""

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from xml.etree import ElementTree

import branding_canvas as canvas
import branding_handoff as handoff
from builder import require_identifier, require_text
from provider import ProviderError, STRING, STRING_LIST, object_schema
from branding_provider import BrandingProvider


TEMPLATE = Path(__file__).with_name('templates') / 'branding-45'
MARK_TYPES = ('icon', 'monogram', 'wordmark', 'combination')
DUBAI = timezone(timedelta(hours=4))
COLOR = re.compile(r'#[a-fA-F0-9]{6}')
SVG_NS = '{http://www.w3.org/2000/svg}'
SVG_ELEMENTS = frozenset((
    'svg', 'title', 'desc', 'g', 'defs', 'path', 'rect', 'circle', 'ellipse', 'line',
    'polyline', 'polygon', 'clipPath', 'linearGradient', 'radialGradient', 'stop',
))
SVG_ATTRIBUTES = frozenset((
    'id', 'version', 'viewBox', 'width', 'height', 'x', 'y', 'x1', 'x2', 'y1', 'y2',
    'cx', 'cy', 'r', 'rx', 'ry', 'fx', 'fy', 'd', 'points', 'transform', 'fill',
    'fill-rule', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-opacity',
    'stroke-linecap', 'stroke-linejoin', 'stroke-miterlimit', 'stroke-dasharray',
    'stroke-dashoffset', 'opacity', 'preserveAspectRatio', 'clip-path', 'clip-rule',
    'clipPathUnits', 'gradientUnits', 'gradientTransform', 'spreadMethod',
    'offset', 'stop-color', 'stop-opacity',
))
SVG_PAINT = re.compile(r'(?:#[a-fA-F0-9]{3,8}|[a-zA-Z]+|url\(#[\w.-]+\))')
PLAN = object_schema({
    **dict.fromkeys((
        'brand_name', 'direction', 'rationale', 'positioning', 'voice', 'type_system',
        'font_source_and_license_to_check', 'logo_use', 'minimum_size', 'clear_space',
        'trend_rationale', 'image_prompt', 'brand_signal', 'inspiration', 'visual_mechanism',
    ), STRING),
    'expected_reading': STRING,
    'subject_index': {'type': 'integer', 'enum': [1, 2, 3]},
    'alternatives': {'type': 'array', 'minItems': 2, 'maxItems': 2,
                     'items': object_schema({'construction': STRING, 'tradeoff': STRING})},
    'palette': {'type': 'array', 'items': object_schema({'role': STRING, 'hex': STRING})},
    'mark_type': {'type': 'string', 'enum': list(MARK_TYPES)},
    'lettering': STRING,
    'text_color': STRING,
    'background_color': STRING,
    'variants': STRING_LIST,
    'applications': STRING_LIST,
    'review_notes': STRING_LIST,
})
REFERENCE_ANALYSIS = object_schema({'observations': STRING, 'transferable_principles': STRING,
                                    'uncertainties': STRING})
DESIGN_INTENT = object_schema({
    'deliverable': STRING, 'purpose': STRING, 'audience': STRING, 'theme': STRING, 'references_used': STRING,
    'assumption': STRING,
    'subjects': {'type': 'array', 'minItems': 3, 'maxItems': 3, 'items': object_schema({
        'subject': STRING, 'relationship': STRING, 'construction': STRING, 'misreading_risk': STRING,
    })},
})
GUIDELINES = object_schema({key: PLAN['properties'][key] for key in (
    'logo_use', 'minimum_size', 'clear_space', 'variants', 'applications', 'font_source_and_license_to_check'
)})
TABLES = """
CREATE TABLE IF NOT EXISTS branding_memory (
    key TEXT PRIMARY KEY, value TEXT NOT NULL, changed TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_research (
    id INTEGER PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_design_intent (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_concepts (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL, svg BLOB NOT NULL, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_approval (
    id INTEGER PRIMARY KEY, concept TEXT NOT NULL, reviewer TEXT NOT NULL,
    reviewed TEXT NOT NULL, FOREIGN KEY(concept) REFERENCES branding_concepts(id)
);
""" + canvas.SKETCH_TABLES


def now():
    return datetime.now(DUBAI).isoformat(timespec='seconds')


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def read_bounded(path, limit):
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f'{path.name} must contain 1 to {limit:,} bytes.')
    return data


def normalize_svg(data):
    svg = data.decode('utf-8')
    if len(data) > 2_000_000 or '<!' in re.sub(r'<!--.*?-->', '', svg, flags=re.S):
        raise ValueError('SVG exceeds the size limit or contains XML declarations such as a DTD.')
    if '<?' in re.sub(r'^\ufeff?<\?xml\s[^?]*\?>', '', svg):
        raise ValueError('SVG processing instructions are unsupported.')
    root = ElementTree.fromstring(svg)
    if root.tag != SVG_NS + 'svg':
        raise ValueError('The vector must have an SVG root.')
    try:
        view_box = [float(value) for value in re.split(r'[\s,]+', root.get('viewBox', '').strip())]
        if len(view_box) != 4 or not all(map(math.isfinite, view_box)) or min(view_box[2:]) <= 0:
            raise ValueError
    except ValueError:
        raise ValueError('Provide a finite SVG viewBox with positive dimensions.') from None
    has_geometry = False
    for count, element in enumerate(root.iter(), 1):
        if (count > 2200 or not element.tag.startswith(SVG_NS) or
                element.tag[len(SVG_NS):] not in SVG_ELEMENTS):
            raise ValueError('SVG contains unsupported content. Use static outlined vector geometry.')
        has_geometry |= element.tag in {SVG_NS + name for name in
                                        ('path', 'rect', 'circle', 'ellipse', 'line', 'polygon', 'polyline')}
        for name, value in element.attrib.items():
            if name not in SVG_ATTRIBUTES:
                raise ValueError(f'Unsupported SVG attribute {name!r}.')
            if name in ('fill', 'stroke', 'stop-color', 'clip-path') and not SVG_PAINT.fullmatch(value):
                raise ValueError('SVG paint must use a simple color or a local fragment reference.')
    if not has_geometry:
        raise ValueError('SVG has no editable geometry.')
    return data


def contrast(foreground, background):
    def luminance(color):
        if not COLOR.fullmatch(color):
            raise ValueError('Palette colors must use six-digit hex values.')
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                  for value in channels]
        return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))
    dark, light = sorted((luminance(foreground), luminance(background)))
    return (light + .05) / (dark + .05)


def construction_key(value):
    return ''.join(c for c in value.casefold() if c.isalnum())


def validate_plan(plan, name):
    if not isinstance(plan, dict) or plan.keys() != PLAN['properties'].keys() or plan['brand_name'] != name:
        raise ValueError('The identity plan omitted required fields or changed the brand name.')
    for key, schema in PLAN['properties'].items():
        if schema == STRING:
            if key == 'lettering':
                continue
            require_text(plan[key], key, 2500)
        elif schema == STRING_LIST:
            if not isinstance(plan[key], list) or not 1 <= len(plan[key]) <= 8:
                raise ValueError(f'{key} must contain one to eight entries.')
            for value in plan[key]:
                require_text(value, key, 500)
    if type(plan['subject_index']) is not int or plan['subject_index'] not in (1, 2, 3):
        raise ValueError('Choose one of the three subjects from the design intent.')
    alternatives = plan['alternatives']
    if not isinstance(alternatives, list) or len(alternatives) != 2:
        raise ValueError('Compare two alternatives with the chosen construction.')
    routes = {construction_key(plan['visual_mechanism'])}
    for route in alternatives:
        if not isinstance(route, dict) or route.keys() != {'construction', 'tradeoff'}:
            raise ValueError('Explain the construction and tradeoff for each alternative.')
        for value in route.values():
            require_text(value, 'Alternative design', 650)
        routes.add(construction_key(route['construction']))
    if len(routes) != 3 or '' in routes:
        raise ValueError('Explore three distinct constructions.')
    mark_type, lettering = plan['mark_type'], plan['lettering']
    if mark_type not in MARK_TYPES or not isinstance(lettering, str):
        raise ValueError('Choose a supported logo type and explicit lettering.')
    if mark_type == 'icon' and lettering:
        raise ValueError('An icon-only plan cannot include lettering. Use a monogram for initials or numerals.')
    if mark_type != 'icon':
        require_text(lettering, 'Mark lettering', 120)
    if mark_type in ('wordmark', 'combination') and lettering != name:
        raise ValueError('Wordmark lettering must match the exact brand name.')
    if not isinstance(plan['palette'], list) or not 2 <= len(plan['palette']) <= 8:
        raise ValueError('Provide two to eight palette colors.')
    for swatch in plan['palette']:
        if (not isinstance(swatch, dict) or swatch.keys() != {'role', 'hex'} or
                not isinstance(swatch['hex'], str)):
            raise ValueError('Each palette entry requires a role and a hex value.')
        require_text(swatch['role'], 'Color role', 100)
        if not COLOR.fullmatch(swatch['hex']):
            raise ValueError('Palette colors must use six-digit hex values.')
    ratio = contrast(plan['text_color'], plan['background_color'])
    if ratio < 4.5:
        raise ValueError(f'The proposed normal-size text pairing only reaches {ratio:.2f}:1. Revise the palette.')
    return round(ratio, 2)


def trusted_url(url):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return (parsed.scheme == 'https' and not parsed.username and not parsed.password
            and bool(parsed.hostname) and not any(ord(c) < 33 or c == '\\' for c in url))


def reference_images(reference):
    return (reference,) if isinstance(reference, str) else reference or ()


def reference_content(reference):
    return [{'type': 'input_image', 'image_url': url, 'detail': 'auto'}
            for url in reference_images(reference)]


def load_reference(path):
    return reference_url(read_bounded(path, 8_000_000))


def reference_url(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        kind = 'png'
    elif data.startswith(b'\xff\xd8\xff'):
        kind = 'jpeg'
    elif data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        kind = 'webp'
    else:
        raise ValueError('Authorized image references must be PNG, JPEG, or WebP.')
    return 'data:image/' + kind + ';base64,' + base64.b64encode(data).decode('ascii')


def concept(db, provider, *, name, brief, feedback='', reference=None, direction_source=None,
            use_canvas=False, seed_sketch=None, on_step=None, format_lock=None, on_stage=None):
    memory = dict(db.execute('SELECT key, value FROM branding_memory'))
    row = db.execute('SELECT payload FROM branding_research ORDER BY id DESC LIMIT 1').fetchone()
    if not row:
        raise ValueError('Run public research first.')
    research = json.loads(row[0])
    if datetime.now(DUBAI) - datetime.fromisoformat(research['retrieved']) > timedelta(days=30):
        raise ValueError('Research is over 30 days old. Refresh it before making the next concept.')
    earlier = []
    for (payload,) in db.execute('SELECT payload FROM branding_concepts ORDER BY rowid DESC LIMIT 12'):
        prior = json.loads(payload)['plan']
        earlier.append({key: prior.get(key, '')[:350] for key in ('direction', 'brand_signal', 'visual_mechanism')})
    if use_canvas:
        for (payload,) in db.execute('SELECT plan FROM branding_sketches GROUP BY plan ORDER BY MAX(rowid) DESC LIMIT 12'):
            prior = json.loads(payload)
            summary = {key: prior.get(key, '')[:350] for key in ('direction', 'brand_signal', 'visual_mechanism')}
            if summary not in earlier:
                earlier.append(summary)
    old_plan = None
    if seed_sketch:
        old_plan = canvas.sketch_plan(db, seed_sketch)
    elif direction_source:
        old_plan = lookup(db, direction_source)[0]['plan']
    client_feedback = feedback
    original_brief = brief
    if format_lock:
        brief = encode({'client_brief': brief, 'required_artwork': format_lock})
    if old_plan:
        feedback = encode({'revise': old_plan, 'requested_change': feedback,
                           'preserve': {key: old_plan.get(key) for key in ('mark_type', 'lettering')}})
    visual_input = {'reference': reference} if use_canvas and reference else {}
    planning_research = research
    intent = None
    if isinstance(provider, BrandingProvider):
        if on_stage:
            on_stage('references')
        analysis = provider.interpret_references(research, reference)
        if on_stage:
            on_stage('ideation')
        inputs = encode({'name': name, 'brief': brief, 'research': research, 'reference_analysis': analysis,
                         'preferences': memory, 'feedback': feedback, 'stage': provider.settings('design_intent'),
                         'skills': provider.skill_receipt()})
        intent_key = sha256(inputs.encode()).hexdigest()
        saved = db.execute('SELECT payload FROM branding_design_intent WHERE id=?', (intent_key,)).fetchone()
        if saved:
            intent = json.loads(saved[0])
        else:
            intent = provider.define_intent(name, brief, analysis, memory, feedback)
        # Keep the brief used by this run visible even if it matches an older cached entry.
        with db:
            db.execute('INSERT OR REPLACE INTO branding_design_intent VALUES (?,?)', (intent_key, encode(intent)))
        planning_research = research | {'reference_analysis': analysis, 'design_intent': intent}
    if on_stage:
        on_stage('direction')
    plan = provider.identity(name, brief, planning_research, memory, earlier, feedback, **visual_input)
    ratio = validate_plan(plan, name)
    if old_plan and any(key in old_plan and plan[key] != old_plan[key] for key in ('mark_type', 'lettering')):
        raise canvas.SketchLimitReached('The revision changed the required format or lettering. Revise the saved sketch.')
    if format_lock and any(plan[key] != value for key, value in format_lock.items()):
        raise canvas.SketchLimitReached('The plan changed the required format or lettering. Try a new direction.')
    if use_canvas and not old_plan and any(
            construction_key(item['visual_mechanism']) == construction_key(plan['visual_mechanism'][:350])
            for item in earlier):
        raise canvas.SketchLimitReached('The plan repeats an earlier construction. Try a new direction.')
    selected = (intent['subjects'][plan['subject_index'] - 1] if intent else None)
    direction_intent = ({key: intent[key] for key in ('purpose', 'theme')} | selected) if selected else None
    sketch_plan = plan | {'design_intent': direction_intent} if direction_intent else plan
    sketch_id, artwork_reference = (canvas.explore(db, provider, sketch_plan, brief, research, reference,
                                                    seed=seed_sketch, feedback=client_feedback, on_step=on_step,
                                                    on_stage=on_stage)
                                    if use_canvas else (None, reference))
    if isinstance(provider, BrandingProvider):
        if on_stage:
            on_stage('guidelines')
        plan = plan | provider.guidelines(plan, brief, artwork_reference if sketch_id else None, research=research)
        validate_plan(plan, name)
    artwork_plan = (plan | {'design_intent': direction_intent}) if direction_intent else plan
    if on_stage:
        on_stage('artwork')
    svg = provider.artwork(artwork_plan, artwork_reference)
    if use_canvas and db.execute('SELECT 1 FROM branding_concepts WHERE svg=?', (svg,)).fetchone():
        raise canvas.SketchLimitReached('Vector conversion repeated earlier artwork. Revise the saved sketch.')
    record = {'plan': plan, 'contrast': ratio, 'research': research, 'preferences': memory,
              'brief_sha256': sha256(original_brief.encode()).hexdigest(), 'text_model': provider.model,
              'image_model': provider.images.artwork_model,
              'revises': direction_source,
              'reference_sha256': sha256((reference if isinstance(reference, str) else
                                          encode(reference_images(reference))).encode()).hexdigest()
              if reference else None}
    if intent:
        record['design_intent'] = intent
    if format_lock:
        record['required_artwork'] = format_lock
    if sketch_id:
        record['sketch_id'] = sketch_id
    if isinstance(provider, BrandingProvider):
        record['skill_package'] = provider.skill_receipt()
        record['model_stages'] = provider.model_receipt(research, use_canvas)
    payload = encode(record)
    revision = sha256(payload.encode() + b'\0' + svg).hexdigest()
    with db:
        db.execute('INSERT OR IGNORE INTO branding_concepts VALUES (?, ?, ?, ?)',
                   (revision, payload, svg, now()))
    return revision


def lookup(db, revision):
    if not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{64}', revision):
        raise ValueError('Provide the full revision hash.')
    row = db.execute('SELECT payload, svg FROM branding_concepts WHERE id = ?', (revision,)).fetchone()
    if row is None:
        raise ValueError('Revision was not found in this project.')
    payload, svg = row
    if sha256(payload.encode() + b'\0' + svg).hexdigest() != revision:
        raise ValueError('The saved concept no longer matches its revision hash.')
    return json.loads(payload), svg


def approve(db, revision, reviewer):
    lookup(db, revision)
    require_text(reviewer, 'Reviewer', 120)
    with db:
        db.execute('INSERT INTO branding_approval(concept, reviewer, reviewed) VALUES (?, ?, ?)',
                   (revision, reviewer, now()))


def guide(record, revision):
    plan = record['plan']
    fields = {
        'Positioning': 'positioning', 'Direction': 'direction', 'Design rationale': 'rationale',
        'Brand signal': 'brand_signal', 'Inspiration': 'inspiration', 'Construction': 'visual_mechanism',
        'Voice': 'voice', 'Typography': 'type_system', 'Font source and license review': 'font_source_and_license_to_check',
        'Logo use': 'logo_use', 'Clear space': 'clear_space', 'Minimum size': 'minimum_size',
        'Trend rationale': 'trend_rationale', 'Variants to produce': 'variants',
        'Applications': 'applications', 'Review notes': 'review_notes',
    }
    sections = ''.join('<section><h2>' + title + '</h2><p>' +
                       escape('\n'.join(plan[key]) if isinstance(plan[key], list) else plan[key]) +
                       '</p></section>' for title, key in fields.items() if key in plan)
    palette = ''.join(f'<li><span style="background:{item["hex"]}"></span>'
                      f'{escape(item["role"])} {item["hex"]}</li>' for item in plan['palette'])
    references = ''.join(f'<li><a href="{escape(url)}">{escape(title)}</a></li>'
                         for url, title in record['research']['sources'].items() if trusted_url(url))
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(plan['brand_name'])} brand guide</title>
<style>
body {{font: 16px/1.55 system-ui,sans-serif;color:#19221f;background:#f5f5ef;max-width:780px;margin:5vh auto;padding:24px}}
h1 {{font: 52px/1.1 Georgia,serif;margin:0 0 16px}} h2 {{font-size:19px}} p {{white-space:pre-line}}
figure {{display:flex;flex-wrap:wrap;gap:12px;margin:0}} figure div {{padding:16px;background:white}}
figure div:nth-child(2) {{background:#262822}} ul {{padding-left:24px}}
li span {{display:inline-block;width:28px;height:18px;margin-right:8px;border:1px solid #999;vertical-align:middle}}
small {{overflow-wrap:anywhere}} section {{break-inside:avoid}} a {{color:#195845}}
@page {{size:A4;margin:15mm}}
@media print {{
 body {{margin:0;padding:0;background:white;font-size:10.5pt;line-height:1.35;print-color-adjust:exact;-webkit-print-color-adjust:exact}}
 h1 {{font-size:32pt;margin-bottom:6pt}} h2 {{font-size:12pt;margin:10pt 0 2pt}} p,ul {{margin:0 0 5pt}}
 figure {{break-inside:avoid;margin:10pt 0}} figure div {{padding:8pt}} h2 {{break-after:avoid}}
}}
</style><body><header><h1>{escape(plan['brand_name'])}</h1><p>Brand guidelines</p></header>
<figure><div style="background:{plan['background_color']}"><img src="logo.svg" width="176" alt="Logo on the specified background"></div>
<div><img src="logo.svg" width="176" alt="Dark-background legibility check"></div>
<div><img src="logo.svg" width="32" alt="Logo at 32 pixels"> <img src="logo.svg" width="16" alt="Logo at 16 pixels"></div></figure>
<h2>Color palette</h2><ul>{palette}</ul>
<p>Normal text contrast {record['contrast']}:1 ({plan['text_color']} on {plan['background_color']})</p>
{sections}<section><h2>Research references</h2><p>Retrieved {escape(record['research']['retrieved'])}</p><ul>{references}</ul>
<small>Revision {revision}</small></section></body></html>'''


def write_bundle(db, revision, destination, *, release=False):
    record, svg = lookup(db, revision)
    if destination.exists():
        raise ValueError('Choose a new output directory.')
    with TemporaryDirectory(dir=destination.parent) as work:
        stage = Path(work) / 'bundle'
        stage.mkdir()
        (stage / 'logo.svg').write_bytes(normalize_svg(svg))
        (stage / 'brand-guide.html').write_text(guide(record, revision), encoding='utf-8')
        (stage / 'research.json').write_text(encode(record['research']), encoding='utf-8')
        with db:
            db.execute('BEGIN IMMEDIATE')
            decision = db.execute(
                'SELECT concept, reviewer, reviewed FROM branding_approval ORDER BY id DESC LIMIT 1').fetchone()
            if release:
                if not decision or decision[0] != revision:
                    raise ValueError('Approve this exact revision before preparing production files.')
                script = (TEMPLATE / 'save-in-illustrator.jsx').read_text(encoding='utf-8')
                approved_svg = base64.b64encode(svg).decode('ascii')
                script = script.replace('@@APPROVED_SVG@@', approved_svg)
                (stage / 'save-in-illustrator.jsx').write_text(script, encoding='utf-8')
                sketch_count = handoff.write_sketches(db, stage / 'sketches', record.get('sketch_id'))
                handoff.write_rationale(stage, record, revision)
                handoff.write_mockups(stage / 'mockups', svg)
                handoff.write_brand_book(stage, record)
            receipt = {'revision': revision, 'status': 'awaiting_illustrator' if release else 'preview',
                       'svg_sha256': sha256(svg).hexdigest()}
            if 'model_stages' in record:
                receipt['model_stages'] = record['model_stages']
            if release:
                receipt['approval'] = {'reviewer': decision[1], 'reviewed': decision[2]}
                receipt['presentation'] = {'saved_sketches': sketch_count, 'rationale': 'logo-rationale.html',
                                           'brand_book': 'brand-book.html',
                                           'mockup_status': 'placement_checks_only',
                                           'mockups': ['mockups/print-card.svg', 'mockups/digital-profile.svg']}
            (stage / 'receipt.json').write_text(encode(receipt), encoding='utf-8')
            stage.rename(destination)
