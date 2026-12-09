import json
from contextlib import asynccontextmanager, aclosing
from uuid import UUID,uuid4
from typing import Annotated
from fastapi import FastAPI, Depends, Header, UploadFile, File, Form, Query
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from .config import Settings
from .db import Database,DomainError
from .model import Model,supports_thinking
from .migrate import check_profile
from .service import Service
from .runtime import Runtime
from .auth import authenticate,login
from .memory import create_preference, delete_memory, list_memories
from .parsing import MAX_BYTES


class Body(BaseModel): model_config=ConfigDict(extra='forbid')
class Login(Body):
    username:str=Field(min_length=1,max_length=80)
    password:str=Field(min_length=1,max_length=200)
class Named(Body): name:str=Field(min_length=1,max_length=255)
class Folder(Named): parentId:UUID|None=None
class Edit(Named):
    knowledgeBaseId:UUID
    folderId:UUID|None=None
class Ask(Body):
    question:str=Field(min_length=1,max_length=8000)
    knowledgeBaseIds:list[UUID]=Field(min_length=1,max_length=20)
    thinkingEnabled:bool=Field(default=False,strict=True)
class MemoryCreate(Body):
    content:str=Field(min_length=1,max_length=400)


def create_app(settings=None,model=None):
    settings=settings or Settings.load()
    db=Database(settings.database_url)
    model=model or Model(settings)
    service=Service(db,settings,model); runtime=Runtime(service)

    @asynccontextmanager
    async def lifespan(app):
        db.open()
        check_profile(db,settings)
        try: yield
        finally:
            await model.close(); db.close()
    app=FastAPI(title='PKMIA API',lifespan=lifespan)
    app.state.service=service

    @app.exception_handler(DomainError)
    async def domain_error(request,e): return JSONResponse({'error':{'code':e.code}},status_code=e.status)

    @app.exception_handler(Exception)
    async def unexpected(request,e): return JSONResponse({'error':{'code':'INTERNAL_ERROR'}},status_code=500)

    def user(authorization:Annotated[str|None,Header()]=None):
        if not authorization or not authorization.startswith('Bearer '): raise DomainError('UNAUTHORIZED',401)
        return authenticate(db,authorization[7:])
    User=Annotated[UUID,Depends(user)]

    @app.get('/health')
    def health():
        with db.tx() as c: c.execute('SELECT 1')
        return {'status':'ok'}

    @app.post('/auth/login')
    def sign_in(body:Login): return {'access_token':login(db,body.username,body.password),'token_type':'bearer'}

    @app.get('/model-capabilities')
    def model_capabilities(u:User):
        return {'thinkingToggle':supports_thinking(settings.chat_model)}

    @app.get('/auth/me')
    def me(u:User):
        with db.tx() as c: return c.execute('SELECT id,username FROM users WHERE id=%s',(u,)).fetchone()

    @app.get('/knowledge-bases')
    def knowledge_bases(u:User):
        with db.tx() as c: return c.execute('SELECT id,name FROM knowledge_bases WHERE owner_id=%s ORDER BY id',(u,)).fetchall()

    @app.post('/knowledge-bases',status_code=201)
    def create_kb(body:Named,u:User): return service.create_kb(u,body.name)

    @app.get('/knowledge-bases/{kb}/folders')
    def folders(kb:UUID,u:User):
        with db.tx() as c:
            service.authorize(c,u,[kb])
            return c.execute('SELECT id,parent_id,name FROM folders WHERE knowledge_base_id=%s ORDER BY id',(kb,)).fetchall()

    @app.post('/knowledge-bases/{kb}/folders',status_code=201)
    def create_folder(kb:UUID,body:Folder,u:User): return service.folder(u,kb,body.name,body.parentId)

    @app.patch('/folders/{ident}')
    def move_folder(ident:UUID,body:Folder,u:User): return service.move_folder(u,ident,body.parentId,body.name)

    @app.post('/knowledge-bases/{kb}/documents',status_code=202)
    async def upload(kb:UUID,u:User,file:UploadFile=File(),folderId:UUID|None=Form(None),metadata:str=Form('{}')):
        data=await file.read(MAX_BYTES+1)
        try: meta=json.loads(metadata)
        except ValueError: raise DomainError('INVALID_METADATA') from None
        if not isinstance(meta,dict) or set(meta)-{'fund_code','share_class','report_period','source_url','published_at'} or any(not isinstance(v,str) or len(v)>2000 for v in meta.values()):
            raise DomainError('INVALID_METADATA')
        return service.upload(u,kb,file.filename or 'unnamed',data,folderId,meta)

    @app.get('/knowledge-bases/{kb}/documents')
    def files(kb:UUID,u:User): return service.files(u,kb)

    @app.get('/documents/{ident}')
    def document(ident:UUID,u:User):
        with db.tx() as c:
            r=service.document(c,u,ident)
            return {k:r[k] for k in ('id','name','status','knowledge_base_id','folder_id','current_version_id','error_code','metadata')}

    @app.patch('/documents/{ident}')
    def edit(ident:UUID,body:Edit,u:User): return service.edit(u,ident,body.name,body.knowledgeBaseId,body.folderId)

    @app.delete('/documents/{ident}')
    def delete(ident:UUID,u:User): return service.delete(u,ident)

    @app.post('/documents/{ident}/retry')
    def retry(ident:UUID,u:User): return service.retry(u,ident)

    @app.get('/documents/{ident}/blocks')
    def blocks(ident:UUID,u:User,startBlock:int=Query(0,ge=0),maxBlocks:int=Query(20,ge=1,le=20)):
        with db.tx() as c: r=service.document(c,u,ident)
        return service.read(u,ident,startBlock,maxBlocks,[r['knowledge_base_id']])

    @app.get('/search')
    async def search(u:User,query:str=Query(min_length=1,max_length=2000),knowledgeBaseIds:list[UUID]=Query(),topK:int=Query(5,ge=1,le=10)):
        return await service.search(u,knowledgeBaseIds,query,topK)

    @app.get('/sessions')
    def sessions(u:User):
        with db.tx() as c:
            return c.execute("SELECT s.id,coalesce(m.title,'新会话') AS title,r.started_at AS updated_at,"
                'coalesce(r.knowledge_base_ids,ARRAY[]::uuid[]) AS knowledge_base_ids FROM sessions s '
                "LEFT JOIN LATERAL (SELECT left(content,80) AS title FROM messages WHERE session_id=s.id AND role='user' ORDER BY ordinal LIMIT 1) m ON true "
                'LEFT JOIN LATERAL (SELECT started_at,knowledge_base_ids FROM agent_runs WHERE session_id=s.id ORDER BY started_at DESC,id DESC LIMIT 1) r ON true '
                'WHERE s.owner_id=%s ORDER BY r.started_at DESC NULLS LAST,s.id',(u,)).fetchall()

    @app.delete('/sessions/{ident}')
    def delete_session(ident:UUID,u:User):
        with db.tx() as c:
            if not c.execute('SELECT id FROM sessions WHERE id=%s AND owner_id=%s FOR UPDATE',(ident,u)).fetchone():
                raise DomainError('NOT_FOUND',404)
            c.execute("UPDATE agent_runs SET state='failed',error_code='INTERRUPTED',finished_at=now() "
                      "WHERE session_id=%s AND state='running' AND started_at<now()-interval '180 seconds'",(ident,))
            if c.execute("SELECT 1 FROM agent_runs WHERE session_id=%s AND state='running'",(ident,)).fetchone():
                raise DomainError('SESSION_BUSY',409)
            c.execute('DELETE FROM run_events WHERE run_id IN (SELECT id FROM agent_runs WHERE session_id=%s)',(ident,))
            c.execute('DELETE FROM agent_runs WHERE session_id=%s',(ident,))
            c.execute('DELETE FROM citations WHERE message_id IN (SELECT id FROM messages WHERE session_id=%s)',(ident,))
            c.execute('DELETE FROM messages WHERE session_id=%s',(ident,))
            c.execute('DELETE FROM sessions WHERE id=%s',(ident,))
            service.audit(c,u,'delete_session',ident)
        return {'id':str(ident),'status':'deleted'}

    @app.get('/sessions/{ident}/runs')
    def runs(ident:UUID,u:User):
        with db.tx() as c:
            if not c.execute('SELECT 1 FROM sessions WHERE id=%s AND owner_id=%s',(ident,u)).fetchone(): raise DomainError('NOT_FOUND',404)
            return c.execute('SELECT id,state,error_code,started_at,finished_at,knowledge_base_ids,message_id FROM agent_runs WHERE session_id=%s ORDER BY started_at,id',(ident,)).fetchall()

    @app.post('/sessions',status_code=201)
    def session(u:User):
        ident=uuid4()
        with db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(ident,u))
        return {'id':str(ident)}

    @app.get('/sessions/{ident}/messages')
    def messages(ident:UUID,u:User):
        with db.tx() as c:
            if not c.execute('SELECT 1 FROM sessions WHERE id=%s AND owner_id=%s',(ident,u)).fetchone(): raise DomainError('NOT_FOUND',404)
            return c.execute('SELECT id,ordinal,role,content,status FROM messages WHERE session_id=%s ORDER BY ordinal',(ident,)).fetchall()

    @app.post('/sessions/{ident}/runs')
    async def run(ident:UUID,body:Ask,u:User):
        rid,scope,context=runtime.begin(u,ident,body.knowledgeBaseIds,body.question,body.thinkingEnabled)
        async def stream():
            async with aclosing(runtime.events(rid,scope,context)) as events:
                async for event in events:
                    yield 'data: '+json.dumps(event,ensure_ascii=False)+'\n\n'
        return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Run-ID':rid})

    @app.get('/runs/{ident}/events')
    def events(ident:UUID,u:User):
        with db.tx() as c:
            if not c.execute('SELECT 1 FROM agent_runs r JOIN sessions s ON s.id=r.session_id WHERE r.id=%s AND s.owner_id=%s',(ident,u)).fetchone(): raise DomainError('NOT_FOUND',404)
            return [r['payload'] for r in c.execute('SELECT payload FROM run_events WHERE run_id=%s ORDER BY sequence',(ident,)).fetchall()]

    @app.get('/memories')
    def memories(u:User):
        return list_memories(db,u)

    @app.post('/memories',status_code=201)
    def add_memory(body:MemoryCreate,u:User):
        return create_preference(db,u,body.content)

    @app.delete('/memories/{ident}')
    def remove_memory(ident:UUID,u:User):
        return delete_memory(db,u,ident)

    @app.get('/citations/{ident}')
    def citation(ident:UUID,u:User):
        with db.tx() as c:
            r=c.execute('SELECT ci.* FROM citations ci JOIN messages m ON m.id=ci.message_id '
                'JOIN sessions s ON s.id=m.session_id WHERE ci.id=%s AND s.owner_id=%s',(ident,u)).fetchone()
            if not r: raise DomainError('NOT_FOUND',404)
            try: doc=service.document(c,u,r['document_id'])
            except DomainError: return {'available':False,'snapshot':r['snapshot']}
            b=c.execute('SELECT text,locator,ordinal FROM source_blocks WHERE id=%s AND version_id=%s',(r['block_id'],r['version_id'])).fetchone()
            return {'available':bool(b),'snapshot':r['snapshot'],'currentName':doc['name'],'block':b}
    return app


app=create_app()
