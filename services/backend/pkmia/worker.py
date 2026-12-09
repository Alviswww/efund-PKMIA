import asyncio
from uuid import uuid4
from psycopg.types.json import Jsonb
from .db import DomainError, Database
from .config import Settings
from .model import Model
from .migrate import check_profile
from .parsing import parse, chunks
from .memory import invalidate_for_document
from .retrieval import build_search_lexemes
from .service import vector_literal


class Worker:
    def __init__(self, db, settings, model):
        self.db,self.s,self.model=db,settings,model

    def claim(self):
        with self.db.tx() as c:
            # Document-first lock order matches delete/retry/publish; jobs skip locked as well.
            row=c.execute("""SELECT d.id AS document_id,d.storage_key,d.name,v.id AS version_id,v.metadata,j.id AS job_id
                FROM documents d JOIN document_versions v ON v.id=d.current_version_id
                JOIN ingestion_jobs j ON j.version_id=v.id
                WHERE d.deleted_at IS NULL AND ((j.state='queued' AND j.available_at<=now())
                    OR (j.state='running' AND j.lease_until<now()))
                ORDER BY j.available_at FOR UPDATE OF d,j SKIP LOCKED LIMIT 1""").fetchone()
            if not row: return None
            token=uuid4()
            job=c.execute("UPDATE ingestion_jobs SET state='running',attempts=attempts+1,claim_token=%s,"
                "lease_until=now()+interval '180 seconds' WHERE id=%s RETURNING attempts",(token,row['job_id'])).fetchone()
            if job['attempts']>3:
                c.execute("UPDATE ingestion_jobs SET state='failed',last_error_code='ATTEMPTS_EXHAUSTED' WHERE id=%s",(row['job_id'],))
                c.execute("UPDATE documents SET status='failed' WHERE id=%s",(row['document_id'],))
                c.execute("UPDATE document_versions SET error_code='ATTEMPTS_EXHAUSTED' WHERE id=%s",(row['version_id'],))
                return None
            c.execute("UPDATE documents SET status='processing' WHERE id=%s",(row['document_id'],))
            return {**row,'claim_token':token}

    def locked_claim(self,c,job):
        doc=c.execute('SELECT * FROM documents WHERE id=%s FOR UPDATE',(job['document_id'],)).fetchone()
        claim=c.execute("SELECT * FROM ingestion_jobs WHERE id=%s AND state='running' AND claim_token=%s "
                        'AND lease_until>now() FOR UPDATE',(job['job_id'],job['claim_token'])).fetchone()
        return bool(claim and doc and not doc['deleted_at'] and doc['current_version_id']==job['version_id'])

    def renew(self,job):
        with self.db.tx() as c:
            if not self.locked_claim(c,job): raise DomainError('STALE_CLAIM')
            c.execute("UPDATE ingestion_jobs SET lease_until=now()+interval '180 seconds' WHERE id=%s",(job['job_id'],))

    def publish(self,job,blocks,parts,vectors):
        with self.db.tx() as c:
            if not self.locked_claim(c,job): return False
            for table in ('chunks','source_blocks'):
                c.execute(f'DELETE FROM {table} WHERE version_id=%s',(job['version_id'],))
            for i,b in enumerate(blocks):
                c.execute('INSERT INTO source_blocks VALUES (%s,%s,%s,%s,%s,%s)',
                          (uuid4(),job['version_id'],i,b['block_type'],b['text'],Jsonb(b['locator'])))
            for p,v in zip(parts,vectors,strict=True):
                c.execute("INSERT INTO chunks VALUES (%s,%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s::vector)",
                    (uuid4(),job['version_id'],p['ordinal'],p['start_block'],p['end_block'],p['text'],p['retrieval_text'],
                     build_search_lexemes(p['retrieval_text']),vector_literal(v)))
            c.execute("UPDATE documents SET status='ready' WHERE id=%s",(job['document_id'],))
            c.execute("UPDATE ingestion_jobs SET state='done',claim_token=NULL,lease_until=NULL WHERE id=%s",(job['job_id'],))
            c.execute('UPDATE document_versions SET error_code=NULL WHERE id=%s',(job['version_id'],))
            invalidate_for_document(c,job['document_id'],'VERSION_UPDATED',keep_version_id=job['version_id'])
        return True

    def fail(self,job,code):
        with self.db.tx() as c:
            if not self.locked_claim(c,job): return
            c.execute("UPDATE documents SET status='failed' WHERE id=%s",(job['document_id'],))
            c.execute("UPDATE ingestion_jobs SET state='failed',last_error_code=%s WHERE id=%s",(code,job['job_id']))
            c.execute('UPDATE document_versions SET error_code=%s WHERE id=%s',(code,job['version_id']))

    async def once(self):
        job=self.claim()
        if not job: return False
        try:
            path=self.s.storage/job['storage_key']
            blocks=await asyncio.to_thread(parse,path.read_bytes(),path.suffix)
            parts=chunks(blocks,job['name'],job['metadata'])
            vectors=[]
            for start in range(0,len(parts),16):
                self.renew(job)
                vectors.extend(await self.model.embed([p['retrieval_text'] for p in parts[start:start+16]]))
            self.publish(job,blocks,parts,vectors)
        except Exception as e:
            self.fail(job,e.code if isinstance(e,DomainError) else 'INGESTION_FAILED')
        return True


async def main():
    settings=Settings.load(); db=Database(settings.database_url); db.open(); model=Model(settings)
    check_profile(db,settings)
    worker=Worker(db,settings,model)
    try:
        while True:
            if not await worker.once(): await asyncio.sleep(1)
    finally:
        await model.close(); db.close()


if __name__=='__main__': asyncio.run(main())
