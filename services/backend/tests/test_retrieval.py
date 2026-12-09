import json
from types import SimpleNamespace
from pkmia.agent_plan import route_query
from pkmia.retrieval import (
    BM25Index,
    build_search_lexemes,
    chunk_structure_parent_child,
    entity_alignment_bonus,
    extract_financial_entities,
    normalize_retrieval_text,
)


def test_normalize_collapses_pdf_layout_spaces():
    raw = '华泰柏瑞交易货币     2025   年年度报告\n第 十二 条  收取不 高于 0.8% 的费用'
    norm = normalize_retrieval_text(raw)
    assert '2025年年度报告' in norm
    assert '第十二条' in norm
    assert '不高于0.8%的费用' in norm


def test_extract_entities_and_alignment_bonus():
    q_etf = extract_financial_entities('易方达上证50ETF（510100）2025年年度报告本期利润')
    d_etf = extract_financial_entities('易方达上证50交易型开放式指数证券投资基金（ETF）510100 2025年年度报告')
    d_lof = extract_financial_entities('易方达上证50指数证券投资基金（LOF）502048 2025年年度报告')
    d_2023 = extract_financial_entities('易方达上证50ETF 510100 2023年年度报告')

    assert 'code:510100' in q_etf
    assert 'year:2025' in q_etf
    assert entity_alignment_bonus(q_etf, d_etf) > entity_alignment_bonus(q_etf, d_lof)
    assert entity_alignment_bonus(q_etf, d_etf) > entity_alignment_bonus(q_etf, d_2023)


def test_structure_parent_child_merges_short_docx_and_splits_long_pdf():
    docx_blocks = [
        {'block_type': 'paragraph', 'text': '第三十二条  基金管理人运用基金财产进行证券投资，不得有下列情形：', 'locator': {'element': 73}},
        {'block_type': 'paragraph', 'text': '（一）一只基金持有一家公司发行的证券，其市值超过基金资产净值的百分之十；', 'locator': {'element': 74}},
        {'block_type': 'paragraph', 'text': '（二）同一基金管理人管理的全部基金持有一家公司发行的证券，超过该证券的百分之十；', 'locator': {'element': 75}},
    ]
    merged = chunk_structure_parent_child(docx_blocks, '104号运作管理办法.docx', {})
    assert len(merged) == 1
    assert merged[0]['start_block'] == 0
    assert merged[0]['end_block'] == 2
    assert '第三十二条' in merged[0]['retrieval_text']
    assert '百分之十' in merged[0]['retrieval_text']

    long_pdf = [
        {
            'block_type': 'page',
            'text': '第十六部分 基金的费用与税收\n' + '\n'.join(f'第{i}条 费用明细与托管费计提说明内容。' for i in range(1, 70)),
            'locator': {'page': 76},
        }
    ]
    split = chunk_structure_parent_child(long_pdf, '卫星产业ETF招募说明书.pdf', {})
    assert len(split) >= 2
    assert all(c['start_block'] == 0 and c['end_block'] == 0 for c in split)
    assert all('第十六部分' in c['retrieval_text'] for c in split)


def test_cjk_bm25_and_lexemes():
    docs = [
        '易方达中证500ETF 2023年年度报告 本期利润 -119,287,022.52',
        '易方达中证500ETF 2025年年度报告 本期利润 854,319,342.56',
        '公开募集证券投资基金销售费用管理规定 主动偏股型基金认申购费不高于0.8%',
    ]
    idx = BM25Index(docs)
    scores = idx.score_all('主动偏股型基金认申购费上限')
    assert scores[2] > scores[0] and scores[2] > scores[1]
    lex = build_search_lexemes('第 十二 条 主动偏股型 0.8%')
    assert '主动' in lex and '0.8' in lex


def test_adaptive_router_three_tiers():
    one_kb = SimpleNamespace(knowledge_bases=('kb1',))
    two_kb = SimpleNamespace(knowledge_bases=('kb1', 'kb2'))

    # Single-doc A/C table lookup & single-share lookup avoid multi-agent over-planning
    r_q07 = route_query('贝莱德费率一览中，中国新视野混合A/C各自代码、原申购费率和优惠申购费率是多少？', one_kb)
    r_q08 = route_query('仅核查易方达化工ETF联接C类：认购申购是否收费？', one_kb)
    assert r_q07.tier == 'fast'
    assert r_q08.tier == 'fast'

    # Multi-article regulation lookup uses lightweight single_plan (no subagent fan-out)
    r_reg = route_query('《公开募集证券投资基金销售费用管理规定》对主动偏股型基金认申购费上限及客户维护费返还有何规定？', one_kb)
    assert r_reg.tier == 'single_plan'

    # Cross-KB compliance & multi-fund comparisons keep full multi_agent
    r_cross = route_query('跨库合规核对：华夏优势增长2026Q1报告送出日期与新信息披露准则施行日期对比', two_kb)
    r_pair = route_query('对比华夏优势增长与华夏平稳增长2026Q1季报：本期利润与期末基金资产净值', one_kb)
    assert r_cross.tier == 'multi_agent'
    assert r_pair.tier == 'multi_agent'


def test_working_context_compaction_and_preference_extraction():
    from pkmia.memory import compact_working_context, extract_preference
    assert extract_preference('请记住以后都区分A/C份额与个人机构赎回档。') is not None
    assert extract_preference('华夏优势增长2026Q1本期利润是多少？') is None

    big_chunk = {'citationId': 'cid-1', 'name': '年报.pdf', 'locator': {'page': 9}, 'text': '甲' * 18000}
    ctx = [
        {'role': 'system', 'content': 'sys'},
        {'role': 'user', 'content': 'q'},
        {'role': 'tool', 'tool_call_id': '1', 'content': json.dumps({'chunks': [big_chunk]}, ensure_ascii=False)},
        {'role': 'tool', 'tool_call_id': '2', 'content': json.dumps({'chunks': [big_chunk]}, ensure_ascii=False)},
        {'role': 'tool', 'tool_call_id': '3', 'content': json.dumps({'chunks': [big_chunk]}, ensure_ascii=False)},
        {'role': 'tool', 'tool_call_id': '4', 'content': json.dumps({'chunks': [big_chunk]}, ensure_ascii=False)},
    ]
    assert compact_working_context(ctx, soft_limit=40000) is True
    assert 'cid-1' in ctx[2]['content']
    assert '已压缩' in ctx[2]['content']
    assert len(ctx[-1]['content']) > 15000  # latest tool result preserved
