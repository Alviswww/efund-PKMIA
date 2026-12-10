"""Explicit dual-source demo migration and read-only evaluation corpus inventory."""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from .config import ROOT, Settings
from .db import Database, DomainError
from .eval_fixtures import database_url
from .eval_runner import save
from .migrate import check_profile, migrate
from .model import Model
from .parsing import parse
from .retrieval_ablation import EmbedCache, infer_ext_metadata
from .seed_dataset import MANIFEST, PRODUCTS, PEERS, RULES
from .service import Service
from .worker import Worker

OUT = ROOT / 'artifacts/dual-source-20261210'
CASE_DIR = ROOT / 'services/backend/eval'
BASES = {PRODUCTS:'易方达基金资料', PEERS:'同业基金资料', RULES:'公募基金法规与规则'}
PRIVATE = '私募基金法规与规则'
EVAL_DB = 'pkmia_dual_20261210'


def manifest():
    rows=[]
    for name,base,folders,meta in MANIFEST:
        folders=tuple({'产品与费率':'费率资料','风险与上市公告':'临时公告'}.get(p,p) for p in folders)
        rows.append(dict(name=name,source='efund-data',kb=BASES[base],folders=folders,metadata=meta,
                         expected_error='EMPTY_TEXT' if name=='广发基金产品.docx' else None))
    names=[
        '104号《公开募集证券投资基金运作管理办法》.docx',
        '公开募集证券投资基金销售费用管理规定.pdf',
        '兴业上证科创板人工智能交易型开放式指数证券投资基金基金产品资料概要.pdf',
        '华泰柏瑞交易型货币市场基金 2025 年年度报告.pdf',
        '南方中证全指证券公司交易型开放式指数证券投资基金招募说明书.pdf',
        '易方达上证 50 交易型开放式指数证券投资基金 2025 年年度报告.pdf',
        '易方达上证 50 指数证券投资基金（LOF） 2025 年年度报告 .pdf',
        '易方达中证 500 交易型开放式指数证券投资基金 2023 年年度报告.pdf',
        '易方达中证 500 交易型开放式指数证券投资基金 2024 年年度报告.pdf',
        '易方达中证 500 交易型开放式指数证券投资基金 2025 年年度报告.pdf',
        '易方达中证卫星产业交易型开放式指数证券投资基金招募说明书.pdf',
        '易方达如意招享混合型基金中基金2025 年年度报告.pdf',
        '易方达沪深300自由现金流交易型开放式指数证券投资基金基金产品资料概要更新.pdf',
        '附件1：私募投资基金信息披露监督管理办法.pdf',
    ]
    for name in names:
        if '私募投资' in name: base,folders=PRIVATE,('信息披露',)
        elif '运作管理办法' in name: base,folders=BASES[RULES],('运作管理',)
        elif '销售费用管理规定' in name: base,folders=BASES[RULES],('销售费用',)
        else:
            base=BASES[PRODUCTS] if name.startswith('易方达') else BASES[PEERS]
            folders=('定期报告','年度报告') if '年度报告' in name else ('招募说明书',) if '招募说明书' in name else ('产品资料概要',)
        rows.append(dict(name=name,source='efund-data2',kb=base,folders=folders,
                         metadata=infer_ext_metadata(name),expected_error=None))
    return rows


def inventory(source_root):
    docs=[]; hashes=set()
    for spec in manifest():
        path=source_root/spec['source']/spec['name']
        if not path.is_file() or path.is_symlink(): raise ValueError('Missing or symlinked manifest file')
        data=path.read_bytes(); digest=hashlib.sha256(data).hexdigest()
        if digest in hashes: raise ValueError('Unexpected duplicate content in frozen union')
        hashes.add(digest)
        try: blocks=parse(data,path.suffix); error=None
        except DomainError as exc: blocks=[]; error=exc.code
        if error!=spec['expected_error']: raise ValueError(f'Unexpected parse status: {spec["name"]}/{error}')
        docs.append({**spec,'sha256':digest,'size':len(data),'blocks':blocks,'parse_error':error})
    return docs


def dump_database(path, name='pkmia'):
    if path.exists(): return
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.partial')
    with temporary.open('wb') as output:
        subprocess.run(['docker','compose','exec','-T','db','pg_dump','-U','pkmia_admin','-d',name,'-Fc'],
                       cwd=ROOT,stdout=output,stderr=subprocess.PIPE,check=True)
    if temporary.stat().st_size<1000: raise ValueError('Database backup unexpectedly small')
    temporary.replace(path); path.chmod(0o600)


class CachedEmbeddingModel:
    """Exact-text, exact-model cache; vector dimensions checked by EmbedCache unpacking."""
    def __init__(self,settings):
        self.model=Model(settings)
        # Copy historic cache before reuse; do not modify past experiment evidence.
        import shutil
        historical=ROOT/'artifacts/eval-retrieval/emb_cache.sqlite'
        target=OUT/'embeddings.sqlite'
        if not target.exists() and historical.exists(): shutil.copy2(historical,target)
        self.cache=EmbedCache(target,settings.embedding_model,settings.dimensions)

    async def embed(self,texts): return await self.cache.embed_many(self.model,texts)
    async def close(self): self.cache.close(); await self.model.close()


async def prepare(settings,source_root):
    if (OUT/'ingestion.json').exists():
        raise ValueError('Preparation already completed; refusing to clear demo sessions again')
    docs=inventory(source_root); OUT.mkdir(parents=True,exist_ok=True)
    save(OUT/'local-corpus.json',docs)
    dump_database(OUT/'before-migration.dump')
    db=Database(settings.database_url); db.open(); model=CachedEmbeddingModel(settings)
    service=Service(db,settings,model)
    try:
        check_profile(db,settings)
        subprocess.run(['docker','compose','stop','worker'],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
        with db.tx() as c:
            user=c.execute("SELECT id FROM users WHERE username=%s AND active",(os.getenv('PKMIA_DEMO_USERNAME','demo'),)).fetchone()['id']
            if c.execute("SELECT 1 FROM agent_runs r JOIN sessions s ON s.id=r.session_id WHERE s.owner_id=%s AND r.state='running'",(user,)).fetchone():
                raise ValueError('Demo has active runs; no migration performed')
            # Existing sessions were explicitly authorized for removal; preserve audit and source data.
            sessions=[r['id'] for r in c.execute('SELECT id FROM sessions WHERE owner_id=%s FOR UPDATE',(user,))]
            for ident in sessions:
                c.execute('DELETE FROM run_events WHERE run_id IN (SELECT id FROM agent_runs WHERE session_id=%s)',(ident,))
                c.execute('DELETE FROM agent_runs WHERE session_id=%s',(ident,))
                c.execute('DELETE FROM citations WHERE message_id IN (SELECT id FROM messages WHERE session_id=%s)',(ident,))
                c.execute('DELETE FROM messages WHERE session_id=%s',(ident,))
                c.execute('DELETE FROM sessions WHERE id=%s',(ident,)); service.audit(c,user,'delete_session',ident)
            # Avoid orphaned historical answer memories appearing in the refreshed demo.
            c.execute("UPDATE user_memories SET status='stale',stale_reason='DEMO_DATASET_REORGANIZED' WHERE owner_id=%s AND kind='verified_fact'",(user,))
            for before,after in BASES.items():
                old=c.execute('SELECT id FROM knowledge_bases WHERE owner_id=%s AND name=%s',(user,before)).fetchall()
                new=c.execute('SELECT id FROM knowledge_bases WHERE owner_id=%s AND name=%s',(user,after)).fetchall()
                if len(old)>1 or len(new)>1 or (old and new): raise ValueError('Ambiguous KB migration')
                if old: c.execute('UPDATE knowledge_bases SET name=%s WHERE id=%s',(after,old[0]['id']))
        bases={}; folders={}; uploaded=[]
        for spec in docs:
            name=spec['kb']
            if name not in bases:
                with db.tx() as c: row=c.execute('SELECT id FROM knowledge_bases WHERE owner_id=%s AND name=%s',(user,name)).fetchone()
                bases[name]=str(row['id']) if row else service.create_kb(user,name)['id']
            kb=bases[name]; parent=None
            for part in spec['folders']:
                key=(kb,parent,part)
                if key not in folders:
                    with db.tx() as c: row=c.execute('SELECT id FROM folders WHERE knowledge_base_id=%s AND parent_id IS NOT DISTINCT FROM %s::uuid AND name=%s',(kb,parent,part)).fetchone()
                    folders[key]=str(row['id']) if row else service.folder(user,kb,part,parent)['id']
                parent=folders[key]
            with db.tx() as c:
                existing=c.execute('SELECT d.id,d.current_version_id FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id WHERE k.owner_id=%s AND d.content_sha256=%s AND d.deleted_at IS NULL',(user,spec['sha256'])).fetchall()
            if len(existing)>1: raise ValueError('Unexpected cross-library duplicate')
            if existing:
                row=existing[0]; ident=str(row['id'])
                service.edit(user,ident,spec['name'],kb,parent)
            else:
                result=service.upload(user,kb,spec['name'],(source_root/spec['source']/spec['name']).read_bytes(),parent,spec['metadata'])
                ident=result['id']
            # Provenance is data; do not alter existing embedding-related metadata.
            with db.tx() as c:
                c.execute("UPDATE document_versions SET metadata=metadata || jsonb_build_object('source_dataset',%s::text) WHERE id=(SELECT current_version_id FROM documents WHERE id=%s)",(spec['source'],ident))
            uploaded.append((spec,ident))
        # Remove obsolete empty folders leaf-first, preserving all folders containing files.
        with db.tx() as c:
            for _ in range(5):
                c.execute('DELETE FROM folders f USING knowledge_bases k WHERE f.knowledge_base_id=k.id AND k.owner_id=%s AND NOT EXISTS(SELECT 1 FROM documents d WHERE d.folder_id=f.id AND d.deleted_at IS NULL) AND NOT EXISTS(SELECT 1 FROM folders child WHERE child.parent_id=f.id)',(user,))
        worker=Worker(db,settings,model)
        for _ in range(2400):
            with db.tx() as c:
                pending=c.execute("SELECT count(*) AS n FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id WHERE k.owner_id=%s AND d.status IN ('queued','processing')",(user,)).fetchone()['n']
            if not pending: break
            if not await worker.once(): await asyncio.sleep(1)
        report=[]
        with db.tx() as c:
            for spec,ident in uploaded:
                row=service.document(c,user,ident)
                counts=c.execute('SELECT (SELECT count(*) FROM source_blocks WHERE version_id=%s) AS blocks,(SELECT count(*) FROM chunks WHERE version_id=%s) AS chunks',(row['current_version_id'],row['current_version_id'])).fetchone()
                expected='failed' if spec['expected_error'] else 'ready'
                report.append(dict(name=spec['name'],kb=spec['kb'],status=row['status'],error=row['error_code'],id=ident,version=str(row['current_version_id']),**counts))
                if row['status']!=expected or row['error_code']!=spec['expected_error']: raise ValueError('Unexpected ingestion result')
        save(OUT/'ingestion.json',dict(documents=report,cache_hits=model.cache.hits,cache_misses=model.cache.misses,embedding_batches=model.cache.batches,removed_sessions=len(sessions)))
        dump_database(OUT/'frozen-union.dump')
        print(f'Prepared {len(report)} documents; {sum(r["status"]=="ready" for r in report)} ready; removed {len(sessions)} demo sessions',flush=True)
    finally:
        await model.close(); db.close()
        subprocess.run(['docker','compose','start','worker'],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)


def clone(settings):
    with psycopg.connect(settings.admin_url,autocommit=True) as c:
        exists=c.execute('SELECT 1 FROM pg_database WHERE datname=%s',(EVAL_DB,)).fetchone()
        if not exists: c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(EVAL_DB)))
    target=replace(settings,database_url=database_url(settings.database_url,EVAL_DB),admin_url=database_url(settings.admin_url,EVAL_DB))
    marker=OUT/'clone-ready.json'
    if not marker.exists():
        with (OUT/'frozen-union.dump').open('rb') as source:
            subprocess.run(['docker','compose','exec','-T','db','pg_restore','-U','pkmia_admin','-d',EVAL_DB,'--no-owner','--no-privileges'],cwd=ROOT,stdin=source,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
        migrate(target)
        save(marker,{'database':EVAL_DB,'backup_sha256':hashlib.sha256((OUT/'frozen-union.dump').read_bytes()).hexdigest()})
    return target


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--stage',choices=('inventory','prepare','clone'),required=True)
    parser.add_argument('--source-root',type=Path,default=Path('/Users/alvis/workspace/datasets'))
    args=parser.parse_args(); settings=Settings.load(); OUT.mkdir(parents=True,exist_ok=True)
    if args.stage=='inventory':
        docs=inventory(args.source_root); save(OUT/'local-corpus.json',docs)
        print(f'Inventory: {len(docs)} files, {sum(len(d["blocks"]) for d in docs)} blocks; no model calls')
    elif args.stage=='prepare': asyncio.run(prepare(settings,args.source_root))
    else: clone(settings); print('Isolated evaluation database ready')


if __name__=='__main__': main()
