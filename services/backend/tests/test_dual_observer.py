import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx


def module():
    path=Path(__file__).parents[1]/'eval/run_dual_observed.py'
    spec=importlib.util.spec_from_file_location('dual_observed',path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


def test_error_observer_redacts_and_preserves_response(tmp_path):
    observer=module();observer.OUT=tmp_path
    settings=SimpleNamespace(api_key='fake-secret',base_url='https://gateway.invalid/v1',headers={'identity':'private-person'})
    payload={'error':{'code':'unavailable','message':'fake-secret private-person https://gateway.invalid/v1','type':'upstream'}}
    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(503,json=payload)),
                                     event_hooks={'response':[observer.observer(settings)]}) as client:
            response=await client.get('https://example.invalid')
            assert response.status_code==503 and response.json()==payload
    asyncio.run(check())
    text=(tmp_path/'http-errors.jsonl').read_text()
    assert all(secret not in text for secret in ('fake-secret','private-person','gateway.invalid'))
    assert json.loads(text)['http_status']==503


def test_success_is_not_logged_and_log_failure_does_not_change_error(tmp_path):
    observer=module();observer.OUT=tmp_path
    settings=SimpleNamespace(api_key='fake',base_url='https://gateway.invalid',headers={})
    async def check():
        callback=observer.observer(settings)
        await callback(httpx.Response(200,json={'usage':{'total_tokens':11}}))
        assert not (tmp_path/'http-errors.jsonl').exists()
        (tmp_path/'http-errors.jsonl').mkdir()
        response=httpx.Response(502,json=['nonstandard','error'])
        await callback(response)
        assert response.status_code==502 and response.json()==['nonstandard','error']
    asyncio.run(check())
