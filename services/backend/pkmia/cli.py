import argparse
import os
import getpass
import logging
import sys
from .config import Settings
from .db import Database, DomainError
from .auth import seed_user, login


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('command',choices=['seed','mcp-token'])
    parser.add_argument('--username')
    args=parser.parse_args()
    if args.command=='mcp-token' and not args.username: parser.error('--username is required')
    if args.command=='mcp-token': logging.getLogger('psycopg.pool').disabled=True
    settings=Settings.load(); db=Database(settings.database_url); db.open()
    try:
        if args.command=='mcp-token':
            try:
                password=getpass.getpass('Password: ') if sys.stdin.isatty() else sys.stdin.readline().rstrip('\r\n')
                token=login(db,args.username,password)
            except DomainError:
                print('UNAUTHORIZED',file=sys.stderr)
                raise SystemExit(1) from None
            print(token)
            return
        seed_user(db,os.environ.get('PKMIA_DEMO_USERNAME','demo'),os.environ['PKMIA_DEMO_PASSWORD'])
        seed_user(db,os.environ.get('PKMIA_SECOND_USERNAME','demo2'),os.environ['PKMIA_SECOND_PASSWORD'])
    finally: db.close()
    print('Demo users ready; existing passwords preserved')


if __name__=='__main__':
    try: main()
    except Exception:
        print('PKMIA CLI failed',file=sys.stderr)
        raise SystemExit(1) from None
