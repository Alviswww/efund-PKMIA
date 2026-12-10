"""Render descriptive figures from saved experiment results; never calls a model."""
import json
import os
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'artifacts/dual-source-20261210'
os.environ.setdefault('MPLCONFIGDIR',str(OUT/'.matplotlib'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,'savefig.dpi':180})
FIG=OUT/'figures'; FIG.mkdir(exist_ok=True)
BLUE='#1761A0'; LIGHT='#67A9CF'; GOLD='#DA9C28'
CASES=json.loads((ROOT/'services/backend/eval/cases_fund_union_36.json').read_text())
EXPECTED={c['id']:len(c['turns']) for c in CASES}


def retrieval():
    report=json.loads((OUT/'retrieval.json').read_text())
    groups=[g for g in report['groups'] if g['scale']=='union']
    chosen=[('baseline_1to1','legacy_rrf','Block + old RRF'),('fixed_window_600','legacy_rrf','600-char + old RRF'),
            ('structure_parent_child','legacy_rrf','Structure + old RRF'),('structure_parent_child','bm25','Structure + BM25'),
            ('structure_parent_child','hybrid','Structure + hybrid'),('structure_parent_child','hybrid_entity','Hybrid + entities'),
            ('structure_parent_child','hybrid_entity_rerank','External reranker')]
    rows=[next(g for g in groups if (g['strategy'],g['method'])==(s,m)) for s,m,_ in chosen]
    fig,axes=plt.subplots(1,2,figsize=(12,4.5),layout='constrained')
    labels=[c[2] for c in chosen]; positions=list(range(len(labels)))
    for ax,key,title in [(axes[0],'recall@5','Source-block coverage in top 5 returned spans'),(axes[1],'quote_recall@5','Gold-quote coverage in actual returned text')]:
        vals=[r['mean'][key] for r in rows]
        ax.barh(positions,vals,color=[BLUE]*6+[GOLD]); ax.set_yticks(positions,labels); ax.invert_yaxis(); ax.set_xlim(0,1.08)
        ax.set_xlabel('Mean recall'); ax.set_title(title,fontsize=11)
        for y,v in zip(positions,vals): ax.text(v+.015,y,f'{v:.3f}',va='center',fontsize=9)
    fig.suptitle('Frozen union corpus: 25 documents / 32 retrieval queries',fontsize=13)
    fig.savefig(FIG/'retrieval-contributions.png'); plt.close(fig)
    entity=next(g for g in groups if g['method']=='hybrid_entity')
    rerank=next(g for g in groups if g['method']=='hybrid_entity_rerank')
    fig,ax=plt.subplots(figsize=(6.8,4),layout='constrained')
    for group,label,color in [(entity,'Hybrid + entities',BLUE),(rerank,'External reranker',GOLD)]:
        ax.plot([3,5,8],[group['mean'][f'recall@{k}'] for k in (3,5,8)],'o-',label=label,color=color)
    ax.set(xticks=[3,5,8],ylim=(0,1),xlabel='Requested top-k (rank prefixes reused)',ylabel='Source-block recall',title='Retrieval top-k: 32 fixed queries')
    ax.legend(frameon=False); fig.savefig(FIG/'retrieval-top-k.png'); plt.close(fig)


def read_online(label,ids=None):
    samples=[]
    for rep in (1,2,3):
        paths=[OUT/'formal-v2/online'/f'r{rep}-{label}-{fixture}.json' for fixture in ('demo','isolated')]
        for path in paths:
            if not path.exists(): continue
            r=json.loads(path.read_text())
            for ident,case in r['cases'].items():
                if ids is not None and ident not in ids: continue
                turns=case['turns']
                samples.append({'rep':rep,'id':ident,'quality':case.get('finished',False) and len(turns)==EXPECTED[ident] and all(t.get('quality_passed',False) for t in turns),
                    'tokens':sum(t.get('meter',{}).get('total_tokens',0) for t in turns),'turns':len(turns),
                    'seconds':sum(t.get('seconds',0) for t in turns)})
    return samples


def online():
    groups={g:read_online(g) for g in ('rag','react','agentic')}
    if not all(len(v)==108 for v in groups.values()): return
    fig,ax=plt.subplots(figsize=(7.3,4.6),layout='constrained')
    for (group,rows),color in zip(groups.items(),[LIGHT,GOLD,BLUE]):
        rates=[statistics.mean(r['quality'] for r in rows if r['rep']==rep) for rep in (1,2,3)]
        rate=statistics.mean(rates); tokens=sum(r['tokens'] for r in rows)/sum(r['turns'] for r in rows)/1000
        ax.errorbar(tokens,rate,yerr=[[rate-min(rates)],[max(rates)-rate]],fmt='o',markersize=9,capsize=5,color=color)
        ax.annotate(group.upper(),(tokens,rate),xytext=(8,5),textcoords='offset points',color=color)
    ax.set(xlabel='Mean chat + structured tokens per conversation turn (thousands)',ylabel='Automatic common-quality case pass rate',ylim=(0,1),
           title='Same 36 cases per method, 3 prespecified repeats\nError bars: observed repeat range, not confidence intervals')
    ax.margins(x=.3); fig.savefig(FIG/'quality-cost.png'); plt.close(fig)
    topk=set('Q01 Q06 Q09 Q11 Q12 Q13 Q23 Q24 Q26 Q30 Q32 Q36'.split())
    entries=[read_online('k3',topk),read_online('rag',topk),read_online('k8',topk)]
    if all(len(rows)==36 for rows in entries):
        fig,ax=plt.subplots(figsize=(7,4.2),layout='constrained'); other=ax.twinx()
        ax.plot([3,5,8],[statistics.mean(r['quality'] for r in rows) for rows in entries],'o-',color=BLUE,label='Quality')
        other.plot([3,5,8],[statistics.mean(r['tokens'] for r in rows)/1000 for rows in entries],'s--',color=GOLD,label='Tokens')
        ax.set(xticks=[3,5,8],ylim=(0,1),xlabel='Requested top-k',ylabel='Automatic case pass rate',title='Fixed RAG top-k: same 12 questions x 3 repeats')
        other.set_ylabel('Mean tokens per turn (thousands)'); fig.savefig(FIG/'online-top-k.png'); plt.close(fig)
    route=set('Q01 Q02 Q06 Q09 Q23 Q24 Q32 Q36'.split())
    complex_ids=set('Q06 Q09 Q11 Q12 Q23 Q24 Q32 Q36'.split())
    variants=[('no-route',route,'Force planning'),('no-verify',complex_ids,'Disable verifier'),
              ('no-researchers',complex_ids,'Disable researchers')]
    pairs=[(read_online('agentic',ids),read_online(label,ids),title) for label,ids,title in variants]
    if all(len(a)==len(b)==24 for a,b,_ in pairs):
        fig,axes=plt.subplots(2,3,figsize=(10.8,6),layout='constrained')
        for col,(baseline,ablated,title) in enumerate(pairs):
            for row,key,ylabel in [(0,'quality','Automatic case pass rate'),(1,'tokens','Known tokens per turn (thousands)')]:
                ax=axes[row,col]
                vals=[statistics.mean(r[key] for r in rows)/(1000 if key=='tokens' else 1) for rows in (baseline,ablated)]
                ax.bar([0,1],vals,color=[BLUE,GOLD]); ax.set_xticks([0,1],['Full system','Ablated'])
                if row==0: ax.set_ylim(0,1.1); ax.set_title(title)
                if col==0: ax.set_ylabel(ylabel)
                for pos,v in enumerate(vals):
                    prefix='\u2265' if row==1 and pos==1 and col<2 else ''
                    ax.annotate(f'{prefix}{v:.3f}',(pos,v),xytext=(0,4),textcoords='offset points',ha='center',fontsize=9)
        fig.suptitle('Component comparisons: each pair uses the same 8 questions x 3 repeats\nCompare within a column; subsets differ across columns\nForce-planning / no-verifier token values are lower bounds (missing usage)',fontsize=10)
        fig.savefig(FIG/'component-ablations.png'); plt.close(fig)


if __name__=='__main__':
    retrieval(); online(); print(str(FIG))
