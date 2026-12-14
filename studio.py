"""Run the standalone studio on the loopback interface."""

import argparse
from contextlib import closing
from getpass import getpass
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from auth import Auth, SESSION_SECONDS
from branding_provider import configured_provider
from branding_studio import BrandingStudio
from builder import require_text
from http_handler import Handler


WORKSPACE = '45-open'
FONT_ASSETS = ('archivoblack', 'bricolagegrotesque', 'fraunces', 'manrope', 'spacegrotesk', 'syne')


class Studio(ThreadingHTTPServer):
    secure = False
    cookie_name = 'branding_open_local'
    assets = {
        '/': ('branding.html', 'text/html'), '/branding': ('branding.html', 'text/html'),
        '/sign-in': ('sign-in.html', 'text/html'),
        **{f'/{name}.css': (f'{name}.css', 'text/css') for name in ('branding', 'mobile', 'studio')},
        **{f'/{name}.js': (f'{name}.js', 'text/javascript') for name in ('branding', 'session', 'sign-in')},
        **{f'/branding-{name}.ttf': (f'branding-{name}.ttf', 'font/ttf') for name in ('italiana', 'nunito')},
        **{f'/branding-{name}.woff2': (f'branding-{name}.woff2', 'font/woff2') for name in ('dm', 'instrument')},
        **{f'/branding-fonts/{name}.ttf': (f'branding-fonts/{name}.ttf', 'font/ttf') for name in FONT_ASSETS},
    }

    def __init__(self, port, database, provider=None):
        database = Path(database).resolve()
        database.parent.mkdir(parents=True, exist_ok=True)
        self.auth = Auth(database, WORKSPACE)
        self.branding = BrandingStudio(database, WORKSPACE, Lock())
        self.provider = provider
        super().__init__(('127.0.0.1', port), Handler)
        self.authority = f'127.0.0.1:{self.server_port}'
        self.origin = f'http://{self.authority}'

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address

    def session_cookie(self, token='', max_age=SESSION_SECONDS):
        return f'{self.cookie_name}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}'

    def api_get(self, path, query, session):
        if path == '/api/state':
            return {'csrf': session.csrf, 'provider': bool(self.provider),
                    'image_backend': self.provider.images.protocol if self.provider else None}
        if path == '/api/branding':
            return self.branding.summary(session.username, query.get('id', [None])[0])
        if path == '/api/branding/memory':
            project = self.branding.project(session.username, query.get('id', [None])[0])
            with closing(self.branding.project_db(project)) as db:
                return {'preferences': dict(db.execute('SELECT key,value FROM branding_memory ORDER BY key'))}
        raise LookupError

    def api_post(self, path, body, session):
        owner, project_id = session.username, body.get('id')
        if path == '/api/branding/create':
            return self.branding.create(owner, body)
        if path == '/api/branding/start':
            return self.branding.begin(owner, project_id, self.provider, revise=body.get('revise'),
                                       sketch=body.get('sketch'), feedback=body.get('feedback', ''),
                                       restart=body.get('restart', False))
        if path == '/api/branding/approve':
            return self.branding.approve(owner, project_id, body.get('revision'))
        if path == '/api/branding/memory':
            return self.store_memory(owner, project_id, body)
        raise LookupError

    def store_memory(self, owner, project_id, body):
        from branding45 import now

        project = self.branding.project(owner, project_id)
        key, value = body.get('key'), body.get('value')
        require_text(key, 'Preference key', 80)
        key = key.strip()
        if value is not None:
            require_text(value, 'Preference value', 600)
        with closing(self.branding.project_db(project)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if value is None:
                db.execute('DELETE FROM branding_memory WHERE key=?', (key,))
            else:
                existing = db.execute('SELECT COUNT(*) FROM branding_memory WHERE key<>?', (key,)).fetchone()[0]
                if existing >= 24:
                    raise ValueError('Use up to 24 preferences per project.')
                db.execute('INSERT OR REPLACE INTO branding_memory VALUES(?,?,?)', (key, value.strip(), now()))
        return {'saved': True}


def main():
    parser = argparse.ArgumentParser(description='Run .45branding Open')
    parser.add_argument('--port', type=int, default=8878)
    parser.add_argument('--database', type=Path, default=Path('data/branding.sqlite3'))
    parser.add_argument('--set-owner', action='store_true')
    args = parser.parse_args()
    if args.set_owner:
        args.database.parent.mkdir(parents=True, exist_ok=True)
        auth = Auth(args.database, WORKSPACE)
        username = input('Owner username: ').strip()
        password = getpass('Owner password (15+ characters): ')
        if password != getpass('Confirm password: '):
            parser.error('Passwords did not match.')
        try:
            auth.set_owner(username, password)
        except ValueError as error:
            parser.error(str(error))
        print('Owner account saved.')
        return
    try:
        provider = configured_provider()
    except (ValueError, OSError) as error:
        parser.error(str(error))
    with Studio(args.port, args.database, provider) as studio:
        if not studio.auth.owner():
            parser.error('Use python studio.py --set-owner to create the owner account first.')
        print(f'Open {studio.origin}/branding', flush=True)
        studio.serve_forever()


if __name__ == '__main__':
    main()
