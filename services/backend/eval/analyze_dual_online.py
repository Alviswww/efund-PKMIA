"""Summarize saved formal responses without modifying scores or making requests."""
import collections
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'artifacts/dual-source-20261210/formal-v2'
MANIFEST=json.loads((ROOT/'services/backend/eval/cases_fund_union_36.json').read_text())
CASES={c['id']:c for c in MANIFEST}


def main():
    groups=collections.defaultdict(list)
    for path in sorted((OUT/'online').glob('*.json')):
        if path.name.endswith('-cases.json'): continue
        report=json.loads(path.read_text())
        label=path.stem.removesuffix('-demo').removesuffix('-isolated')
        repeat,group=label.split('-',1)
        for ident,case in report['cases'].items():
            turns=case['turns']; expected=CASES[ident]['turns']
            complete=case.get('finished',False) and len(turns)==len(expected)
            failures=[{'turn':i+1,'checks':[k for k,v in t.get('checks',{}).items() if not v],
                       'error':t.get('errorCode') or next((e.get('errorCode') for e in reversed(t.get('events',[])) if e.get('type')=='run_finished'),None)} for i,t in enumerate(turns)]
            retrieval=[e['retrieval'] for t in turns for e in t.get('events',[]) if e.get('retrieval')]
            events=[e for t in turns for e in t.get('events',[])]
            groups[group].append({'repeat':repeat,'id':ident,'category':CASES[ident]['category'],
                'source_group':'old20' if int(ident[1:])<=20 else 'new16',
                'multiturn':len(expected)>1,'complete':complete,
                'quality':complete and all(t.get('quality_passed',False) for t in turns),
                'contract':case.get('passed',False),'turns':len(turns),
                'tokens':sum(t.get('meter',{}).get('total_tokens',0) for t in turns),
                'seconds':sum(t.get('seconds',0) for t in turns),
                'tool_calls':sum(e.get('type')=='tool_finished' for e in events),
                'researchers':sum(e.get('type')=='subagent_started' for e in events),
                'plans':sum(e.get('type')=='plan_updated' for e in events),
                'routes':[e.get('tier') for e in events if e.get('type')=='route_decided'],
                'verification_notices':[e.get('text') for e in events if e.get('type')=='thinking_delta' and e.get('text','').startswith(('正在核对实体','核验已完成','核验发现缺口'))],
                'retrieval':retrieval,'failures':failures,'path':str(path.relative_to(ROOT))})
    summary={}
    for group,rows in groups.items():
        partitions={}
        for key in ('category','source_group','multiturn'):
            partitions[key]={}
            for value in sorted({r[key] for r in rows},key=str):
                selected=[r for r in rows if r[key]==value]
                partitions[key][str(value)]={'cases':len(selected),'complete':sum(r['complete'] for r in selected),
                    'quality_passes':sum(r['quality'] for r in selected)}
        failures=collections.Counter(k for r in rows for t in r['failures'] for k in t['checks'])
        quality_failures={k:v for k,v in failures.items() if k not in ('tools','plan','history')}
        summary[group]={'cases_observed':len(rows),'cases_complete':sum(r['complete'] for r in rows),
            'runtime_errors':dict(collections.Counter(t['error'] for r in rows for t in r['failures'] if t['error'])),
            'partitions':partitions,'failed_quality_checks':quality_failures,'details':rows}
    paired={}
    subsets={'k3':('rag','Q01 Q06 Q09 Q11 Q12 Q13 Q23 Q24 Q26 Q30 Q32 Q36'),
             'k8':('rag','Q01 Q06 Q09 Q11 Q12 Q13 Q23 Q24 Q26 Q30 Q32 Q36'),
             'no-route':('agentic','Q01 Q02 Q06 Q09 Q23 Q24 Q32 Q36'),
             'no-verify':('agentic','Q06 Q09 Q11 Q12 Q23 Q24 Q32 Q36'),
             'no-researchers':('agentic','Q06 Q09 Q11 Q12 Q23 Q24 Q32 Q36')}
    for variant,(base,ids) in subsets.items():
        keys={(f'r{rep}',ident) for rep in (1,2,3) for ident in ids.split()}
        a={(r['repeat'],r['id']):r for r in groups[base] if r['complete']}
        b={(r['repeat'],r['id']):r for r in groups[variant] if r['complete']}
        if not keys<=a.keys() or not keys<=b.keys(): continue
        paired[variant]={'baseline':base,'different_questions':len(ids.split()),'repeats':3,
            'full_quality_rate':statistics.mean(a[k]['quality'] for k in keys),
            'variant_quality_rate':statistics.mean(b[k]['quality'] for k in keys),
            'full_mean_tokens':statistics.mean(a[k]['tokens'] for k in keys),
            'variant_mean_tokens':statistics.mean(b[k]['tokens'] for k in keys),
            'full_mean_tool_calls':statistics.mean(a[k]['tool_calls'] for k in keys),
            'variant_mean_tool_calls':statistics.mean(b[k]['tool_calls'] for k in keys),
            'full_researchers':sum(a[k]['researchers'] for k in keys),
            'variant_researchers':sum(b[k]['researchers'] for k in keys),
            'full_plans':sum(a[k]['plans'] for k in keys),
            'variant_plans':sum(b[k]['plans'] for k in keys),
            'full_verification_notices':sum(len(a[k]['verification_notices']) for k in keys),
            'variant_verification_notices':sum(len(b[k]['verification_notices']) for k in keys),
            'quality_wins':sum(b[k]['quality']>a[k]['quality'] for k in keys),
            'quality_losses':sum(b[k]['quality']<a[k]['quality'] for k in keys)}
        infra={'MODEL_FAILED','MODEL_RATE_LIMIT','EVALUATION_TRANSPORT_FAILED'}
        clean={k for k in keys if not any(t['error'] in infra for item in (a[k],b[k]) for t in item['failures'])}
        paired[variant]['service_error_pairs']=len(keys-clean)
        if clean and clean!=keys:
            paired[variant]['posthoc_service_error_sensitivity']={
                'note':'supplementary paired exclusion; original primary scores retained',
                'pairs':len(clean),'full_quality_rate':statistics.mean(a[k]['quality'] for k in clean),
                'variant_quality_rate':statistics.mean(b[k]['quality'] for k in clean)}
    ledger=OUT/'conversation-budget.jsonl'
    payload={'attempts':len(ledger.read_text().splitlines()) if ledger.exists() else 0,
        'expected_attempts':504,'groups':summary,'paired_subsets':paired,
        'scope':'mechanical scoring only; incomplete outputs remain explicitly marked'}
    (OUT/'analysis.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2))
    print(json.dumps({'attempts':payload['attempts'],'groups':{g:r['cases_complete'] for g,r in summary.items()}},ensure_ascii=False))


if __name__=='__main__': main()
