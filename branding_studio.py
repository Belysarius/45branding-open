"""Owner-scoped browser workflow for .45branding."""

from base64 import b64decode
from contextlib import closing
from datetime import datetime, timedelta
from io import BytesIO
import json
import logging
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from urllib.parse import quote
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

import branding45 as branding
import branding_canvas as canvas
from branding_type import FONT_CHOICES, font_brief, font_preferences, marketplace_links
from builder import require_identifier, require_text
from provider import ProviderError


MAX_REFERENCES = 4
REFERENCE_BYTES = 280_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS branding_studio_projects (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL,
    name TEXT NOT NULL, brief TEXT NOT NULL, topic TEXT NOT NULL, example TEXT,
    phase TEXT NOT NULL DEFAULT 'brief', updated TEXT NOT NULL, error TEXT,
    requested_concepts INTEGER NOT NULL DEFAULT 2
);
CREATE TABLE IF NOT EXISTS branding_studio_usage (
    workspace TEXT NOT NULL, owner TEXT NOT NULL, day TEXT NOT NULL, attempts INTEGER NOT NULL,
    PRIMARY KEY(workspace, owner, day)
);
CREATE TABLE IF NOT EXISTS branding_studio_formats (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id),
    mark_type TEXT NOT NULL, lettering TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_references (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id), image BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_reference_items (
    project_id TEXT NOT NULL REFERENCES branding_studio_projects(id),
    position INTEGER NOT NULL, image BLOB NOT NULL, PRIMARY KEY (project_id, position)
);
CREATE TABLE IF NOT EXISTS branding_studio_brief_options (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id),
    preferred_font TEXT NOT NULL, client_idea TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_type (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id), roles TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_fonts (
    project_id TEXT NOT NULL REFERENCES branding_studio_projects(id), position INTEGER NOT NULL,
    name TEXT NOT NULL, font BLOB NOT NULL, PRIMARY KEY (project_id, position)
);
CREATE TABLE IF NOT EXISTS branding_studio_activity (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id), stage TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_pending (
    project_id TEXT PRIMARY KEY REFERENCES branding_studio_projects(id), request TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branding_studio_events (
    id INTEGER PRIMARY KEY, project_id TEXT NOT NULL REFERENCES branding_studio_projects(id),
    stage TEXT NOT NULL, recorded TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS branding_studio_events_by_project ON branding_studio_events(project_id, id);
"""

def decode_references(body):
    encoded = body.get('references')
    legacy = body.get('reference')
    if encoded is None:
        encoded = [] if legacy is None else [legacy]
    elif legacy is not None:
        raise ValueError('Choose one set of reference images.')
    if not isinstance(encoded, list) or len(encoded) > MAX_REFERENCES:
        raise ValueError(f'Choose up to {MAX_REFERENCES} reference images.')
    images = []
    for ref in encoded:
        if not isinstance(ref, str) or not 1 <= len(ref) <= 4 * ((REFERENCE_BYTES + 2) // 3):
            raise ValueError('Choose PNG, JPEG or WebP references up to 280 KB each.')
        try:
            image = b64decode(ref, validate=True)
        except ValueError:
            raise ValueError('A reference image is unreadable.') from None
        if len(image) > REFERENCE_BYTES:
            raise ValueError('Choose references up to 280 KB each.')
        branding.reference_url(image)
        if image not in images:
            images.append(image)
    return images


class BrandingStudio:
    def __init__(self, database, workspace, provider_lock):
        self.database, self.workspace, self.provider_lock = database, workspace, provider_lock
        self.root = Path(database).resolve().parent / 'branding-projects'

    def connect(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        return db

    def project(self, owner, key):
        require_identifier(key, 'Project ID')
        with closing(self.connect()) as db:
            row = db.execute('SELECT * FROM branding_studio_projects WHERE workspace=? AND owner=? AND id=?',
                             (self.workspace, owner, key)).fetchone()
        if not row:
            raise LookupError
        return dict(row)

    def project_db(self, project):
        self.root.mkdir(exist_ok=True)
        db = sqlite3.connect(self.root / (project['id'] + '.sqlite3'))
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(branding.TABLES)
        return db

    def update(self, project, phase, error=None):
        with closing(self.connect()) as db, db:
            recorded = branding.now()
            db.execute('UPDATE branding_studio_projects SET phase=?, updated=?, error=? WHERE id=?',
                       (phase, recorded, error, project['id']))
            if phase in ('review', 'paused', 'approved'):
                db.execute('INSERT INTO branding_studio_events(project_id,stage,recorded) VALUES (?,?,?)',
                           (project['id'], phase, recorded))
            if phase in ('review', 'approved'):
                db.execute('DELETE FROM branding_studio_pending WHERE project_id=?', (project['id'],))

    def set_stage(self, project, stage, *, phase=None, pending=None):
        with closing(self.connect()) as db, db:
            recorded = branding.now()
            db.execute('INSERT INTO branding_studio_activity VALUES (?,?) '
                       'ON CONFLICT(project_id) DO UPDATE SET stage=excluded.stage', (project['id'], stage))
            db.execute('INSERT INTO branding_studio_events(project_id,stage,recorded) VALUES (?,?,?)',
                       (project['id'], stage, recorded))
            if phase is not None:
                db.execute('UPDATE branding_studio_projects SET phase=?, updated=?, error=NULL WHERE id=?',
                           (phase, recorded, project['id']))
            if pending is not None:
                db.execute('INSERT INTO branding_studio_pending VALUES (?,?) '
                           'ON CONFLICT(project_id) DO UPDATE SET request=excluded.request',
                           (project['id'], branding.encode(pending)))
            db.execute('DELETE FROM branding_studio_events WHERE project_id=? AND id NOT IN '
                       '(SELECT id FROM branding_studio_events WHERE project_id=? ORDER BY id DESC LIMIT 256)',
                       (project['id'], project['id']))

    def summary(self, owner, key=None):
        if key is None:
            with closing(self.connect()) as db:
                return {'font_choices': FONT_CHOICES, 'font_marketplaces': marketplace_links(),
                        'projects': [dict(row) for row in db.execute(
                    'SELECT id,name,phase,example FROM branding_studio_projects WHERE workspace=? AND owner=? '
                    'ORDER BY rowid DESC LIMIT 40', (self.workspace, owner))]}
        project = self.project(owner, key)
        if project['phase'] in ('research', 'concepts') and (
                datetime.now(branding.DUBAI) - datetime.fromisoformat(project['updated']) > timedelta(minutes=15)):
            with closing(self.connect()) as db, db:
                paused = db.execute('UPDATE branding_studio_projects SET phase=?, updated=?, error=? '
                                    'WHERE id=? AND phase=? AND updated=?',
                                    ('paused', branding.now(), 'The previous run was interrupted. Resume to continue.',
                                     key, project['phase'], project['updated']))
                if paused.rowcount:
                    db.execute('INSERT INTO branding_studio_events(project_id,stage,recorded) VALUES (?,?,?)',
                               (key, 'paused', branding.now()))
            project = self.project(owner, key)
        with closing(self.connect()) as studio_db:
            options = studio_db.execute('SELECT preferred_font,client_idea FROM branding_studio_brief_options '
                                        'WHERE project_id=?', (key,)).fetchone()
            roles, fonts = self.type_preferences(studio_db, key)
            stage = studio_db.execute('SELECT stage FROM branding_studio_activity WHERE project_id=?',
                                      (key,)).fetchone()
            events = [dict(row) for row in studio_db.execute(
                'SELECT id,stage,recorded FROM branding_studio_events WHERE project_id=? ORDER BY id DESC LIMIT 256',
                (key,))]
            references = studio_db.execute('SELECT COUNT(*) FROM branding_studio_reference_items '
                                           'WHERE project_id=?', (key,)).fetchone()[0]
            if not references:
                references = studio_db.execute('SELECT COUNT(*) FROM branding_studio_references '
                                               'WHERE project_id=?', (key,)).fetchone()[0]
        with closing(self.project_db(project)) as db:
            research = db.execute('SELECT payload FROM branding_research ORDER BY id DESC LIMIT 1').fetchone()
            approval = db.execute('SELECT concept FROM branding_approval ORDER BY id DESC LIMIT 1').fetchone()
            intent = db.execute('SELECT payload FROM branding_design_intent ORDER BY rowid DESC LIMIT 1').fetchone()
            concepts = []
            for revision, payload in db.execute(
                    'SELECT id,payload FROM branding_concepts WHERE id NOT IN '
                    '(SELECT revision FROM branding_retired_concepts) ORDER BY rowid'):
                record = json.loads(payload)
                plan = {k: v for k, v in record['plan'].items() if k != 'image_prompt'}
                concepts.append({'revision': revision, 'plan': plan, 'contrast': record['contrast'],
                                 'model_stages': record.get('model_stages'), 'design_intent': record.get('design_intent'),
                                 'skill_package': record.get('skill_package'), 'sketch_id': record.get('sketch_id')})
            sketches = [{'id': row[0], 'direction': row[1], 'parent': row[2], 'attempt': row[3],
                         'expected_letters': json.loads(row[7]).get('lettering'), 'issue': row[6],
                         'critique': json.loads(row[4]) if row[4] else None,
                         'comparison': json.loads(row[5]) if row[5] else None}
                        for row in db.execute('SELECT s.id,direction,parent,attempt,critique,comparison,i.issue,s.plan '
                                              'FROM branding_sketches s LEFT JOIN branding_sketch_issues i '
                                              'ON i.id=s.id ORDER BY s.rowid DESC LIMIT 72')]
        return {'id': key, 'name': project['name'], 'phase': project['phase'], 'example': project['example'],
                'topic': project['topic'], 'brief_options': dict(options) if options else {},
                'font_roles': font_brief(roles, fonts), 'font_files': fonts,
                'reference_count': references, 'activity': stage[0] if stage else None,
                'events': events,
                'error': project['error'], 'research': json.loads(research[0]) if research else None,
                'approved': approval[0] if approval and project['phase'] == 'approved' else None,
                'design_intent': json.loads(intent[0]) if intent else None,
                'concepts': concepts, 'sketches': sketches}

    def create(self, owner, body):
        mark_type = None
        name, brief, topic = (body.get(key) for key in ('name', 'brief', 'topic'))
        require_text(name, 'Brand name', 120)
        require_text(brief, 'Brand brief', 3500)
        require_text(topic, 'Public research topic', 500)
        name, brief, topic = name.strip(), brief.strip(), topic.strip()
        mark_type = body.get('mark_type')
        if mark_type is not None:
            if mark_type not in branding.MARK_TYPES:
                raise ValueError('Select a supported mark type.')
            lettering = '' if mark_type == 'icon' else name
            if mark_type == 'monogram':
                lettering = body.get('lettering')
                require_text(lettering, 'Exact monogram characters', 120)
                lettering = lettering.strip()
        preferred_font = body.get('preferred_font', '')
        if preferred_font not in ('', *FONT_CHOICES):
            raise ValueError('Choose a typeface from the studio list.')
        client_idea = body.get('client_idea', '')
        if not isinstance(client_idea, str) or len(client_idea) > 1600:
            raise ValueError('Use up to 1600 characters for your idea or comment.')
        client_idea = client_idea.strip()
        images = decode_references(body)
        roles, fonts = font_preferences(body)
        if roles:
            preferred_font = ''
        key = uuid4().hex
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            total = db.execute('SELECT COUNT(*) FROM branding_studio_projects WHERE workspace=? AND owner=?',
                               (self.workspace, owner)).fetchone()[0]
            if total >= 40:
                raise ValueError('This workspace has reached its 40-project pilot limit.')
            db.execute('INSERT INTO branding_studio_projects(id,workspace,owner,name,brief,topic,example,updated) '
                       'VALUES(?,?,?,?,?,?,?,?)', (key, self.workspace, owner, name, brief, topic, None, branding.now()))
            if mark_type:
                db.execute('INSERT INTO branding_studio_formats VALUES(?,?,?)', (key, mark_type, lettering))
            if images:
                db.executemany('INSERT INTO branding_studio_reference_items VALUES(?,?,?)',
                               ((key, i, image) for i, image in enumerate(images)))
            if preferred_font or client_idea:
                db.execute('INSERT INTO branding_studio_brief_options VALUES(?,?,?)',
                           (key, preferred_font, client_idea))
            if roles:
                db.execute('INSERT INTO branding_studio_type VALUES(?,?)', (key, branding.encode(roles)))
            if fonts:
                db.executemany('INSERT INTO branding_studio_fonts VALUES(?,?,?,?)',
                               ((key, i, name, data) for i, (name, data) in enumerate(fonts)))
        return {'id': key}

    @staticmethod
    def type_preferences(db, key):
        selected = db.execute('SELECT roles FROM branding_studio_type WHERE project_id=?', (key,)).fetchone()
        names = [row[0] for row in db.execute('SELECT name FROM branding_studio_fonts WHERE project_id=? '
                                             'ORDER BY position', (key,))]
        return json.loads(selected[0]) if selected else {}, names

    def begin(self, owner, key, provider, *, revise=None, feedback='', sketch=None, restart=False):
        project = self.project(owner, key)
        if type(restart) is not bool or (restart and (revise is not None or sketch is not None)):
            raise ValueError('Choose either a fresh direction or a saved direction to revise.')
        if project['phase'] in ('research', 'concepts'):
            raise ValueError('This project is already running.')
        if revise is None and sketch is None and not restart and project['phase'] not in ('brief', 'paused'):
            raise ValueError('This project already has research and concepts.')
        if not isinstance(feedback, str) or len(feedback) > 1200:
            raise ValueError('Provide up to 1200 characters of feedback.')
        resuming = (project['phase'] == 'paused' and revise is None and sketch is None
                    and not restart and not feedback)
        saved = None
        if resuming:
            with closing(self.connect()) as db:
                row = db.execute('SELECT request FROM branding_studio_pending WHERE project_id=?', (key,)).fetchone()
            if row:
                saved = json.loads(row[0])
                revise, feedback, sketch, restart = (saved[name] for name in ('revise', 'feedback', 'sketch', 'restart'))
        if revise is not None and sketch is not None:
            raise ValueError('Choose one starting sketch or concept.')
        if revise is not None or sketch is not None:
            require_text(feedback, 'Revision feedback', 1200)
            with closing(self.project_db(project)) as db:
                if revise is not None:
                    old, _ = branding.lookup(db, revise)
                    if sketch is None:
                        sketch = old.get('sketch_id')
                if sketch is not None:
                    canvas.sketch_image(db, sketch)
        if restart and feedback:
            require_text(feedback, 'New direction feedback', 1200)
        with closing(self.project_db(project)) as db:
            count, latest = db.execute('SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM branding_concepts').fetchone()
            if count >= 12:
                raise ValueError('This project has reached its 12-concept pilot limit.')
            if db.execute('SELECT COUNT(*) FROM branding_sketches').fetchone()[0] >= canvas.PROJECT_LIMIT:
                raise ValueError(f'This project has reached its {canvas.PROJECT_LIMIT}-sketch pilot limit.')
            research_through = db.execute('SELECT COALESCE(MAX(id), 0) FROM branding_research').fetchone()[0]
        pending = saved or {'revise': revise, 'feedback': feedback, 'sketch': None if revise else sketch, 'restart': restart,
                            'retire_through': latest, 'research_through': research_through}
        if provider is None:
            raise ValueError('Configure the studio model backends before starting.')
        if not self.provider_lock.acquire(blocking=False):
            raise ValueError('Another AI job is running. Try again when it finishes.')
        try:
            current = self.project(owner, key)
            if current['phase'] != project['phase'] or current['updated'] != project['updated']:
                raise ValueError('This project changed. Reload before starting.')
            with closing(self.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                day = branding.now()[:10]
                row = db.execute('SELECT attempts FROM branding_studio_usage WHERE workspace=? AND owner=? AND day=?',
                                 (self.workspace, owner, day)).fetchone()
                if row and row[0] >= 4:
                    raise ValueError('Today’s four live branding starts have been used.')
                db.execute('INSERT INTO branding_studio_usage VALUES(?,?,?,1) '
                           'ON CONFLICT(workspace,owner,day) DO UPDATE SET attempts=attempts+1',
                           (self.workspace, owner, day))
            kickoff = 'resume' if resuming else 'restart' if restart else 'revision' if revise or sketch else 'start'
            self.set_stage(project, kickoff, phase='concepts' if revise or sketch else 'research', pending=pending)
            Thread(target=self.run, args=(project, provider, pending, sketch), daemon=True).start()
        except Exception:
            self.provider_lock.release()
            raise
        return {'id': key}

    def run(self, project, provider, pending, sketch):
        revise, feedback, restart = (pending[name] for name in ('revise', 'feedback', 'restart'))
        try:
            with closing(self.connect()) as data:
                lock = data.execute('SELECT mark_type,lettering FROM branding_studio_formats WHERE project_id=?',
                                    (project['id'],)).fetchone()
                sources = data.execute('SELECT image FROM branding_studio_reference_items WHERE project_id=? '
                                       'ORDER BY position', (project['id'],)).fetchall()
                if not sources:
                    sources = data.execute('SELECT image FROM branding_studio_references WHERE project_id=?',
                                           (project['id'],)).fetchall()
                options = data.execute('SELECT preferred_font,client_idea FROM branding_studio_brief_options '
                                       'WHERE project_id=?', (project['id'],)).fetchone()
                roles, fonts = self.type_preferences(data, project['id'])
            references = tuple(branding.reference_url(row[0]) for row in sources)
            brief = project['brief']
            if options or roles or fonts:
                details = {'client_brief': brief, **(dict(options) if options else {})}
                if roles or fonts:
                    details['typeface_roles'] = font_brief(roles, fonts)
                    details['font_reference_filenames'] = fonts
                brief = branding.encode(details)
            with closing(self.project_db(project)) as db:
                if restart:
                    with db:
                        db.execute('INSERT OR IGNORE INTO branding_retired_concepts '
                                   'SELECT id FROM branding_concepts WHERE rowid<=?', (pending['retire_through'],))
                    feedback = 'Start with a different brand idea and geometry. Prior concepts were rejected. ' + feedback
                research = db.execute('SELECT id,payload FROM branding_research ORDER BY id DESC LIMIT 1').fetchone()
                if research:
                    retrieved = datetime.fromisoformat(json.loads(research[1])['retrieved'])
                    stale = datetime.now(branding.DUBAI) - retrieved > timedelta(days=30)
                if not research or stale or (restart and research[0] <= pending['research_through']):
                    self.set_stage(project, 'research')
                    record = provider.research(project['topic'])
                    with db:
                        db.execute('INSERT INTO branding_research(payload) VALUES (?)', (branding.encode(record),))
                else:
                    self.set_stage(project, 'saved-research')
                self.update(project, 'concepts')
                count = db.execute('SELECT COUNT(*) FROM branding_concepts WHERE id NOT IN '
                                   '(SELECT revision FROM branding_retired_concepts)').fetchone()[0]
                total = db.execute('SELECT COUNT(*) FROM branding_concepts').fetchone()[0]
                remaining = 1 if revise or sketch else max(0, project['requested_concepts'] - count)
                remaining = min(remaining, 12 - total)
                if remaining < 1 and not count:
                    raise ValueError('This project has reached its 12-concept pilot limit.')
                gated = []
                for _ in range(remaining):
                    try:
                        branding.concept(db, provider, name=project['name'], brief=brief,
                                         feedback=feedback, direction_source=revise, reference=references or None,
                                         use_canvas=True, seed_sketch=sketch, format_lock=dict(lock) if lock else None,
                                         on_step=lambda: self.update(project, 'concepts'),
                                         on_stage=lambda stage: self.set_stage(project, stage))
                    except canvas.SketchLimitReached as stopped:
                        gated.append(str(stopped))
                    self.update(project, 'concepts')
            if gated and len(gated) == remaining:
                self.update(project, 'paused', gated[-1])
            else:
                self.update(project, 'review', gated[-1] if gated else None)
        except ProviderError as error:
            self.update(project, 'paused', str(error))
        except Exception as error:
            logging.warning('Branding worker paused (%s).', type(error).__name__)
            self.update(project, 'paused', 'This run stopped before completion. Review saved progress before retrying.')
        finally:
            self.provider_lock.release()

    def approve(self, owner, key, revision):
        if not self.provider_lock.acquire(blocking=False):
            raise ValueError('Wait until the current job finishes before approving.')
        try:
            project = self.project(owner, key)
            if project['phase'] not in ('review', 'approved'):
                raise ValueError('Wait until this run is ready for review.')
            with closing(self.project_db(project)) as db:
                if db.execute('SELECT 1 FROM branding_retired_concepts WHERE revision=?', (revision,)).fetchone():
                    raise ValueError('This direction was retired. Approve a current direction.')
                branding.approve(db, revision, owner)
            self.update(project, 'approved')
        finally:
            self.provider_lock.release()
        return {'id': key, 'approved': revision}

    def asset(self, owner, key, revision, kind):
        project = self.project(owner, key)
        if kind == 'font':
            if revision not in ('0', '1', '2'):
                raise LookupError
            with closing(self.connect()) as db:
                row = db.execute('SELECT name,font FROM branding_studio_fonts WHERE project_id=? AND position=?',
                                 (key, int(revision))).fetchone()
            if not row:
                raise LookupError
            return row['font'], 'application/octet-stream', {
                'Content-Disposition': "attachment; filename*=UTF-8''" + quote(row['name'], safe=''),
            }
        with closing(self.project_db(project)) as db:
            if kind == 'svg':
                return branding.normalize_svg(branding.lookup(db, revision)[1]), 'image/svg+xml', {}
            if kind == 'sketch':
                image = canvas.sketch_image(db, revision)
                canvas.png_reference(image)
                return image, 'image/png', {}
            if kind != 'bundle':
                raise LookupError
            if project['phase'] != 'approved':
                raise ValueError('Approve a direction before downloading a kit.')
            with TemporaryDirectory(dir=self.root) as directory:
                bundle = Path(directory) / 'bundle'
                branding.write_bundle(db, revision, bundle, release=True)
                output = BytesIO()
                with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
                    for path in sorted(bundle.rglob('*')):
                        if path.is_file():
                            archive.write(path, path.relative_to(bundle).as_posix())
            return output.getvalue(), 'application/zip', {'Content-Disposition': 'attachment; filename="branding-kit.zip"'}
