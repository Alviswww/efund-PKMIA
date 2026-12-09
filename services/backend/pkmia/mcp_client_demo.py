"""Independent stdio client against the existing public fund dataset (no writes)."""
import argparse
import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .config import ROOT, Settings
from .seed_dataset import PRODUCTS, PEERS, RULES


async def verify(output):
    Settings.load()
    token=os.getenv('PKMIA_MCP_TOKEN')
    if not token:
        async with httpx.AsyncClient(base_url='http://127.0.0.1:8000',timeout=20) as client:
            r=await client.post('/auth/login',json={'username':os.getenv('PKMIA_DEMO_USERNAME','demo'),
                'password':os.environ['PKMIA_DEMO_PASSWORD']})
            r.raise_for_status(); token=r.json()['access_token']
    report={'status':'failed','transport':'stdio','embedding':'real configured service',
            'timestamp':datetime.now(timezone.utc).isoformat(),'documents':[],'checks':[]}
    env={**os.environ,'PKMIA_MCP_TOKEN':token}
    env.pop('PKMIA_MCP_KB_IDS',None)
    params=StdioServerParameters(command=sys.executable,args=['-m','pkmia.mcp_server'],
                                cwd=str(ROOT/'services/backend'),env=env)
    try:
        async with stdio_client(params) as (reader,writer):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                tools=(await session.list_tools()).tools
                report['tools']=[t.name for t in tools]
                assert set(report['tools'])=={'list_knowledge_bases','list_files','search_chunks','read_document'}

                async def call(name,args=None,code=None):
                    r=await session.call_tool(name,args or {})
                    data=json.loads(r.content[0].text)
                    assert r.isError==(code is not None)
                    if code: assert data=={'error':{'code':code}}
                    return data

                bases=(await call('list_knowledge_bases'))['knowledgeBases']
                selected=[b for b in bases if b['name'] in (PRODUCTS,PEERS,RULES)]
                assert len(selected)==3
                for kb in selected:
                    files=(await call('list_files',{'knowledgeBaseId':kb['id']}))['files']
                    for f in files:
                        entry={'name':f['name'],'status':f['status'],'error_code':f['error_code']}
                        read={'documentId':f['id'],'startBlock':0,'maxBlocks':3}
                        if f['name']=='广发基金产品.docx':
                            assert f['status']=='failed' and f['error_code']=='EMPTY_TEXT'
                            await call('read_document',read,'NOT_READY')
                            entry['negative']='NOT_READY / isError=true'
                        else:
                            assert f['status']=='ready'
                            blocks=[]
                            while True:
                                page=await call('read_document',read)
                                blocks.extend(page['blocks'])
                                if page['nextBlock'] is None: break
                                read['startBlock']=page['nextBlock']
                            assert blocks
                            result=await call('search_chunks',{'query':Path(f['name']).stem,
                                'knowledgeBaseIds':[kb['id']],'topK':10})
                            assert result['chunks'] and any(c['document_id']==f['id'] for c in result['chunks'])
                            assert all(c['document_id'] in {d['id'] for d in files if d['status']=='ready'} for c in result['chunks'])
                            entry.update(blocks=len(blocks),retrieved=True,
                                text_sha256=hashlib.sha256(''.join(b['text'] for b in blocks).encode()).hexdigest())
                        report['documents'].append(entry)
                assert len(report['documents'])==12
                assert sum(d['status']=='ready' for d in report['documents'])==11
                await call('read_document',{'documentId':str(uuid4()),'startBlock':0,'maxBlocks':1},'NOT_FOUND')
                await call('search_chunks',{'query':'x','knowledgeBaseIds':[selected[0]['id']],'topK':0},'INVALID_ARGUMENTS')
                report['checks']=['4 tools discovered','11 ready documents read + real embedding retrieval',
                                  'empty DOCX NOT_READY','unknown document NOT_FOUND','invalid args INVALID_ARGUMENTS',
                                  'all negative calls isError=true']
        report['status']='passed'
    except Exception:
        report['error']='Verification failed; no raw exception or credentials retained'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'status':report['status'],'documents':len(report['documents']),'report':str(output)}))
    if report['status']!='passed': raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/d2-mcp-live.json')
    args=parser.parse_args()
    asyncio.run(verify(args.output))


if __name__=='__main__': main()
