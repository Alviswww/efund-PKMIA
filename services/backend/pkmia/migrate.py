import hashlib
import os
from pathlib import Path
import psycopg
from psycopg import sql
from .config import Settings


def profile(settings):
    return hashlib.sha256(f'{settings.embedding_model}:{settings.dimensions}:prefix-v1'.encode()).hexdigest()


def check_profile(db, settings):
    with db.tx() as c:
        rows = c.execute('SELECT id FROM embedding_profiles').fetchall()
        if len(rows) != 1 or rows[0]['id'] != profile(settings):
            raise ValueError('Embedding profile mismatch; explicit rebuild required')


def migrate(settings):
    if not 1 <= settings.dimensions <= 16000 or not settings.embedding_model:
        raise ValueError('Embedding profile required')
    password = os.environ['PKMIA_APP_DB_PASSWORD']
    with psycopg.connect(settings.admin_url) as conn:
        conn.execute('SELECT pg_advisory_xact_lock(7820101)')
        conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, checksum text NOT NULL)')
        source = (Path(__file__).resolve().parents[1] / 'migrations/001_initial.sql').read_text().replace('__DIMENSIONS__', str(settings.dimensions))
        checksum = hashlib.sha256(source.encode()).hexdigest()
        old = conn.execute("SELECT checksum FROM schema_migrations WHERE version='001'").fetchone()
        if old and old[0] != checksum:
            raise ValueError('Migration checksum mismatch; explicit rebuild required')
        if not old:
            conn.execute(source)
            conn.execute("INSERT INTO schema_migrations VALUES ('001',%s)", (checksum,))
        for path in sorted((Path(__file__).resolve().parents[1] / 'migrations').glob('*.sql')):
            version=path.stem.split('_')[0]
            if version=='001': continue
            source=path.read_text()
            checksum=hashlib.sha256(source.encode()).hexdigest()
            old=conn.execute('SELECT checksum FROM schema_migrations WHERE version=%s',(version,)).fetchone()
            if old and old[0]!=checksum: raise ValueError('Migration checksum mismatch; explicit rebuild required')
            if not old:
                conn.execute(source)
                conn.execute('INSERT INTO schema_migrations VALUES (%s,%s)',(version,checksum))
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='pkmia_app'").fetchone():
            conn.execute('CREATE ROLE pkmia_app LOGIN NOSUPERUSER NOBYPASSRLS')
        conn.execute(sql.SQL('ALTER ROLE pkmia_app PASSWORD {}').format(sql.Literal(password)))
        conn.execute('GRANT USAGE ON SCHEMA public TO pkmia_app')
        conn.execute('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO pkmia_app')
        conn.execute('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO pkmia_app')
        conn.execute('REVOKE ALL ON schema_migrations FROM pkmia_app')
        existing = conn.execute('SELECT id FROM embedding_profiles').fetchall()
        if existing and any(x[0] != profile(settings) for x in existing):
            raise ValueError('Embedding profile mismatch; explicit rebuild required')
        conn.execute('INSERT INTO embedding_profiles VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                     (profile(settings), settings.embedding_model, settings.dimensions, 'prefix-v1'))


if __name__ == '__main__':
    migrate(Settings.load())
    print('Migration applied')
