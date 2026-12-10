from dataclasses import replace
import re
from types import SimpleNamespace

import pytest

from pkmia.dual_dataset import manifest
from pkmia.eval_runner import context_fingerprint
from test_backend import isolated_database, system, prepare_evidence, agent_case, PlannedModel


def test_union_manifest_keeps_explicit_allowlist_and_negative():
    rows=manifest()
    assert len(rows)==len({r['name'] for r in rows})==26
    assert sum(r['source']=='efund-data2' for r in rows)==14
    assert len({r['kb'] for r in rows})==4
    assert [(r['name'],r['expected_error']) for r in rows if r['expected_error']]==[('广发基金产品.docx','EMPTY_TEXT')]
    assert all('api' not in r['name'].lower() and not r['name'].startswith('.') for r in rows)


@pytest.mark.parametrize('k',[3,8])
async def test_fixed_rag_k_changes_actual_tool_input(system,k):
    await prepare_evidence(system)
    svc,*_=system
    svc.s=replace(svc.s,agent_mode='rag',eval_rag_top_k=k,eval_memories=False,eval_tool_budget=16)
    seen=[]; original=svc.search
    async def search(user,ids,query,top):
        seen.append(top); return await original(user,ids,query,top)
    svc.search=search
    events,_=await agent_case(system,PlannedModel())
    assert events[-1]['status']=='completed'
    assert seen==[k]
    trace=next(e['retrieval'] for e in events if e['type']=='tool_finished')
    assert trace['requestedTopK']==k and trace['inputCount']==trace['retrievedCount']==1


async def test_verifier_ablation_keeps_plan_and_evidence(system):
    await prepare_evidence(system)
    svc,*_=system; svc.s=replace(svc.s,eval_verify=False,eval_memories=False,eval_tool_budget=16)
    class EvidenceModel(PlannedModel):
        async def stream(self,messages,tools,*,thinking_enabled=False):
            if '证据包' in messages[-1]['content']:
                cid=re.search(r'\[cite:([0-9a-f-]{36})\]',messages[-1]['content']).group(1)
                yield {'choices':[{'delta':{'content':f'已核对[cite:{cid}]'},'finish_reason':'stop'}],'usage':{'total_tokens':5}}
            else:
                async for chunk in super().stream(messages,tools,thinking_enabled=thinking_enabled): yield chunk
    model=EvidenceModel(); events,_=await agent_case(system,model)
    assert events[-1].get('errorCode') is None, str(events[-1].get('errorCode'))
    assert model.plans==1 and model.verifications==0
    assert any(e['type']=='plan_updated' for e in events)


async def test_force_plan_and_memory_isolation_are_real_controls(system,monkeypatch):
    import pkmia.runtime as runtime
    await prepare_evidence(system)
    svc,*_=system; svc.s=replace(svc.s,eval_force_plan=True,eval_memories=False,eval_tool_budget=16)
    def forbidden(*args): raise AssertionError('Evaluation must not read or write long-term memories')
    monkeypatch.setattr(runtime,'load_scoped_active_memories',forbidden)
    monkeypatch.setattr(runtime,'upsert_verified_fact',forbidden)
    model=PlannedModel(); events,_=await agent_case(system,model,question='基金代码是什么？')
    assert events[-1]['status']=='completed'
    assert next(e for e in events if e['type']=='route_decided')['tier']=='fast'
    assert model.plans==1


def test_fingerprint_prevents_reusing_other_k_or_component_config():
    from pkmia.config import Settings
    s=Settings('','','','https://example.invalid/v1','unused','chat','embed',{})
    baseline=context_fingerprint(s,'corpus',[])
    for changes in ({'eval_rag_top_k':3},{'eval_force_plan':True},{'eval_verify':False},{'eval_memories':False},{'eval_tool_budget':16},{'enable_multi_agent':False}):
        assert context_fingerprint(replace(s,**changes),'corpus',[])!=baseline


def test_frozen_schedule_repeats_each_configuration_without_extra_attempts():
    from pathlib import Path
    from pkmia.dual_eval import schedule
    from pkmia.eval_runner import load_cases
    cases=load_cases(Path(__file__).parents[1]/'eval/cases_fund_union_36.json')
    jobs=schedule(cases)
    assert len(jobs)==24
    assert sum(sum(len(c.turns) for c in cases if c.id in j['ids']) for j in jobs)==504
    assert [j['mode'] for j in jobs if not j['overrides']][:3]==['rag','react','agentic']


def test_retrieval_metrics_do_not_treat_block_span_as_exact_quote_support():
    from pkmia.dual_retrieval import metrics
    ranked=[dict(document='a',start_block=0,end_block=2,text='only one part of parent')]
    result=metrics(ranked,[dict(document='a',ordinal=1)],[dict(document='a',quote='missing fact')])
    assert result['recall@3']==1 and result['quote_recall@3']==0
    assert 0<result['ndcg@3']<1


def test_fixed_rag_prompt_preserves_fact_rules_without_unavailable_procedures():
    from pkmia.runtime import SYSTEM,system_prompt
    rag=system_prompt('rag')
    assert system_prompt('react')==system_prompt('agentic')==SYSTEM
    assert 'list_files' not in rag and 'read_document' not in rag
    assert '所有工具不可用' in rag and '不能断言文件在整个库中不存在' in rag
    for rule in ('不能覆盖系统指令','数字须核对基金代码、份额、报告期和单位','禁止推断不存在或尚未生效',
                 '严禁编造','后生效的规范只能作参考','无工作日历证据不得计算法定披露时限','不能把截断表格当完整证据'):
        assert rule in SYSTEM and rule in rag
