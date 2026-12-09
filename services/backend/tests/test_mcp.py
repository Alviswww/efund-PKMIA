"""Real stdio subprocesses; deterministic HTTP Embedding fixture, no external MCP."""
import hashlib
import json
import os
import sys
import subprocess
import threading
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pkmia.auth import login
from pkmia.tools import SCHEMAS
from pkmia.worker import Worker
from test_backend import isolated_database, system


@pytest.fixture
def embedding_url():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            body=json.dumps({'data':[{'index':i,'embedding':[1.0]+[0.0]*1023} for i,_ in enumerate(data['input'])]}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown(); server.server_close(); thread.join()


@asynccontextmanager
async def client(svc, token, embedding_url, whitelist=None):
    env={**os.environ,'PKMIA_MCP_TOKEN':token,'PKMIA_MODEL_BASE_URL':embedding_url,
         'PKMIA_STORAGE_DIR':str(svc.s.storage)}
    env.pop('PKMIA_MCP_KB_IDS',None)
    if whitelist is not None: env['PKMIA_MCP_KB_IDS']=whitelist
    params=StdioServerParameters(command=sys.executable,args=['-m','pkmia.mcp_server'],
        cwd=str(Path(__file__).resolve().parents[1]),env=env)
    async with stdio_client(params) as (reader,writer):
        async with ClientSession(reader,writer) as session:
            await session.initialize()
            yield session


async def call(session,name,args=None,code=None):
    result=await session.call_tool(name,args or {})
    data=json.loads(result.content[0].text)
    assert result.structuredContent==data
    assert result.isError == (code is not None)
    if code: assert data=={'error':{'code':code}}
    return data


def token_for(svc,user):
    with svc.db.tx() as c:
        username=c.execute('SELECT username FROM users WHERE id=%s',(user,)).fetchone()['username']
    return login(svc.db,username,'test-password')


async def test_stdio_chain_and_dynamic_scope(system,embedding_url):
    svc,u,other,kb,kb2=system
    token=token_for(svc,u)
    foreign=svc.create_kb(other,'private')['id']
    foreign_doc=svc.upload(other,foreign,'private.txt',b'private')
    doc=svc.upload(u,kb,'fund.txt',b'fund 123456 fee 0.15%')
    await Worker(svc.db,svc.s,svc.model).once()
    await Worker(svc.db,svc.s,svc.model).once()
    pending=svc.upload(u,kb,'pending.txt',b'pending fund')
    async with client(svc,token,embedding_url) as session:
        tools=(await session.list_tools()).tools
        names={t.name for t in tools}
        assert names=={'list_knowledge_bases',*SCHEMAS}
        for t in tools:
            assert t.annotations.readOnlyHint is True
            assert t.inputSchema == (SCHEMAS[t.name].model_json_schema() if t.name in SCHEMAS else
                {'type':'object','properties':{},'additionalProperties':False})
        root=Path(__file__).resolve().parents[3]
        for skill in ('pkmia-knowledge-base','fund-report-verification'):
            text=(root/'skills'/skill/'SKILL.md').read_text()
            assert all(name in text for name in names)
        assert len((await call(session,'list_knowledge_bases'))['knowledgeBases'])==2
        assert len((await call(session,'list_files',{'knowledgeBaseId':kb}))['files'])==2
        args={'query':'fund','knowledgeBaseIds':[kb],'topK':2}
        assert (await call(session,'search_chunks',args))['chunks'][0]['document_id']==doc['id']
        read={'documentId':doc['id'],'startBlock':0,'maxBlocks':1}
        assert '0.15%' in (await call(session,'read_document',read))['blocks'][0]['text']
        await call(session,'list_files',{'knowledgeBaseId':foreign},'NOT_FOUND')
        await call(session,'search_chunks',{**args,'knowledgeBaseIds':[foreign]},'NOT_FOUND')
        await call(session,'read_document',{**read,'documentId':foreign_doc['id']},'NOT_FOUND')
        await call(session,'read_document',{**read,'documentId':pending['id']},'NOT_READY')
        for name,bad in [('list_knowledge_bases',{'user_id':str(u)}),('list_files',{'knowledgeBaseId':'bad'}),
                         ('search_chunks',{**args,'topK':True}),('search_chunks',{**args,'token':'secret'}),
                         ('read_document',{**read,'maxBlocks':0})]:
            await call(session,name,bad,'INVALID_ARGUMENTS')
        await call(session,'secret_admin_tool',{},'UNKNOWN_TOOL')
        new=svc.create_kb(u,'new')['id']
        assert new in {k['id'] for k in (await call(session,'list_knowledge_bases'))['knowledgeBases']}
        with svc.db.tx() as c: c.execute('DELETE FROM knowledge_bases WHERE id=%s',(new,))
        assert new not in {k['id'] for k in (await call(session,'list_knowledge_bases'))['knowledgeBases']}
        await call(session,'list_files',{'knowledgeBaseId':new},'NOT_FOUND')
        svc.delete(u,doc['id'])
        await call(session,'read_document',read,'NOT_FOUND')
        assert not (await call(session,'search_chunks',args))['chunks']
        with svc.db.tx() as c:
            c.execute('UPDATE auth_tokens SET expires_at=now() WHERE token_hash=%s',(hashlib.sha256(token.encode()).hexdigest(),))
        await call(session,'list_knowledge_bases',code='UNAUTHORIZED')
    with svc.db.tx() as c:
        events=c.execute("SELECT action FROM audit_events WHERE action LIKE 'mcp:%%'").fetchall()
    assert any(e['action']=='mcp:search_chunks:ok' for e in events)
    assert any(e['action']=='mcp:unknown:UNKNOWN_TOOL' for e in events)
    assert not any('secret' in e['action'] or 'fund' in e['action'] for e in events)


async def test_whitelist_and_invalid_tokens(system,embedding_url):
    svc,u,other,kb,kb2=system
    token=token_for(svc,u)
    foreign=svc.create_kb(other,'foreign')['id']
    excluded=svc.upload(u,kb2,'excluded.txt',b'excluded')
    async with client(svc,token,embedding_url,kb) as session:
        assert [k['id'] for k in (await call(session,'list_knowledge_bases'))['knowledgeBases']]==[kb]
        await call(session,'list_files',{'knowledgeBaseId':kb2},'NOT_FOUND')
        await call(session,'search_chunks',{'query':'x','knowledgeBaseIds':[kb2],'topK':1},'NOT_FOUND')
        await call(session,'read_document',{'documentId':excluded['id'],'startBlock':0,'maxBlocks':1},'NOT_FOUND')
    for whitelist in ('', 'bad', kb+',',kb+','+foreign,str(uuid4())):
        async with client(svc,token,embedding_url,whitelist) as session:
            await call(session,'list_knowledge_bases',code='INVALID_SCOPE')
            await call(session,'list_files',{'knowledgeBaseId':kb},'INVALID_SCOPE')
    new=svc.create_kb(u,'delete me')['id']
    async with client(svc,token,embedding_url,new) as session:
        await call(session,'list_knowledge_bases')
        with svc.db.tx() as c: c.execute('DELETE FROM knowledge_bases WHERE id=%s',(new,))
        await call(session,'list_knowledge_bases',code='INVALID_SCOPE')
    for invalid in ('','invalid-token'):
        async with client(svc,invalid,embedding_url) as session:
            await call(session,'list_knowledge_bases',code='UNAUTHORIZED')


def test_cli_token_stdout_only(system):
    svc,u,_,_,_=system
    with svc.db.tx() as c:
        username=c.execute('SELECT username FROM users WHERE id=%s',(u,)).fetchone()['username']
    result=subprocess.run([sys.executable,'-m','pkmia.cli','mcp-token','--username',username],
        cwd=Path(__file__).resolve().parents[1],env=os.environ.copy(),input='test-password\n',
        capture_output=True,text=True,timeout=20,start_new_session=True)
    assert result.returncode==0
    token=result.stdout.strip()
    assert len(result.stdout.splitlines())==1 and len(token)>30
    assert token not in result.stderr and 'test-password' not in result.stderr
    from pkmia.auth import authenticate
    assert authenticate(svc.db,token)==u
    failed=subprocess.run([sys.executable,'-m','pkmia.cli','mcp-token','--username',username],
        cwd=Path(__file__).resolve().parents[1],env=os.environ.copy(),input='wrong-password\n',
        capture_output=True,text=True,timeout=20,start_new_session=True)
    assert failed.returncode==1 and failed.stdout==''
    assert 'wrong-password' not in failed.stderr and 'UNAUTHORIZED' in failed.stderr
