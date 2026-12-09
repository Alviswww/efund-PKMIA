"""Local verification; restarts only this Compose database and restores to a new temporary DB."""
import hashlib
import argparse
import json
import subprocess
import zipfile
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg import sql
from .config import Settings,ROOT
from .migrate import migrate

TABLES=('users','auth_tokens','knowledge_bases','folders','embedding_profiles','documents','document_versions',
        'source_blocks','chunks','ingestion_jobs','sessions','messages','agent_runs','citations','run_events','audit_events')


def snapshot(url):
    with psycopg.connect(url) as c:
        result={}
        for table in TABLES:
            rows=c.execute(sql.SQL('SELECT to_jsonb(t)::text FROM {} t ORDER BY to_jsonb(t)::text').format(sql.Identifier(table))).fetchall()
            result[table]={'count':len(rows),'sha256':hashlib.sha256('\n'.join(r[0] for r in rows).encode()).hexdigest()}
        return result


def docker(*args,input=None):
    return subprocess.run(['/usr/local/bin/docker','compose',*args],cwd=ROOT,input=input,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True).stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,default=ROOT/'artifacts')
    args=parser.parse_args(); args.output_dir.mkdir(parents=True,exist_ok=True)
    s=Settings.load(); before=snapshot(s.database_url); name='pkmia_restore_'+uuid4().hex
    report={}; backup=args.output_dir/'d1b-backup.dump'; files=args.output_dir/'d1b-files.zip'
    dump=docker('exec','-T','db','pg_dump','-U','pkmia_admin','-d','pkmia','--format=custom')
    backup.write_bytes(dump); backup.chmod(0o600)
    with psycopg.connect(s.admin_url) as c:
        keys=[r[0] for r in c.execute('SELECT storage_key FROM documents WHERE deleted_at IS NULL').fetchall()]
    hashes={k:hashlib.sha256((s.storage/k).read_bytes()).hexdigest() for k in keys}
    with zipfile.ZipFile(files,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for key in keys:z.write(s.storage/key,arcname=key)
    files.chmod(0o600)
    with zipfile.ZipFile(files) as z:
        report['fileArchiveRecoverable']=all(hashlib.sha256(z.read(k)).hexdigest()==v for k,v in hashes.items())
    docker('restart','db'); docker('up','-d','--wait','db')
    report['containerRestartPreservesRows']=snapshot(s.database_url)==before
    report['containerRestartPreservesFiles']=all(hashlib.sha256((s.storage/k).read_bytes()).hexdigest()==v for k,v in hashes.items())
    migrate(s); report['migrationReplay']=snapshot(s.database_url)==before
    with psycopg.connect(s.admin_url,autocommit=True) as c:
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        docker('exec','-T','db','pg_restore','-U','pkmia_admin','--no-owner','--no-acl','-d',name,input=dump)
        restored_url=s.admin_url.rsplit('/',1)[0]+'/'+name
        report['databaseBackupRestore']=snapshot(restored_url)==before
    finally:
        with psycopg.connect(s.admin_url,autocommit=True) as c:
            c.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
    report['tableSnapshots']=before
    report['status']='passed' if all(v for k,v in report.items() if k!='tableSnapshots') else 'failed'
    (args.output_dir/'d1b-persistence.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    if report['status']!='passed':raise SystemExit(1)


if __name__=='__main__':main()
