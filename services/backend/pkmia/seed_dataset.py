"""Import the explicit public fund manifest through Service and the real worker."""
import argparse
import asyncio
import json
import time
from pathlib import Path
from .config import Settings
from .db import Database, DomainError
from .model import Model
from .service import Service
from .worker import Worker
from .migrate import check_profile

PRODUCTS='易方达产品资料与公告'
PEERS='同业基金季报与费率对比'
RULES='监管准则与合规依据'
LINK='易方达中证细分化工产业主题交易型开放式指数证券投资基金发起式联接基金（易方达中证细分化工产业主题ETF联接发起式'
# Exact names, no directory glob: API notes and all other files are excluded.
MANIFEST=[
    (LINK+'A）基金产品资料概要.pdf',PRODUCTS,('产品资料概要',),{'share_class':'A'}),
    (LINK+'C）基金产品资料概要.pdf',PRODUCTS,('产品资料概要',),{'share_class':'C'}),
    ('易方达中证A500成长交易型开放式指数证券投资基金基金产品资料概要.pdf',PRODUCTS,('产品资料概要',),{'share_class':'场内ETF'}),
    ('易方达基金管理有限公司关于旗下部分基金新增流动性服务商的公告.txt',PRODUCTS,('临时公告',),{}),
    ('华夏优势增长混合型证券投资基金2026年第一季度报告.pdf',PEERS,('定期报告','2026Q1季报'),{'report_period':'2026Q1'}),
    ('华夏平稳增长混合型证券投资基金2026年第一季度报告.pdf',PEERS,('定期报告','2026Q1季报'),{'report_period':'2026Q1'}),
    ('贝莱德基金管理有限公司基金费率一览.docx',PEERS,('产品与费率',),{}),
    ('广发基金产品.docx',PEERS,('产品与费率',),{}),
    ('景顺长城全球半导体芯片产业股票型证券投资基金（QDIILOF）二级市场交易价格溢价风险提示公告.pdf',PEERS,('风险与上市公告',),{}),
    ('景顺长城国证粮食产业交易型开放式指数证券投资基金基金资产净值连续低于5000万元的提示性公告.txt',PEERS,('风险与上市公告',),{}),
    ('鹏华中证家电龙头交易型开放式指数证券投资基金上市交易提示性公告.docx',PEERS,('风险与上市公告',),{}),
    ('公开募集证券投资基金信息披露内容与格式准则.pdf',RULES,('信息披露准则',),{}),
]


async def seed(service, directory, username, timeout=600):
    for name,*_ in MANIFEST:
        path=directory/name
        if not path.is_file() or path.is_symlink(): raise DomainError('DATASET_FILE_MISSING')
    with service.db.tx() as c:
        user=c.execute('SELECT id FROM users WHERE username=%s AND active',(username,)).fetchone()
    if not user: raise DomainError('DATASET_USER_NOT_FOUND')
    user=user['id']; docs=[]; bases={}; folders={}
    # Serialize manifest creation across concurrent seed invocations; normal Service
    # operations keep their own short transactions and existing hash deduplication.
    with service.db.tx() as guard:
        guard.execute('SELECT pg_advisory_xact_lock(7820102)')
        for name,base,parts,metadata in MANIFEST:
            if base not in bases:
                with service.db.tx() as c:
                    row=c.execute('SELECT id FROM knowledge_bases WHERE owner_id=%s AND name=%s ORDER BY id LIMIT 1',(user,base)).fetchone()
                bases[base]=str(row['id']) if row else service.create_kb(user,base)['id']
            kb=bases[base]; parent=None
            for part in parts:
                key=(kb,parent,part)
                if key not in folders:
                    with service.db.tx() as c:
                        row=c.execute('SELECT id FROM folders WHERE knowledge_base_id=%s AND parent_id IS NOT DISTINCT FROM %s::uuid AND name=%s ORDER BY id LIMIT 1',(kb,parent,part)).fetchone()
                    folders[key]=str(row['id']) if row else service.folder(user,kb,part,parent)['id']
                parent=folders[key]
            uploaded=service.upload(user,kb,name,(directory/name).read_bytes(),parent,metadata)
            docs.append({'name':name,'id':uploaded['id'],'deduplicated':uploaded['deduplicated']})
    deadline=time.monotonic()+timeout; worker=Worker(service.db,service.s,service.model)
    while True:
        report=[]
        with service.db.tx() as c:
            for doc in docs:
                row=service.document(c,user,doc['id'])
                counts=c.execute('SELECT count(*) AS blocks FROM source_blocks WHERE version_id=%s',(row['current_version_id'],)).fetchone()
                vectors=c.execute('SELECT count(*) AS chunks FROM chunks WHERE version_id=%s',(row['current_version_id'],)).fetchone()
                report.append({**doc,'status':row['status'],'blocks':counts['blocks'],'chunks':vectors['chunks'],'error_code':row['error_code']})
        if all(d['status'] in ('ready','failed') for d in report) or time.monotonic()>=deadline: break
        if not await worker.once(): await asyncio.sleep(.25)
    return {'username':username,'knowledgeBases':bases,'documents':report,
            'status':'passed' if all(d['status']=='ready' and d['chunks']>0 for d in report) else 'failed'}


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--dir',type=Path,required=True)
    parser.add_argument('--username',default='demo')
    args=parser.parse_args()
    settings=Settings.load(); db=Database(settings.database_url); db.open(); model=Model(settings)
    try:
        check_profile(db,settings)
        report=await seed(Service(db,settings,model),args.dir,args.username)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        if report['status']!='passed': raise SystemExit(1)
    finally:
        await model.close(); db.close()


if __name__=='__main__': asyncio.run(main())
