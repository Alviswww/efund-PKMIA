"""Isolated Compose/Nginx smoke test with a local model stub and backup recovery."""
import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import ROOT, Settings
from .eval_runner import save


async def verify(output_dir):
    settings = Settings.load(); output_dir.mkdir(parents=True, exist_ok=True)
    files = output_dir / 'files'; files.mkdir(exist_ok=True)
    # Separate project, named database volume, bind directory and host ports.
    project = 'pkmia-c-smoke'
    env = {**os.environ, 'COMPOSE_PROJECT_NAME': project, 'PKMIA_DB_PORT': '55433',
           'PKMIA_API_PORT': '18000', 'PKMIA_WEB_PORT': '18080', 'PKMIA_COMPOSE_STORAGE_DIR': str(files)}
    stub_env = {'PKMIA_MODEL_BASE_URL': 'http://127.0.0.1:18081', 'PKMIA_MODEL_API_KEY': 'local-stub',
                'PKMIA_MODEL_HEADERS_JSON': '{}'}
    override = output_dir / 'override.json'
    override.write_text(json.dumps({'services': {
        'api': {'environment': stub_env},
        'worker': {'environment': stub_env, 'network_mode': 'service:api',
                   'depends_on': {'api': {'condition': 'service_healthy'}}}}}))
    command = ['docker', 'compose', '-p', project, '-f', str(ROOT / 'docker-compose.yml'), '-f', str(override)]
    report = {'status': 'incomplete', 'model': 'local HTTP stub inside API container', 'checks': {}}
    report_path = output_dir / 'compose.json'; save(report_path, report)
    log = (output_dir / 'compose.log').open('w')

    async def compose(*args):
        process = await asyncio.create_subprocess_exec(*command, *args, cwd=ROOT, env=env, stdout=log, stderr=log)
        if await process.wait() != 0: raise RuntimeError('Compose command failed; see local log')

    async def stub():
        await compose('exec', '-d', 'api', 'python', '-c',
            'import uvicorn,os; from pkmia.load_verify import model_stub; '
            'uvicorn.run(model_stub(int(os.environ.get("PKMIA_EMBEDDING_DIMENSIONS","1024"))),'
            'host="127.0.0.1",port=18081,log_level="error",access_log=False)')
        await asyncio.sleep(1)

    try:
        await compose('up', '-d', '--build', '--wait')
        await stub()
        async with httpx.AsyncClient(base_url='http://127.0.0.1:18080', timeout=60) as client:
            response = await client.get('/'); report['checks']['web_home'] = response.status_code == 200 and '<div id="root">' in response.text
            response = await client.get('/api/health'); report['checks']['proxy_health'] = response.status_code == 200 and response.json()['status'] == 'ok'
            async def login():
                response = await client.post('/api/auth/login', json={'username': os.getenv('PKMIA_DEMO_USERNAME', 'demo'), 'password': os.environ['PKMIA_DEMO_PASSWORD']})
                response.raise_for_status(); client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
            await login(); report['checks']['proxy_login'] = True
            response = await client.post('/api/knowledge-bases', json={'name': 'Compose smoke'}); response.raise_for_status()
            kb = response.json()['id']
            response = await client.post('/api/knowledge-bases/' + kb + '/documents', files={'file': ('compose.txt', b'COMPOSE_PERSISTENT fund SAFE2026')})
            response.raise_for_status(); doc = response.json()['id']
            for _ in range(200):
                response = await client.get('/api/documents/' + doc); response.raise_for_status()
                if response.json()['status'] == 'ready': break
                await asyncio.sleep(.1)
            report['checks']['worker_ingestion'] = response.json()['status'] == 'ready'
            response = await client.post('/api/sessions'); response.raise_for_status(); sid = response.json()['id']
            events = []; times = []; start = time.monotonic()
            async with client.stream('POST', '/api/sessions/' + sid + '/runs', json={'question': '基金代码', 'knowledgeBaseIds': [kb]}) as response:
                response.raise_for_status()
                report['checks']['sse_content_type'] = 'text/event-stream' in response.headers.get('content-type', '')
                async for line in response.aiter_lines():
                    if line.startswith('data: '): events.append(json.loads(line[6:])); times.append(time.monotonic() - start)
            answer = ''.join(e.get('text', '') for e in events)
            text_times = [t for t, e in zip(times, events) if e['type'] == 'text_delta']
            report['checks']['sse_unbuffered'] = bool(text_times and text_times[0] - times[0] > .05)
            report['checks']['sse_completed'] = bool(events and events[-1].get('status') == 'completed' and 'COMPOSE_PERSISTENT' in answer)
            report['sse_first_event_seconds'] = times[0] if times else None
            report['sse_first_text_seconds'] = text_times[0] if text_times else None
            save(report_path, report)
            await compose('down')  # No --volumes: the test must preserve stored data.
            await compose('up', '-d', '--wait'); await stub(); await login()
            response = await client.get('/api/documents/' + doc)
            report['checks']['compose_down_up_document'] = response.status_code == 200 and response.json()['status'] == 'ready'
            response = await client.get('/api/documents/' + doc + '/blocks')
            report['checks']['compose_down_up_blocks'] = response.status_code == 200 and 'COMPOSE_PERSISTENT' in json.dumps(response.json())
        # The existing recovery tool operates only on the smoke project/port here.
        def with_port(url):
            parts = urlsplit(url)
            return urlunsplit(parts._replace(netloc=parts.netloc.rsplit(':', 1)[0] + ':55433'))
        restore_env = {**env, 'PKMIA_DATABASE_URL': with_port(settings.database_url),
                       'PKMIA_ADMIN_DATABASE_URL': with_port(settings.admin_url), 'PKMIA_STORAGE_DIR': str(files)}
        process = await asyncio.create_subprocess_exec(str(ROOT / 'services/backend/.venv/bin/python'),
            '-m', 'pkmia.verify_persistence', '--output-dir', str(output_dir / 'recovery'),
            cwd=ROOT / 'services/backend', env=restore_env, stdout=log, stderr=log)
        report['checks']['restart_and_backup_restore'] = await process.wait() == 0
        report['status'] = 'passed' if all(report['checks'].values()) else 'failed'
        save(report_path, report)
    except Exception:
        report['status'] = 'failed'; report['errorCode'] = 'COMPOSE_VERIFICATION_FAILED'; save(report_path, report)
        raise
    finally:
        await compose('down')
        log.close()
    print(report['status'])
    return report['status'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'artifacts/c-compose')
    args = parser.parse_args()
    try: passed = asyncio.run(verify(args.output_dir.resolve()))
    except Exception:
        print('COMPOSE_VERIFICATION_FAILED; inspect local compose.log'); passed = False
    if not passed: raise SystemExit(1)


if __name__ == '__main__':
    main()
