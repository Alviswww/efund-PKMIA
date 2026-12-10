"""Observe failed HTTP responses without changing frozen evaluation requests."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import re

from pkmia.config import Settings
from pkmia.dual_eval import OUT, run
from pkmia.model import Model


def redact(value, settings):
    text=str(value)
    for secret in (settings.api_key,settings.base_url,*settings.headers.values()):
        if secret: text=text.replace(secret,'[redacted]')
    return re.sub(r'https?://\S+','[endpoint]',text)[:1500]


def observer(settings):
    async def record(response):
        if response.status_code<400: return
        entry={'time':datetime.now(timezone.utc).isoformat(),'http_status':response.status_code}
        try:
            payload=json.loads(await response.aread())
            error=payload.get('error',payload) if isinstance(payload,dict) else payload
            entry['error']={k:redact(v,settings) for k,v in error.items() if k in ('code','type','message')} if isinstance(error,dict) else redact(error,settings)
        except Exception as exc: entry['observation_error']=type(exc).__name__
        try:
            with (OUT/'http-errors.jsonl').open('a') as output:
                output.write(json.dumps(entry,ensure_ascii=False)+'\n')
        except OSError: pass  # Diagnostic logging must not change model error handling.
    return record


async def probe():
    settings=Settings.load(); model=Model(settings)
    record={'time':datetime.now(timezone.utc).isoformat(),'purpose':'availability diagnosis, separate from formal cases','max_tokens':8,'generation_requests':1}
    with (OUT/'diagnostic-budget.jsonl').open('a') as output: output.write(json.dumps(record)+'\n')
    try:
        response=await model.client.post(settings.base_url+'/chat/completions',json={
            'model':settings.chat_model,'messages':[{'role':'user','content':'Reply OK.'}],
            'max_tokens':8,'thinking':{'type':'disabled'}})
        record['http_status']=response.status_code
        if response.is_success: record['usage']=response.json().get('usage')
    except Exception as exc:
        record['exception']=type(exc).__name__
    finally: await model.close()
    with (OUT/'diagnostic-results.jsonl').open('a') as output: output.write(json.dumps(record)+'\n')
    print(json.dumps(record),flush=True)


def install():
    original=Model.__init__
    def observed(self,*args,**kwargs):
        original(self,*args,**kwargs)
        self.client.event_hooks['response'].append(observer(self.s))
    Model.__init__=observed


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--stage',choices=('probe','run'),required=True);args=parser.parse_args()
    install()
    try: asyncio.run(probe() if args.stage=='probe' else run())
    except Exception as exc:
        print('OBSERVED_EVAL_STOPPED: '+type(exc).__name__+'; inspect checkpoints; no automatic retry',flush=True)
        raise SystemExit(1) from None
