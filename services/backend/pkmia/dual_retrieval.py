"""Frozen dual-source retrieval comparisons using actual PostgreSQL candidate ranking."""
import asyncio
import hashlib
import json
import math
import time
from collections import defaultdict

import httpx
import psycopg
from psycopg.rows import dict_row

from .config import Settings
from .dual_dataset import OUT, CASE_DIR, CachedEmbeddingModel
from .eval_runner import normalize, reserve_run, save
from .retrieval import BM25Index, build_search_lexemes, entity_alignment_bonus, extract_financial_entities, tokenize_terms
from .retrieval_ablation import build_chunks_for_corpus, load_core_queries, load_ext_queries
from .service import vector_literal


def metrics(ranked,targets,quotes=()):
    target={(x['document'],x['ordinal']) for x in targets}
    result={}
    # NDCG ranks unique original source blocks, so a merged span cannot receive
    # several relevant-block gains at the cost of just one ranked position.
    block_ranking=[]; seen_blocks=set()
    for row in ranked:
        for ordinal in range(row['start_block'],row['end_block']+1):
            key=(row['document'],ordinal)
            if key not in seen_blocks: block_ranking.append(key); seen_blocks.add(key)
    for k in (3,5,8):
        covered=set(); dcg=0.0
        for rank,r in enumerate(ranked[:k],1):
            newly={(d,o) for d,o in target if d==r['document'] and r['start_block']<=o<=r['end_block']}-covered
            if newly: dcg+=1/math.log2(rank+1)
            covered|=newly
        ideal=sum(1/math.log2(i+1) for i in range(1,min(k,len(target))+1)) or 1
        result[f'recall@{k}']=len(covered)/max(1,len(target))
        canonical_dcg=sum(1/math.log2(rank+1) for rank,key in enumerate(block_ranking[:k],1) if key in target)
        result[f'hit@{k}']=float(bool(covered)); result[f'ndcg@{k}']=canonical_dcg/ideal
        result[f'characters@{k}']=sum(len(r['text']) for r in ranked[:k])
        if quotes:
            result[f'quote_recall@{k}']=sum(any(r['document']==e['document'] and normalize(e['quote']) in normalize(r['text']) for r in ranked[:k]) for e in quotes)/len(quotes)
    result['mrr@8']=next((1/i for i,r in enumerate(ranked[:8],1) if any(d==r['document'] and r['start_block']<=o<=r['end_block'] for d,o in target)),0.0)
    return result


def collapse(rows):
    seen=set(); result=[]
    for row in rows:
        key=(row['document'],row['start_block'],row['end_block'])
        if key in seen: continue
        seen.add(key); result.append(row)
    return result


def pg_candidates(c,query,vector,legacy=False):
    dense=c.execute('SELECT id FROM eval_chunks ORDER BY embedding <=> %s::vector,id LIMIT '+('40' if legacy else '50'),(vector_literal(vector),)).fetchall()
    ilike='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    if legacy:
        keyword=c.execute("SELECT id FROM eval_chunks WHERE legacy_vector @@ plainto_tsquery('simple',%s) OR retrieval_text ILIKE %s OR similarity(retrieval_text,%s)>0.01 ORDER BY ts_rank(legacy_vector,plainto_tsquery('simple',%s)) DESC,similarity(retrieval_text,%s) DESC,id LIMIT 40",(query,ilike,query,query,query)).fetchall()
    else:
        tokens=list(dict.fromkeys(t for t in tokenize_terms(query) if t.replace('_','').replace('.','').replace('-','').isalnum()))[:32]
        tsquery=' | '.join("'"+t.replace("'",'')+"'" for t in tokens)
        keyword=c.execute("SELECT id FROM eval_chunks WHERE search_vector @@ to_tsquery('simple',%s) OR retrieval_text ILIKE %s OR similarity(retrieval_text,%s)>0.01 ORDER BY ts_rank_cd(search_vector,to_tsquery('simple',%s)) DESC,similarity(retrieval_text,%s) DESC,id LIMIT 50",(tsquery,ilike,query,tsquery,query)).fetchall() if tsquery else []
    return {r['id']:i for i,r in enumerate(dense,1)},{r['id']:i for i,r in enumerate(keyword,1)}


async def run():
    settings=Settings.load(); docs=[d for d in json.loads((OUT/'local-corpus.json').read_text()) if not d['parse_error']]
    queries=load_core_queries()+load_ext_queries(); cases=json.loads((CASE_DIR/'cases_fund_union_36.json').read_text())
    query_quotes={}
    for q in queries:
        cid=q['id'] if q['group']=='core' else f'Q{20+int(q["id"][1:]):02}'
        case=next(x for x in cases if x['id']==cid)
        target={(x['document'],x['ordinal']) for x in q['targets']}
        query_quotes[q['id']]=[e for f in case['turns'][0]['expected_facts'] for e in f['evidence'] if (e['document'],e['ordinal']) in target]
    model=CachedEmbeddingModel(settings); reports=[]
    path=OUT/'retrieval.json'
    if path.exists(): raise ValueError('Retrieval report exists; do not repeat external calls')
    fingerprint=hashlib.sha256(json.dumps({'docs':docs,'queries':queries,'profile':[settings.embedding_model,settings.dimensions]},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    report={'fingerprint':fingerprint,'status':'running','groups':reports,'rerank_model':settings.rerank_model,'rerank_requests':0}
    save(path,report)
    try:
        qvecs=await model.embed([q['question'] for q in queries])
        with psycopg.connect(settings.admin_url,row_factory=dict_row,autocommit=True) as c:
            c.execute(f'CREATE TEMP TABLE eval_chunks(id integer PRIMARY KEY,retrieval_text text,search_vector tsvector,legacy_vector tsvector,embedding vector({settings.dimensions}))')
            for scale,subset,qs in [('core',[d for d in docs if d['source']=='efund-data'],queries[:16]),('union',docs,queries)]:
                strategies=['structure_parent_child'] if scale=='core' else ['baseline_1to1','fixed_window_600','structure_parent_child']
                for strategy in strategies:
                    chunks=build_chunks_for_corpus(subset,strategy)
                    vectors=await model.embed([r['retrieval_text'] for r in chunks])
                    c.execute('TRUNCATE eval_chunks')
                    with c.cursor() as cur:
                        cur.executemany("INSERT INTO eval_chunks VALUES (%s,%s,to_tsvector('simple',%s),to_tsvector('simple',%s),%s::vector)",[(i,r['retrieval_text'],build_search_lexemes(r['retrieval_text']),r['retrieval_text'],vector_literal(vectors[i])) for i,r in enumerate(chunks)])
                    methods=['legacy_rrf','dense','bm25','hybrid','hybrid_entity'] if strategy=='structure_parent_child' else ['legacy_rrf']
                    group={m:[] for m in methods}
                    if scale=='union' and strategy=='structure_parent_child': group['hybrid_entity_rerank']=[]
                    for qi,q in enumerate(qs):
                        query=q['question']; vector=qvecs[qi]
                        t0=time.perf_counter(); dr,kr=pg_candidates(c,query,vector)
                        pool=sorted(set(dr)|set(kr)); rows=[chunks[i] for i in pool]
                        candidate_metrics=metrics(collapse(rows),q['targets'])
                        # Candidate recall must consider the complete pool, not its first eight.
                        target={(x['document'],x['ordinal']) for x in q['targets']}
                        candidate_recall=sum(any(r['document']==d and r['start_block']<=o<=r['end_block'] for r in rows) for d,o in target)/len(target)
                        scores=BM25Index([r['retrieval_text'] for r in rows]).score_all(query)
                        br={pool[j]:rank for rank,j in enumerate(sorted([j for j,s in enumerate(scores) if s>0],key=lambda j:scores[j],reverse=True),1)}
                        ent=extract_financial_entities(query)
                        modern={}
                        for i in pool:
                            v=(.20/(45+dr[i]) if i in dr else 0)+(.80/(45+br[i]) if i in br else .40/(45+kr[i]) if i in kr else 0)
                            modern[i]=v
                        base_ms=(time.perf_counter()-t0)*1000
                        for method in methods:
                            start=time.perf_counter()
                            if method=='legacy_rrf':
                                ld,lk=pg_candidates(c,query,vector,True)
                                scored=[((1/(60+ld[i]) if i in ld else 0)+(1/(60+lk[i]) if i in lk else 0),i) for i in set(ld)|set(lk)]
                            elif method=='dense': scored=[(sum(a*b for a,b in zip(vector,vectors[i],strict=True)),i) for i in pool]
                            elif method=='bm25': scored=[(1/rank,i) for i,rank in br.items()]
                            else: scored=[(v+(entity_alignment_bonus(ent,extract_financial_entities(chunks[i]['retrieval_text'])) if method=='hybrid_entity' else 0),i) for i,v in modern.items()]
                            scored.sort(key=lambda x:(x[0],x[1]),reverse=True)
                            ranked=collapse([chunks[i] for _,i in scored])
                            actual_pool=set(ld)|set(lk) if method=='legacy_rrf' else pool
                            pool_recall=sum(any(chunks[i]['document']==d and chunks[i]['start_block']<=o<=chunks[i]['end_block'] for i in actual_pool) for d,o in target)/len(target)
                            item={'id':q['id'],'group':q['group'],'candidate_recall':pool_recall,**metrics(ranked,q['targets'],query_quotes[q['id']]),'milliseconds':(time.perf_counter()-start)*1000+(0 if method=='legacy_rrf' else base_ms),'ranked':ranked[:8]}
                            group[method].append(item)
                            if method=='hybrid_entity' and 'hybrid_entity_rerank' in group:
                                if not settings.rerank_model: raise ValueError('Rerank model required by approved matrix')
                                candidates=[chunks[i] for _,i in scored[:20]]
                                reserve_run(OUT/'rerank-budget.jsonl',q['id'],32)
                                rt=time.perf_counter()
                                async with httpx.AsyncClient(timeout=30,headers={**settings.headers,'Authorization':'Bearer '+settings.api_key}) as client:
                                    response=await client.post(settings.base_url+'/rerank',json={'model':settings.rerank_model,'query':query,'documents':[r['retrieval_text'] for r in candidates],'top_n':len(candidates)})
                                    response.raise_for_status(); data=response.json()
                                # Preserve each paid response before validating or interpreting it.
                                save(OUT/'rerank-responses'/f'{q["id"]}.json',{'question_id':q['id'],'response':data,
                                     'candidate_text_hashes':[hashlib.sha256(r['retrieval_text'].encode()).hexdigest() for r in candidates]})
                                results=data['results']
                                if len(results)!=len(candidates) or {r['index'] for r in results}!=set(range(len(candidates))): raise ValueError('Incomplete rerank response')
                                if any(not math.isfinite(float(r['relevance_score'])) for r in results): raise ValueError('Invalid rerank score')
                                reranked=collapse([candidates[r['index']] for r in sorted(results,key=lambda r:float(r['relevance_score']),reverse=True)])
                                group['hybrid_entity_rerank'].append({'id':q['id'],'group':q['group'],'candidate_recall':candidate_recall,**metrics(reranked,q['targets'],query_quotes[q['id']]),'milliseconds':(time.perf_counter()-rt)*1000+item['milliseconds'],'ranked':reranked[:8]})
                                report['rerank_requests']+=1
                        # Persist progress after every query; no silent external fallback.
                        save(OUT/'retrieval-progress.json',{'scale':scale,'strategy':strategy,'completed_queries':qi+1,'rerank_requests':report['rerank_requests']})
                        save(OUT/'retrieval-active.json',{'scale':scale,'strategy':strategy,'groups':group})
                    for method,items in group.items():
                        keys=[k for k in items[0] if k not in ('id','group','ranked')]
                        reports.append({'scale':scale,'strategy':strategy,'method':method,'chunks':len(chunks),'questions':len(qs),'mean':{k:sum(r[k] for r in items)/len(items) for k in keys},'queries':items})
                    report['embedding_cache']={'hits':model.cache.hits,'misses':model.cache.misses,'batches':model.cache.batches}; save(path,report)
                    print(f'Retrieval {scale}/{strategy}: {len(qs)} queries, {len(group)} methods complete',flush=True)
        report['status']='completed'; save(path,report)
    except Exception as exc:
        report['status']='failed'; report['error_type']=type(exc).__name__; save(path,report)
        raise
    finally: await model.close()


if __name__=='__main__':
    try: asyncio.run(run())
    except Exception as exc:
        print('RETRIEVAL_FAILED: '+type(exc).__name__+'; details kept out of console to protect endpoint credentials',flush=True)
        raise SystemExit(1) from None
