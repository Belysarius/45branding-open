"""Prepare approved handoff files from the artwork and its saved sketch trail."""

from base64 import b64encode
from html import escape

import branding_canvas as canvas


def write_sketches(db, directory, selected):
    directory.mkdir()
    lineage = []
    visited = set()
    while selected:
        if selected in visited or len(lineage) >= canvas.PROJECT_LIMIT:
            raise ValueError('The approved sketch history has an invalid parent chain.')
        visited.add(selected)
        row = db.execute('SELECT parent FROM branding_sketches WHERE id=?', (selected,)).fetchone()
        if row is None:
            raise ValueError('A sketch in the approved direction is missing.')
        lineage.append(selected)
        selected = row[0]
    if not lineage:
        (directory / 'README.txt').write_text('This revision has no saved sketch history.\n', encoding='utf-8')
    for index, key in enumerate(reversed(lineage), start=1):
        image = canvas.sketch_image(db, key)
        canvas.png_reference(image)
        (directory / f'sketch-{index:02}.png').write_bytes(image)
    return len(lineage)


def write_rationale(directory, record, revision):
    plan = record['plan']
    fields = {
        'The idea': 'rationale',
        'What it says about the brand': 'brand_signal',
        'Inspiration': 'inspiration',
        'How the shape works': 'visual_mechanism',
        'Intended first impression': 'expected_reading',
    }
    intent = record.get('design_intent')
    if intent:
        selected = intent['subjects'][plan['subject_index'] - 1]
        plan = plan | {'purpose': intent['purpose'], 'theme': intent['theme'], 'subject': selected['subject'],
                       'relationship': selected['relationship']}
        fields = {'Purpose': 'purpose', 'Theme': 'theme', 'Chosen subject': 'subject',
                  'Relationship to the brief': 'relationship'} | fields
    sections = ''.join(f'<section><h2>{title}</h2><p>{escape(plan[key])}</p></section>'
                       for title, key in fields.items() if plan.get(key))
    brand = escape(plan['brand_name'])
    html = f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{brand} logo rationale</title>
<style>
body {{background:#f3efe8;color:#25201d;font:17px/1.55 system-ui,sans-serif;max-width:720px;margin:5vh auto;padding:24px}}
h1 {{font:51px/1 Georgia,serif;margin:24px 0}} h2 {{font-size:17px;margin:22px 0 4px}}
p {{margin:0;white-space:pre-line}} figure {{display:flex;flex-wrap:wrap;gap:10px;margin:0}}
figure div {{display:grid;place-items:center;background:#fff;width:140px;height:122px}}
figure div + div {{background:#141414}} img {{width:96px;height:84px;object-fit:contain}}
small {{overflow-wrap:anywhere}}
</style><body><p>Logo rationale</p><h1>{brand}</h1>
<figure><div><img src="logo.svg" alt="Approved logo on light"></div>
<div><img src="logo.svg" alt="Approved logo on dark"></div></figure>
{sections}<small>Approved revision {revision}</small></body></html>'''
    (directory / 'logo-rationale.html').write_text(html, encoding='utf-8')


def write_brand_book(directory, record):
    """Create a self-contained print layout that references the kit's approved assets."""
    plan = record['plan']
    brand = escape(plan['brand_name'])

    def blocks(*fields):
        parts = []
        for title, key in fields:
            value = plan.get(key)
            if value:
                copy = '\n'.join(value) if isinstance(value, list) else value
                parts.append(f'<section><h3>{title}</h3><p>{escape(copy)}</p></section>')
        return ''.join(parts)

    palette = ''.join(f'<li><span style="background:{color["hex"]}"></span>'
                      f'{escape(color["role"])}<br>{color["hex"]}</li>' for color in plan['palette'])
    story = blocks(('Positioning', 'positioning'), ('What the mark means', 'rationale'),
                   ('Inspiration', 'inspiration'), ('Construction', 'visual_mechanism'))
    usage = blocks(('Logo use', 'logo_use'), ('Clear space', 'clear_space'), ('Minimum size', 'minimum_size'),
                   ('Typography', 'type_system'), ('Voice', 'voice'))
    applications = blocks(('Proposed applications', 'applications'))
    html = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{brand} · Brand book</title>
<style>
@page {{size:A4;margin:16mm}} * {{box-sizing:border-box}}
body {{margin:0;background:#e9e4de;color:#22191c;font:16px/1.55 system-ui,sans-serif}}
main {{max-width:850px;margin:0 auto;padding:24px}} article {{background:#fffcf8;padding:clamp(18px,6vw,50px);margin-block:20px}}
h1,h2 {{font-family:Georgia,serif;font-weight:400;line-height:1.1;overflow-wrap:anywhere}}
h1 {{font-size:clamp(36px,8vw,66px);margin:0 0 20px}} h2 {{font-size:36px;margin:0 0 20px}}
h3 {{margin:0;font-size:1.05rem}} p {{margin:.45em 0;white-space:pre-line;overflow-wrap:anywhere}}
header {{margin-bottom:30px}} .eyebrow {{font-size:.74rem;letter-spacing:.16em;text-transform:uppercase}}
.plate {{display:grid;grid-template-columns:1fr 1fr;gap:9px}} figure {{margin:0}}
.plate div {{display:grid;place-items:center;min-height:150px;padding:18px;background:#f1e9e0}}
.plate div+div {{background:#21191a}} .plate img {{width:100%;max-height:130px;object-fit:contain}}
.plate figcaption {{grid-column:1 / -1;font-size:.86rem}}
.details {{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-block:23px}}
.details section {{border-top:1px solid #ad8a7d;padding-top:10px;break-inside:avoid}}
.palette {{display:flex;flex-wrap:wrap;gap:13px;list-style:none;padding:0;font-size:.86rem}}
.palette li {{min-width:98px;flex:1;overflow-wrap:anywhere;break-inside:avoid}}
.palette span {{display:block;height:52px;margin-bottom:8px;border:1px solid #aaa}}
.mockup {{width:100%;display:block;margin:12px 0;break-inside:avoid}}
footer {{border-top:1px solid #ad8a7d;padding-top:14px;font-size:.92rem}} a {{color:inherit}}
@media(max-width:520px) {{main {{padding:8px}} .details {{grid-template-columns:1fr}}}}
@media print {{body {{background:#fff;print-color-adjust:exact;-webkit-print-color-adjust:exact}} main,article {{padding:0;margin:0}}
article+article {{break-before:page}} .mockup {{max-height:72mm;object-fit:contain}}}}
</style></head><body><main>
<article><header><p class="eyebrow">Brand book · Approved identity</p><h1>{brand}</h1></header>
<figure class="plate"><div style="background:{plan['background_color']}"><img src="logo.svg" alt="Approved logo on the specified background"></div>
<div><img src="logo.svg" alt="Dark-background legibility check"></div>
<figcaption>The specified background is shown first. Check legibility before using the same artwork on dark backgrounds.</figcaption></figure>
<div class="details">{story}</div></article>
<article><h2>Using the identity</h2><h3>Color palette</h3><ul class="palette">{palette}</ul>
<div class="details">{usage}</div></article>
<article><h2>Applications</h2><div class="details">{applications}</div>
<h3>Basic placement checks</h3>
<p>These layouts check the approved artwork against light and dark backgrounds. Client mockups require their own reference and artwork review.</p>
<img class="mockup" src="mockups/print-card.svg" alt="Light and dark print placement checks">
<img class="mockup" src="mockups/digital-profile.svg" alt="Light and dark digital placement checks">
<footer><a href="brand-guide.html">Detailed usage guidelines</a> · <a href="logo-rationale.html">Logo rationale</a></footer>
</article></main></body></html>'''
    (directory / 'brand-book.html').write_text(html, encoding='utf-8')


def write_mockups(directory, svg):
    """Embed the exact approved vector in light and dark placement checks."""
    directory.mkdir()
    asset = 'data:image/svg+xml;base64,' + b64encode(svg).decode('ascii')
    print_scene = f'''
<rect width="960" height="640" fill="#d6cdc0"/>
<path d="M0 585L960 315V640H0Z" fill="#c3b8a9"/>
<g transform="rotate(-8 300 300)">
  <rect x="103" y="218" width="374" height="234" rx="5" fill="#433529" opacity=".18"/>
  <rect x="90" y="201" width="374" height="234" rx="5" fill="#f9f5ed"/>
  <image x="175" y="250" width="204" height="136" href="{asset}"/>
</g>
<g transform="rotate(8 685 320)">
  <rect x="499" y="233" width="374" height="234" rx="5" fill="#433529" opacity=".22"/>
  <rect x="486" y="216" width="374" height="234" rx="5" fill="#171717"/>
  <image x="571" y="265" width="204" height="136" href="{asset}"/>
</g>'''
    digital_scene = f'''
<rect width="960" height="640" fill="#232323"/>
<path d="M0 640V410L960 96V640Z" fill="#292929"/>
<rect x="157" y="182" width="300" height="300" rx="64" fill="#0b0b0b" opacity=".42"/>
<rect x="145" y="165" width="300" height="300" rx="64" fill="#131313" stroke="#595959"/>
<image x="208" y="228" width="174" height="174" href="{asset}"/>
<rect x="527" y="182" width="300" height="300" rx="64" fill="#0b0b0b" opacity=".42"/>
<rect x="515" y="165" width="300" height="300" rx="64" fill="#faf9f7" stroke="#d1cfcb"/>
<image x="578" y="228" width="174" height="174" href="{asset}"/>'''
    for name, title, scene in (
        ('print-card.svg', 'Print placement check for the approved logo', print_scene),
        ('digital-profile.svg', 'Digital placement check for the approved logo', digital_scene),
    ):
        (directory / name).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 640" role="img">'
            f'<title>{title}</title>{scene}</svg>', encoding='utf-8')
