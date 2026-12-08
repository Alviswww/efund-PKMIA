"""Opt-in real HTTP/model checks against seeded demo libraries (four bounded runs)."""
import asyncio
import json
import os
import re
import time
from pathlib import Path
import httpx
from .config import Settings, ROOT
from .seed_dataset import PRODUCTS, PEERS, RULES


async def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',action='append',choices=['fast','comparison','followup','cross_library','empty_document'])
    parser.add_argument('--output',type=Path,default=ROOT/'artifacts/d2-agentic-live.json')
    args=parser.parse_args(); Settings.load()
    report={'cases':[], 'status':'failed'}
    try:
        async with httpx.AsyncClient(base_url='http://127.0.0.1:8000',timeout=180) as client:
            response=await client.post('/auth/login',json={'username':os.environ.get('PKMIA_DEMO_USERNAME','demo'),
                'password':os.environ['PKMIA_DEMO_PASSWORD']})
            response.raise_for_status(); client.headers['Authorization']='Bearer '+response.json()['access_token']
            response=await client.get('/knowledge-bases'); response.raise_for_status()
            bases={x['name']:x['id'] for x in response.json()}
            session=(await client.post('/sessions')).json()['id']
            cases=[
                ('fast','易方达化工ETF联接发起式A的管理费、托管费年费率各是多少？请引用原文。',[bases[PRODUCTS]],session),
                ('comparison','对比易方达化工ETF联接发起式A与C的费率结构及申购、赎回规则，逐项列出差异，核对份额类别和费率单位并引用。',[bases[PRODUCTS]],None),
                ('followup','沿用上一轮有效证据，解释这两项费用的计费基数，仍引用来源。',[bases[PRODUCTS]],session),
                ('empty_document','请先列出同业基金库文件，核查广发基金产品.docx是否成功解析。如果失败，说明错误码和为何不能据此回答基金费率，不要用其他文件替代或猜测。',[bases[PEERS]],None),
                ('cross_library','跨库合规核对：华夏优势增长2026年第一季度报告的报告期、财务数据是否审计，以及信息披露准则对季度报告内容的要求。分别引用季报与准则，明确可核实范围。',[bases[PEERS],bases[RULES]],None),
            ]
            selected=set(args.case or [c[0] for c in cases])
            if 'followup' in selected: selected.add('fast')
            for name,question,ids,sid in cases:
                if name not in selected: continue
                if sid is None: sid=(await client.post('/sessions')).json()['id']
                events=[]; start=time.monotonic()
                async with client.stream('POST',f'/sessions/{sid}/runs',json={'question':question,'knowledgeBaseIds':ids}) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if line.startswith('data: '): events.append(json.loads(line[6:]))
                answer=''.join(e.get('text','') for e in events if e['type']=='text_delta')
                citations=set(re.findall(r'\[cite:([^\]]+)\]',answer)); sources=[]
                for cid in sorted(citations):
                    r=await client.get('/citations/'+cid); r.raise_for_status()
                    sources.append({'citationId':cid,**r.json()})
                check={'name':name,'sessionId':sid,'question':question,'seconds':round(time.monotonic()-start,2),
                       'events':events,'answer':answer,'sources':sources}
                check['passed']=bool(events and events[-1].get('status')=='completed' and citations and
                    all(s['available'] for s in sources) and [e['sequence'] for e in events]==list(range(1,len(events)+1)))
                if name=='empty_document':
                    check['passed']=bool(events and events[-1].get('status')=='completed' and not citations and
                        'EMPTY_TEXT' in answer and any(e['type']=='tool_finished' and e['tool']=='list_files' for e in events))
                if name=='fast':
                    check['passed'] &= (not any(e['type']=='plan_updated' for e in events) and '0.15%' in answer and '0.05%' in answer)
                if name=='comparison':
                    check['passed'] &= all(value in answer for value in ('032487','032488','0.15%','0.05%')) and bool(re.search(r'0\.20?%',answer))
                    check['passed'] &= any(e['type']=='plan_updated' for e in events) and sum(e['type']=='subagent_finished' and e['status']=='completed' for e in events)>=2
                if name=='followup':
                    previous=set(re.findall(r'\[cite:([^\]]+)\]',report['cases'][0]['answer']))
                    check['reusedCitation']=bool(previous & citations)
                    check['passed'] &= check['reusedCitation']
                if name=='cross_library':
                    check['passed'] &= '未经审计' in answer and bool(re.search(r'不能|无法|不构成|不适用|仅.*参考',answer))
                    check['passed'] &= any(s['snapshot']['name'].endswith('第一季度报告.pdf') for s in sources) and any(s['snapshot']['name']=='公开募集证券投资基金信息披露内容与格式准则.pdf' for s in sources)
                report['cases'].append(check)
                print(name, 'passed' if check['passed'] else 'failed', check['seconds'], flush=True)
            report['status']='passed' if all(c['passed'] for c in report['cases']) else 'failed'
    except Exception:
        report['errorCode']='LIVE_VERIFICATION_FAILED'
    finally:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    if report['status']!='passed': raise SystemExit(1)


if __name__=='__main__': asyncio.run(main())
