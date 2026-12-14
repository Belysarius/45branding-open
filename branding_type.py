"""Typeface catalog and bounded, private font attachments for the studio brief."""

from base64 import b64decode
import os
from pathlib import PurePath
import struct
from urllib.parse import urlsplit


FONT_CHOICES = ('Nunito', 'Italiana', 'DM Sans', 'Instrument Serif', 'Archivo Black',
                'Bricolage Grotesque', 'Fraunces', 'Manrope', 'Space Grotesk', 'Syne')
FONT_ROLES = ('logo', 'heading', 'body')
MAX_FONTS = 3
FONT_BYTES = 512 * 1024
MARKETPLACES = (
    ('MyFonts', 'https://www.myfonts.com/', 'BRANDING_MYFONTS_AFFILIATE_URL', ('myfonts.com', 'www.myfonts.com')),
    ('Creative Market Fonts', 'https://creativemarket.com/fonts', 'BRANDING_CREATIVE_MARKET_AFFILIATE_URL',
     ('creativemarket.com', 'www.creativemarket.com', 'creativemarket.sjv.io')),
)


def marketplace_links():
    links = []
    for title, url, setting, hosts in MARKETPLACES:
        candidate = os.getenv(setting, '').strip()
        try:
            parsed = urlsplit(candidate)
            affiliate = (parsed.scheme == 'https' and parsed.hostname in hosts and
                         not parsed.username and not parsed.password and parsed.port in (None, 443)
                         and not any(ord(char) < 33 or char == '\\' for char in candidate)
                         and candidate != url)
        except ValueError:
            affiliate = False
        links.append({'title': title, 'url': candidate if affiliate else url, 'affiliate': affiliate})
    return links


def validate_font(data, suffix):
    magic = {'.ttf': b'\x00\x01\x00\x00', '.otf': b'OTTO'}.get(suffix)
    if len(data) < 12 or data[:4] != magic:
        raise ValueError('Choose a valid TTF or OTF font file.')
    count = int.from_bytes(data[4:6], 'big')
    end = 12 + count * 16
    if not 1 <= count <= 128 or end > len(data):
        raise ValueError('The font table directory is invalid.')
    tables = set()
    spans = []
    for tag, _, offset, length in struct.iter_unpack('>4sIII', data[12:end]):
        if tag in tables or offset < end or offset % 4 or offset + length > len(data):
            raise ValueError('The font table directory is invalid.')
        tables.add(tag)
        if length:
            spans.append((offset, offset + length))
    spans.sort()
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise ValueError('The font contains overlapping tables.')
    required = {b'head', b'maxp', b'cmap', b'name', b'hhea', b'hmtx'}
    outlines = {b'glyf', b'loca'} <= tables if suffix == '.ttf' else bool({b'CFF ', b'CFF2'} & tables)
    if not required <= tables or not outlines:
        raise ValueError('The file is missing required font tables.')


def font_preferences(body):
    files = body.get('font_files', [])
    selections = body.get('font_roles', {})
    if not isinstance(files, list) or len(files) > MAX_FONTS:
        raise ValueError('Attach up to three font files.')
    if files and body.get('font_permission') is not True:
        raise ValueError('Confirm you have permission to share the attached fonts for this project.')
    uploads = []
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError('The font attachment is unreadable.')
        name, encoded = entry.get('name'), entry.get('data')
        if (not isinstance(name, str) or not 1 <= len(name) <= 120 or any(
                c in '/\\:' or ord(c) < 32 for c in name)):
            raise ValueError('Use a font filename of up to 120 characters.')
        if not isinstance(encoded, str) or not 1 <= len(encoded) <= 4 * ((FONT_BYTES + 2) // 3):
            raise ValueError('Each font file must be 512 KB or smaller.')
        try:
            data = b64decode(encoded, validate=True)
        except ValueError:
            raise ValueError('The font attachment is unreadable.') from None
        if len(data) > FONT_BYTES:
            raise ValueError('Each font file must be 512 KB or smaller.')
        validate_font(data, PurePath(name).suffix.lower())
        if any(existing == data for _, existing in uploads):
            raise ValueError('Each font file should be attached only once.')
        uploads.append((name, data))
    if not isinstance(selections, dict) or any(role not in FONT_ROLES for role in selections):
        raise ValueError('Choose fonts for the logo, headings or body copy.')
    for choice in selections.values():
        if isinstance(choice, str) and choice in FONT_CHOICES:
            continue
        if (isinstance(choice, dict) and choice.keys() == {'upload'} and
                type(choice['upload']) is int and 0 <= choice['upload'] < len(uploads)):
            continue
        raise ValueError('Choose a listed typeface or an attached font.')
    return selections, uploads


def font_brief(roles, fonts):
    return {role: choice if isinstance(choice, str) else fonts[choice['upload']]
            for role, choice in roles.items()}
