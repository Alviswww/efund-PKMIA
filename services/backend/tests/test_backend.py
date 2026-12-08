import asyncio
import json
import os
from dataclasses import replace
from io import BytesIO
from uuid import uuid4
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pkmia.config import Settings
from pkmia.db import Database,DomainError
from pkmia.service import Service
from pkmia.worker import Worker
from pkmia.auth import seed_user,login,authenticate
from pkmia.parsing import parse,chunks
from pkmia.tools import Scope,execute
from pkmia.runtime import Runtime
from pkmia.api import create_app


class FakeModel:
    def __init__(self,dimensions=1024): self.dimensions=dimensions
    async def embed(self,texts): return [[1.0]+[0.0]*(self.dimensions-1) for _ in texts]
    async def close(self): pass
    async def stream(self,messages,tools):
        if messages[-1]['role']=='tool':
            result=json.loads(messages[-1]['content'])
            ref=result.get('chunks',[{}])[0].get('citationId')
            text='已核对'+(f'[cite:{ref}]' if ref else '。')
            yield {'choices':[{'delta':{'content':text},'finish_reason':'stop'}],'usage':{'total_tokens':10}}
        else:
            ids=messages[0]['content'].split('允许知识库：')[1].split(',')
            yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'call_1','function':{'name':'search_chunks','arguments':json.dumps({'query':'基金代码','knowledgeBaseIds':ids,'topK':2})}}]},'finish_reason':'tool_calls'}],'usage':{'total_tokens':10}}


@pytest.fixture(scope='session', autouse=True)
def isolated_database():
    if not os.getenv('PKMIA_TEST_DB'):
        yield
        return
    import psycopg
    from psycopg import sql
    from pkmia.migrate import migrate
    settings=Settings.load()
    name='pkmia_test_'+uuid4().hex
    test_url=settings.database_url.rsplit('/',1)[0]+'/'+name
    test_admin=settings.admin_url.rsplit('/',1)[0]+'/'+name
    previous=os.environ.get('PKMIA_DATABASE_URL')
    with psycopg.connect(settings.admin_url,autocommit=True) as c:
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        migrate(replace(settings,database_url=test_url,admin_url=test_admin))
        os.environ['PKMIA_DATABASE_URL']=test_url
        yield
    finally:
        if previous is None: os.environ.pop('PKMIA_DATABASE_URL',None)
        else: os.environ['PKMIA_DATABASE_URL']=previous
        with psycopg.connect(settings.admin_url,autocommit=True) as c:
            c.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.fixture
def system(tmp_path):
    s=Settings.load()
    if not os.getenv('PKMIA_TEST_DB'):
        pytest.skip('Set PKMIA_TEST_DB=1 after migrating a local database')
    s=replace(s,storage=tmp_path)
    db=Database(s.database_url); db.open()
    username='test-'+str(uuid4()); seed_user(db,username,'test-password')
    user=authenticate(db,login(db,username,'test-password'))
    othername='test-'+str(uuid4()); seed_user(db,othername,'test-password')
    other=authenticate(db,login(db,othername,'test-password'))
    model=FakeModel(s.dimensions); svc=Service(db,s,model)
    kb=svc.create_kb(user,'test')['id']; kb2=svc.create_kb(user,'test2')['id']
    yield svc,user,other,kb,kb2
    with db.tx() as c:
        docs=c.execute('SELECT d.id FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id WHERE k.owner_id=ANY(%s::uuid[]) AND d.deleted_at IS NULL',([user,other],)).fetchall()
    for doc in docs:
        with db.tx() as c:
            owner=c.execute('SELECT k.owner_id FROM documents d JOIN knowledge_bases k ON k.id=d.knowledge_base_id WHERE d.id=%s',(doc['id'],)).fetchone()['owner_id']
        svc.delete(owner,doc['id'])
    db.close()


def test_parsing_docx_and_txt():
    d=Document(); d.add_paragraph('基金代码 123456'); t=d.add_table(rows=1,cols=2)
    t.cell(0,0).text='费率'; t.cell(0,1).text='0.15%'
    out=BytesIO(); d.save(out)
    blocks=parse(out.getvalue(),'.docx')
    assert [b['block_type'] for b in blocks]==['paragraph','table']
    assert '0.15%' in blocks[1]['text']
    assert parse('第一行\n第二行'.encode(),'.txt')[1]['locator']['lineStart']==2


@pytest.mark.parametrize('data,suffix,code',[(b'bad','.pdf','PARSE_FAILED'),(b'','.txt','EMPTY_TEXT'),(b'bad','.exe','UNSUPPORTED_FORMAT')])
def test_parse_failures(data,suffix,code):
    with pytest.raises(DomainError,match=code): parse(data,suffix)


def test_dedup_scope_and_delete(system):
    svc,u,other,kb,kb2=system
    a=svc.upload(u,kb,'a.txt',b'fund 123456')
    assert svc.upload(u,kb,'renamed.txt',b'fund 123456')['id']==a['id']
    b=svc.upload(u,kb2,'b.txt',b'fund 123456')
    assert b['id']!=a['id']
    with pytest.raises(DomainError,match='NOT_FOUND'): svc.files(other,kb)
    with pytest.raises(DomainError,match='DUPLICATE_IN_TARGET'): svc.edit(u,a['id'],'a.txt',kb2,None)
    svc.delete(u,a['id']); svc.delete(u,a['id'])
    c=svc.upload(u,kb,'a.txt',b'fund 123456')
    assert c['id']!=a['id']


async def test_worker_search_read_isolation(system):
    svc,u,other,kb,kb2=system
    d=svc.upload(u,kb,'基金.txt','基金代码 123456，C类，费率0.15%。'.encode())
    w=Worker(svc.db,svc.s,svc.model)
    assert await w.once()
    result=await svc.search(u,[kb],'123456',5)
    assert result['chunks'][0]['document_id'].__str__()==d['id']
    assert (await svc.search(u,[kb2],'123456',5))['chunks']==[]
    scope=Scope(str(other),'', (kb,))
    assert (await execute(svc,scope,'read_document',{'documentId':d['id'],'startBlock':0,'maxBlocks':1}))['error']['code']=='NOT_FOUND'
    read=svc.read(u,d['id'],0,1,[kb]); assert '0.15%' in read['blocks'][0]['text']
    svc.delete(u,d['id'])
    assert (await svc.search(u,[kb],'123456',5))['chunks']==[]


def test_fencing_and_delete_race(system):
    svc,u,other,kb,_=system
    d=svc.upload(u,kb,'race.txt',b'race content')
    w=Worker(svc.db,svc.s,svc.model); old=w.claim()
    assert old and w.claim() is None
    with svc.db.tx() as c:
        c.execute("UPDATE ingestion_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",(old['job_id'],))
    new=w.claim(); assert new['claim_token']!=old['claim_token']
    blocks=parse(b'race content','.txt'); parts=chunks(blocks,'race.txt',{})
    vectors=[[1.0]+[0.0]*1023]
    assert not w.publish(old,blocks,parts,vectors)
    svc.delete(u,d['id'])
    assert not w.publish(new,blocks,parts,vectors)


def test_retry_and_folder_cycle(system):
    svc,u,_,kb,_=system
    a=svc.folder(u,kb,'a')['id']; b=svc.folder(u,kb,'b',a)['id']
    with pytest.raises(DomainError,match='FOLDER_CYCLE'): svc.move_folder(u,a,b,'a')
    d=svc.upload(u,kb,'failure.pdf',b'bad')
    worker=Worker(svc.db,svc.s,svc.model); job=worker.claim(); worker.fail(job,'PARSE_FAILED')
    assert svc.retry(u,d['id'])['status']=='queued'
    with pytest.raises(DomainError,match='INVALID_STATE'): svc.retry(u,d['id'])


async def test_tool_validation(system):
    svc,u,_,kb,_=system; scope=Scope(str(u),'',(kb,))
    for args in ({'knowledgeBaseId':kb,'user_id':str(u)}, {'knowledgeBaseId':'invalid'}):
        assert 'error' in await execute(svc,scope,'list_files',args)
    assert (await execute(svc,scope,'shell',{}))['error']['code']=='UNKNOWN_TOOL'


async def test_runtime_citations_multiturn_and_busy(system):
    svc,u,other,kb,_=system
    svc.upload(u,kb,'evidence.txt',b'fund code 123456'); await Worker(svc.db,svc.s,svc.model).once()
    session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    runtime=Runtime(svc); rid,scope,context=runtime.begin(u,session,[kb],'核对基金代码')
    with pytest.raises(DomainError,match='SESSION_BUSY'): runtime.begin(u,session,[kb],'并发')
    events=[e async for e in runtime.events(rid,scope,context)]
    assert events[-1]['status']=='completed'
    assert [e['sequence'] for e in events]==list(range(1,len(events)+1))
    assert any(e['type']=='tool_finished' and e['citations'] for e in events)
    with svc.db.tx() as c: assert c.execute('SELECT 1 FROM citations WHERE message_id IN (SELECT id FROM messages WHERE session_id=%s)',(session,)).fetchone()
    rid,scope,context=runtime.begin(u,session,[kb],'它是什么？')
    assert len(context)>2
    _=[e async for e in runtime.events(rid,scope,context)]


def test_http_auth_and_upload(system):
    svc,u,other,kb,_=system
    app=create_app(svc.s,FakeModel())
    with TestClient(app) as client:
        assert client.get('/knowledge-bases').status_code==401
        seed_user(app.state.service.db,'http-'+str(u),'secret-password')
        token=client.post('/auth/login',json={'username':'http-'+str(u),'password':'secret-password'}).json()['access_token']
        headers={'Authorization':'Bearer '+token}
        assert client.get('/knowledge-bases/'+kb+'/documents',headers=headers).status_code==404
        newkb=client.post('/knowledge-bases',json={'name':'HTTP'},headers=headers).json()['id']
        response=client.post('/knowledge-bases/'+newkb+'/documents',files={'file':('demo.txt',b'hello')},headers=headers)
        assert response.status_code==202
        assert client.post('/knowledge-bases/'+newkb+'/documents',files={'file':('demo.txt',b'hello')},headers=headers).json()['deduplicated']
        assert client.delete('/documents/'+response.json()['id'],headers=headers).status_code==200


async def test_embedding_contract_validation(tmp_path):
    import httpx
    from pkmia.model import Model
    settings=replace(Settings.load(),dimensions=2,base_url='http://127.0.0.1')
    async def bad(request):
        return httpx.Response(200,json={'data':[{'index':0,'embedding':[0,0]}]})
    model=Model(settings,httpx.MockTransport(bad))
    with pytest.raises(DomainError,match='EMBEDDING_FAILED'): await model.embed(['text'])
    await model.close()
    async def good(request):
        return httpx.Response(200,json={'data':[{'index':1,'embedding':[0,1]},{'index':0,'embedding':[1,0]}]})
    model=Model(settings,httpx.MockTransport(good))
    assert await model.embed(['a','b'])==[[1,0],[0,1]]
    await model.close()


async def test_runtime_budget_and_cancel(system):
    svc,u,_,kb,_=system
    class Loop(FakeModel):
        async def stream(self,messages,tools):
            yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'loop','function':{'name':'unknown','arguments':'{}'}}]},'finish_reason':'tool_calls'}]}
    svc.model=Loop(); runtime=Runtime(svc); session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    rid,scope,context=runtime.begin(u,session,[kb],'loop')
    events=[e async for e in runtime.events(rid,scope,context)]
    assert events[-1]['errorCode']=='STEP_LIMIT'
    class Cancel(FakeModel):
        async def stream(self,messages,tools):
            raise asyncio.CancelledError()
            yield
    svc.model=Cancel(); runtime=Runtime(svc)
    rid,scope,context=runtime.begin(u,session,[kb],'cancel')
    with pytest.raises(asyncio.CancelledError):
        _=[e async for e in runtime.events(rid,scope,context)]
    with svc.db.tx() as c:
        assert c.execute('SELECT error_code FROM agent_runs WHERE id=%s',(rid,)).fetchone()['error_code']=='CANCELLED'


def test_profile_and_non_admin(system):
    from pkmia.migrate import check_profile
    svc,*_=system
    with svc.db.tx() as c:
        role=c.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
        assert not role['rolsuper'] and not role['rolbypassrls']
    with pytest.raises(ValueError,match='profile mismatch'): check_profile(svc.db,replace(svc.s,embedding_model='different-model'))


def test_concurrent_uploads_and_skip_locked(system):
    from concurrent.futures import ThreadPoolExecutor
    svc,u,_,kb,_=system
    def upload(i): return svc.upload(u,kb,f'copy{i}.txt',b'concurrent same bytes')['id']
    with ThreadPoolExecutor(max_workers=5) as pool: ids=list(pool.map(upload,range(5)))
    assert len(set(ids))==1
    second=svc.upload(u,kb,'second.txt',b'different content')
    with svc.db.tx() as c:
        c.execute('SELECT id FROM documents WHERE id=%s FOR UPDATE',(ids[0],))
        claim=Worker(svc.db,svc.s,svc.model).claim()
        assert str(claim['document_id'])==second['id']


def test_http_stream_and_deleted_citation(system):
    svc,u,_,kb,_=system
    username=None
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    app=create_app(svc.s,FakeModel())
    with TestClient(app) as client:
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        doc=client.post('/knowledge-bases/'+kb+'/documents',files={'file':('evidence.txt',b'fund 123456')}).json()['id']
        asyncio.run(Worker(app.state.service.db,svc.s,FakeModel()).once())
        assert client.get('/auth/me').json()['id']==str(u)
        session=client.post('/sessions').json()['id']
        assert any(x['id']==session for x in client.get('/sessions').json())
        response=client.post('/sessions/'+session+'/runs',json={'question':'核对代码','knowledgeBaseIds':[kb]})
        events=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        assert events[-1]['status']=='completed'
        runs=client.get('/sessions/'+session+'/runs').json()
        messages=client.get('/sessions/'+session+'/messages').json()
        assert runs[0]['id']==response.headers['x-run-id']
        assert runs[0]['message_id']==messages[-1]['id']
        assert runs[0]['knowledge_base_ids']==[kb]
        assert client.get('/sessions').json()[0]['title']=='核对代码'
        with svc.db.tx() as c: othername=c.execute('SELECT username FROM users WHERE id=%s',(system[2],)).fetchone()['username']
        other_token=client.post('/auth/login',json={'username':othername,'password':'test-password'}).json()['access_token']
        other_headers={'Authorization':'Bearer '+other_token}
        assert client.get('/sessions',headers=other_headers).json()==[]
        for path in ('/sessions/'+session+'/runs','/sessions/'+session+'/messages','/runs/'+runs[0]['id']+'/events'):
            assert client.get(path,headers=other_headers).status_code==404
        citation=next(e['citations'][0]['citationId'] for e in events if e['type']=='tool_finished' and e['citations'])
        assert client.get('/citations/'+citation).json()['available']
        assert client.patch('/documents/'+doc,json={'name':'new.txt','knowledgeBaseId':kb}).status_code==200
        assert client.get('/citations/'+citation).json()['currentName']=='new.txt'
        assert client.delete('/documents/'+doc).status_code==200
        assert client.get('/citations/'+citation).json()['available'] is False
        assert client.get('/documents/'+doc+'/blocks').status_code==404


async def test_stream_close_and_unknown_citation(system):
    svc,u,_,kb,_=system; session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    runtime=Runtime(svc); rid,scope,context=runtime.begin(u,session,[kb],'cancel at first event')
    stream=runtime.events(rid,scope,context)
    assert (await anext(stream))['type']=='run_started'
    await stream.aclose()
    with svc.db.tx() as c:
        assert c.execute('SELECT error_code FROM agent_runs WHERE id=%s',(rid,)).fetchone()['error_code']=='CANCELLED'
    class Invented(FakeModel):
        async def stream(self,messages,tools):
            yield {'choices':[{'delta':{'content':'无依据引用[cite:invented]'},'finish_reason':'stop'}]}
    svc.model=Invented(); runtime=Runtime(svc)
    rid,scope,context=runtime.begin(u,session,[kb],'test invented reference')
    events=[e async for e in runtime.events(rid,scope,context)]
    assert events[-1]['errorCode']=='INVALID_CITATION'


def test_attempt_exhaustion_and_reconnect(system):
    svc,u,_,kb,_=system
    doc=svc.upload(u,kb,'crash.txt',b'worker crashed')
    w=Worker(svc.db,svc.s,svc.model)
    for _ in range(3):
        job=w.claim(); assert job
        with svc.db.tx() as c:
            c.execute("UPDATE ingestion_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",(job['job_id'],))
    assert w.claim() is None
    with svc.db.tx() as c:
        assert svc.document(c,u,doc['id'])['status']=='failed'
    reopened=Database(svc.s.database_url); reopened.open()
    try:
        with reopened.tx() as c:
            assert c.execute('SELECT status FROM documents WHERE id=%s',(doc['id'],)).fetchone()['status']=='failed'
    finally: reopened.close()



def test_query_summary_redacts_known_credentials():
    from pkmia.runtime import safe_summary
    s=replace(Settings.load(),api_key='sk-example-secret-1234',base_url='https://private.example',headers={'X-Identity':'private-identity'})
    summary=safe_summary('sk-example-secret-1234 https://private.example private-identity Bearer abc-123 fund code',s)
    assert summary=='[redacted] [redacted] [redacted] Bearer [redacted] fund code'


def test_http_session_discovery_contract(system):
    svc,u,_,kb,_=system
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    with TestClient(create_app(svc.s,FakeModel())) as client:
        for path in ('/auth/me','/sessions','/sessions/'+str(uuid4())+'/runs'):
            assert client.get(path).status_code==401
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        assert client.get('/auth/me').json()=={'id':str(u),'username':username}
        empty=client.post('/sessions').json()['id']
        assert client.get('/sessions').json()[0]['knowledge_base_ids']==[]
        active=client.post('/sessions').json()['id']
        client.post('/sessions/'+active+'/runs',json={'question':'title','knowledgeBaseIds':[kb]})
        listed=client.get('/sessions').json()
        assert [s['id'] for s in listed]==[active,empty]
        assert listed[0]['title']=='title' and listed[0]['knowledge_base_ids']==[kb]
        assert client.get('/sessions/'+empty+'/runs').json()==[]
        assert client.get('/sessions/'+str(uuid4())+'/runs').status_code==404
