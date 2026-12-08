import argparse
import os
from .config import Settings
from .db import Database
from .auth import seed_user


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('command',choices=['seed'])
    parser.parse_args()
    settings=Settings.load(); db=Database(settings.database_url); db.open()
    try:
        seed_user(db,os.environ.get('PKMIA_DEMO_USERNAME','demo'),os.environ['PKMIA_DEMO_PASSWORD'])
        seed_user(db,os.environ.get('PKMIA_SECOND_USERNAME','demo2'),os.environ['PKMIA_SECOND_PASSWORD'])
    finally: db.close()
    print('Demo users ready; existing passwords preserved')


if __name__=='__main__': main()
