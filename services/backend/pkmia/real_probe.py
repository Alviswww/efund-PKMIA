"""Exactly three concurrent real fact queries, charged to the shared C budget."""
import argparse
import asyncio
import os
from pathlib import Path

import httpx

from .config import ROOT, Settings
from .eval_runner import catalog, evaluation_api, grade, load_cases, reserve_run, run_turn, save
from .load_verify import distribution


async def verify(output, budget):
    if output.exists(): raise ValueError('Output already exists')
    settings = Settings.load()
    case = load_cases(ROOT / 'services/backend/eval/cases_fund_20.json')[0]
    report = {'status': 'incomplete', 'model': settings.chat_model, 'kind': 'real API, three concurrent queries', 'runs': []}
    report['requests'] = {}
    async with evaluation_api(settings, report['requests']) as url, httpx.AsyncClient(base_url=url, timeout=180) as client:
        response = await client.post('/auth/login', json={'username': os.getenv('PKMIA_DEMO_USERNAME', 'demo'), 'password': os.environ['PKMIA_DEMO_PASSWORD']})
        response.raise_for_status(); client.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
        bases, docs, report['corpus'] = await catalog(client, [case])
        sessions = []
        for _ in range(3):
            response = await client.post('/sessions'); response.raise_for_status(); sessions.append(response.json()['id'])
        for i in range(3): reserve_run(budget, f'real-probe/{i + 1}')
        save(output, report)
        results = await asyncio.gather(*(run_turn(client, sid, case.turns[0], bases) for sid in sessions), return_exceptions=True)
        allowed = {d['id'] for d in docs.values() if d['status'] == 'ready'}
        for result in results:
            if isinstance(result, BaseException): result = {'passed': False, 'errorCode': 'PROBE_TRANSPORT_FAILED'}
            else:
                result['checks'] = grade(case.turns[0], result['events'], result['answer'], result['sources'], allowed, settings.agent_mode)
                result['passed'] = all(result['checks'].values())
            report['runs'].append(result)
        report['total_seconds'] = distribution([r['seconds'] for r in report['runs'] if 'seconds' in r])
        report['ttft_seconds'] = distribution([r['ttft'] for r in report['runs'] if r.get('ttft') is not None])
        report['status'] = 'passed' if all(r['passed'] for r in report['runs']) else 'failed'
        save(output, report)
    print(report['status'])
    return report['status'] == 'passed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/eval-c-real-concurrency.json')
    parser.add_argument('--budget-file', type=Path, default=ROOT / 'artifacts/eval-c-budget.jsonl')
    args = parser.parse_args()
    try: passed = asyncio.run(verify(args.output, args.budget_file))
    except Exception:
        print('REAL_PROBE_FAILED'); passed = False
    if not passed: raise SystemExit(1)


if __name__ == '__main__':
    main()
