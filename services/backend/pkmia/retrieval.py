"""Financial-document chunking, text normalization, CJK lexical tokenization, and entity-aware hybrid retrieval."""
import math
import re
from collections import Counter

CJK_RE = re.compile(r'[\u4e00-\u9fff]')
CJK_RUN_RE = re.compile(r'[\u4e00-\u9fff]+')
ALNUM_RE = re.compile(r'[a-z0-9]+(?:[.\-][a-z0-9]+)*')
FUND_CODE_RE = re.compile(r'(?<!\d)(\d{6})(?!\d)')
YEAR_RE = re.compile(r'(?<!\d)(20[12]\d)(?:年|Q[1-4]|q[1-4]|年度)?')
PERIOD_RE = re.compile(r'(20[12]\d\s*[Qq][1-4]|20[12]\d年(?:第[一二三四]季度|年度报告|年报|中期报告))')
ARTICLE_RE = re.compile(r'第[一二三四五六七八九十百零\d]+条')
HEADING_RE = re.compile(
    r'^(?:第[一二三四五六七八九十百零\d]+[部分章节]|[一二三四五六七八九十]+[、.．]|§\s*\d+(?:\.\d+)*|\d+\.\d+\s+\S)'
)

DOMAIN_TAGS = (
    'etf', 'lof', 'fof', 'qdii', '联接', '货币', '主动偏股', '混合型', '指数型', '债券型',
    'a类', 'c类', '私募', '公募', '发起式', '年报', '年度报告', '季度报告', '招募说明书', '资料概要',
    '管理费', '托管费', '销售服务费', '申购费', '赎回费', '客户维护费', '巨额赎回', '本期利润',
    '资产净值', '标的指数', '最小申购', '审计', '溢价', '清盘', '流动性服务商',
)

STOP_CHARS = set('的了是在和与及或为对以中上下来到这那有不人也都而就但并其该本等之')


def normalize_retrieval_text(text: str) -> str:
    """Collapse spurious intra-CJK spaces introduced by PDF layout extraction while preserving lines."""
    if not text:
        return ''
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        # Collapse spaces between CJK chars, or between digits and CJK chars
        line = re.sub(r'(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])', '', line)
        line = re.sub(r'(?<=\d)[ \t]+(?=[\u4e00-\u9fff])', '', line)
        line = re.sub(r'(?<=[\u4e00-\u9fff])[ \t]+(?=\d)', '', line)
        line = re.sub(r'(?<=[\u4e00-\u9fff])[ \t]+(?=[（(）)《》：:，,。；;、%])', '', line)
        line = re.sub(r'(?<=[（(）)《》：:，,。；;、%])[ \t]+(?=[\u4e00-\u9fff])', '', line)
        line = re.sub(r'[ \t]{2,}', ' ', line)
        lines.append(line)
    return '\n'.join(lines)


def extract_financial_entities(text: str) -> set[str]:
    """Extract high-precision financial identifiers for exact-match boosting."""
    norm = normalize_retrieval_text(text)
    lower = norm.lower()
    entities: set[str] = set()
    for code in FUND_CODE_RE.findall(norm):
        entities.add(f'code:{code}')
    for yr in YEAR_RE.findall(norm):
        entities.add(f'year:{yr}')
    for per in PERIOD_RE.findall(norm):
        entities.add('period:' + re.sub(r'\s+', '', per.lower()))
    for art in ARTICLE_RE.findall(norm):
        entities.add(f'art:{art}')
    for tag in DOMAIN_TAGS:
        if tag in lower:
            entities.add(f'tag:{tag}')
    # Specific fund-type disambiguators
    if '上证50' in norm:
        entities.add('idx:上证50')
    if '中证500' in norm:
        entities.add('idx:中证500')
    if '沪深300' in norm:
        entities.add('idx:沪深300')
    if 'a500' in lower:
        entities.add('idx:a500')
    if '科创板' in norm or '科创' in norm:
        entities.add('idx:科创')
    if '卫星' in norm:
        entities.add('idx:卫星')
    if '证券公司' in norm or '券商' in norm:
        entities.add('idx:证券公司')
    if '化工' in norm:
        entities.add('idx:化工')
    if '家电' in norm:
        entities.add('idx:家电')
    if '芯片' in norm or '半导体' in norm:
        entities.add('idx:芯片')
    if '粮食' in norm:
        entities.add('idx:粮食')
    if '自由现金流' in norm:
        entities.add('idx:自由现金流')
    if '人工智能' in norm:
        entities.add('idx:人工智能')
    if '如意招享' in norm:
        entities.add('idx:如意招享')
    if '优势增长' in norm:
        entities.add('idx:优势增长')
    if '平稳增长' in norm:
        entities.add('idx:平稳增长')
    if '新视野' in norm:
        entities.add('idx:新视野')
    if '华泰柏瑞' in norm:
        entities.add('mgr:华泰柏瑞')
    if '易方达' in norm:
        entities.add('mgr:易方达')
    if '华夏' in norm:
        entities.add('mgr:华夏')
    if '南方' in norm:
        entities.add('mgr:南方')
    if '兴业' in norm:
        entities.add('mgr:兴业')
    if '景顺长城' in norm or '景顺' in norm:
        entities.add('mgr:景顺长城')
    if '鹏华' in norm:
        entities.add('mgr:鹏华')
    if '贝莱德' in norm:
        entities.add('mgr:贝莱德')
    return entities


def tokenize_terms(text: str) -> list[str]:
    """Zero-dependency Chinese-aware tokenizer: alphanumeric tokens + CJK bigrams + entity tags."""
    norm = normalize_retrieval_text(text)
    lower = norm.lower()
    tokens: list[str] = []
    # 1. Alphanumeric tokens (codes, years, percentages, acronyms)
    for tok in ALNUM_RE.findall(lower):
        if len(tok) >= 2 or tok in ('a', 'c'):
            tokens.append(tok)
    # 2. CJK bigrams (plus unigrams for 1-char runs)
    for run in CJK_RUN_RE.findall(norm):
        if len(run) == 1:
            if run not in STOP_CHARS:
                tokens.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i:i + 2]
                if not (bg[0] in STOP_CHARS and bg[1] in STOP_CHARS):
                    tokens.append(bg)
            # Also add 3-grams for high-specificity financial phrases
            for i in range(len(run) - 2):
                tg = run[i:i + 3]
                if tg[0] not in STOP_CHARS and tg[-1] not in STOP_CHARS:
                    tokens.append(tg)
    # 3. High-precision entity tokens (added once per entity for lexical anchoring)
    for ent in sorted(extract_financial_entities(norm)):
        tokens.append(ent.replace(':', '_'))
    return tokens


def build_search_lexemes(text: str) -> str:
    """Space-separated token string compatible with PostgreSQL to_tsvector('simple', ...)."""
    return ' '.join(tokenize_terms(text))


def _meta_prefix(name: str, metadata: dict) -> str:
    parts = [f'文档：{normalize_retrieval_text(name)}']
    for k in ('fund_code', 'share_class', 'report_period'):
        if metadata.get(k):
            parts.append(f'{k}：{metadata[k]}')
    return '\n'.join(parts)


def chunk_baseline(blocks: list[dict], name: str, metadata: dict) -> list[dict]:
    """Existing 1:1 block-to-chunk mapping."""
    prefix = '\n'.join([f'文档：{name}'] + [f'{k}：{metadata[k]}' for k in
                       ('fund_code', 'share_class', 'report_period') if metadata.get(k)])
    return [
        {
            'ordinal': i,
            'start_block': i,
            'end_block': i,
            'text': b['text'],
            'retrieval_text': prefix + '\n位置：' + str(b['locator']) + '\n' + b['text'],
        }
        for i, b in enumerate(blocks)
    ]


def chunk_fixed_window(
    blocks: list[dict], name: str, metadata: dict, window: int = 600, overlap: int = 100
) -> list[dict]:
    """Fixed-size sliding window per block (no short-block merging, no layout normalization)."""
    prefix = '\n'.join([f'文档：{name}'] + [f'{k}：{metadata[k]}' for k in
                       ('fund_code', 'share_class', 'report_period') if metadata.get(k)])
    out: list[dict] = []
    step = max(1, window - overlap)
    for i, b in enumerate(blocks):
        text = b['text']
        if len(text) <= window:
            out.append({
                'ordinal': len(out),
                'start_block': i,
                'end_block': i,
                'text': text,
                'retrieval_text': prefix + '\n位置：' + str(b['locator']) + '\n' + text,
            })
        else:
            for start in range(0, len(text), step):
                seg = text[start:start + window]
                if not seg.strip():
                    continue
                out.append({
                    'ordinal': len(out),
                    'start_block': i,
                    'end_block': i,
                    'text': seg,
                    'retrieval_text': prefix + '\n位置：' + str(b['locator']) + '\n' + seg,
                })
                if start + window >= len(text):
                    break
    return out


def _detect_heading(norm_text: str) -> str:
    for line in norm_text.splitlines()[:4]:
        line = line.strip()
        if 3 <= len(line) <= 60 and HEADING_RE.match(line):
            return line
    return ''


def _split_lines_with_overlap(norm_text: str, target: int = 650, overlap: int = 120) -> list[str]:
    lines = [ln for ln in norm_text.splitlines() if ln.strip()]
    if not lines:
        return []
    segments: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for ln in lines:
        # If a single line is very long, split on sentence punctuation
        pieces = [ln] if len(ln) <= target else re.split(r'(?<=[。；;！!？?])', ln)
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            if buf_len + len(piece) + 1 > target and buf:
                segments.append('\n'.join(buf))
                # Carry trailing lines up to overlap chars
                tail: list[str] = []
                tlen = 0
                for prev in reversed(buf):
                    if tlen + len(prev) > overlap and tail:
                        break
                    tail.insert(0, prev)
                    tlen += len(prev) + 1
                buf = tail
                buf_len = sum(len(x) + 1 for x in buf)
            buf.append(piece)
            buf_len += len(piece) + 1
    if buf:
        segments.append('\n'.join(buf))
    return segments


def chunk_structure_parent_child(
    blocks: list[dict],
    name: str,
    metadata: dict,
    target_chars: int = 650,
    overlap_chars: int = 120,
    merge_threshold: int = 480,
) -> list[dict]:
    """Financial structure-aware parent-child chunking:
    1. Merges consecutive fragmented short blocks (DOCX paragraphs / TXT lines) into coherent chunks
       recording exact start_block..end_block provenance.
    2. Splits long PDF pages along line/sentence boundaries with overlap and propagated section headings,
       while mapping back to the exact parent source_block.
    3. Normalizes layout whitespace in retrieval_text while keeping original text intact.
    """
    prefix = _meta_prefix(name, metadata)
    out: list[dict] = []
    current_heading = ''

    i = 0
    n = len(blocks)
    while i < n:
        b = blocks[i]
        norm = normalize_retrieval_text(b['text'])
        h = _detect_heading(norm)
        if h:
            current_heading = h

        # Case A: Short/fragmented non-page block (e.g., DOCX paragraph or TXT line) -> merge neighbors
        if b.get('block_type') in ('paragraph', 'line', 'table') and len(norm) < merge_threshold:
            start_idx = i
            end_idx = i
            merged_raw = [b['text']]
            merged_norm = [norm]
            cur_len = len(norm)
            j = i + 1
            while j < n:
                nb = blocks[j]
                if nb.get('block_type') not in ('paragraph', 'line', 'table'):
                    break
                nnorm = normalize_retrieval_text(nb['text'])
                # Stop merging before a new major chapter/section heading if we already have enough text
                if cur_len >= 180 and re.match(r'^第[一二三四五六七八九十百零\d]+[部分章]', nnorm):
                    break
                if cur_len + len(nnorm) + 1 > target_chars:
                    break
                merged_raw.append(nb['text'])
                merged_norm.append(nnorm)
                cur_len += len(nnorm) + 1
                end_idx = j
                nh = _detect_heading(nnorm)
                if nh and not h:
                    current_heading = nh
                j += 1
            head_line = f'\n章节：{current_heading}' if current_heading else ''
            joined_norm = '\n'.join(merged_norm)
            out.append({
                'ordinal': len(out),
                'start_block': start_idx,
                'end_block': end_idx,
                'text': '\n'.join(merged_raw),
                'retrieval_text': f'{prefix}{head_line}\n{joined_norm}',
            })
            i = end_idx + 1
            continue

        # Case B: Medium block -> single normalized chunk
        if len(norm) <= target_chars + 150:
            head_line = f'\n章节：{current_heading}' if current_heading else ''
            out.append({
                'ordinal': len(out),
                'start_block': i,
                'end_block': i,
                'text': b['text'],
                'retrieval_text': f'{prefix}{head_line}\n{norm}',
            })
            i += 1
            continue

        # Case C: Long block (typically PDF page) -> semantic line/sentence split with overlap
        segs = _split_lines_with_overlap(norm, target=target_chars, overlap=overlap_chars)
        for seg in segs:
            sh = _detect_heading(seg)
            if sh:
                current_heading = sh
            head_line = f'\n章节：{current_heading}' if current_heading else ''
            out.append({
                'ordinal': len(out),
                'start_block': i,
                'end_block': i,
                'text': b['text'],  # Parent block preserved for exact provenance
                'retrieval_text': f'{prefix}{head_line}\n{seg}',
            })
        i += 1
    return out


class BM25Index:
    """Fast zero-dependency BM25 index over CJK-aware tokenized chunks."""

    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.n = len(texts)
        self.doc_freqs: list[Counter] = []
        self.doc_lens: list[int] = []
        df: Counter = Counter()
        for t in texts:
            toks = tokenize_terms(t)
            c = Counter(toks)
            self.doc_freqs.append(c)
            self.doc_lens.append(len(toks))
            for term in c:
                df[term] += 1
        self.avgdl = (sum(self.doc_lens) / self.n) if self.n else 1.0
        self.idf = {
            term: math.log(1.0 + (self.n - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def score_all(self, query: str) -> list[float]:
        q_terms = tokenize_terms(query)
        if not q_terms or not self.n:
            return [0.0] * self.n
        scores = [0.0] * self.n
        for term in set(q_terms):
            idf = self.idf.get(term)
            if not idf:
                continue
            for idx, tf_map in enumerate(self.doc_freqs):
                tf = tf_map.get(term, 0)
                if not tf:
                    continue
                dl = self.doc_lens[idx]
                denom = tf + self.k1 * (1.0 - self.b + self.b * dl / self.avgdl)
                scores[idx] += idf * (tf * (self.k1 + 1.0)) / denom
        return scores


def entity_alignment_bonus(query_entities: set[str], doc_entities: set[str]) -> float:
    """Compute bounded financial-entity alignment bonus (and mild mismatch penalty for years/codes)."""
    if not query_entities:
        return 0.0
    bonus = 0.0
    q_codes = {e for e in query_entities if e.startswith('code:')}
    d_codes = {e for e in doc_entities if e.startswith('code:')}
    if q_codes:
        if q_codes & d_codes:
            bonus += 0.012
        elif d_codes:
            bonus -= 0.004

    q_years = {e for e in query_entities if e.startswith('year:')}
    d_years = {e for e in doc_entities if e.startswith('year:')}
    if q_years:
        if q_years & d_years:
            bonus += 0.006
        elif d_years:
            bonus -= 0.003

    q_idx = {e for e in query_entities if e.startswith(('idx:', 'mgr:', 'art:'))}
    d_idx = {e for e in doc_entities if e.startswith(('idx:', 'mgr:', 'art:'))}
    if q_idx:
        overlap = len(q_idx & d_idx)
        bonus += 0.005 * (overlap / len(q_idx))

    # Disambiguate ETF vs LOF and 公募 vs 私募 when explicitly queried
    for pair in (('tag:etf', 'tag:lof'), ('tag:公募', 'tag:私募')):
        for a, b in (pair, (pair[1], pair[0])):
            if a in query_entities and b not in query_entities:
                if a in doc_entities and b not in doc_entities:
                    bonus += 0.004
                elif b in doc_entities and a not in doc_entities:
                    bonus -= 0.004
    return bonus
