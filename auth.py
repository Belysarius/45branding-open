"""Single-owner credentials and expiring browser sessions for a workspace."""

from collections import deque
from contextlib import closing
from dataclasses import dataclass
import hashlib
import hmac
import re
import secrets
import sqlite3
from threading import Lock
import time


ITERATIONS = 600_000
SESSION_SECONDS = 8 * 60 * 60
LOGIN_WINDOW = 60
LOGIN_LIMIT = 8


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ITERATIONS)


@dataclass(frozen=True)
class Session:
    csrf: str
    username: str
    account_version: str
    expires: float


class LoginLimited(Exception):
    pass


class Auth:
    def __init__(self, database, workspace, clock=time.monotonic):
        self.database = database
        self.workspace = workspace
        self.clock = clock
        self.sessions = {}
        self.attempts = deque()
        self.lock = Lock()
        with closing(sqlite3.connect(database)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS workspace_owners (
                workspace TEXT PRIMARY KEY, username TEXT NOT NULL, salt BLOB NOT NULL,
                digest BLOB NOT NULL, version TEXT NOT NULL
            )''')

    def owner(self):
        with closing(sqlite3.connect(self.database)) as db:
            return db.execute('SELECT username, salt, digest, version FROM workspace_owners WHERE workspace = ?',
                              (self.workspace,)).fetchone()

    def set_owner(self, username, password):
        if not isinstance(username, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}', username):
            raise ValueError('Use 1 to 64 letters, numbers, dots, dashes or underscores for the username.')
        if not isinstance(password, str) or not 15 <= len(password) <= 128 or not password.strip():
            raise ValueError('Use a password of 15 to 128 characters.')
        salt = secrets.token_bytes(32)
        row = (self.workspace, username.lower(), salt, password_hash(password, salt), secrets.token_hex(16))
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute('INSERT OR REPLACE INTO workspace_owners VALUES (?, ?, ?, ?, ?)', row)

    def login(self, username, password):
        with self.lock:
            now = self.clock()
            while self.attempts and self.attempts[0] <= now - LOGIN_WINDOW:
                self.attempts.popleft()
            if len(self.attempts) >= LOGIN_LIMIT:
                raise LoginLimited
            self.attempts.append(now)

        if not isinstance(username, str) or len(username) > 64 or not isinstance(password, str) or len(password) > 128:
            return None
        owner = self.owner()
        if owner is None:
            return None
        stored_user, salt, digest, version = owner
        try:
            candidate = password_hash(password, salt)
        except UnicodeEncodeError:
            return None
        if not hmac.compare_digest(candidate, digest) or username.strip().lower() != stored_user:
            return None
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = self.clock()
            self.sessions = {key: session for key, session in self.sessions.items()
                             if session.expires > now and session.account_version == version}
            self.sessions[self.token_digest(token)] = Session(secrets.token_urlsafe(32), stored_user, version,
                                                             now + SESSION_SECONDS)
        return token

    @staticmethod
    def token_digest(token):
        return hashlib.sha256(token.encode()).digest()

    def session(self, token):
        if not token or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            return None
        with self.lock:
            session = self.sessions.get(self.token_digest(token))
        if session is None or session.expires <= self.clock():
            return None
        owner = self.owner()
        return session if owner and session.account_version == owner[3] else None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(self.token_digest(token), None)
