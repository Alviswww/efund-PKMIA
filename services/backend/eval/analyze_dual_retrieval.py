"""Exact full-corpus diagnostic from saved vectors only; no network client exists here."""
import json
import sqlite3
import struct
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pkmia.dual_dataset import OUT,CASE_DIR
from pkmia.dual_retrieval import collapse,metrics
from pkmia.eval_runner import save
from pkmia.retrieval import BM25Index
from pkmia.retrieval_ablation import EmbedCache,build_chunks_for_corpus,load_core_queries,load_ext_queries


def main():
    frozen=json.loads((OUT/'freeze.json').read_text())
    docs=[d for d in json.loads((OUT/'local-corpus.json').read_text()) if not d['parse_error']]
    qs=load_core_queries()+load_ext_queries()
    cases=json.loads((CASE_DIR/'cases_fund_union_36.json').read_text())
    chunks=build_chunks_for_corpus(docs,'structure_parent_child')
    cache=EmbedCache(OUT/'embeddings.sqlite',frozen['profile']['embedding'],frozen['profile']['dimensions'])
    def vector(text):
        row=cache.conn.execute('SELECT vec FROM embeddings WHERE key=?',(cache._key(text),)).fetchone()
        if row is None: raise ValueError('Missing frozen vector: analysis will not make a request')
        return cache._unpack(row[0])
    vectors=[vector(r['retrieval_text']) for r in chunks]; bm=BM25Index([r['retrieval_text'] for r in chunks])
    groups={m:[] for m in ('full_corpus_dense','full_corpus_bm25')}
    for q in qs:
        cid=q['id'] if q['group']=='core' else f'Q{20+int(q["id"][1:]):02}'
        case=next(c for c in cases if c['id']==cid); target={(t['document'],t['ordinal']) for t in q['targets']}
        quotes=[e for f in case['turns'][0]['expected_facts'] for e in f['evidence'] if (e['document'],e['ordinal']) in target]
        qv=vector(q['question'])
        for method,scores in [('full_corpus_dense',[sum(a*b for a,b in zip(qv,v,strict=True)) for v in vectors]),('full_corpus_bm25',bm.score_all(q['question']))]:
            order=sorted(range(len(chunks)),key=lambda i:(scores[i],i),reverse=True)
            ranked=collapse([chunks[i] for i in order])
            groups[method].append({'id':q['id'],'group':q['group'],**metrics(ranked,q['targets'],quotes)})
    result={}
    for method,rows in groups.items():
        result[method]={'queries':rows,'mean':{k:sum(r[k] for r in rows)/len(rows) for k in rows[0] if k not in ('id','group')}}
    save(OUT/'retrieval-full-corpus-diagnostic.json',{'network_requests':0,'source':'exact saved vectors and frozen lexical texts','results':result})
    cache.close()
    print({m:round(r['mean']['recall@5'],4) for m,r in result.items()})


if __name__=='__main__':main()
