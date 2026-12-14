"""Bounded, persistent sketch and visual review for branding directions."""

import base64
from functools import lru_cache
import json
from hashlib import sha256
from struct import pack, unpack
from uuid import uuid4
from zlib import compress, crc32

from provider import ProviderError, STRING, object_schema


THRESHOLD = 8
LIMIT = 3
PROJECT_LIMIT = 72
PNG = b'\x89PNG\r\n\x1a\n'
SKETCH_TABLES = """
CREATE TABLE IF NOT EXISTS branding_sketches (
    id TEXT PRIMARY KEY, direction TEXT NOT NULL, parent TEXT, attempt INTEGER NOT NULL,
    image BLOB NOT NULL, plan TEXT NOT NULL, critique TEXT, comparison TEXT
);
CREATE TABLE IF NOT EXISTS branding_sketch_issues (
    id TEXT PRIMARY KEY REFERENCES branding_sketches(id), issue TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_retired_concepts (revision TEXT PRIMARY KEY);
"""
SCORE = {'type': 'integer', 'minimum': 0, 'maximum': 10}
BOOL = {'type': 'boolean'}
CRITIQUE = object_schema({
    'first_read': STRING, 'visible_lettering': STRING, 'recognition': SCORE, 'originality': SCORE,
    'brand_fit': SCORE, 'confidence': SCORE, 'next_change': STRING,
    'clear_read': BOOL, 'matches_intended_reading': BOOL, 'specific_to_brand': BOOL,
    'geometry_consistent': BOOL, 'geometry_observation': STRING,
    'stands_without_explanation': BOOL, 'complexity_observation': STRING,
    'visible_evidence': STRING, 'swap_test': STRING,
})
COMPARISON = object_schema({
    'matches_format': BOOL, 'matches_lettering': BOOL, 'matches_brief': BOOL,
    'distinct_from_reference': BOOL, 'has_brand_meaning': BOOL,
    'reference_observation': STRING, 'next_change': STRING,
    'matches_feedback': BOOL, 'distinct_direction': BOOL, 'construction_observation': STRING,
})


class SketchLimitReached(ValueError):
    pass


def png_reference(image):
    if (not 33 <= len(image) <= 2_500_000 or not image.startswith(PNG) or
            image[8:16] != b'\0\0\0\rIHDR' or
            any(side < 1 or side > 2048 for side in unpack('>II', image[16:24]))):
        raise ProviderError('The sketch provider did not return a bounded PNG.')
    return 'data:image/png;base64,' + base64.b64encode(image).decode('ascii')


@lru_cache(maxsize=1)
def grid_reference():
    """A physical drafting guide, with 16 equal divisions and a stronger center cross."""
    size = 1024
    field = bytearray([250] * size)
    for x in range(0, size, size // 16):
        field[x] = 186 if x == size // 2 else 221
    base = b'\0' + bytes(field)
    lines = b''.join(b'\0' + bytes([186 if y == size // 2 else 221]) * size
                     if y % (size // 16) == 0 else base for y in range(size))

    def chunk(kind, data):
        return pack('>I', len(data)) + kind + data + pack('>I', crc32(kind + data))

    return png_reference(PNG + chunk(b'IHDR', pack('>IIBBBBB', size, size, 8, 0, 0, 0, 0)) +
                         chunk(b'IDAT', compress(lines)) + chunk(b'IEND', b''))


def validate_review(result, schema):
    fields = schema['properties']
    if not isinstance(result, dict) or result.keys() != fields.keys():
        raise ProviderError('The sketch review omitted required observations.')
    for name, field in fields.items():
        value = result[name]
        if field == SCORE:
            valid = type(value) is int and 0 <= value <= 10
        elif field == BOOL:
            valid = type(value) is bool
        elif name == 'visible_lettering':
            valid = isinstance(value, str) and len(value) <= 120
        else:
            valid = isinstance(value, str) and bool(value.strip()) and len(value) <= 2000
        if not valid:
            raise ProviderError('The sketch review returned an invalid score or observation.')
    return result


def review_passes(critique):
    if not all(critique[key] for key in ('clear_read', 'matches_intended_reading', 'specific_to_brand',
                                             'geometry_consistent', 'stands_without_explanation')):
        return False
    return all(critique[key] >= THRESHOLD for key in ('confidence', 'recognition', 'originality', 'brand_fit'))


def comparison_passes(comparison):
    return all(value for key, value in comparison.items() if COMPARISON['properties'][key] == BOOL)


def sketch_image(db, key):
    if not isinstance(key, str) or len(key) != 64:
        raise ValueError('Choose a saved sketch.')
    row = db.execute('SELECT image FROM branding_sketches WHERE id=?', (key,)).fetchone()
    if not row:
        raise LookupError
    return row[0]


def sketch_plan(db, key):
    row = db.execute('SELECT plan FROM branding_sketches WHERE id=?', (key,)).fetchone()
    if not row:
        raise LookupError
    return json.loads(row[0])


def explore(db, provider, plan, brief, research, reference, *, seed=None, feedback='', on_step=None, on_stage=None):
    """Keep every image, then its critique, then its comparison in separate transactions."""
    previous = png_reference(sketch_image(db, seed)) if seed else None
    source = previous
    parent = seed
    peers = []
    if not seed:
        # Include failed and retired directions as well as successful ones.
        rows = db.execute('SELECT MAX(rowid) FROM branding_sketches GROUP BY plan ORDER BY MAX(rowid) DESC LIMIT 2')
        for (rowid,) in rows.fetchall():
            image = db.execute('SELECT image FROM branding_sketches WHERE rowid=?', (rowid,)).fetchone()[0]
            peers.append(png_reference(image))
    review_brief = {'client_brief': brief, 'client_feedback': feedback}
    correction = ''
    for attempt in range(1, LIMIT + 1):
        if db.execute('SELECT COUNT(*) FROM branding_sketches').fetchone()[0] >= PROJECT_LIMIT:
            raise SketchLimitReached(f'This project has reached its {PROJECT_LIMIT}-sketch pilot limit.')
        instructions = json.dumps({'client_feedback': feedback, 'revision_note': correction}, ensure_ascii=False)
        if on_stage:
            on_stage('sketch')
        image = provider.sketch(plan, previous, instructions)
        data_url = png_reference(image)
        key = sha256(uuid4().bytes + image).hexdigest()
        with db:
            db.execute('INSERT INTO branding_sketches(id,direction,parent,attempt,image,plan) VALUES(?,?,?,?,?,?)',
                       (key, plan['direction'], parent, attempt, image, json.dumps(plan)))
        if on_step:
            on_step()
        repeated = db.execute('SELECT 1 FROM branding_sketches WHERE id<>? AND image=? LIMIT 1',
                              (key, image)).fetchone()
        if repeated or data_url == grid_reference():
            correction = 'The image repeats a previous drawing or the grid. Redraw the construction.'
            with db:
                db.execute('INSERT INTO branding_sketch_issues VALUES (?, ?)', (key, correction))
            previous, parent = data_url, key
            continue
        if on_stage:
            on_stage('critique')
        critique = validate_review(provider.critique_sketch(plan, review_brief, data_url), CRITIQUE)
        with db:
            db.execute('UPDATE branding_sketches SET critique=? WHERE id=?', (json.dumps(critique), key))
        correction = critique['next_change']
        if not critique['specific_to_brand']:
            correction += ' Rethink the construction. ' + critique['swap_test']
        if not critique['clear_read'] or not critique['matches_intended_reading']:
            correction += ' Resolve this unintended reading. ' + critique['first_read']
        if not critique['geometry_consistent']:
            correction += ' Address the construction mismatch. ' + critique['geometry_observation']
        if not critique['stands_without_explanation']:
            correction += ' Simplify the first impression. ' + critique['complexity_observation']
        exact = critique['visible_lettering'] == plan['lettering']
        if not exact:
            correction = 'Restore the exact lettering. Observed ' + json.dumps(critique['visible_lettering']) + '. ' + correction
        if exact and review_passes(critique):
            if on_stage:
                on_stage('comparison')
            comparison = validate_review(
                provider.compare_sketch(plan, review_brief, research, data_url, reference, peers=peers,
                                        source=source),
                COMPARISON)
            with db:
                db.execute('UPDATE branding_sketches SET comparison=? WHERE id=?', (json.dumps(comparison), key))
            if comparison_passes(comparison):
                return key, data_url
            correction = comparison['next_change']
        previous, parent = data_url, key
    raise SketchLimitReached(f'None of the {LIMIT} saved sketches met the {THRESHOLD}/10 review and brief checks.')
