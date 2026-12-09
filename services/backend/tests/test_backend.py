import asyncio
import json
import os
import re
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
    async def stream(self,messages,tools,*,thinking_enabled=False):
        if messages[-1]['role']=='tool':
            result=json.loads(messages[-1]['content'])
            ref=result.get('chunks',[{}])[0].get('citationId')
            text='已核对'+(f'[cite:{ref}]' if ref else '。')
            yield {'choices':[{'delta':{'content':text},'finish_reason':'stop'}],'usage':{'total_tokens':10}}
        else:
            ids=messages[0]['content'].split('允许知识库：')[1].split('\n')[0].split(',')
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
        async def stream(self,messages,tools,*,thinking_enabled=False):
            yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'loop','function':{'name':'unknown','arguments':'{}'}}]},'finish_reason':'tool_calls'}]}
    svc.model=Loop(); runtime=Runtime(svc); session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    rid,scope,context=runtime.begin(u,session,[kb],'loop')
    events=[e async for e in runtime.events(rid,scope,context)]
    assert events[-1]['errorCode']=='STEP_LIMIT'
    class Cancel(FakeModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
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
        async def stream(self,messages,tools,*,thinking_enabled=False):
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


async def agent_case(system, model, question='比较A与C费率', ids=None, session=None):
    svc,u,_,kb,_=system
    svc.model=model
    if session is None:
        session=uuid4()
        with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    runtime=Runtime(svc)
    rid,scope,context=runtime.begin(u,session,ids or [kb],question)
    events=[e async for e in runtime.events(rid,scope,context)]
    return events,session


class PlannedModel(FakeModel):
    def __init__(self, fail=False, refine=False, bad_plan=False):
        super().__init__(); self.fail=fail; self.refine=refine; self.bad_plan=bad_plan
        self.verifications=0; self.plans=0; self.active=0; self.peak=0
    async def structured(self,purpose,instruction,data):
        if purpose=='planner':
            self.plans+=1
            if self.bad_plan: return {'mode':'invalid'},None
            return {'mode':'multi_agent','steps':['核查A份额','核查C份额'],
                    'subtasks':[{'agentName':x+'核查员','focusQuery':x+'份额费率'} for x in ('A','C')]}, {'total_tokens':5}
        self.verifications+=1
        return {'sufficient':not self.refine,'gaps':['缺报告期'] if self.refine else [],'refineQuery':'报告期费率'}, {'total_tokens':5}
    async def stream(self,messages,tools,*,thinking_enabled=False):
        research='你是只读资料核查员' in messages[0]['content']
        if research:
            self.active+=1; self.peak=max(self.peak,self.active)
            try:
                await asyncio.sleep(.01)
                if self.fail and messages[1]['content'].startswith('C'): raise DomainError('MODEL_FAILED')
                async for x in super().stream(messages,tools): yield x
            finally: self.active-=1
        elif messages[-1]['role']=='tool':
            async for x in super().stream(messages,tools): yield x
        elif '证据包' in messages[-1]['content'] or '核验补检' in messages[-1]['content'] or '固定检索结果' in messages[-1]['content']:
            refs=re.findall(r'\[cite:([^\]]+)\]|"citationId": "([^"]+)"',messages[-1]['content'])
            cid=next((a or b for a,b in refs),None)
            yield {'choices':[{'delta':{'content':'费率核查'+(f'[cite:{cid}]' if cid else '无证据')},'finish_reason':'stop'}],'usage':{'total_tokens':5}}
        else:
            async for x in super().stream(messages,tools): yield x


async def prepare_evidence(system):
    svc,u,_,kb,_=system
    svc.upload(u,kb,'A.txt','A份额费率0.15%'.encode())
    await Worker(svc.db,svc.s,svc.model).once()


@pytest.mark.parametrize('failed,refine',[(False,False),(True,False),(False,True)])
async def test_parallel_plan_verifier_and_failure(system,failed,refine):
    await prepare_evidence(system)
    model=PlannedModel(fail=failed,refine=refine)
    events,_=await agent_case(system,model)
    assert events[-1]['status']=='completed'
    assert model.peak==2 and model.verifications==1
    assert len([e for e in events if e['type']=='plan_updated'])==1
    ends=[e for e in events if e['type']=='subagent_finished']
    assert len(ends)==2 and sum(e['status']=='failed' for e in ends)==int(failed)
    assert sum(e['type']=='tool_started' and not e.get('agentId') for e in events)==int(refine)
    assert [e['sequence'] for e in events]==list(range(1,len(events)+1))
    assert sum(e['type']=='tool_started' for e in events)==sum(e['type']=='tool_finished' for e in events)


@pytest.mark.parametrize('mode,multi', [('agentic',False),('react',True),('rag',True)])
async def test_agent_modes(system,mode,multi):
    await prepare_evidence(system)
    svc,*_=system; svc.s=replace(svc.s,agent_mode=mode,enable_multi_agent=multi)
    model=PlannedModel()
    events,_=await agent_case(system,model)
    assert events[-1]['status']=='completed'
    assert not any(e['type']=='subagent_started' for e in events)
    assert model.plans==int(mode=='agentic')
    if mode=='rag': assert sum(e['type']=='tool_finished' for e in events)==1


async def test_bad_planner_falls_back(system):
    await prepare_evidence(system)
    events,_=await agent_case(system,PlannedModel(bad_plan=True))
    assert events[-1]['status']=='completed'
    assert not any(e['type']=='plan_updated' for e in events)


@pytest.mark.parametrize('invalidate',['none','delete','scope','owner','move','session'])
async def test_history_evidence_reuse_and_scope(system,invalidate):
    await prepare_evidence(system)
    svc,u,other,kb,kb2=system
    first,session=await agent_case(system,FakeModel(),question='基金费率')
    cid=next(e['citations'][0]['citationId'] for e in first if e['type']=='tool_finished')
    doc=next(e['citations'][0]['documentId'] for e in first if e['type']=='tool_finished')
    if invalidate=='delete': svc.delete(u,doc)
    if invalidate=='move': svc.edit(u,doc,'A.txt',kb2,None)
    if invalidate=='owner':
        with svc.db.tx() as c: c.execute('UPDATE knowledge_bases SET owner_id=%s WHERE id=%s',(other,kb))
    class Reuse(FakeModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            yield {'choices':[{'delta':{'content':f'沿用[cite:{cid}]'},'finish_reason':'stop'}]}
    events,_=await agent_case(system,Reuse(),question='继续解释',session=None if invalidate=='session' else session,ids=[kb2] if invalidate in ('scope','owner') else [kb])
    assert events[-1]['errorCode']==(None if invalidate=='none' else 'INVALID_CITATION')
    if invalidate=='none':
        with svc.db.tx() as c: assert c.execute('SELECT count(*) AS n FROM citations WHERE id=%s',(cid,)).fetchone()['n']==2


async def test_seed_manifest_idempotency_and_allowlist(system,tmp_path,monkeypatch):
    import pkmia.seed_dataset as seed_module
    svc,u,_,kb,_=system
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    monkeypatch.setattr(seed_module,'MANIFEST',[('public.txt','dataset',('父目录','子目录'),{})])
    (tmp_path/'public.txt').write_text('公开资料基金代码123456')
    (tmp_path/'private.txt').write_text('not imported')
    first=await seed_module.seed(svc,tmp_path,username)
    second=await seed_module.seed(svc,tmp_path,username)
    assert first['status']==second['status']=='passed'
    assert first['knowledgeBases']==second['knowledgeBases']
    assert first['documents'][0]['id']==second['documents'][0]['id']
    assert second['documents'][0]['deduplicated']
    assert len(svc.files(u,first['knowledgeBases']['dataset'])['files'])==1


async def test_empty_dataset_document_is_rejected_without_vectors(system,tmp_path,monkeypatch):
    import pkmia.seed_dataset as seed_module
    svc,u,_,kb,_=system
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    monkeypatch.setattr(seed_module,'MANIFEST',[('empty.docx','negative dataset',('空文档',),{})])
    Document().save(tmp_path/'empty.docx')
    report=await seed_module.seed(svc,tmp_path,username)
    assert report['status']=='failed'
    assert report['documents'][0]['status']=='failed'
    assert report['documents'][0]['error_code']=='EMPTY_TEXT'
    assert report['documents'][0]['blocks']==report['documents'][0]['chunks']==0
    repeat=await seed_module.seed(svc,tmp_path,username)
    assert repeat['documents'][0]['deduplicated']
    assert repeat['documents'][0]['id']==report['documents'][0]['id']


async def test_search_output_keeps_complete_bounded_evidence(system,monkeypatch):
    svc,u,_,kb,_=system
    async def large(*args):
        return {'chunks':[{'text':'原文'*1200,'name':'基金资料','id':i} for i in range(10)],'scoreType':'rrf'}
    monkeypatch.setattr(svc,'search',large)
    result=await execute(svc,Scope(str(u),'',(kb,)),'search_chunks',{'query':'费率','knowledgeBaseIds':[kb],'topK':10})
    assert 'error' not in result and result['truncated']
    assert 1<=len(result['chunks'])<10
    assert all(len(c['text'])==2400 for c in result['chunks'])
    assert len(json.dumps(result,ensure_ascii=False))<=12000


async def test_verifier_unavailable_refines_only_once(system):
    await prepare_evidence(system)
    class Unavailable(PlannedModel):
        async def structured(self,purpose,instruction,data):
            if purpose=='verifier':
                self.verifications+=1
                raise DomainError('STRUCTURED_MODEL_FAILED')
            return await super().structured(purpose,instruction,data)
    model=Unavailable()
    events,_=await agent_case(system,model)
    assert events[-1]['status']=='completed' and events[-1]['usage'] is None
    assert model.verifications==1
    assert sum(e['type']=='tool_started' and not e.get('agentId') for e in events)==1


async def test_cancel_stops_parallel_researchers(system):
    svc,u,_,kb,_=system
    class Waiting(PlannedModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            self.active+=1
            try:
                await asyncio.Event().wait()
                yield {}
            finally: self.active-=1
    model=Waiting(); svc.model=model
    session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    runtime=Runtime(svc); rid,scope,context=runtime.begin(u,session,[kb],'比较A和C')
    stream=runtime.events(rid,scope,context); started=0
    while started<2:
        e=await anext(stream)
        started+=e['type']=='subagent_started'
    assert model.active==2
    await stream.aclose()
    assert model.active==0
    with svc.db.tx() as c:
        assert c.execute('SELECT error_code FROM agent_runs WHERE id=%s',(rid,)).fetchone()['error_code']=='CANCELLED'


async def test_fast_path_validates_intermediate_streamed_citations(system):
    await prepare_evidence(system)
    class Intermediate(FakeModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            if messages[-1]['role']!='tool':
                yield {'choices':[{'delta':{'content':'待核对[cite:invented]'}}]}
            async for chunk in super().stream(messages,tools): yield chunk
    events,_=await agent_case(system,Intermediate(),question='核查费率')
    assert events[-1]['errorCode']=='INVALID_CITATION'


@pytest.mark.parametrize('model_name,disabled',[('glm-5.1',True),('other-compatible-model',False)])
async def test_structured_calls_bound_output_without_glm_reasoning_exhaustion(model_name,disabled):
    import httpx
    from pkmia.model import Model
    seen=[]
    async def response(request):
        body=json.loads(request.content); seen.append(body)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"sufficient":true}'}}],'usage':{'total_tokens':7}})
    s=replace(Settings.load(),chat_model=model_name,base_url='http://127.0.0.1')
    model=Model(s,httpx.MockTransport(response))
    try:
        result,usage=await model.structured('verifier','return JSON',{})
        assert result=={'sufficient':True} and usage['total_tokens']==7
        assert seen[0]['max_tokens']==900
        assert seen[0].get('thinking')==({'type':'disabled'} if disabled else None)
    finally: await model.close()


@pytest.mark.parametrize('sent,start,conflict',[('2026年4月22日','2026年5月1日',True),('二〇二六年四月二十二日','2026年5月1日',True),('2026年6月1日','2026年5月1日',False),('2026年4月22日','2026年4月22日',False)])
def test_temporal_gate_uses_cited_explicit_dates(sent,start,conflict):
    from pkmia.agent_plan import temporal_conflict,temporal_answer
    refs={'report':{'documentId':'d1','blockId':'b1','name':'季报','text':'报告送出日期：'+sent+' 本报告财务资料未经审计。'},
          'rule':{'documentId':'d2','blockId':'b2','name':'准则','text':'季度报告要求。本准则自'+start+'起施行。'}}
    result=temporal_conflict('[cite:report][cite:rule]',refs)
    assert bool(result)==conflict
    assert temporal_conflict('[cite:report]',refs) is None
    if result:
        refs['other']={'documentId':'d3','blockId':'b3','name':'其他基金','text':'其他基金本报告未经审计'}
        answer=temporal_answer(result,refs)
        assert '其他基金' not in answer
        assert '不能据此判定该历史报告合规' in answer
        assert '未经审计' in answer and '[cite:rule]' in answer


async def test_thinking_options_are_request_local_and_structured_calls_stay_fast():
    import httpx
    from pkmia.model import Model
    seen=[]
    async def response(request):
        body=json.loads(request.content); seen.append(body)
        await asyncio.sleep(.01)
        if body.get('stream'):
            return httpx.Response(200,text='data: '+json.dumps({'choices':[{'delta':{'content':'回答'},'finish_reason':'stop'}]})+'\n\ndata: [DONE]\n\n')
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{}'}}]})
    model=Model(replace(Settings.load(),chat_model='glm-5.1',base_url='http://127.0.0.1'),httpx.MockTransport(response))
    async def collect(enabled):
        return [chunk async for chunk in model.stream([{'role':'user','content':str(enabled)}],[],thinking_enabled=enabled)]
    try:
        await asyncio.gather(collect(True),collect(False),model.structured('verifier','JSON',{}))
        enabled=next(x for x in seen if x.get('stream') and x['messages'][0]['content']=='True')
        disabled=next(x for x in seen if x.get('stream') and x['messages'][0]['content']=='False')
        structured=next(x for x in seen if not x.get('stream'))
        assert enabled['thinking']=={'type':'enabled'} and enabled['max_tokens']==8192
        assert disabled['thinking']==structured['thinking']=={'type':'disabled'}
        assert disabled['max_tokens']==4096 and structured['max_tokens']==900
    finally: await model.close()


def test_http_thinking_selection_and_capabilities(system):
    svc,u,_,kb,_=system
    settings=replace(svc.s,chat_model='glm-5.1'); flags=[]
    class Recording(FakeModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            flags.append(thinking_enabled)
            yield {'choices':[{'delta':{'reasoning_content':'private reasoning','content':'没有足够证据，不能确认。'},'finish_reason':'stop'}]}
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    with TestClient(create_app(settings,Recording())) as client:
        assert client.get('/model-capabilities').status_code==401
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        assert client.get('/model-capabilities').json()=={'thinkingToggle':True}
        session=client.post('/sessions').json()['id']
        for option in (True,False,None):
            body={'question':'核查费用','knowledgeBaseIds':[kb]}
            if option is not None: body['thinkingEnabled']=option
            response=client.post('/sessions/'+session+'/runs',json=body)
            events=[json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
            assert events[-1]['status']=='completed'
            assert events[0]['thinkingEnabled']==bool(option)
            assert 'private reasoning' not in response.text
        assert flags==[True,False,False]
        assert client.post('/sessions/'+session+'/runs',json={**body,'thinkingEnabled':'true'}).status_code==422


def test_http_unsupported_thinking_does_not_create_a_run(system):
    svc,u,_,kb,_=system
    with svc.db.tx() as c: username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    with TestClient(create_app(replace(svc.s,chat_model='other-compatible-model'),FakeModel())) as client:
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        assert client.get('/model-capabilities').json()=={'thinkingToggle':False}
        session=client.post('/sessions').json()['id']
        response=client.post('/sessions/'+session+'/runs',json={'question':'核查费用','knowledgeBaseIds':[kb],'thinkingEnabled':True})
        assert response.status_code==422 and response.json()['error']['code']=='THINKING_UNSUPPORTED'
        assert client.get('/sessions/'+session+'/runs').json()==[]
        assert client.get('/sessions/'+session+'/messages').json()==[]


async def test_researchers_inherit_run_thinking_choice(system):
    await prepare_evidence(system)
    svc,u,_,kb,_=system; svc.s=replace(svc.s,chat_model='glm-5.1'); flags=[]
    class RecordingPlan(PlannedModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            flags.append(('你是只读资料核查员' in messages[0]['content'],thinking_enabled))
            async for chunk in super().stream(messages,tools): yield chunk
    svc.model=RecordingPlan(); runtime=Runtime(svc); session=uuid4()
    with svc.db.tx() as c: c.execute('INSERT INTO sessions VALUES (%s,%s)',(session,u))
    rid,scope,context=runtime.begin(u,session,[kb],'比较A和C费率',thinking_enabled=True)
    events=[e async for e in runtime.events(rid,scope,context)]
    assert events[-1]['status']=='completed' and events[0]['thinkingEnabled']
    assert any(research for research,enabled in flags) and all(enabled for research,enabled in flags)


def test_date_order_conflict_precision():
    from pkmia.agent_plan import date_order_conflict
    err=date_order_conflict('概要送出日期（2026年12月3日）早于新准则施行日（2026年5月1日）')
    assert err and err['left']=='2026-12-03' and err['right']=='2026-05-01' and err['actual']=='晚于'
    assert date_order_conflict('送出日2026-04-22，晚于2026-05-01施行的准则')['actual']=='早于'
    assert date_order_conflict('2026年5月1日先于2026-05-01')['actual']=='等于（同一日）'
    assert date_order_conflict('2026年4月22日早于2026年5月1日') is None
    assert date_order_conflict('2026-12-03 晚于 2026-05-01') is None
    assert date_order_conflict('甲基金于2026年12月3日成立，乙基金早于2026年5月1日成立') is None


async def test_tool_payload_hides_block_ids_from_model_while_preserving_event_refs(system):
    svc,u,_,kb,_=system
    doc=svc.upload(u,kb,'A500.txt','管理费0.50%，托管费0.10%'.encode())
    await Worker(svc.db,svc.s,svc.model).once()
    tool_payloads=[]
    class InspectingModel(FakeModel):
        def __init__(self): super().__init__(); self.step=0
        async def stream(self,messages,tools,*,thinking_enabled=False):
            if messages[-1]['role']=='tool': tool_payloads.append(json.loads(messages[-1]['content']))
            self.step+=1
            if self.step==1:
                yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'c1','function':{'name':'search_chunks','arguments':json.dumps({'query':'管理费','knowledgeBaseIds':[kb],'topK':1})}}]},'finish_reason':'tool_calls'}]}
            elif self.step==2:
                yield {'choices':[{'delta':{'tool_calls':[{'index':0,'id':'c2','function':{'name':'read_document','arguments':json.dumps({'documentId':doc['id'],'startBlock':0,'maxBlocks':1})}}]},'finish_reason':'tool_calls'}]}
            else:
                cid=tool_payloads[-1]['blocks'][0]['citationId']
                yield {'choices':[{'delta':{'content':f'管理费0.50%[cite:{cid}]'},'finish_reason':'stop'}]}
    events,_=await agent_case(system,InspectingModel(),question='核查管理费')
    assert events[-1]['status']=='completed'
    chunk_obj=tool_payloads[0]['chunks'][0]; block_obj=tool_payloads[1]['blocks'][0]
    assert list(chunk_obj)[0]=='citationId' and 'block_id' not in chunk_obj and 'version_id' not in chunk_obj and 'id' not in chunk_obj
    assert list(block_obj)[0]=='citationId' and 'id' not in block_obj and 'versionId' not in tool_payloads[1]
    finished=[e for e in events if e['type']=='tool_finished']
    assert all('blockId' in e['citations'][0] and 'versionId' in e['citations'][0] for e in finished)


async def test_researcher_tool_limit_synthesizes_and_plan_repairs_citation_and_date(system):
    await prepare_evidence(system)
    seen_tools=[]; repair_prompts=[]
    class OveragerAndBadDraft(PlannedModel):
        def __init__(self): super().__init__(); self.sub_turns={}
        async def stream(self,messages,tools,*,thinking_enabled=False):
            research='你是只读资料核查员' in messages[0]['content']
            ids=messages[0]['content'].split('允许知识库：')[1].split('\n')[0].split(',')
            if research:
                key=messages[1]['content']; turn=self.sub_turns.get(key,0); self.sub_turns[key]=turn+1
                seen_tools.append((key,turn,bool(tools)))
                if turn==0:
                    yield {'choices':[{'delta':{'tool_calls':[
                        {'index':0,'id':'s1','function':{'name':'search_chunks','arguments':json.dumps({'query':'A份额','knowledgeBaseIds':ids,'topK':1})}},
                        {'index':1,'id':'s2','function':{'name':'search_chunks','arguments':json.dumps({'query':'费率','knowledgeBaseIds':ids,'topK':1})}}
                    ]},'finish_reason':'tool_calls'}],'usage':{'total_tokens':5}}
                elif turn==1:
                    # 2 more parallel calls when only 1 slot remains in tool_limit=3
                    yield {'choices':[{'delta':{'tool_calls':[
                        {'index':0,'id':'s3','function':{'name':'search_chunks','arguments':json.dumps({'query':'0.15%','knowledgeBaseIds':ids,'topK':1})}},
                        {'index':1,'id':'s4','function':{'name':'search_chunks','arguments':json.dumps({'query':'超限','knowledgeBaseIds':ids,'topK':1})}}
                    ]},'finish_reason':'tool_calls'}],'usage':{'total_tokens':5}}
                else:
                    raw=''.join(m['content'] for m in messages if isinstance(m.get('content'),str))
                    refs=re.findall(r'"citationId":\s*"([^"]+)"',raw)
                    yield {'choices':[{'delta':{'content':f'子代理汇总0.15%[cite:{refs[0]}]'},'finish_reason':'stop'}],'usage':{'total_tokens':5}}
            elif '核验补检仅此一次' in messages[-1]['content']:
                repair_prompts.append(messages[-1]['content'])
                refs=re.findall(r'"citationId":\s*"([^"]+)"',messages[-1]['content'])
                yield {'choices':[{'delta':{'content':f'修正后：2026年12月3日晚于2026年5月1日，费率0.15%[cite:{refs[0]}]'},'finish_reason':'stop'}],'usage':{'total_tokens':5}}
            else:
                # Emit bad citation ID AND reversed date while verifier says sufficient=True
                yield {'choices':[{'delta':{'content':'草稿：2026年12月3日早于2026年5月1日，费率0.15%[cite:wrong-block-id]'},'finish_reason':'stop'}],'usage':{'total_tokens':5}}
    events,_=await agent_case(system,OveragerAndBadDraft())
    assert events[-1]['status']=='completed'
    subs=[e for e in events if e['type']=='subagent_finished']
    assert len(subs)==2 and all(e['status']=='completed' for e in subs)
    assert any(turn==2 and not has_tools for _,turn,has_tools in seen_tools)
    assert len(repair_prompts)==1 and 'wrong-block-id' in repair_prompts[0] and '实际晚于' in repair_prompts[0]


def test_http_delete_session_cleans_history_and_preserves_sources(system):
    svc,u,other,kb,_=system
    doc=svc.upload(u,kb,'retained.txt',b'fund 123456')
    asyncio.run(Worker(svc.db,svc.s,svc.model).once())
    with svc.db.tx() as c:
        username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
        othername=c.execute('SELECT username FROM users WHERE id=%s',(other,)).fetchone()['username']
        stored=c.execute('SELECT storage_key FROM documents WHERE id=%s',(doc['id'],)).fetchone()['storage_key']
    with TestClient(create_app(svc.s,FakeModel())) as client:
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        sid=client.post('/sessions').json()['id']
        response=client.post('/sessions/'+sid+'/runs',json={'question':'fund 123456','knowledgeBaseIds':[kb]})
        rid=response.headers['x-run-id']
        messages=client.get('/sessions/'+sid+'/messages').json()
        mids=[m['id'] for m in messages]
        with svc.db.tx() as c:
            assert c.execute('SELECT 1 FROM citations WHERE message_id=ANY(%s::uuid[])',(mids,)).fetchone()
            assert c.execute('SELECT 1 FROM run_events WHERE run_id=%s',(rid,)).fetchone()
            audit_ids=[r['id'] for r in c.execute('SELECT id FROM audit_events WHERE actor_id=%s',(u,)).fetchall()]
        other_token=client.post('/auth/login',json={'username':othername,'password':'test-password'}).json()['access_token']
        assert client.delete('/sessions/'+sid,headers={'Authorization':'Bearer '+other_token}).status_code==404
        assert client.delete('/sessions/'+sid,headers={'Authorization':''}).status_code==401
        assert client.get('/sessions/'+sid+'/messages').json()==messages
        deleted=client.delete('/sessions/'+sid)
        assert deleted.status_code==200 and deleted.json()=={'id':sid,'status':'deleted'}
        assert client.delete('/sessions/'+sid).status_code==404
        assert client.get('/sessions/'+sid+'/messages').status_code==404
        assert all(s['id']!=sid for s in client.get('/sessions').json())
        assert client.get('/documents/'+doc['id']+'/blocks').status_code==200
        with svc.db.tx() as c:
            assert not c.execute('SELECT 1 FROM sessions WHERE id=%s',(sid,)).fetchone()
            assert not c.execute('SELECT 1 FROM messages WHERE session_id=%s',(sid,)).fetchone()
            assert not c.execute('SELECT 1 FROM agent_runs WHERE session_id=%s',(sid,)).fetchone()
            assert not c.execute('SELECT 1 FROM run_events WHERE run_id=%s',(rid,)).fetchone()
            assert not c.execute('SELECT 1 FROM citations WHERE message_id=ANY(%s::uuid[])',(mids,)).fetchone()
            remaining=[r['id'] for r in c.execute('SELECT id FROM audit_events WHERE actor_id=%s',(u,)).fetchall()]
            assert set(audit_ids)<=set(remaining)
            assert c.execute("SELECT count(*) AS n FROM audit_events WHERE action='delete_session' AND resource_id=%s AND actor_id=%s",(sid,u)).fetchone()['n']==1
        assert (svc.s.storage/stored).read_bytes()==b'fund 123456'


def test_http_delete_session_busy_and_stale_run(system):
    svc,u,_,kb,_=system
    with svc.db.tx() as c:
        username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    with TestClient(create_app(svc.s,FakeModel())) as client:
        token=client.post('/auth/login',json={'username':username,'password':'test-password'}).json()['access_token']
        client.headers['Authorization']='Bearer '+token
        sid=client.post('/sessions').json()['id']
        rid,_,_=Runtime(svc).begin(u,sid,[kb],'pending')
        response=client.delete('/sessions/'+sid)
        assert response.status_code==409 and response.json()['error']['code']=='SESSION_BUSY'
        assert len(client.get('/sessions/'+sid+'/messages').json())==1
        assert client.get('/sessions/'+sid+'/runs').json()[0]['state']=='running'
        with svc.db.tx() as c:
            assert not c.execute("SELECT 1 FROM audit_events WHERE action='delete_session' AND resource_id=%s",(sid,)).fetchone()
            c.execute("UPDATE agent_runs SET started_at=now()-interval '181 seconds' WHERE id=%s",(rid,))
        assert client.delete('/sessions/'+sid).status_code==200
        empty=client.post('/sessions').json()['id']
        assert client.delete('/sessions/'+empty).status_code==200


async def test_long_term_memory_isolation_and_version_invalidation(system):
    from pkmia.memory import create_preference, delete_memory, invalidate_for_document, list_memories, load_scoped_active_memories
    svc, u, other, kb, kb2 = system
    d = svc.upload(u, kb, '化工A概要.txt', '易方达化工ETF联接A管理费0.15%，托管费0.05%。'.encode())
    assert await Worker(svc.db, svc.s, svc.model).once()

    # 1. Completed cited run persists a version-pinned verified_fact + extracted preference
    events, _ = await agent_case(
        system, FakeModel(), question='请记住以后都区分A/C份额；核查化工A管理费率', ids=[kb]
    )
    assert events[-1]['status'] == 'completed'
    mems = list_memories(svc.db, u)
    kinds = {m['kind'] for m in mems}
    assert 'preference' in kinds and 'verified_fact' in kinds
    assert all(m['status'] == 'active' for m in mems)

    # 2. User isolation & KB scope isolation
    assert list_memories(svc.db, other) == []
    with pytest.raises(DomainError, match='NOT_FOUND'):
        delete_memory(svc.db, other, mems[0]['id'])
    kb1_scoped = load_scoped_active_memories(svc.db, u, [kb])
    kb2_scoped = load_scoped_active_memories(svc.db, u, [kb2])
    assert any(m['kind'] == 'verified_fact' for m in kb1_scoped)
    assert not any(m['kind'] == 'verified_fact' for m in kb2_scoped)

    # 3. Document version update marks old verified_fact stale
    with svc.db.tx() as c:
        updated = invalidate_for_document(c, d['id'], 'VERSION_UPDATED', keep_version_id=uuid4())
    assert updated >= 1
    mems_after_ver = list_memories(svc.db, u)
    fact = next(m for m in mems_after_ver if m['kind'] == 'verified_fact')
    assert fact['status'] == 'stale' and fact['stale_reason'] == 'VERSION_UPDATED'
    assert not any(m['kind'] == 'verified_fact' for m in load_scoped_active_memories(svc.db, u, [kb]))

    # 4. Re-verify fresh fact then delete document -> DOCUMENT_DELETED stale
    events2, _ = await agent_case(system, FakeModel(), question='核查化工A管理费率', ids=[kb])
    assert events2[-1]['status'] == 'completed'
    svc.delete(u, d['id'])
    mems_after_del = list_memories(svc.db, u)
    assert any(m['kind'] == 'verified_fact' and m['status'] == 'stale' and m['stale_reason'] == 'DOCUMENT_DELETED' for m in mems_after_del)
    assert not any(m['kind'] == 'verified_fact' for m in load_scoped_active_memories(svc.db, u, [kb]))

    # 5. Manual preference CRUD
    pref = create_preference(svc.db, u, '默认同时列出个人与机构赎回档')
    assert delete_memory(svc.db, u, pref['id'])['status'] == 'deleted'
