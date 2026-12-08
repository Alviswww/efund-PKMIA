"""Small opt-in live embedding contract probe. Never prints private configuration."""
import asyncio
import json
from .config import Settings,ROOT
from .model import Model
from .db import DomainError


async def main():
    s=Settings.load(); m=Model(s)
    try:
        vectors=await m.embed(['公开基金资料核对测试','基金代码与报告期'])
        report={'embedding':'passed','dimensions':len(vectors[0]),'count':len(vectors)}
    except DomainError as e: report={'embedding':'failed','errorCode':e.code}
    finally: await m.close()
    (ROOT/'artifacts').mkdir(exist_ok=True)
    (ROOT/'artifacts/d1b-embedding-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False))
    if report['embedding']!='passed': raise SystemExit(1)


if __name__=='__main__': asyncio.run(main())
