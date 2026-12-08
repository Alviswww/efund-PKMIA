import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from .db import DomainError


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return salt + ':' + digest


def seed_user(db, username, password):
    with db.tx() as c:
        c.execute('INSERT INTO users VALUES (%s,%s,%s,true) ON CONFLICT(username) DO NOTHING',
                  (uuid4(), username, password_hash(password)))


def login(db, username, password):
    with db.tx() as c:
        row = c.execute('SELECT * FROM users WHERE username=%s AND active', (username,)).fetchone()
        # Spend the hash cost even for an unknown username.
        stored = row['password_hash'] if row else '0' * 32 + ':invalid'
        candidate = password_hash(password, stored.split(':')[0])
        if not row or not hmac.compare_digest(candidate, stored): raise DomainError('UNAUTHORIZED', 401)
        token = secrets.token_urlsafe(32)
        c.execute('INSERT INTO auth_tokens VALUES (%s,%s,%s)',
                  (hashlib.sha256(token.encode()).hexdigest(), row['id'], datetime.now(timezone.utc) + timedelta(hours=12)))
        return token


def authenticate(db, token):
    with db.tx() as c:
        row = c.execute('SELECT u.id FROM auth_tokens t JOIN users u ON u.id=t.user_id '
                        'WHERE t.token_hash=%s AND t.expires_at>now() AND u.active',
                        (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not row: raise DomainError('UNAUTHORIZED', 401)
        return row['id']
