"""Local HTTP transport for the studio."""

from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
import hmac
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from auth import LOGIN_WINDOW, LoginLimited
from provider import ProviderError


WEB = Path(__file__).with_name("web")
WORKSPACE_PAGES = ("/", "/branding")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def respond(self, status, body, content_type='application/json', headers=None):
        if content_type == 'application/json':
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', (f'{content_type}; charset=utf-8'
                                         if content_type.startswith('text/') or content_type == 'application/json'
                                         else content_type))
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        policy = "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'"
        if content_type == 'text/html' and urlsplit(self.path).path in WORKSPACE_PAGES:
            policy += "; img-src 'self' blob:"
        self.send_header('Content-Security-Policy', policy)
        if self.server.secure:
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get('Cookie', ''))
        except CookieError:
            return None
        session = cookie.get(self.server.cookie_name)
        return session.value if session else None

    def do_GET(self):
        if self.headers.get('Host') != self.server.authority:
            self.respond(403, {'error': 'Open the local editor at its printed address.'})
            return
        try:
            url = urlsplit(self.path)
            needs_session = url.path in WORKSPACE_PAGES or url.path.startswith('/api/')
            session = self.server.auth.session(self.token()) if needs_session else None
            if url.path in WORKSPACE_PAGES and not session:
                self.respond(303, {}, headers={'Location': f'/sign-in?next={url.path}'})
                return
            if url.path in self.server.assets:
                filename, content_type = self.server.assets[url.path]
                self.respond(200, (WEB / filename).read_bytes(), content_type)
                return
            if url.path.startswith('/api/') and not session:
                self.respond(401, {'error': 'Sign in to open this workspace.'})
                return
            if url.path == '/api/branding/asset':
                query = parse_qs(url.query)
                values = [query.get(key, [''])[0] for key in ('id', 'revision', 'kind')]
                data, content_type, headers = self.server.branding.asset(session.username, *values)
                self.respond(200, data, content_type, headers)
                return
            self.respond(200, self.server.api_get(url.path, parse_qs(url.query), session))
        except LookupError:
            self.respond(404, {'error': 'Page not found.'})
        except ValueError as error:
            self.respond(400, {'error': str(error)})

    def do_POST(self):
        if self.headers.get('Host') != self.server.authority or self.headers.get('Origin') != self.server.origin:
            self.respond(403, {'error': 'Open or reload the local editor before making changes.'})
            return
        session_token = self.token()
        if self.path != '/api/login':
            session = self.server.auth.session(session_token)
            if session is None:
                self.respond(401, {'error': 'Sign in to open this workspace.'})
                return
            csrf = self.headers.get('X-Builder-Token', '').encode()
            if not hmac.compare_digest(csrf, session.csrf.encode()):
                self.respond(403, {'error': 'Reload the workspace before making changes.'})
                return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            limits = {'/api/login': 4, '/api/branding/create': 3584}
            limit_kb = limits.get(self.path, 512)
            if self.headers.get_content_type() != 'application/json' or not 1 <= length <= limit_kb * 1024:
                raise ValueError(f'Send a JSON request of up to {limit_kb} KB.')
            self.connection.settimeout(5)
            try:
                body = json.loads(self.rfile.read(length))
            except (ValueError, TimeoutError):
                raise ValueError('The editor could not read this request.') from None
            if not isinstance(body, dict):
                raise ValueError('Send a JSON object.')
            if self.path == '/api/login':
                session = self.server.auth.login(body.get('username'), body.get('password'))
                if session is None:
                    self.respond(401, {'error': 'Username or password did not match.'})
                    return
                if session_token:
                    self.server.auth.logout(session_token)
                self.respond(200, {'signed_in': True}, headers={'Set-Cookie': self.server.session_cookie(session)})
                return
            if self.path == '/api/logout':
                self.server.auth.logout(session_token)
                self.respond(200, {'signed_in': False}, headers={'Set-Cookie': self.server.session_cookie(max_age=0)})
                return
            result = self.server.api_post(self.path, body, session)
            self.respond(200, result)
        except LookupError:
            self.respond(404, {'error': 'Page not found.'})
        except ValueError as error:
            self.respond(400, {'error': str(error)})
        except ProviderError as error:
            self.respond(502, {'error': str(error)})
        except LoginLimited:
            self.respond(429, {'error': 'Too many sign-in attempts. Try again in a minute.'},
                         headers={'Retry-After': str(LOGIN_WINDOW)})
