"""Opt-in local HTTP + real worker/model verification on an explicit public sample allowlist."""
import asyncio
import hashlib
import json
from pathlib import Path
from uuid import uuid4
import httpx
import uvicorn
from .config import Settings,ROOT
from .db import Database,DomainError
from .auth import seed_user
from .model import Model
from .worker import Worker
from .api import create_app


async def main():
    import argparse
    parser=argparse.ArgumentParser(); parser.add_argument('--samples',type=Path,required=True)
    args=parser.parse_args()
    s=Settings.load()
    # Explicitly excludes API instructions, credentials, and unrelated documents.
    files=[next(args.samples.glob('易方达中证细分化工*联接发起式C*概要.pdf')),
           args.samples/'贝莱德基金管理有限公司基金费率一览.docx',
           args.samples/'易方达基金管理有限公司关于旗下部分基金新增流动性服务商的公告.txt']
    model=Model(s); app=create_app(s,model)
    config=uvicorn.Config(app,host='127.0.0.1',port=8766,log_level='error',access_log=False)
    server=uvicorn.Server(config)
    task=asyncio.create_task(server.serve())
    report={'samples':[],'checks':{},'limitations':['Not the 20-case financial evaluation or full product acceptance.']}
    try:
        for _ in range(100):
            if server.started: break
            await asyncio.sleep(.1)
        if not server.started: raise DomainError('LOCAL_SERVER_FAILED')
        db=app.state.service.db
        username='live-'+str(uuid4()); password=str(uuid4()); seed_user(db,username,password)
        worker=Worker(db,s,model)
        async with httpx.AsyncClient(base_url='http://127.0.0.1:8766',timeout=150) as client:
            r=await client.post('/auth/login',json={'username':username,'password':password}); r.raise_for_status()
            client.headers['Authorization']='Bearer '+r.json()['access_token']
            r=await client.post('/knowledge-bases',json={'name':'D1-B public samples'}); r.raise_for_status(); kb=r.json()['id']
            docs=[]
            for path in files:
                data=path.read_bytes()
                r=await client.post('/knowledge-bases/'+kb+'/documents',files={'file':(path.name,data)}); r.raise_for_status()
                ident=r.json()['id']; docs.append(ident)
                for _ in range(100):
                    if not await worker.once(): break
                    status=(await client.get('/documents/'+ident)).json()['status']
                    if status in ('ready','failed'): break
                r=await client.get('/documents/'+ident); r.raise_for_status()
                status=r.json()['status']
                report['samples'].append({'name':path.name,'sha256':hashlib.sha256(data).hexdigest(),'status':status,'errorCode':r.json().get('error_code')})
                if status!='ready': raise DomainError('SAMPLE_INGESTION_FAILED')
            for name,params in [('search',{'query':'基金费率','knowledgeBaseIds':[kb],'topK':3})]:
                r=await client.get('/search',params=params); r.raise_for_status()
                report['checks']['hybridSearch']=bool(r.json()['chunks'])
            r=await client.get('/documents/'+docs[0]+'/blocks'); r.raise_for_status()
            report['checks']['readBlocks']=bool(r.json()['blocks'])
            r=await client.post('/sessions'); r.raise_for_status(); session=r.json()['id']
            tool_names=set(); references=[]
            for question in ['请先列出库里的文件，再检索并读取一份原文，概述资料包含什么信息并引用来源。',
                             '它们分别来自哪些文档？请再次检索核对并引用。']:
                async with client.stream('POST','/sessions/'+session+'/runs',json={'question':question,'knowledgeBaseIds':[kb]}) as response:
                    response.raise_for_status()
                    events=[]
                    async for line in response.aiter_lines():
                        if line.startswith('data: '): events.append(json.loads(line[6:]))
                for e in events:
                    if e['type']=='tool_finished': tool_names.add(e['tool']); references.extend(e.get('citations',[]))
                if not events or events[-1].get('status')!='completed':
                    report['lastRunError']=events[-1].get('errorCode') if events else 'NO_EVENTS'
                    raise DomainError('LIVE_RUN_FAILED')
            report['checks']['realModelMultiturn']=True
            report['realToolsUsed']=sorted(tool_names)
            report['checks']['threeRealTools']=tool_names=={'search_chunks','list_files','read_document'}
            # Resolve only citations actually persisted on an answer.
            with db.tx() as c:
                cited=c.execute('SELECT ci.id FROM citations ci JOIN messages m ON m.id=ci.message_id WHERE m.session_id=%s LIMIT 1',(session,)).fetchone()
            if cited:
                r=await client.get('/citations/'+str(cited['id'])); r.raise_for_status()
                report['checks']['citationResolvable']=r.json()['available']
            else: report['checks']['citationResolvable']=False
            r=await client.delete('/documents/'+docs[0]); r.raise_for_status()
            r=await client.get('/search',params={'query':'基金','knowledgeBaseIds':[kb],'topK':10}); r.raise_for_status()
            report['checks']['deleteInvisible']=all(x['document_id']!=docs[0] for x in r.json()['chunks'])
        report['status']='passed' if all(report['checks'].values()) else 'failed'
    except DomainError as e: report.update(status='failed',errorCode=e.code)
    except Exception: report.update(status='failed',errorCode='VERIFICATION_FAILED')
    finally:
        server.should_exit=True
        await task
        (ROOT/'artifacts/d1b-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(report,ensure_ascii=False,indent=2))
    if report['status']!='passed': raise SystemExit(1)


if __name__=='__main__': asyncio.run(main())
