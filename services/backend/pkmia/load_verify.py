"""Opt-in 5/10/20-session HTTP load and process-failure checks in a disposable DB."""
import argparse
import asyncio
import json
import math
import os
import platform
import re
import signal
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .auth import seed_user
from .config import ROOT, Settings
from .db import Database
from .eval_fixtures import isolated_settings
from .eval_runner import evaluation_api, save, serve_app


def percentile(values, p):
    values = sorted(values)
    return values[max(0, math.ceil(p * len(values)) - 1)] if values else None


def distribution(values):
    return {'samples': len(values), 'p50': statistics.median(values) if values else None,
            'p95': percentile(values, .95)}


def model_stub(dimensions):
    app = FastAPI(); app.state.crash_started = asyncio.Event(); app.state.release = asyncio.Event()
    app.state.calls = {}

    @app.post('/embeddings')
    async def embed(request: Request):
        texts = (await request.json())['input']
        if any('CRASH_FIXTURE' in text for text in texts) and not app.state.release.is_set():
            app.state.crash_started.set()
            await app.state.release.wait()
        await asyncio.sleep(.1)
        return {'data': [{'index': i, 'embedding': [1.] + [0.] * (dimensions - 1)} for i, _ in enumerate(texts)]}

    @app.post('/chat/completions')
    async def chat(request: Request):
        body = await request.json(); messages = body['messages']
        question = next(m['content'] for m in reversed(messages) if m['role'] == 'user')
        app.state.calls[question] = app.state.calls.get(question, 0) + 1
        if question == 'FAULT_429':
            return JSONResponse({'error': {'message': 'simulated rate limit'}}, status_code=429)
        if question == 'FAULT_TIMEOUT':
            await asyncio.sleep(31)
        if messages[-1]['role'] == 'tool':
            chunks = json.loads(messages[-1]['content']).get('chunks', [])
            text = ''.join(x['text'] + '[cite:' + x['citationId'] + ']' for x in chunks)
            delta = {'content': text or '证据不足'}; finish = 'stop'
        else:
            ids = messages[0]['content'].split('允许知识库：')[1].split('\n')[0].split(',')
            delta = {'tool_calls': [{'index': 0, 'id': 'call_load', 'function': {'name': 'search_chunks',
                     'arguments': json.dumps({'query': question, 'knowledgeBaseIds': ids, 'topK': 1})}}]}
            finish = 'tool_calls'
        async def stream():
            await asyncio.sleep(.1)
            if question == 'FAULT_TRUNCATED':
                yield 'data: ' + json.dumps({'choices': [{'delta': {'content': 'partial'}}]}) + '\n\n'
                return
            yield 'data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}],
                                         'usage': {'total_tokens': 5}}) + '\n\ndata: [DONE]\n\n'
        return StreamingResponse(stream(), media_type='text/event-stream')
    return app


async def ask(client, kb, question, session=None):
    if session is None:
        response = await client.post('/sessions'); response.raise_for_status(); session = response.json()['id']
    start = time.monotonic(); first = None; events = []
    async with client.stream('POST', f'/sessions/{session}/runs',
                             json={'question': question, 'knowledgeBaseIds': [kb]}) as response:
        if response.status_code != 200:
            return {'http': response.status_code, 'seconds': time.monotonic() - start, 'events': []}
        async for line in response.aiter_lines():
            if line.startswith('data: '):
                event = json.loads(line[6:]); events.append(event)
                if first is None and event['type'] == 'text_delta': first = time.monotonic() - start
    text = ''.join(e.get('text', '') for e in events if e['type'] == 'text_delta')
    citations = {}
    for cid in re.findall(r'\[cite:([^\]]+)\]', text):
        resolved = await client.get('/citations/' + cid)
        citations[cid] = resolved.json() if resolved.is_success else {}
    return {'http': 200, 'seconds': time.monotonic() - start, 'ttft': first, 'events': events,
            'text': text, 'citations': citations}


def start_worker(settings, log):
    # Explicitly override every model field so a stub run cannot use real credentials.
    env = {**os.environ, 'PKMIA_DATABASE_URL': settings.database_url, 'PKMIA_STORAGE_DIR': str(settings.storage),
           'PKMIA_MODEL_BASE_URL': settings.base_url, 'PKMIA_MODEL_API_KEY': 'local-stub',
           'PKMIA_MODEL_HEADERS_JSON': '{}', 'PKMIA_CHAT_MODEL': settings.chat_model,
           'PKMIA_EMBEDDING_MODEL': settings.embedding_model, 'PKMIA_EMBEDDING_DIMENSIONS': str(settings.dimensions)}
    return subprocess.Popen([sys.executable, '-m', 'pkmia.worker'], cwd=ROOT / 'services/backend',
                            env=env, stdout=log, stderr=log)


async def stop_worker(process):
    if process.poll() is None:
        process.terminate()
        try: await asyncio.wait_for(asyncio.to_thread(process.wait), 5)
        except TimeoutError:
            process.kill(); await asyncio.to_thread(process.wait)


async def wait_ready(client, doc, timeout=30):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        response = await client.get('/documents/' + doc); response.raise_for_status()
        if response.json()['status'] == 'ready': return time.monotonic() - start
        if response.json()['status'] == 'failed': raise ValueError('Fixture ingestion failed')
        await asyncio.sleep(.05)
    raise TimeoutError('Fixture ingestion timeout')


async def sample(db, processes, samples, stop):
    while not stop.is_set():
        with db.tx() as c:
            row = c.execute("SELECT count(*) AS connections, count(*) FILTER (WHERE state='active') AS active, "
                "coalesce(max(extract(epoch FROM (now()-xact_start))) FILTER (WHERE state='idle in transaction'),0) AS idle_seconds "
                'FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()').fetchone()
        rss = {}
        for process in [os.getpid()] + [p.pid for p in processes if p.poll() is None]:
            result = await asyncio.to_thread(subprocess.run, ['ps', '-o', 'rss=', '-p', str(process)], capture_output=True, text=True)
            if result.stdout.strip(): rss[str(process)] = int(result.stdout.strip())
        samples.append({**{k: float(v) for k, v in row.items()}, 'rss_kib': rss})
        await asyncio.sleep(.1)


async def verify(output):
    report = {'status': 'incomplete', 'model': 'deterministic local HTTP stub', 'tiers': [], 'checks': {},
              'environment': {'platform': platform.platform(), 'python': platform.python_version(), 'cpu_count': os.cpu_count()},
              'limits': ['One wave per tier; demonstration measurements, not production capacity.',
                         'Parent RSS includes API, stub and load client; worker RSS sampled separately.',
                         'PostgreSQL activity sampled every ~100 ms; not an instrumented pool peak.']}
    save(output, report)
    stub = model_stub(Settings.load().dimensions)
    processes = []; samples = []; stop = asyncio.Event(); sampler = None
    async with serve_app(stub) as model_url:
        settings = replace(Settings.load(), base_url=model_url, api_key='local-stub', headers={}, agent_mode='react')
        with isolated_settings(settings) as isolated:
            db = Database(isolated.database_url); db.open()
            log_path = output.with_suffix('.workers.log'); log = log_path.open('w')
            try:
                for name in ('load-a', 'load-b'): seed_user(db, name, 'disposable-load-password')
                async with evaluation_api(isolated) as api_url, httpx.AsyncClient(base_url=api_url, timeout=60) as a, httpx.AsyncClient(base_url=api_url, timeout=60) as b:
                    clients = [a, b]; bases = []; docs = []; ingestion_bases = []
                    for i, client in enumerate(clients):
                        response = await client.post('/auth/login', json={'username': ('load-a', 'load-b')[i], 'password': 'disposable-load-password'})
                        response.raise_for_status(); client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
                        response = await client.post('/knowledge-bases', json={'name': f'load-{i}'}); response.raise_for_status()
                        bases.append(response.json()['id'])
                        response = await client.post('/knowledge-bases', json={'name': f'ingestion-{i}'})
                        response.raise_for_status(); ingestion_bases.append(response.json()['id'])
                    processes.extend(start_worker(isolated, log) for _ in range(2))
                    sampler = asyncio.create_task(sample(db, processes, samples, stop))
                    for i, client in enumerate(clients):
                        response = await client.post('/knowledge-bases/' + bases[i] + '/documents', files={'file': ('fund.txt', f'OWNER_{i} 基金代码 SAFE{i}'.encode())})
                        response.raise_for_status(); docs.append(response.json()['id'])
                    report['ingestion_seconds'] = await asyncio.gather(*(wait_ready(clients[i], doc) for i, doc in enumerate(docs)))
                    for n in (5, 10, 20):
                        async def upload_and_wait(i):
                            owner = i % 2; started = time.monotonic()
                            response = await clients[owner].post('/knowledge-bases/' + ingestion_bases[owner] + '/documents',
                                files={'file': (f'queue-{n}-{i}.txt', f'OWNER_{owner} QUEUE_{n}_{i}'.encode())})
                            response.raise_for_status(); ident = response.json()['id']; first_processing = None
                            while time.monotonic() - started < 45:
                                response = await clients[owner].get('/documents/' + ident); response.raise_for_status()
                                state = response.json()['status']; elapsed = time.monotonic() - started
                                if state == 'processing' and first_processing is None: first_processing = elapsed
                                if state == 'ready': return {'queue_observed_seconds': first_processing, 'total_seconds': elapsed}
                                if state == 'failed': raise ValueError('Concurrent upload failed')
                                await asyncio.sleep(.05)
                            raise TimeoutError('Concurrent upload stalled')
                        batch = await asyncio.gather(
                            asyncio.gather(*(ask(clients[i % 2], bases[i % 2], '基金代码') for i in range(n))),
                            asyncio.gather(*(upload_and_wait(i) for i in range(n))))
                        results, ingestion = batch
                        passed = []
                        for i, result in enumerate(results):
                            owner = i % 2
                            passed.append(bool(result['events'] and result['events'][-1].get('status') == 'completed'
                                and f'OWNER_{owner}' in result['text'] and f'OWNER_{1-owner}' not in result['text']
                                and result['citations'] and all(s.get('available') and s['snapshot']['documentId'] == docs[owner] for s in result['citations'].values())
                                and [e['sequence'] for e in result['events']] == list(range(1, len(result['events']) + 1))))
                        report['tiers'].append({'sessions': n, 'requests': n, 'failures': len(passed) - sum(passed),
                            'failure_rate': 1 - sum(passed) / n, 'ttft_seconds': distribution([r['ttft'] for r in results if r.get('ttft') is not None]),
                            'total_seconds': distribution([r['seconds'] for r in results]),
                            'uploads': len(ingestion), 'upload_to_ready_seconds': distribution([r['total_seconds'] for r in ingestion]),
                            'upload_to_processing_observed_seconds': distribution([r['queue_observed_seconds'] for r in ingestion if r['queue_observed_seconds'] is not None])})
                        save(output, report); print('tier', n, 'failures', n - sum(passed), flush=True)
                    session = (await a.post('/sessions')).json()['id']
                    overlap = await asyncio.gather(*(ask(a, bases[0], '基金代码', session) for _ in range(2)))
                    report['checks']['session_conflict'] = sorted(r['http'] for r in overlap) == [200, 409]
                    foreign = await b.get('/documents/' + docs[0]); report['checks']['direct_api_isolation'] = foreign.status_code == 404
                    cid = next(iter(results[0]['citations']))
                    foreign = await b.get('/citations/' + cid); report['checks']['citation_isolation'] = foreign.status_code == 404
                    for question, code in [('FAULT_429', 'MODEL_RATE_LIMIT'), ('FAULT_TRUNCATED', 'MODEL_INCOMPLETE'), ('FAULT_TIMEOUT', 'MODEL_FAILED')]:
                        result = await ask(a, bases[0], question)
                        report['checks'][question] = bool(result['events'] and result['events'][-1].get('errorCode') == code and result['seconds'] < 35 and stub.state.calls[question] == 1)
                        save(output, report)
                    for process in processes: await stop_worker(process)
                    # A single worker claims the held job, so the killed owner is unambiguous.
                    process = start_worker(isolated, log); processes.append(process)
                    response = await a.post('/knowledge-bases/' + bases[0] + '/documents', files={'file': ('crash.txt', b'CRASH_FIXTURE')})
                    response.raise_for_status(); crashed = response.json()['id']
                    await asyncio.wait_for(stub.state.crash_started.wait(), 20)
                    process.send_signal(signal.SIGKILL); await asyncio.to_thread(process.wait)
                    # Force only this fixture lease to expire, rather than change production lease duration.
                    with db.tx() as c:
                        c.execute("UPDATE ingestion_jobs SET lease_until=now()-interval '1 second' WHERE version_id=(SELECT current_version_id FROM documents WHERE id=%s)", (crashed,))
                    stub.state.release.set(); processes.append(start_worker(isolated, log))
                    report['crash_recovery_seconds'] = await wait_ready(a, crashed)
                    with db.tx() as c:
                        row = c.execute('SELECT j.attempts, count(ch.id) AS chunks FROM documents d JOIN ingestion_jobs j ON j.version_id=d.current_version_id LEFT JOIN chunks ch ON ch.version_id=d.current_version_id WHERE d.id=%s GROUP BY j.attempts', (crashed,)).fetchone()
                    report['checks']['worker_sigkill_lease_recovery'] = row['attempts'] == 2 and row['chunks'] == 1
                    # Hold a fresh parse while deletion commits; late worker publish must be fenced out.
                    stub.state.release.clear(); stub.state.crash_started.clear()
                    response = await b.post('/knowledge-bases/' + bases[1] + '/documents', files={'file': ('delete-race.txt', b'CRASH_FIXTURE DELETE_RACE')})
                    response.raise_for_status(); deleted = response.json()['id']
                    await asyncio.wait_for(stub.state.crash_started.wait(), 20)
                    response = await b.delete('/documents/' + deleted); response.raise_for_status(); stub.state.release.set()
                    await asyncio.sleep(.5)
                    with db.tx() as c:
                        row = c.execute('SELECT d.status,(SELECT count(*) FROM chunks WHERE version_id=d.current_version_id) AS chunks FROM documents d WHERE d.id=%s', (deleted,)).fetchone()
                        running = c.execute("SELECT count(*) AS n FROM agent_runs WHERE state='running'").fetchone()['n']
                    report['checks']['delete_during_parse'] = row['status'] == 'deleted' and row['chunks'] == 0
                    report['checks']['no_running_runs'] = running == 0
                    report['checks']['no_long_idle_transaction'] = bool(samples) and max(s['idle_seconds'] for s in samples) < 1
                    report['resources'] = {'samples': len(samples), 'peak_pg_connections': max(s['connections'] for s in samples),
                        'peak_active_pg_connections': max(s['active'] for s in samples),
                        'max_idle_transaction_seconds': max(s['idle_seconds'] for s in samples),
                        'peak_rss_kib_by_process': {pid: max(s['rss_kib'].get(pid, 0) for s in samples) for pid in {p for s in samples for p in s['rss_kib']}}}
                    report['status'] = 'passed' if all(report['checks'].values()) and all(t['failures'] == 0 for t in report['tiers']) else 'failed'
                    save(output, report)
            finally:
                stub.state.release.set(); stop.set()
                if sampler: await sampler
                for process in processes: await stop_worker(process)
                log.close(); db.close()
    print(report['status'], flush=True)
    return report['status'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/eval-c-load.json')
    args = parser.parse_args()
    try:
        passed = asyncio.run(verify(args.output))
    except Exception:
        report = json.loads(args.output.read_text()) if args.output.exists() else {}
        report.update(status='failed', errorCode='LOAD_VERIFICATION_FAILED'); save(args.output, report)
        passed = False
    if not passed: raise SystemExit(1)


if __name__ == '__main__':
    main()
