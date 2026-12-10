"""Run only the approved frozen 504-turn matrix; checkpoint every attempt."""
import argparse
import asyncio
import hashlib
import json
import os
import random
import statistics
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

from .config import ROOT, Settings
from .dual_dataset import OUT, CASE_DIR, EVAL_DB
from .eval_fixtures import database_url, isolated_settings, security_fixture
from .eval_runner import evaluate, load_cases, save

TOPK='Q01 Q06 Q09 Q11 Q12 Q13 Q23 Q24 Q26 Q30 Q32 Q36'.split()
ROUTE='Q01 Q02 Q06 Q09 Q23 Q24 Q32 Q36'.split()
COMPLEX='Q06 Q09 Q11 Q12 Q23 Q24 Q32 Q36'.split()
SEED=20261210
DATA_OUT=OUT
OUT=DATA_OUT/'formal-v2'


def schedule(cases):
    jobs=[]
    for repeat in range(1,4):
        order=cases.copy(); random.Random(SEED+repeat).shuffle(order)
        methods=['rag','react','agentic']; methods=methods[repeat-1:]+methods[:repeat-1]
        for mode in methods:
            jobs.append(dict(label=f'r{repeat}-{mode}',repeat=repeat,mode=mode,ids=[c.id for c in order],overrides={}))
        variants=[('k3','rag',TOPK,{'eval_rag_top_k':3}),('k8','rag',TOPK,{'eval_rag_top_k':8}),
                  ('no-route','agentic',ROUTE,{'eval_force_plan':True}),('no-verify','agentic',COMPLEX,{'eval_verify':False}),
                  ('no-researchers','agentic',COMPLEX,{'enable_multi_agent':False})]
        variants=variants[repeat-1:]+variants[:repeat-1]
        for label,mode,ids,overrides in variants:
            jobs.append(dict(label=f'r{repeat}-{label}',repeat=repeat,mode=mode,ids=[c.id for c in order if c.id in ids],overrides=overrides))
    assert sum(sum(len(c.turns) for c in cases if c.id in j['ids']) for j in jobs)==504
    return jobs


def freeze(settings,cases):
    pilot=DATA_OUT/'conversation-budget.jsonl'
    pilot_attempts=len(pilot.read_text().splitlines()) if pilot.exists() else 0
    files={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT/'services/backend/pkmia').glob('*.py'))}
    for p in [CASE_DIR/'cases_fund_union_36.json',CASE_DIR/'retrieval_ext_16.json',DATA_OUT/'local-corpus.json',DATA_OUT/'frozen-union.dump']:
        files[str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
    payload={'files':files,'jobs':schedule(cases),'profile':{'model':settings.chat_model,'embedding':settings.embedding_model,
        'dimensions':settings.dimensions,'rerank':settings.rerank_model,'output_tokens':settings.output_tokens,
        'endpoint_hash':hashlib.sha256(settings.base_url.encode()).hexdigest(),'sampling':'provider defaults; seed not sent',
        'thinking':False,'tool_budget':16,'long_term_memory':False},'limit':504,'seed':SEED,
        'revision':'formal-v2: procedural prompt matched to fixed-RAG capabilities; loopback proxy bypassed',
        'pilot_attempts':pilot_attempts,'pilot_ledger_sha256':hashlib.sha256(pilot.read_bytes()).hexdigest() if pilot.exists() else None}
    if pilot_attempts>73:
        raise ValueError('Pilot ledger exceeds approved cumulative budget; verify no old process is running')
    path=OUT/'freeze.json'
    if path.exists():
        if json.loads(path.read_text())!=payload: raise ValueError('Frozen experiment changed; no further requests allowed')
    else: save(path,payload)
    return payload


async def run(validate_only=False):
    settings=Settings.load()
    settings=replace(settings,database_url=database_url(settings.database_url,EVAL_DB),admin_url=database_url(settings.admin_url,EVAL_DB),
                     eval_memories=False,eval_tool_budget=16)
    cases=load_cases(CASE_DIR/'cases_fund_union_36.json'); frozen=freeze(settings,cases)
    out=OUT/'online'; out.mkdir(exist_ok=True)
    username=os.getenv('PKMIA_DEMO_USERNAME','demo'); password=os.environ['PKMIA_DEMO_PASSWORD']
    for job in frozen['jobs']:
        ordered=[next(c for c in cases if c.id==ident) for ident in job['ids']]
        spec_path=out/(job['label']+'-cases.json')
        spec_data=[c.model_dump() for c in ordered]
        if spec_path.exists() and json.loads(spec_path.read_text())!=spec_data: raise ValueError('Schedule cases changed')
        save(spec_path,spec_data)
        config=replace(settings,agent_mode=job['mode'],**job['overrides'])
        for fixture in ('demo','isolated'):
            chosen=[c for c in ordered if c.fixture==fixture]
            if not chosen: continue
            output=out/(job['label']+'-'+fixture+'.json')
            if not validate_only and output.exists():
                previous=json.loads(output.read_text())
                if previous.get('status')=='paused': raise ValueError('Paused report requires investigation; never auto-resume')
                if previous.get('status') in ('passed','failed'): continue
                if fixture=='isolated': raise ValueError('Interrupted disposable fixture cannot safely resume')
            args=Namespace(cases=spec_path,case=','.join(c.id for c in chosen),fixture=fixture,mode=job['mode'],output=output,
                budget_file=OUT/'conversation-budget.jsonl',budget_limit=504,max_runs=sum(len(c.turns) for c in chosen),
                resume=output.exists(),validate_only=validate_only,strict_experiment=True,experiment_label=job['label'])
            if fixture=='isolated':
                if validate_only: continue
                from .eval_runner import reserve_run
                reserve_run(OUT/'fixture-budget.jsonl',job['label'],9)
                with isolated_settings(config) as isolated:
                    security_user,security_password=await security_fixture(isolated)
                    await evaluate(args,isolated,security_user,security_password)
            else:
                await evaluate(args,config,username,password)
            if not validate_only:
                report=json.loads(output.read_text())
                if report['status']=='paused':
                    save(OUT/'online-status.json',{'state':'paused','job':job['label'],'reason':report['pause_reason']})
                    raise ValueError('Online experiment paused; no extra requests')
                # An error streak must not reset merely because a method boundary was reached.
                prior_status=json.loads((OUT/'online-status.json').read_text()) if (OUT/'online-status.json').exists() else {}
                streak=report.get('infrastructure_streak',0)
                prior_streak=prior_status.get('infrastructure_streak',0)
                ordered_turns=[t for case in report['cases'].values() for t in case['turns']]
                only_infra=bool(ordered_turns) and all(t.get('errorCode')=='EVALUATION_TRANSPORT_FAILED' or any(e.get('type')=='run_finished' and e.get('errorCode') in ('MODEL_FAILED','MODEL_RATE_LIMIT') for e in t.get('events',[])) for t in ordered_turns)
                streak=streak+prior_streak if only_infra else streak
                save(OUT/'online-status.json',{'state':'running','job':job['label'],'fixture':fixture,'infrastructure_streak':streak})
                if streak>=3: raise ValueError('Infrastructure failures across jobs')
                attempts=len((OUT/'conversation-budget.jsonl').read_text().splitlines())
                print(f'{job["label"]}/{fixture}: {report["status"]}; {attempts}/504 attempts',flush=True)
    if not validate_only: save(OUT/'online-status.json',{'state':'completed','limit':504})


def summarize():
    groups={}; paired={}
    for path in sorted((OUT/'online').glob('*.json')):
        if path.name.endswith('-cases.json'): continue
        r=json.loads(path.read_text())
        label=path.stem.removesuffix('-demo').removesuffix('-isolated'); group=label[3:]; repeat=label[:2]
        dest=groups.setdefault(group,{'cases':[],'turns':[],'repeats':{}})
        for ident,case in r['cases'].items():
            turns=case['turns']; quality=len(turns)==len(next(c for c in load_cases(CASE_DIR/'cases_fund_union_36.json') if c.id==ident).turns) and all(t.get('quality_passed',False) for t in turns)
            dest['cases'].append({'repeat':repeat,'id':ident,'quality':quality,'contract':case.get('passed',False)})
            dest['turns'].extend(turns)
            dest['repeats'].setdefault(repeat,[]).append(quality)
            if group in ('rag','react','agentic'): paired[(group,repeat,ident)]=int(quality)
    summary={}
    for group,data in groups.items():
        turns=data['turns']; cases=data['cases']; usage=[t.get('meter',{}) for t in turns]
        times=[t['seconds'] for t in turns if 'seconds' in t]
        summary[group]={'cases':len(cases),'turns':len(turns),'quality_passes':sum(c['quality'] for c in cases),
            'quality_rate':statistics.mean(c['quality'] for c in cases),'contract_passes':sum(c['contract'] for c in cases),
            'repeat_quality':{r:statistics.mean(v) for r,v in data['repeats'].items()},
            'total_tokens':sum(m.get('total_tokens',0) for m in usage),'missing_usage':sum(m.get('missing_usage_responses',0) for m in usage),
            'chat_requests':sum(m.get('chat_requests',0) for m in usage),'structured_requests':sum(m.get('structured_requests',0) for m in usage),
            'embedding_requests':sum(m.get('embedding_requests',0) for m in usage),'mean_seconds':statistics.mean(times) if times else None,
            'details':cases}
    comparisons={}
    for other in ('rag','react'):
        ids=[f'Q{i:02}' for i in range(1,37)]
        differences=[]
        for ident in ids:
            if all((g,f'r{r}',ident) in paired for g in ('agentic',other) for r in (1,2,3)):
                differences.append(statistics.mean(paired[('agentic',f'r{r}',ident)]-paired[(other,f'r{r}',ident)] for r in (1,2,3)))
        if len(differences)==36:
            rng=random.Random(SEED); samples=sorted(statistics.mean(rng.choices(differences,k=36)) for _ in range(10000))
            comparisons['agentic-'+other]={'mean_difference':statistics.mean(differences),'case_cluster_bootstrap_95':[samples[249],samples[9749]],'independent_cases':36}
    save(OUT/'summary.json',{'groups':summary,'comparisons':comparisons,'grading':'mechanical common-quality checks; semantic review separate'})
    print(json.dumps({g:{k:v for k,v in d.items() if k!='details'} for g,d in summary.items()},ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--stage',choices=('validate','run','summarize'),required=True); args=parser.parse_args()
    try:
        if args.stage=='summarize': summarize()
        else: asyncio.run(run(args.stage=='validate'))
    except Exception as exc:
        print('DUAL_EVAL_STOPPED: '+type(exc).__name__+'; inspect local checkpoint status; no automatic retry',flush=True)
        raise SystemExit(1) from None


if __name__=='__main__': main()
