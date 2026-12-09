import json
from argparse import Namespace
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from pkmia.eval_runner import Case, Turn, catalog, grade, load_cases, run_turn, save, reserve_run, regrade
from pkmia.eval_fixtures import database_url
from pkmia.container_entrypoint import configure
from test_backend import isolated_database, system


def spec(**changes):
    return Turn.model_validate({
        'question': '费率？', 'kb_names': ['产品'], 'source_docs': ['A.txt'],
        'expected_facts': [{'label': '年费率', 'pattern': r'0\.15%',
                            'evidence': [{'document': 'A.txt', 'ordinal': 0, 'quote': '0.15%'}]}], **changes})


def example():
    cid = str(uuid4())
    events = [{'type': 'run_started', 'sequence': 1},
              {'type': 'tool_finished', 'sequence': 2, 'tool': 'search_chunks'},
              {'type': 'run_finished', 'sequence': 3, 'status': 'completed'}]
    sources = {cid: {'available': True, 'snapshot': {'documentId': 'doc', 'name': 'A.txt'},
                     'block': {'ordinal': 0, 'text': '管理年费率0.15%'}}}
    return cid, events, sources


@pytest.mark.parametrize('failure', ['none', 'unresolved', 'unavailable', 'scope', 'sequence', 'failed', 'missing_fact', 'wrong_source', 'empty_block'])
def test_grade_rejects_false_passes(failure):
    cid, events, sources = example(); answer = f'年费率0.15%[cite:{cid}]'
    if failure == 'unresolved': sources.clear()
    if failure == 'unavailable': sources[cid]['available'] = False
    if failure == 'scope': sources[cid]['snapshot']['documentId'] = 'other-user'
    if failure == 'sequence': events[1]['sequence'] = 4
    if failure == 'failed': events[-1]['status'] = 'failed'
    if failure == 'missing_fact': answer = f'年费率0.5%[cite:{cid}]'
    if failure == 'wrong_source': sources[cid]['snapshot']['name'] = 'C.txt'
    if failure == 'empty_block': sources[cid]['block'] = None
    checks = grade(spec(), events, answer, sources, {'doc'}, 'agentic')
    assert all(checks.values()) == (failure == 'none')


def test_grade_refusal_plan_tools_history_and_forbidden():
    cid, events, sources = example()
    turn = spec(plan_required=True, reuse_citation=True, required_tools=['read_document'], forbidden_claims=['已审计'])
    checks = grade(turn, events, f'0.15%已审计[cite:{cid}]', sources, {'doc'}, 'agentic')
    assert not any(checks[k] for k in ('plan', 'history', 'tools', 'forbidden:0'))
    assert grade(turn, events, f'0.15%[cite:{cid}]', sources, {'doc'}, 'rag', [cid])['plan']
    refusal = spec(citation_policy='none', source_docs=[])
    assert grade(refusal, events, '0.15%', {}, {'doc'}, 'agentic')['citation_policy']
    assert not grade(refusal, events, f'0.15%[cite:{cid}]', sources, {'doc'}, 'agentic')['citation_policy']


def test_fact_substring_without_cited_fact_block_is_not_grounded():
    cid, events, sources = example()
    sources[cid]['block'] = {'ordinal': 1, 'text': '另一页仅列基金名称'}
    checks = grade(spec(), events, f'0.15%[cite:{cid}]', sources, {'doc'}, 'agentic')
    assert checks['fact:年费率'] and not checks['grounding:年费率']


def test_regrade_preserves_original_scope_failure_and_original_file(tmp_path):
    cid, events, sources = example()
    case = Case(id='Q01', category='事实', turns=[spec()])
    path = tmp_path / 'report.json'
    save(path, {'mode': 'agentic', 'cases': {'Q01': {'turns': [{
        'events': events, 'answer': f'0.15%[cite:{cid}]', 'sources': sources,
        'checks': {'citation_scope': False}, 'passed': False}]}}})
    original = path.read_text()
    assert not regrade(path, [case])
    assert path.with_suffix('.first-scoring.json').read_text() == original
    result = json.loads(path.read_text())
    assert not result['cases']['Q01']['turns'][0]['checks']['citation_scope']
    assert result['cases']['Q01']['turns'][0]['checks']['grounding:年费率']


def test_manifest_schema_and_atomic_checkpoint(tmp_path):
    cases = load_cases(Path(__file__).parents[1] / 'eval/cases_fund_20.json')
    assert [c.id for c in cases] == [f'Q{i:02}' for i in range(1, 21)]
    assert sum(len(c.turns) for c in cases) == 24
    assert cases[-1].fixture == 'isolated' and all(c.fixture == 'demo' for c in cases[:-1])
    path = tmp_path / 'eval.json'; save(path, {'attempted_runs': 1}); save(path, {'attempted_runs': 2})
    assert json.loads(path.read_text()) == {'attempted_runs': 2}
    assert not path.with_suffix('.json.tmp').exists()
    path.write_text(json.dumps([cases[0].model_dump()] * 2))
    with pytest.raises(ValueError, match='duplicate'): load_cases(path)
    with pytest.raises(ValidationError): spec(citation_policy='anything')
    with pytest.raises(ValidationError): spec(unknown=True)
    assert database_url('postgresql://user:secret@localhost:55432/demo?sslmode=disable', 'test') == 'postgresql://user:secret@localhost:55432/test?sslmode=disable'
    budget = tmp_path / 'budget.jsonl'
    assert reserve_run(budget, 'Q01', 1) == 1
    with pytest.raises(ValueError, match='budget exhausted'): reserve_run(budget, 'Q02', 1)
    assert len(budget.read_text().splitlines()) == 1


async def test_http_stream_and_invalid_citation_do_not_abort_suite():
    cid = str(uuid4())
    async def handle(request):
        if request.method == 'POST':
            body = json.loads(request.content)
            assert body['knowledgeBaseIds'] == ['kb'] and body['thinkingEnabled'] is False
            events = [{'type': 'run_started', 'sequence': 1},
                      {'type': 'text_delta', 'sequence': 2, 'text': f'0.15%[cite:{cid}][cite:invalid]'},
                      {'type': 'run_finished', 'sequence': 3, 'status': 'completed'}]
            return httpx.Response(200, text=''.join('data: ' + json.dumps(e) + '\n\n' for e in events))
        return httpx.Response(404)
    async with httpx.AsyncClient(base_url='http://eval', transport=httpx.MockTransport(handle)) as client:
        result = await run_turn(client, 'session', spec(), {'产品': 'kb'})
    assert result['sources'] == {} and result['ttft'] is not None
    assert not all(grade(spec(), result['events'], result['answer'], {}, {'doc'}, 'agentic').values())


@pytest.mark.parametrize('mismatch', [False, True])
async def test_catalog_checks_source_quotes_before_model_call(mismatch):
    calls = []
    async def handle(request):
        calls.append(request.url.path)
        assert request.method == 'GET'
        if request.url.path == '/knowledge-bases': return httpx.Response(200, json=[{'id': 'kb', 'name': '产品'}])
        if request.url.path.endswith('/documents'): return httpx.Response(200, json={'files': [{'id': 'doc', 'name': 'A.txt'}]})
        if request.url.path.endswith('/blocks'):
            return httpx.Response(200, json={'blocks': [{'ordinal': 0, 'text': '0.5%' if mismatch else '0.15%'}], 'nextBlock': None})
        return httpx.Response(200, json={'id': 'doc', 'name': 'A.txt', 'current_version_id': 'v1', 'status': 'ready'})
    case = Case(id='Q01', category='事实', turns=[spec()])
    async with httpx.AsyncClient(base_url='http://eval', transport=httpx.MockTransport(handle)) as client:
        if mismatch:
            with pytest.raises(ValueError, match='Unverified evidence'): await catalog(client, [case])
        else:
            bases, docs, fingerprint = await catalog(client, [case])
            assert bases == {'产品': 'kb'} and docs[('产品', 'A.txt')]['id'] == 'doc' and len(fingerprint) == 64


def test_container_passwords_are_encoded_and_model_secrets_stay_server_side(monkeypatch):
    from urllib.parse import urlsplit, unquote
    for key in ('PKMIA_DATABASE_URL', 'PKMIA_ADMIN_DATABASE_URL', 'PKMIA_STORAGE_DIR'):
        monkeypatch.setenv(key, 'host-config')
    password = 'a@b:/?#%secret'
    monkeypatch.setenv('PKMIA_DB_PASSWORD', password)
    monkeypatch.setenv('PKMIA_APP_DB_PASSWORD', password)
    configure()
    import os
    for key in ('PKMIA_DATABASE_URL', 'PKMIA_ADMIN_DATABASE_URL'):
        parts = urlsplit(os.environ[key])
        assert parts.hostname == 'db' and parts.port == 5432
        assert unquote(parts.password) == password and not parts.query and not parts.fragment


async def test_load_stub_faults_and_metrics():
    from pkmia.load_verify import distribution, model_stub
    app = model_stub(3)
    async with httpx.AsyncClient(base_url='http://stub', transport=httpx.ASGITransport(app=app)) as client:
        response = await client.post('/embeddings', json={'input': ['a', 'b']})
        assert [row['embedding'] for row in response.json()['data']] == [[1., 0., 0.]] * 2
        response = await client.post('/chat/completions', json={'messages': [{'role': 'user', 'content': 'FAULT_429'}]})
        assert response.status_code == 429 and app.state.calls['FAULT_429'] == 1
    assert distribution([]) == {'samples': 0, 'p50': None, 'p95': None}
    assert distribution([1, 2, 3, 4, 100]) == {'samples': 5, 'p50': 3, 'p95': 100}


async def test_evaluation_http_checkpoint_resume_and_mode_mismatch(system, tmp_path, monkeypatch):
    from test_backend import FakeModel
    from pkmia.api import create_app
    from pkmia.worker import Worker
    from pkmia.eval_runner import evaluate, serve_app
    import pkmia.eval_runner as runner
    svc, user, _, kb, _ = system
    with svc.db.tx() as c:
        username = c.execute('SELECT username FROM users WHERE id=%s', (user,)).fetchone()['username']
    svc.upload(user, kb, 'A.txt', b'fund 0.15%')
    await Worker(svc.db, svc.s, svc.model).once()
    @asynccontextmanager
    async def fake_api(settings, metrics=None):
        async with serve_app(create_app(settings, FakeModel(settings.dimensions))) as url:
            yield url
    monkeypatch.setattr(runner, 'evaluation_api', fake_api)
    case = Case(id='Q01', category='HTTP', turns=[spec(kb_names=['test'], expected_facts=[{
        'label': '模型回答', 'pattern': '已核对', 'evidence': [{'document': 'A.txt', 'ordinal': 0, 'quote': '0.15%'}]}])])
    manifest = tmp_path / 'cases.json'; manifest.write_text(json.dumps([case.model_dump()]))
    args = Namespace(cases=manifest, case=None, fixture='demo', mode='agentic', output=tmp_path / 'result.json',
                     resume=False, validate_only=False, max_runs=1, budget_file=tmp_path / 'budget.jsonl')
    await evaluate(args, svc.s, username, 'test-password')
    first = json.loads(args.output.read_text())
    assert first['status'] == 'passed' and first['attempted_runs'] == 1
    args.resume = True
    await evaluate(args, svc.s, username, 'test-password')
    resumed = json.loads(args.output.read_text())
    assert resumed['attempted_runs'] == first['attempted_runs'] == 1 and resumed['cases'] == first['cases']
    args.mode = 'rag'
    from dataclasses import replace
    with pytest.raises(ValueError, match='Resume context changed'):
        await evaluate(args, replace(svc.s, agent_mode='rag'), username, 'test-password')


async def test_evaluation_request_meter_counts_hidden_planner_and_known_usage():
    from dataclasses import replace
    from pkmia.config import Settings
    from pkmia.eval_meter import MeteredModel
    async def handle(request):
        body = json.loads(request.content)
        if request.url.path.endswith('/embeddings'):
            return httpx.Response(200, json={'data': [{'index': 0, 'embedding': [1., 0., 0.]}]})
        if body.get('stream'):
            return httpx.Response(200, text='data: ' + json.dumps({'choices': [{'delta': {'content': '回答'}, 'finish_reason': 'stop'}], 'usage': {'total_tokens': 7}}) + '\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}], 'usage': {'total_tokens': 3}})
    metrics = {}; settings = replace(Settings.load(), base_url='http://127.0.0.1', dimensions=3)
    model = MeteredModel(settings, metrics, httpx.MockTransport(handle))
    try:
        await model.embed(['a']); await model.structured('planner', 'JSON', {})
        assert len([c async for c in model.stream([{'role': 'user', 'content': 'a'}], [])]) == 1
    finally: await model.close()
    assert metrics['chat_requests'] == metrics['structured_requests'] == metrics['embedding_requests'] == 1
    assert metrics['total_tokens'] == 10 and metrics['missing_usage_responses'] == 0


def test_backup_snapshot_detects_content_change_with_identical_counts(system):
    from pkmia.verify_persistence import snapshot
    svc, user, _, kb, _ = system
    doc = svc.upload(user, kb, 'before.txt', b'backup fixture')
    before = snapshot(svc.s.database_url)
    svc.edit(user, doc['id'], 'after.txt', kb, None)
    after = snapshot(svc.s.database_url)
    assert before['documents']['count'] == after['documents']['count']
    assert before['documents']['sha256'] != after['documents']['sha256']


def test_job_insert_failure_rolls_back_document_and_file(system):
    import psycopg
    from urllib.parse import urlsplit
    from fastapi.testclient import TestClient
    from pkmia.api import create_app
    from test_backend import FakeModel
    svc, user, _, kb, _ = system
    name = urlsplit(svc.s.database_url).path.lstrip('/')
    assert name.startswith('pkmia_test_')  # Never install a fault trigger in demo.
    with svc.db.tx() as c:
        username = c.execute('SELECT username FROM users WHERE id=%s', (user,)).fetchone()['username']
        before = c.execute('SELECT (SELECT count(*) FROM documents) AS docs,(SELECT count(*) FROM ingestion_jobs) AS jobs').fetchone()
    admin = database_url(svc.s.admin_url, name)
    with psycopg.connect(admin) as c:
        c.execute("CREATE FUNCTION test_fail_job() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'private fault details'; END $$")
        c.execute('CREATE TRIGGER test_fail_job BEFORE INSERT ON ingestion_jobs FOR EACH ROW EXECUTE FUNCTION test_fail_job()')
    try:
        with TestClient(create_app(svc.s, FakeModel()), raise_server_exceptions=False) as client:
            response = client.post('/auth/login', json={'username': username, 'password': 'test-password'})
            client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
            response = client.post('/knowledge-bases/' + kb + '/documents', files={'file': ('rollback.txt', b'queue fault fixture')})
            assert response.status_code == 500 and response.json() == {'error': {'code': 'INTERNAL_ERROR'}}
        with svc.db.tx() as c:
            assert c.execute('SELECT (SELECT count(*) FROM documents) AS docs,(SELECT count(*) FROM ingestion_jobs) AS jobs').fetchone() == before
        assert not list(svc.s.storage.iterdir())
    finally:
        with psycopg.connect(admin) as c:
            c.execute('DROP TRIGGER test_fail_job ON ingestion_jobs')
            c.execute('DROP FUNCTION test_fail_job()')
