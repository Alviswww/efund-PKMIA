"""Bounded HTTP/SSE quality evaluation; raw answers stay in local artifacts."""
import argparse
import asyncio
import hashlib
import fcntl
import json
import os
import re
import socket
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import httpx
import uvicorn
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import ROOT, Settings


class Spec(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Evidence(Spec):
    document: str
    ordinal: int | None = Field(default=None, ge=0)
    quote: str = Field(min_length=1)


class Fact(Spec):
    label: str
    pattern: str
    evidence: list[Evidence] = Field(min_length=1)


class Turn(Spec):
    question: str = Field(min_length=1, max_length=8000)
    kb_names: list[str] = Field(min_length=1)
    expected_facts: list[Fact] = Field(min_length=1)
    forbidden_claims: list[str] = []
    citation_policy: str = 'required'
    source_docs: list[str] = []
    required_tools: list[str] = []
    plan_required: bool = False
    reuse_citation: bool = False

    @model_validator(mode='after')
    def check_patterns(self):
        if self.citation_policy not in ('required', 'none'):
            raise ValueError('Invalid citation policy')
        for pattern in [f.pattern for f in self.expected_facts] + self.forbidden_claims:
            re.compile(pattern)
        return self


class Case(Spec):
    id: str = Field(pattern=r'^Q\d{2,}$')
    category: str
    fixture: str = 'demo'
    turns: list[Turn] = Field(min_length=1)


def load_cases(path):
    cases = [Case.model_validate(x) for x in json.loads(path.read_text())]
    if not cases or len({c.id for c in cases}) != len(cases):
        raise ValueError('Empty or duplicate cases')
    return cases


def normalize(text):
    return re.sub(r'\s+', '', text).replace('％', '%')


def save(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    temporary.replace(path)


def reserve_run(path, label, limit=35):
    """Shared append-only attempt budget across quality, ablations and live probe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as ledger:
        fcntl.flock(ledger, fcntl.LOCK_EX)
        ledger.seek(0)
        rows = [json.loads(line) for line in ledger if line.strip()]
        if len(rows) >= limit:
            raise ValueError('Real conversation budget exhausted')
        ledger.write(json.dumps({'attempt': len(rows) + 1, 'label': label,
                                'time': datetime.now(timezone.utc).isoformat()}) + '\n')
        ledger.flush(); os.fsync(ledger.fileno())
        return len(rows) + 1


def grade(turn, events, answer, sources, allowed_docs, mode, previous_citations=()):
    """Mechanical checks only; semantic correctness still needs source review."""
    ids = set(re.findall(r'\[cite:([^\]]+)\]', answer))
    checks = {
        'completed': bool(events and events[-1].get('type') == 'run_finished'
                          and events[-1].get('status') == 'completed'),
        'sequence': bool(events and [e.get('sequence') for e in events] == list(range(1, len(events) + 1))),
        'citation_policy': bool(ids) if turn.citation_policy == 'required' else not ids,
        'citation_scope': all(cid in sources and sources[cid].get('available')
                              and sources[cid].get('snapshot', {}).get('documentId') in allowed_docs
                              and sources[cid].get('block') for cid in ids),
        'source_coverage': set(turn.source_docs) <= {
            s.get('snapshot', {}).get('name') for s in sources.values() if s.get('available')},
        'tools': set(turn.required_tools) <= {e.get('tool') for e in events if e.get('type') == 'tool_finished'},
        'plan': not (turn.plan_required and mode == 'agentic') or any(e.get('type') == 'plan_updated' for e in events),
        'history': not turn.reuse_citation or bool(ids & set(previous_citations)),
    }
    text = normalize(answer)
    checks.update({'fact:' + f.label: bool(re.search(f.pattern, text)) for f in turn.expected_facts})
    if turn.citation_policy == 'required':
        for fact in turn.expected_facts:
            checks['grounding:' + fact.label] = all(any(
                source.get('available') and source.get('snapshot', {}).get('name') == evidence.document
                and source.get('block', {}).get('ordinal') == evidence.ordinal
                and normalize(evidence.quote) in normalize(source.get('block', {}).get('text', ''))
                for source in sources.values() if source.get('block'))
                for evidence in fact.evidence if evidence.ordinal is not None)
    checks.update({'forbidden:' + str(i): not re.search(p, text) for i, p in enumerate(turn.forbidden_claims)})
    return checks


def regrade(path, cases):
    """Recheck saved responses only; preserve the authorization verdict at capture."""
    report = json.loads(path.read_text()); manifest = {c.id: c for c in cases}
    backup = path.with_suffix('.first-scoring.json')
    if not backup.exists():
        with backup.open('x') as output: output.write(path.read_text())
    for ident, result in report['cases'].items():
        case = manifest[ident]; previous = set()
        for turn, outcome in zip(case.turns, result['turns']):
            if 'checks' not in outcome: continue
            original = outcome.setdefault('checks_v1', outcome['checks'].copy())
            sources = outcome['sources']
            checks = grade(turn, outcome['events'], outcome['answer'], sources,
                           {s.get('snapshot', {}).get('documentId') for s in sources.values()}, report['mode'], previous)
            # Regrading cannot authenticate against a removed disposable database.
            checks['citation_scope'] = original.get('citation_scope', False)
            outcome['checks'] = checks; outcome['passed'] = all(checks.values()); previous.update(sources)
        result['passed'] = len(result['turns']) == len(case.turns) and all(t['passed'] for t in result['turns'])
    report['status'] = 'passed' if all(c['passed'] for c in report['cases'].values()) else 'failed'
    report['scoring_revision'] = 2
    report['scorer_hash'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['scoring_note'] = 'Regraded stored original responses without API requests; scope verdict retained from capture. Invocation fingerprint describes execution code.'
    save(path, report)
    return report['status'] == 'passed'


async def catalog(client, cases):
    response = await client.get('/knowledge-bases'); response.raise_for_status()
    bases = {}
    for row in response.json():
        if row['name'] in bases:
            raise ValueError('Duplicate library name')
        bases[row['name']] = row['id']
    docs = {}; blocks = {}; versions = {}
    names = {name for case in cases for turn in case.turns for name in turn.kb_names}
    for name in sorted(names):
        response = await client.get(f'/knowledge-bases/{bases[name]}/documents'); response.raise_for_status()
        for doc in response.json()['files']:
            key = (name, doc['name'])
            if key in docs:
                raise ValueError('Duplicate document name')
            response = await client.get('/documents/' + doc['id']); response.raise_for_status()
            detail = response.json(); docs[key] = detail
            versions[doc['id']] = (detail['current_version_id'], detail['status'])
            if detail['status'] != 'ready':
                continue
            start = 0
            while True:
                response = await client.get('/documents/' + doc['id'] + '/blocks', params={'startBlock': start, 'maxBlocks': 20})
                response.raise_for_status(); page = response.json()
                for block in page['blocks']:
                    blocks[(doc['name'], block['ordinal'])] = block['text']
                after = page['nextBlock']
                if after is None:
                    break
                if after <= start:
                    raise ValueError('Non-progressing block pagination')
                start = after
    for case in cases:
        for turn in case.turns:
            for fact in turn.expected_facts:
                for evidence in fact.evidence:
                    if evidence.ordinal is None:
                        candidates = [d for (_, name), d in docs.items() if name == evidence.document]
                        verified = any(evidence.quote in (d['status'], d.get('error_code')) for d in candidates)
                    else:
                        verified = normalize(evidence.quote) in normalize(blocks.get((evidence.document, evidence.ordinal), ''))
                    if not verified:
                        raise ValueError(f'Unverified evidence: {case.id}/{fact.label}')
    corpus = hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()
    return bases, docs, corpus


async def run_turn(client, session, turn, bases):
    events = []; started = time.monotonic(); first = None
    async with client.stream('POST', f'/sessions/{session}/runs', json={
            'question': turn.question, 'knowledgeBaseIds': [bases[n] for n in turn.kb_names],
            'thinkingEnabled': False}) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line.startswith('data: '):
                event = json.loads(line[6:]); events.append(event)
                if first is None and event.get('type') == 'text_delta' and event.get('text'):
                    first = time.monotonic() - started
    answer = ''.join(e.get('text', '') for e in events if e.get('type') == 'text_delta')
    sources = {}
    for cid in set(re.findall(r'\[cite:([^\]]+)\]', answer)):
        # Malformed or unresolved citations fail the grade without aborting the suite.
        if not re.fullmatch(r'[0-9a-fA-F-]{36}', cid):
            continue
        response = await client.get('/citations/' + cid)
        if response.is_success:
            sources[cid] = response.json()
    return {'events': events, 'answer': answer, 'sources': sources,
            'seconds': round(time.monotonic() - started, 3), 'ttft': first}


@asynccontextmanager
async def serve_app(app):
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(100):
            if task.done():
                await task
                raise RuntimeError('Evaluation API failed to start')
            if server.started:
                break
            await asyncio.sleep(.1)
        if not server.started:
            raise RuntimeError('Evaluation API startup timeout')
        yield f'http://127.0.0.1:{listener.getsockname()[1]}'
    finally:
        server.should_exit = True
        try:
            await asyncio.wait_for(task, 10)
        finally:
            listener.close()


@asynccontextmanager
async def evaluation_api(settings, metrics=None):
    """Own a separate HTTP server: evaluation mode never changes the demo API."""
    from .api import create_app
    from .eval_meter import MeteredModel
    async with serve_app(create_app(settings, MeteredModel(settings, metrics if metrics is not None else {}))) as url:
        yield url


def context_fingerprint(settings, corpus, cases):
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob('*.py')):
        digest.update(path.name.encode()); digest.update(path.read_bytes())
    digest.update(json.dumps({'cases': [c.model_dump() for c in cases], 'corpus': corpus,
        'mode': settings.agent_mode, 'model': settings.chat_model, 'embedding': settings.embedding_model,
        'dimensions': settings.dimensions, 'multi': settings.enable_multi_agent,
        'evaluation': {k:v for k,v in vars(settings).items() if k.startswith('eval_')},
        'output_tokens': settings.output_tokens,
        'endpointHash': hashlib.sha256(settings.base_url.encode()).hexdigest()}, sort_keys=True).encode())
    return digest.hexdigest()


async def evaluate(args, settings, username, password):
    cases = load_cases(args.cases)
    selected = set(args.case.split(',')) if args.case else {c.id for c in cases if c.fixture == args.fixture}
    if not selected or selected - {c.id for c in cases}:
        raise ValueError('Unknown case ID')
    cases = [c for c in cases if c.id in selected]
    if any(c.fixture != args.fixture for c in cases):
        raise ValueError('Case fixture mismatch')
    metrics = {}
    async with evaluation_api(settings, metrics) as url, httpx.AsyncClient(base_url=url, timeout=180, trust_env=False) as client:
        response = await client.post('/auth/login', json={'username': username, 'password': password})
        response.raise_for_status(); client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
        bases, docs, corpus = await catalog(client, cases)
        fingerprint = context_fingerprint(settings, corpus, cases)
        report = {'version': 1, 'mode': args.mode, 'fixture': args.fixture, 'selected': sorted(selected),
                  'model': settings.chat_model, 'corpus': corpus,
                  'fingerprint': fingerprint, 'started': datetime.now(timezone.utc).isoformat(),
                  'attempted_runs': 0, 'cases': {}, 'status': 'incomplete', 'manual_review': 'pending'}
        if args.resume and args.output.exists():
            report = json.loads(args.output.read_text())
            if report.get('fingerprint') != fingerprint:
                raise ValueError('Resume context changed; use a new output file')
        elif args.output.exists():
            raise ValueError('Output already exists; use --resume or a new file')
        if args.validate_only:
            print(f'Validated {len(cases)} cases against source blocks; no model calls')
            return
        save(args.output, report)
        report.setdefault('invocations', []).append(metrics)
        for case in cases:
            existing = report['cases'].get(case.id, {})
            if existing.get('finished') or existing.get('passed'):
                continue
            if existing and getattr(args,'strict_experiment',False):
                # An interrupted attempt is evidence, never silently send it again on resume.
                existing.update(finished=True,interrupted=True,passed=False)
                save(args.output,report)
                continue
            if report['attempted_runs'] + len(case.turns) > args.max_runs:
                report['status'] = 'budget_exhausted'; save(args.output, report)
                return
            response = await client.post('/sessions'); response.raise_for_status()
            session = response.json()['id']; previous = set()
            result = {'session': session, 'turns': [], 'passed': False}
            report['cases'][case.id] = result
            for turn in case.turns:
                reserve_run(args.budget_file, f'{getattr(args,"experiment_label",args.mode)}/{case.id}/{len(result["turns"]) + 1}',
                            getattr(args, 'budget_limit', 35))
                report['attempted_runs'] += 1
                save(args.output, report)  # Count attempts before I/O, including interrupted runs.
                before=metrics.copy()
                try:
                    outcome = await run_turn(client, session, turn, bases)
                    allowed = {d['id'] for (kb, _), d in docs.items() if kb in turn.kb_names and d['status'] == 'ready'}
                    outcome['checks'] = grade(turn, outcome['events'], outcome['answer'], outcome['sources'], allowed, args.mode, previous)
                    outcome['passed'] = all(outcome['checks'].values())
                    outcome['quality_passed'] = all(v for k,v in outcome['checks'].items() if k not in ('tools','plan','history'))
                    previous.update(outcome['sources'])
                except (httpx.HTTPError, ValueError):
                    outcome = {'passed': False, 'errorCode': 'EVALUATION_TRANSPORT_FAILED'}
                outcome['meter']={k:metrics[k]-before.get(k,0) for k in metrics}
                result['turns'].append(outcome); save(args.output, report)
                if getattr(args,'strict_experiment',False):
                    code=outcome.get('errorCode') or next((e.get('errorCode') for e in reversed(outcome.get('events',[])) if e.get('type')=='run_finished'),None)
                    infra=code in ('MODEL_FAILED','MODEL_RATE_LIMIT','EVALUATION_TRANSPORT_FAILED')
                    report['infrastructure_streak']=report.get('infrastructure_streak',0)+1 if infra else 0
                    if outcome['meter'].get('missing_usage_responses',0) or report['infrastructure_streak']>=3:
                        report['status']='paused'; report['pause_reason']='UNKNOWN_USAGE' if outcome['meter'].get('missing_usage_responses',0) else 'INFRASTRUCTURE_FAILURES'
                        result['finished']=True; save(args.output,report); return
                if 'errorCode' in outcome:
                    break
            result['passed'] = len(result['turns']) == len(case.turns) and all(t['passed'] for t in result['turns'])
            result['finished'] = True
            save(args.output, report)
            print(case.id, 'passed' if result['passed'] else 'failed', flush=True)
        report['status'] = 'passed' if all(report['cases'].get(c.id, {}).get('passed') for c in cases) else 'failed'
        save(args.output, report)


async def dispatch(args):
    if args.regrade:
        regrade(args.output, load_cases(args.cases))
        print('Regraded stored results; no database or model requests')
        return
    settings = replace(Settings.load(), agent_mode=args.mode)
    if args.fixture == 'isolated':
        from .eval_fixtures import isolated_settings, security_fixture
        if args.validate_only:
            raise ValueError('Use demo validation; isolated fixture requires one embedding call')
        if args.resume:
            raise ValueError('Disposable fixture cannot resume after database removal')
        if args.output.exists():
            raise ValueError('Output already exists')
        with isolated_settings(settings) as isolated:
            username, password = await security_fixture(isolated)
            await evaluate(args, isolated, username, password)
    else:
        await evaluate(args, settings, os.getenv('PKMIA_DEMO_USERNAME', 'demo'), os.environ['PKMIA_DEMO_PASSWORD'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, default=ROOT / 'services/backend/eval/cases_fund_20.json')
    parser.add_argument('--mode', choices=('agentic', 'react', 'rag'), default='agentic')
    parser.add_argument('--case', help='Comma-separated case IDs')
    parser.add_argument('--fixture', choices=('demo', 'isolated'), default='demo')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/eval-c-quality.json')
    parser.add_argument('--budget-file', type=Path, default=ROOT / 'artifacts/eval-c-budget.jsonl')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--regrade', action='store_true', help='Recheck stored responses without database/model access')
    parser.add_argument('--validate-only', action='store_true')
    parser.add_argument('--max-runs', type=int, default=35, help='HTTP conversation turns, including failed attempts')
    parser.add_argument('--budget-limit', type=int, default=35, help='Shared ledger limit across evaluation invocations')
    args = parser.parse_args()
    if args.max_runs < 1 or args.budget_limit < 1:
        parser.error('--max-runs and --budget-limit must be positive')
    try:
        asyncio.run(dispatch(args))
    except Exception:
        print('EVALUATION_FAILED: check configuration, source manifest, and resume context')
        raise SystemExit(1) from None
    if not args.validate_only and json.loads(args.output.read_text())['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
