"""Container-only DB routing; passwords are encoded rather than interpolated into URLs."""
import os
import sys
from urllib.parse import quote


def configure():
    for variable, user, password in (
        ('PKMIA_DATABASE_URL', 'pkmia_app', 'PKMIA_APP_DB_PASSWORD'),
        ('PKMIA_ADMIN_DATABASE_URL', 'pkmia_admin', 'PKMIA_DB_PASSWORD'),
    ):
        os.environ[variable] = f'postgresql://{user}:{quote(os.environ[password], safe="")}@db:5432/pkmia'
    os.environ['PKMIA_STORAGE_DIR'] = '/data/files'


def main():
    configure()
    command = sys.argv[1] if len(sys.argv) == 2 else ''
    if command == 'migrate':
        from .config import Settings
        from .migrate import migrate
        from .cli import main as cli
        migrate(Settings.load())
        sys.argv = ['pkmia.cli', 'seed']; cli()
    elif command in ('api', 'worker'):
        args = ['-m', 'uvicorn', 'pkmia.api:app', '--host', '0.0.0.0', '--port', '8000', '--no-access-log'] if command == 'api' else ['-m', 'pkmia.worker']
        os.execv(sys.executable, [sys.executable, *args])
    else:
        raise SystemExit('Expected migrate, api or worker')


if __name__ == '__main__':
    main()
