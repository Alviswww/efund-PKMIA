import hashlib
import json
from pathlib import Path
from uuid import uuid4
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from .db import DomainError
from .migrate import profile
from .parsing import MAX_BYTES, PARSER_VERSION
from .memory import invalidate_for_document
from .retrieval import BM25Index, entity_alignment_bonus, extract_financial_entities, tokenize_terms


def vector_literal(vector):
    return '[' + ','.join(str(float(x)) for x in vector) + ']'


class Service:
    def __init__(self, db, settings, model):
        self.db, self.s, self.model = db, settings, model
        settings.storage.mkdir(parents=True, exist_ok=True)

    def authorize(self, c, user, ids):
        if not ids or len(ids) > 20: raise DomainError('INVALID_SCOPE')
        rows = c.execute('SELECT id FROM knowledge_bases WHERE owner_id=%s AND id=ANY(%s::uuid[])', (user, ids)).fetchall()
        if {str(r['id']) for r in rows} != {str(i) for i in ids}: raise DomainError('NOT_FOUND', 404)

    def document(self, c, user, document, scope=None, lock=False):
        row = c.execute('SELECT d.*,v.metadata,v.version_no,v.error_code FROM documents d '
            'JOIN knowledge_bases k ON k.id=d.knowledge_base_id '
            'LEFT JOIN document_versions v ON v.id=d.current_version_id '
            'WHERE d.id=%s AND k.owner_id=%s AND d.deleted_at IS NULL' + (' FOR UPDATE OF d' if lock else ''),
            (document, user)).fetchone()
        if not row or (scope is not None and str(row['knowledge_base_id']) not in set(map(str, scope))):
            raise DomainError('NOT_FOUND', 404)
        return row

    def audit(self, c, user, action, resource, version=None):
        c.execute('INSERT INTO audit_events(actor_id,action,resource_id,version_id,result) VALUES (%s,%s,%s,%s,%s)',
                  (user, action, resource, version, 'ok'))

    def create_kb(self, user, name):
        kb = uuid4()
        with self.db.tx() as c:
            c.execute('INSERT INTO knowledge_bases VALUES (%s,%s,%s)', (kb, user, name))
        return {'id': str(kb), 'name': name}

    def folder(self, user, kb, name, parent=None):
        ident = uuid4()
        with self.db.tx() as c:
            self.authorize(c, user, [kb])
            if parent and not c.execute('SELECT 1 FROM folders WHERE id=%s AND knowledge_base_id=%s', (parent, kb)).fetchone():
                raise DomainError('NOT_FOUND', 404)
            c.execute('INSERT INTO folders VALUES (%s,%s,%s,%s)', (ident, kb, parent, name))
        return {'id': str(ident)}

    def move_folder(self, user, ident, parent, name):
        with self.db.tx() as c:
            row = c.execute('SELECT f.* FROM folders f JOIN knowledge_bases k ON k.id=f.knowledge_base_id '
                            'WHERE f.id=%s AND k.owner_id=%s', (ident, user)).fetchone()
            if not row: raise DomainError('NOT_FOUND', 404)
            # Serialize tree edits within this knowledge base.
            c.execute('SELECT id FROM knowledge_bases WHERE id=%s FOR UPDATE', (row['knowledge_base_id'],))
            if parent:
                ancestors = c.execute('WITH RECURSIVE a AS (SELECT id,parent_id FROM folders WHERE id=%s AND knowledge_base_id=%s '
                    'UNION ALL SELECT f.id,f.parent_id FROM folders f JOIN a ON f.id=a.parent_id) SELECT id FROM a',
                    (parent, row['knowledge_base_id'])).fetchall()
                if not ancestors: raise DomainError('NOT_FOUND', 404)
                if str(ident) in {str(x['id']) for x in ancestors}: raise DomainError('FOLDER_CYCLE', 409)
            c.execute('UPDATE folders SET parent_id=%s,name=%s WHERE id=%s', (parent, name, ident))
        return {'id': str(ident)}

    def upload(self, user, kb, name, data, folder=None, metadata=None):
        suffix = Path(name).suffix.lower()
        if suffix not in ('.pdf', '.docx', '.txt'): raise DomainError('UNSUPPORTED_FORMAT', 415)
        if not data or len(data) > MAX_BYTES: raise DomainError('FILE_SIZE', 413)
        ident, version, job = uuid4(), uuid4(), uuid4()
        digest = hashlib.sha256(data).hexdigest()
        storage_key = str(ident) + suffix
        path = self.s.storage / storage_key
        try:
            with self.db.tx() as c:
                self.authorize(c, user, [kb])
                if folder and not c.execute('SELECT 1 FROM folders WHERE id=%s AND knowledge_base_id=%s', (folder, kb)).fetchone():
                    raise DomainError('NOT_FOUND', 404)
                existing = c.execute('SELECT id,status FROM documents WHERE knowledge_base_id=%s AND content_sha256=%s AND deleted_at IS NULL',
                                     (kb, digest)).fetchone()
                if existing: return {'id': str(existing['id']), 'status': existing['status'], 'deduplicated': True}
                path.write_bytes(data)
                c.execute('INSERT INTO documents(id,knowledge_base_id,folder_id,name,content_sha256,storage_key,media_type,size_bytes,status) '
                          'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)', (ident,kb,folder,name,digest,storage_key,suffix,len(data),'queued'))
                c.execute('INSERT INTO document_versions VALUES (%s,%s,1,%s,%s,%s,NULL)',
                          (version,ident,PARSER_VERSION,profile(self.s),Jsonb(metadata or {})))
                c.execute('UPDATE documents SET current_version_id=%s WHERE id=%s', (version,ident))
                c.execute("INSERT INTO ingestion_jobs(id,version_id,state) VALUES (%s,%s,'queued')", (job,version))
                self.audit(c,user,'upload',ident,version)
            return {'id':str(ident),'status':'queued','deduplicated':False}
        except UniqueViolation:
            path.unlink(missing_ok=True)
            # Concurrent identical upload won the unique constraint.
            with self.db.tx() as c:
                self.authorize(c,user,[kb])
                row = c.execute('SELECT id,status FROM documents WHERE knowledge_base_id=%s AND content_sha256=%s AND deleted_at IS NULL', (kb,digest)).fetchone()
                if row: return {'id':str(row['id']),'status':row['status'],'deduplicated':True}
            raise DomainError('CONFLICT',409) from None
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def files(self, user, kb):
        with self.db.tx() as c:
            self.authorize(c,user,[kb])
            rows = c.execute('SELECT d.id,d.name,d.status,d.folder_id,v.id AS version_id,v.version_no,v.error_code,v.metadata,d.size_bytes,d.media_type '
                'FROM documents d JOIN document_versions v ON v.id=d.current_version_id '
                'WHERE d.knowledge_base_id=%s AND d.deleted_at IS NULL ORDER BY d.id LIMIT 101', (kb,)).fetchall()
            if len(rows)>100: raise DomainError('OUTPUT_LIMIT')
            return {'files':rows}

    def edit(self,user,ident,name,kb,folder):
        try:
            with self.db.tx() as c:
                row=self.document(c,user,ident,lock=True)
                self.authorize(c,user,[kb])
                if folder and not c.execute('SELECT 1 FROM folders WHERE id=%s AND knowledge_base_id=%s',(folder,kb)).fetchone():
                    raise DomainError('NOT_FOUND',404)
                c.execute('UPDATE documents SET name=%s,knowledge_base_id=%s,folder_id=%s WHERE id=%s',(name,kb,folder,ident))
                self.audit(c,user,'edit',ident,row['current_version_id'])
        except UniqueViolation: raise DomainError('DUPLICATE_IN_TARGET',409) from None
        return {'id':str(ident)}

    def delete(self,user,ident):
        with self.db.tx() as c:
            # Include tombstones so retries still clean up a file after a previous crash.
            row=c.execute('SELECT d.* FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id '
                          'WHERE d.id=%s AND k.owner_id=%s FOR UPDATE OF d',(ident,user)).fetchone()
            if not row: raise DomainError('NOT_FOUND',404)
            c.execute("UPDATE documents SET deleted_at=coalesce(deleted_at,now()),status='deleted' WHERE id=%s",(ident,))
            c.execute("UPDATE ingestion_jobs SET state='cancelled',claim_token=NULL WHERE version_id IN "
                      '(SELECT id FROM document_versions WHERE document_id=%s)',(ident,))
            for table in ('chunks','source_blocks'):
                c.execute(f'DELETE FROM {table} WHERE version_id IN (SELECT id FROM document_versions WHERE document_id=%s)',(ident,))
            invalidate_for_document(c,ident,'DOCUMENT_DELETED')
            self.audit(c,user,'delete',ident,row['current_version_id'])
        (self.s.storage/row['storage_key']).unlink(missing_ok=True)
        return {'id':str(ident),'status':'deleted'}

    def retry(self,user,ident):
        with self.db.tx() as c:
            row=self.document(c,user,ident,lock=True)
            if row['status']!='failed': raise DomainError('INVALID_STATE',409)
            c.execute("INSERT INTO ingestion_jobs(id,version_id,state) VALUES (%s,%s,'queued')",(uuid4(),row['current_version_id']))
            c.execute("UPDATE documents SET status='queued' WHERE id=%s",(ident,))
            c.execute('UPDATE document_versions SET error_code=NULL WHERE id=%s',(row['current_version_id'],))
        return {'status':'queued'}

    def read(self,user,ident,start,maximum,scope):
        with self.db.tx() as c:
            row=self.document(c,user,ident,scope)
            if row['status']!='ready': raise DomainError('NOT_READY',409)
            blocks=c.execute('SELECT id,ordinal,block_type,text,locator FROM source_blocks WHERE version_id=%s '
                             'AND ordinal>=%s ORDER BY ordinal LIMIT %s',(row['current_version_id'],start,maximum+1)).fetchall()
            selected=[]
            for block in blocks[:maximum]:
                if len(json.dumps(selected+[block],default=str,ensure_ascii=False))>9500: break
                selected.append(block)
            return {'documentId':str(row['id']),'name':row['name'],'versionId':str(row['current_version_id']),
                    'blocks':selected,'nextBlock':selected[-1]['ordinal']+1 if selected and len(blocks)>len(selected) else None}

    async def search(self,user,ids,query,top):
        with self.db.tx() as c: self.authorize(c,user,ids)
        vector=(await self.model.embed([query]))[0]
        # Safe OR-ed tsquery over CJK bigrams/trigrams + alphanumeric/entity tokens for PG GIN FTS.
        q_tokens=list(dict.fromkeys(t for t in tokenize_terms(query) if t.replace('_','').replace('.','').replace('-','').isalnum()))[:32]
        or_tsquery=' | '.join(f"'{t.replace(chr(39), '')}'" for t in q_tokens) if q_tokens else ''
        ilike_pat='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        with self.db.tx() as c:
            self.authorize(c,user,ids)
            if or_tsquery:
                candidates=c.execute('''WITH allowed AS MATERIALIZED (
                    SELECT ch.*,d.id AS document_id,d.name,v.version_no,b.id AS block_id,b.locator
                    FROM chunks ch JOIN document_versions v ON v.id=ch.version_id
                    JOIN documents d ON d.current_version_id=v.id JOIN knowledge_bases k ON k.id=d.knowledge_base_id
                    JOIN source_blocks b ON b.version_id=v.id AND b.ordinal=ch.start_block
                    WHERE k.owner_id=%s AND k.id=ANY(%s::uuid[]) AND d.deleted_at IS NULL AND d.status='ready'
                    ), dense AS (SELECT id,row_number() OVER(ORDER BY embedding <=> %s::vector,id) AS dr FROM allowed
                        ORDER BY embedding <=> %s::vector,id LIMIT 50),
                    keyword AS (SELECT id,row_number() OVER(ORDER BY
                        ts_rank_cd(search_vector,to_tsquery('simple',%s)) DESC,similarity(retrieval_text,%s) DESC,id) AS kr
                        FROM allowed WHERE search_vector @@ to_tsquery('simple',%s)
                        OR retrieval_text ILIKE %s OR similarity(retrieval_text,%s)>0.01
                        ORDER BY ts_rank_cd(search_vector,to_tsquery('simple',%s)) DESC,similarity(retrieval_text,%s) DESC,id LIMIT 50),
                    merged AS (SELECT coalesce(d.id,k.id) AS id,d.dr,k.kr FROM dense d FULL OUTER JOIN keyword k ON d.id=k.id)
                    SELECT a.id,a.document_id,a.name,a.version_id,a.version_no,a.block_id,a.locator,
                           a.start_block,a.end_block,a.text,a.retrieval_text,m.dr,m.kr
                    FROM merged m JOIN allowed a ON a.id=m.id''',
                    (user,ids,vector_literal(vector),vector_literal(vector),or_tsquery,query,or_tsquery,
                     ilike_pat,query,or_tsquery,query)).fetchall()
            else:
                candidates=c.execute('''WITH allowed AS MATERIALIZED (
                    SELECT ch.*,d.id AS document_id,d.name,v.version_no,b.id AS block_id,b.locator
                    FROM chunks ch JOIN document_versions v ON v.id=ch.version_id
                    JOIN documents d ON d.current_version_id=v.id JOIN knowledge_bases k ON k.id=d.knowledge_base_id
                    JOIN source_blocks b ON b.version_id=v.id AND b.ordinal=ch.start_block
                    WHERE k.owner_id=%s AND k.id=ANY(%s::uuid[]) AND d.deleted_at IS NULL AND d.status='ready'
                    ), dense AS (SELECT id,row_number() OVER(ORDER BY embedding <=> %s::vector,id) AS dr FROM allowed
                        ORDER BY embedding <=> %s::vector,id LIMIT 50)
                    SELECT a.id,a.document_id,a.name,a.version_id,a.version_no,a.block_id,a.locator,
                           a.start_block,a.end_block,a.text,a.retrieval_text,d.dr,NULL::bigint AS kr
                    FROM dense d JOIN allowed a ON a.id=d.id''',
                    (user,ids,vector_literal(vector),vector_literal(vector))).fetchall()
        if not candidates:
            return {'chunks':[],'scoreType':'rrf'}
        # Lexical-dominant hybrid fusion (CJK BM25 + financial entity alignment + dense RRF)
        bm25_scores=BM25Index([r['retrieval_text'] for r in candidates]).score_all(query)
        bm25_order={idx:rank for rank,idx in enumerate(
            sorted([i for i,sc in enumerate(bm25_scores) if sc>0],key=lambda i:bm25_scores[i],reverse=True),1)}
        q_entities=extract_financial_entities(query)
        rescored=[]
        for i,r in enumerate(candidates):
            score=0.0
            if r['dr'] is not None: score+=0.20/(45.0+r['dr'])
            br=bm25_order.get(i)
            if br is not None: score+=0.80/(45.0+br)
            elif r['kr'] is not None: score+=0.40/(45.0+r['kr'])
            score+=entity_alignment_bonus(q_entities,extract_financial_entities(r['retrieval_text']))
            rescored.append((score,r))
        rescored.sort(key=lambda x:(x[0],str(x[1]['id'])),reverse=True)
        seen_spans=set(); seen_text=set(); results=[]
        for score,r in rescored:
            span=(r['document_id'],r['start_block'],r['end_block'])
            tkey=hashlib.sha256(r['text'].encode()).hexdigest()
            if span in seen_spans or tkey in seen_text: continue
            seen_spans.add(span); seen_text.add(tkey)
            results.append({
                'id':r['id'],'document_id':r['document_id'],'name':r['name'],'version_id':r['version_id'],
                'version_no':r['version_no'],'block_id':r['block_id'],'locator':r['locator'],
                'text':r['text'],'score':round(score,6),
            })
            if len(results)>=top: break
        return {'chunks':results,'scoreType':'rrf'}
