"""Offline dual-scale chunking and hybrid retrieval ablation harness.

Read-only against the existing demo DB (for Core 11 docs); parses Extended docs locally.
Caches all embedding vectors to disk so texts are never embedded twice. Zero chat LLM calls.
"""
import argparse
import asyncio
import hashlib
import json
import math
import re
import sqlite3
import struct
import time
from collections import Counter
from pathlib import Path

import httpx

from .config import Settings
from .db import Database
from .model import Model
from .parsing import parse
from .retrieval import (
    BM25Index,
    chunk_baseline,
    chunk_fixed_window,
    chunk_structure_parent_child,
    entity_alignment_bonus,
    extract_financial_entities,
)

ROOT = Path(__file__).resolve().parents[3]
EXT_DIR = ROOT / 'artifacts' / 'eval-corpus-ext'
OUT_DIR = ROOT / 'artifacts' / 'eval-retrieval'
CACHE_DB = OUT_DIR / 'emb_cache.sqlite'


class EmbedCache:
    def __init__(self, path: Path, model_name: str, dims: int):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.model_name = model_name
        self.dims = dims
        self.conn = sqlite3.connect(path)
        self.conn.execute(
            'CREATE TABLE IF NOT EXISTS embeddings (key TEXT PRIMARY KEY, vec BLOB NOT NULL)'
        )
        self.conn.commit()
        self.hits = 0
        self.misses = 0
        self.batches = 0

    def _key(self, text: str) -> str:
        return hashlib.sha256(f'{self.model_name}\n{text}'.encode('utf-8')).hexdigest()

    def _pack(self, vec: list[float]) -> bytes:
        return struct.pack(f'<{len(vec)}f', *vec)

    def _unpack(self, blob: bytes) -> list[float]:
        return list(struct.unpack(f'<{self.dims}f', blob))

    async def embed_many(self, model: Model, texts: list[str], batch_size: int = 16) -> list[list[float]]:
        keys = [self._key(t) for t in texts]
        found: dict[str, list[float]] = {}
        # Query cache in chunks of 500
        for start in range(0, len(keys), 500):
            sub = list(set(keys[start:start + 500]))
            q = ','.join('?' for _ in sub)
            for k, blob in self.conn.execute(f'SELECT key, vec FROM embeddings WHERE key IN ({q})', sub):
                found[k] = self._unpack(blob)

        missing_order: list[tuple[str, str]] = []
        seen_missing: set[str] = set()
        for k, t in zip(keys, texts):
            if k in found:
                self.hits += 1
            else:
                self.misses += 1
                if k not in seen_missing:
                    seen_missing.add(k)
                    missing_order.append((k, t))

        for start in range(0, len(missing_order), batch_size):
            batch = missing_order[start:start + batch_size]
            vecs = await model.embed([t for _, t in batch])
            self.batches += 1
            rows = []
            for (k, _), v in zip(batch, vecs, strict=True):
                # Normalize to unit length for fast cosine dot product
                norm = math.sqrt(sum(x * x for x in v)) or 1.0
                uv = [x / norm for x in v]
                found[k] = uv
                rows.append((k, self._pack(uv)))
            self.conn.executemany('INSERT OR REPLACE INTO embeddings VALUES (?, ?)', rows)
            self.conn.commit()
            if self.batches % 25 == 0:
                print(f'  [embed] batches={self.batches}, newly_embedded={start + len(batch)}/{len(missing_order)}', flush=True)

        return [found[k] for k in keys]

    def close(self):
        self.conn.close()


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def trigram_set(text: str) -> set[str]:
    s = '  ' + re.sub(r'\s+', ' ', text.lower()) + ' '
    return {s[i:i + 3] for i in range(max(0, len(s) - 2))}


def simple_ws_tokens(text: str) -> Counter:
    return Counter(re.findall(r'[0-9a-zA-Z\u4e00-\u9fff]+', text.lower()))


def pg_baseline_keyword_rank(texts: list[str], trigrams: list[set[str]], ws_counters: list[Counter], query: str) -> list[int]:
    """Replica of current service.py PG keyword branch: whitespace simple FTS + ILIKE + trigram similarity > 0.01."""
    ql = query.lower()
    q_ws = set(simple_ws_tokens(ql).keys())
    q_tri = trigram_set(ql)
    scored = []
    for idx, (raw, tri, wsc) in enumerate(zip(texts, trigrams, ws_counters)):
        fts_hits = sum(wsc[t] for t in q_ws if t in wsc)
        fts_all = bool(q_ws) and all(t in wsc for t in q_ws)
        ilike = ql in raw.lower()
        inter = len(q_tri & tri)
        union = len(q_tri | tri) or 1
        sim = inter / union
        if fts_all or ilike or sim > 0.01:
            scored.append((fts_hits if fts_all else 0, sim, -idx, idx))
    scored.sort(reverse=True)
    return [x[3] for x in scored[:40]]


def load_core_docs(settings: Settings) -> list[dict]:
    """Read-only load of the 11 ready Core demo documents and their exact source_blocks."""
    snap = OUT_DIR / 'core_docs_snapshot.json'
    if snap.is_file():
        return json.loads(snap.read_text(encoding='utf-8'))
    db = Database(settings.database_url)
    db.open()
    try:
        with db.tx() as c:
            docs = c.execute("""
                SELECT d.id, d.name, v.id AS version_id, v.metadata
                FROM documents d
                JOIN document_versions v ON v.id = d.current_version_id
                JOIN knowledge_bases k ON k.id = d.knowledge_base_id
                JOIN users u ON u.id = k.owner_id
                WHERE u.username = 'demo' AND d.deleted_at IS NULL AND d.status = 'ready'
                ORDER BY d.name
            """).fetchall()
            out = []
            for d in docs:
                blocks = c.execute("""
                    SELECT ordinal, block_type, text, locator
                    FROM source_blocks
                    WHERE version_id = %s
                    ORDER BY ordinal
                """, (d['version_id'],)).fetchall()
                out.append({
                    'name': d['name'],
                    'metadata': d['metadata'] or {},
                    'corpus': 'core',
                    'blocks': [
                        {'block_type': b['block_type'], 'text': b['text'], 'locator': b['locator']}
                        for b in blocks
                    ],
                })
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            snap.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
            return out
    finally:
        db.close()


def infer_ext_metadata(name: str) -> dict:
    meta: dict = {}
    m = re.search(r'(20[2][0-9])\s*年年度报告', name)
    if m:
        meta['report_period'] = f'{m.group(1)}年报'
    if 'LOF' in name:
        meta['share_class'] = 'LOF'
    elif 'FOF' in name:
        meta['share_class'] = 'FOF'
    elif '交易型' in name or 'ETF' in name:
        meta['share_class'] = 'ETF'
    return meta


def load_ext_docs(ext_dir: Path) -> list[dict]:
    out = []
    for p in sorted(ext_dir.iterdir()):
        if p.name.startswith('.') or not p.is_file():
            continue
        blocks = parse(p.read_bytes(), p.suffix.lower())
        out.append({
            'name': p.name,
            'metadata': infer_ext_metadata(p.name),
            'corpus': 'ext',
            'blocks': blocks,
        })
    return out


def load_core_queries() -> list[dict]:
    cases = json.loads((ROOT / 'services/backend/eval/cases_fund_20.json').read_text(encoding='utf-8'))
    out = []
    for c in cases:
        if c.get('fixture') != 'demo':
            continue
        # Use standalone Turn 1 queries that have block-level evidence (Q01-Q13, Q14-T1, Q15-T1, Q16-T1)
        if c['id'] in ('Q17', 'Q18', 'Q19'):
            continue
        t = c['turns'][0]
        targets = sorted({
            (e['document'], int(e['ordinal']))
            for f in t.get('expected_facts', [])
            for e in f.get('evidence', [])
        })
        if targets:
            out.append({
                'id': c['id'],
                'group': 'core',
                'category': c['category'],
                'question': t['question'],
                'targets': [{'document': d, 'ordinal': o} for d, o in targets],
            })
    return out


def load_ext_queries() -> list[dict]:
    rows = json.loads((ROOT / 'services/backend/eval/retrieval_ext_16.json').read_text(encoding='utf-8'))
    for r in rows:
        r['group'] = 'ext'
    return rows


def build_chunks_for_corpus(docs: list[dict], strategy: str) -> list[dict]:
    fn = {
        'baseline_1to1': chunk_baseline,
        'fixed_window_600': chunk_fixed_window,
        'structure_parent_child': chunk_structure_parent_child,
    }[strategy]
    all_chunks = []
    for doc in docs:
        parts = fn(doc['blocks'], doc['name'], doc['metadata'])
        for p in parts:
            all_chunks.append({
                'document': doc['name'],
                'start_block': p['start_block'],
                'end_block': p['end_block'],
                'text': p['text'],
                'retrieval_text': p['retrieval_text'],
            })
    return all_chunks


def collapse_to_parent_blocks(scored_chunks: list[tuple[float, dict]], top_k: int = 10) -> list[tuple[str, int, int, float]]:
    """Small-to-Big deduplication: rank unique parent (document, start_block..end_block) spans."""
    seen: set[tuple[str, int, int]] = set()
    ranked = []
    for score, ch in scored_chunks:
        key = (ch['document'], ch['start_block'], ch['end_block'])
        if key in seen:
            continue
        seen.add(key)
        ranked.append((ch['document'], ch['start_block'], ch['end_block'], score))
        if len(ranked) >= top_k:
            break
    return ranked


def evaluate_ranked(ranked: list[tuple[str, int, int, float]], targets: list[dict]) -> dict:
    target_set = {(t['document'], int(t['ordinal'])) for t in targets}

    def covered_at(k: int) -> set[tuple[str, int]]:
        cov = set()
        for doc, sb, eb, _ in ranked[:k]:
            for td, to in target_set:
                if td == doc and sb <= to <= eb:
                    cov.add((td, to))
        return cov

    def is_rel(item: tuple[str, int, int, float]) -> bool:
        doc, sb, eb, _ = item
        return any(td == doc and sb <= to <= eb for td, to in target_set)

    n_t = len(target_set) or 1
    r3 = len(covered_at(3)) / n_t
    r5 = len(covered_at(5)) / n_t
    r10 = len(covered_at(10)) / n_t
    hit5 = 1.0 if len(covered_at(5)) > 0 else 0.0

    mrr10 = 0.0
    for rank, item in enumerate(ranked[:10], 1):
        if is_rel(item):
            mrr10 = 1.0 / rank
            break

    # NDCG@5 (binary relevance per unique newly-covered target)
    dcg = 0.0
    already: set[tuple[str, int]] = set()
    for rank, (doc, sb, eb, _) in enumerate(ranked[:5], 1):
        newly = {(td, to) for td, to in target_set if td == doc and sb <= to <= eb} - already
        if newly:
            dcg += 1.0 / math.log2(rank + 1)
            already |= newly
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, min(5, len(target_set)) + 1)) or 1.0
    ndcg5 = dcg / idcg
    return {'hit5': hit5, 'r3': r3, 'r5': r5, 'r10': r10, 'mrr10': mrr10, 'ndcg5': ndcg5}


async def rerank_remote(
    client: httpx.AsyncClient, base_url: str, rerank_model: str, query: str, docs: list[str]
) -> list[float]:
    resp = await client.post(
        base_url + '/rerank',
        json={'model': rerank_model, 'query': query, 'documents': docs, 'top_n': len(docs)},
    )
    resp.raise_for_status()
    data = resp.json()
    scores = [0.0] * len(docs)
    for item in data.get('results', []):
        scores[int(item['index'])] = float(item['relevance_score'])
    return scores


async def run_experiment(
    name: str,
    docs: list[dict],
    queries: list[dict],
    strategy: str,
    methods: list[str],
    model: Model | None,
    cache: EmbedCache | None,
    rerank_client: httpx.AsyncClient | None = None,
    rerank_model: str = '',
) -> list[dict]:
    chunks = build_chunks_for_corpus(docs, strategy)
    texts = [c['retrieval_text'] for c in chunks]
    print(f'\n[{name}] strategy={strategy} | docs={len(docs)} | chunks={len(chunks)}', flush=True)

    # Precompute lexical indexes
    t0 = time.perf_counter()
    bm25 = BM25Index(texts)
    chunk_entities = [extract_financial_entities(t) for t in texts]
    need_pg_baseline = 'pg_rrf_baseline' in methods
    trigrams = [trigram_set(t) for t in texts] if need_pg_baseline else []
    ws_counters = [simple_ws_tokens(t) for t in texts] if need_pg_baseline else []
    print(f'  lexical index built in {(time.perf_counter() - t0)*1000:.0f} ms', flush=True)

    need_dense = any(m != 'bm25_cjk_only' for m in methods)
    chunk_vecs: list[list[float]] = []
    query_vecs: list[list[float]] = []
    if need_dense:
        assert model is not None and cache is not None
        chunk_vecs = await cache.embed_many(model, texts)
        query_vecs = await cache.embed_many(model, [q['question'] for q in queries])

    results_rows = []
    for method in methods:
        metrics_by_group: dict[str, list[dict]] = {'all': [], 'core': [], 'ext': []}
        latencies_ms = []
        per_query = []
        for qi, q in enumerate(queries):
            qt0 = time.perf_counter()
            qtext = q['question']
            if method == 'bm25_cjk_only':
                b_scores = bm25.score_all(qtext)
                scored = sorted(
                    [(s, chunks[i]) for i, s in enumerate(b_scores) if s > 0],
                    key=lambda x: x[0], reverse=True,
                )
            elif method == 'dense_only':
                qv = query_vecs[qi]
                scored = sorted(
                    [(dot(qv, chunk_vecs[i]), chunks[i]) for i in range(len(chunks))],
                    key=lambda x: x[0], reverse=True,
                )
            elif method == 'pg_rrf_baseline':
                qv = query_vecs[qi]
                dense_order = sorted(range(len(chunks)), key=lambda i: dot(qv, chunk_vecs[i]), reverse=True)[:40]
                kw_order = pg_baseline_keyword_rank(texts, trigrams, ws_counters, qtext)
                rrf: dict[int, float] = {}
                for rank, idx in enumerate(dense_order, 1):
                    rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (60.0 + rank)
                for rank, idx in enumerate(kw_order, 1):
                    rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (60.0 + rank)
                scored = sorted([(s, chunks[i]) for i, s in rrf.items()], key=lambda x: x[0], reverse=True)
            elif method in ('cjk_bm25_entity_rrf', 'cjk_bm25_entity_rrf+rerank'):
                qv = query_vecs[qi]
                dense_order = sorted(range(len(chunks)), key=lambda i: dot(qv, chunk_vecs[i]), reverse=True)[:50]
                b_scores = bm25.score_all(qtext)
                bm25_order = sorted(
                    [i for i, s in enumerate(b_scores) if s > 0],
                    key=lambda i: b_scores[i], reverse=True,
                )[:50]
                q_ent = extract_financial_entities(qtext)
                rrf = {}
                for rank, idx in enumerate(dense_order, 1):
                    rrf[idx] = rrf.get(idx, 0.0) + 0.55 / (45.0 + rank)
                for rank, idx in enumerate(bm25_order, 1):
                    rrf[idx] = rrf.get(idx, 0.0) + 0.45 / (45.0 + rank)
                for idx in list(rrf.keys()):
                    rrf[idx] += entity_alignment_bonus(q_ent, chunk_entities[idx])
                scored = sorted([(s, chunks[i]) for i, s in rrf.items()], key=lambda x: x[0], reverse=True)
                if method == 'cjk_bm25_entity_rrf+rerank' and rerank_client is not None:
                    top_cand = scored[:20]
                    if top_cand:
                        try:
                            r_scores = await rerank_remote(
                                rerank_client, model.s.base_url, rerank_model, qtext,
                                [c['retrieval_text'] for _, c in top_cand],
                            )
                            # Blend rerank score with small entity alignment tie-breaker
                            scored = sorted(
                                [
                                    (rs + 0.15 * entity_alignment_bonus(q_ent, extract_financial_entities(c['retrieval_text'])), c)
                                    for rs, (_, c) in zip(r_scores, top_cand)
                                ],
                                key=lambda x: x[0], reverse=True,
                            )
                        except Exception as e:
                            print(f'  [rerank skipped due to error: {e}]', flush=True)
                            rerank_client = None
            else:
                raise ValueError(method)

            ranked = collapse_to_parent_blocks(scored, top_k=10)
            latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
            ev = evaluate_ranked(ranked, q['targets'])
            metrics_by_group['all'].append(ev)
            metrics_by_group[q['group']].append(ev)
            per_query.append({'id': q['id'], 'group': q['group'], **ev, 'top3': [(d, s, e) for d, s, e, _ in ranked[:3]]})

        def avg(rows: list[dict]) -> dict:
            if not rows:
                return {}
            return {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in rows[0]}

        row = {
            'scale': name,
            'strategy': strategy,
            'method': method,
            'chunks': len(chunks),
            'avg_latency_ms': round(sum(latencies_ms) / max(1, len(latencies_ms)), 1),
            'all': avg(metrics_by_group['all']),
            'core': avg(metrics_by_group['core']),
            'ext': avg(metrics_by_group['ext']),
            'per_query': per_query,
        }
        results_rows.append(row)
        m = row['all']
        print(
            f"  {method:28s} | Hit@5={m['hit5']:.3f} | R@3={m['r3']:.3f} | R@5={m['r5']:.3f} | "
            f"R@10={m['r10']:.3f} | MRR@10={m['mrr10']:.3f} | NDCG@5={m['ndcg5']:.3f} | {row['avg_latency_ms']:5.1f}ms",
            flush=True,
        )
    return results_rows


def parse_args(settings, argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--lexical-only', action='store_true')
    parser.add_argument('--with-rerank', action='store_true')
    parser.add_argument('--rerank-model', default=settings.rerank_model,
                        help='Override PKMIA_RERANK_MODEL; requires --with-rerank to enable requests')
    args = parser.parse_args(argv)
    args.rerank_model = args.rerank_model.strip()
    if args.with_rerank and not args.lexical_only and not args.rerank_model:
        parser.error('Set PKMIA_RERANK_MODEL or pass --rerank-model before enabling reranking')
    return args


async def main():
    settings = Settings.load()
    args = parse_args(settings)
    core_docs = load_core_docs(settings)
    ext_docs = load_ext_docs(EXT_DIR)
    all_docs = core_docs + ext_docs
    core_queries = load_core_queries()
    ext_queries = load_ext_queries()
    all_queries = core_queries + ext_queries

    print(
        f'Loaded Core={len(core_docs)} docs ({sum(len(d["blocks"]) for d in core_docs)} blocks), '
        f'Ext={len(ext_docs)} docs ({sum(len(d["blocks"]) for d in ext_docs)} blocks), '
        f'Queries={len(core_queries)} core + {len(ext_queries)} ext = {len(all_queries)} total',
        flush=True,
    )

    model = None if args.lexical_only else Model(settings)
    cache = None if args.lexical_only else EmbedCache(CACHE_DB, settings.embedding_model, settings.dimensions)
    rerank_client = None
    if args.with_rerank and not args.lexical_only:
        rerank_client = httpx.AsyncClient(
            timeout=30,
            headers={**settings.headers, 'Authorization': f'Bearer {settings.api_key}'},
        )

    all_rows = []
    try:
        if args.lexical_only:
            for strat in ('baseline_1to1', 'fixed_window_600', 'structure_parent_child'):
                all_rows.extend(await run_experiment('Expanded-32', all_docs, all_queries, strat, ['bm25_cjk_only'], None, None))
        else:
            # 1. Core-16 on Core-74 (Baseline vs Best)
            all_rows.extend(await run_experiment(
                'Core-74 (16Q)', core_docs, core_queries, 'baseline_1to1',
                ['dense_only', 'pg_rrf_baseline', 'bm25_cjk_only', 'cjk_bm25_entity_rrf'],
                model, cache,
            ))
            all_rows.extend(await run_experiment(
                'Core-74 (16Q)', core_docs, core_queries, 'structure_parent_child',
                ['dense_only', 'cjk_bm25_entity_rrf'],
                model, cache,
            ))

            # 2. Expanded-1256 (All 32Q = 16 Core + 16 Ext Hard Negatives)
            # Chunking + Retrieval matrix
            all_rows.extend(await run_experiment(
                'Expanded-1256 (32Q)', all_docs, all_queries, 'baseline_1to1',
                ['dense_only', 'pg_rrf_baseline', 'bm25_cjk_only', 'cjk_bm25_entity_rrf'],
                model, cache,
            ))
            all_rows.extend(await run_experiment(
                'Expanded-1256 (32Q)', all_docs, all_queries, 'fixed_window_600',
                ['dense_only', 'pg_rrf_baseline', 'cjk_bm25_entity_rrf'],
                model, cache,
            ))
            spc_methods = ['dense_only', 'pg_rrf_baseline', 'bm25_cjk_only', 'cjk_bm25_entity_rrf']
            if args.with_rerank:
                spc_methods.append('cjk_bm25_entity_rrf+rerank')
            all_rows.extend(await run_experiment(
                'Expanded-1256 (32Q)', all_docs, all_queries, 'structure_parent_child',
                spc_methods, model, cache, rerank_client, args.rerank_model,
            ))
    finally:
        if rerank_client is not None:
            await rerank_client.aclose()
        if model is not None:
            await model.close()
        if cache is not None:
            print(f'\nEmbedCache stats: hits={cache.hits}, misses={cache.misses}, api_batches={cache.batches}', flush=True)
            cache.close()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / 'ablation_report.json'
    out_path.write_text(json.dumps(all_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Saved report to {out_path}', flush=True)


if __name__ == '__main__':
    asyncio.run(main())
