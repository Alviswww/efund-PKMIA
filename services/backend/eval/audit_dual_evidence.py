"""Posthoc exact-quote evidence-location audit; never changes frozen grades."""
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'artifacts/dual-source-20261210/formal-v2'


def normalize(text):
    return re.sub(r'\s+','',text).replace('％','%')


def equivalent_quote(fact,sources):
    return all(any(source.get('available') and source.get('snapshot',{}).get('name')==evidence['document']
        and normalize(evidence['quote']) in normalize(source.get('block',{}).get('text',''))
        for source in sources.values()) for evidence in fact['evidence'] if evidence.get('ordinal') is not None)


def main():
    cases={c['id']:c for c in json.loads((ROOT/'services/backend/eval/cases_fund_union_36.json').read_text())}
    findings=[];sensitivity={}
    for path in sorted((OUT/'online').glob('*.json')):
        if path.name.endswith('-cases.json'):continue
        report=json.loads(path.read_text());label=path.stem.removesuffix('-demo').removesuffix('-isolated')
        group=label.split('-',1)[1]
        dest=sensitivity.setdefault(group,{'cases':0,'primary_passes':0,'quote_location_sensitivity_passes':0})
        for ident,case in report['cases'].items():
            if not case.get('finished') or len(case['turns'])!=len(cases[ident]['turns']):continue
            primary=all(t.get('quality_passed',False) for t in case['turns']);updated=[]
            for index,(outcome,turn) in enumerate(zip(case['turns'],cases[ident]['turns'])):
                checks={k:v for k,v in outcome.get('checks',{}).items() if k not in ('tools','plan','history')}
                for fact in turn['expected_facts']:
                    key='grounding:'+fact['label']
                    if checks.get(key) is False and equivalent_quote(fact,outcome.get('sources',{})):
                        checks[key]=True
                        findings.append({'job':label,'case':ident,'turn':index+1,'fact':fact['label'],
                            'reason':'same document and exact gold quote present in a cited block at another ordinal'})
                updated.append(bool(checks) and all(checks.values()))
            dest['cases']+=1;dest['primary_passes']+=primary;dest['quote_location_sensitivity_passes']+=all(updated)
    payload={'scope':'posthoc sensitivity only; permits the same exact quote at another location in the same cited document; original grades untouched; not business review',
        'groups':sensitivity,'findings':findings}
    (OUT/'evidence-location-audit.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2))
    print(json.dumps(sensitivity,ensure_ascii=False))


if __name__=='__main__':main()
