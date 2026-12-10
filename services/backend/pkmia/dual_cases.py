"""Build and validate the frozen dual-source regression questions from local evidence."""
import copy
import json
import re
from .dual_dataset import OUT, CASE_DIR, BASES, PRIVATE
from .eval_runner import load_cases, normalize, save


def build():
    docs={d['name']:d for d in json.loads((OUT/'local-corpus.json').read_text())}
    ext=json.loads((CASE_DIR/'retrieval_ext_16.json').read_text())
    old=json.loads((CASE_DIR/'cases_fund_20.json').read_text())
    cases=copy.deepcopy(old)
    for case in cases:
        for turn in case['turns']:
            turn['kb_names']=[BASES.get(k,k) for k in turn['kb_names']]
    def name(e): return ext[e-1]['targets'][0]['document']
    def fact(label,pattern,doc,ordinal,quote):
        assert normalize(quote) in normalize(docs[doc]['blocks'][ordinal]['text']), (label,doc,ordinal)
        return dict(label=label,pattern=pattern,evidence=[dict(document=doc,ordinal=ordinal,quote=quote)])
    def numeric(label,value,doc,ordinal):
        pattern=re.escape(value).replace(',',',?')
        if pattern.startswith('\\-'): pattern='[-−－]'+pattern[2:]
        return fact(label,pattern,doc,ordinal,value)
    def add(e,question,facts,extra_docs=(),extra_kbs=()):
        sources=list(dict.fromkeys([v['document'] for f in facts for v in f['evidence']]+list(extra_docs)))
        kbs=list(dict.fromkeys([docs[n]['kb'] for n in sources]+list(extra_kbs)))
        cases.append(dict(id=f'Q{e+20:02}',category=ext[e-1]['category'],fixture='demo',turns=[dict(
            question=question+' 请逐项引用原文；财务金额保留人民币元，区分产品、份额及报告期。',
            kb_names=kbs,expected_facts=facts,source_docs=sources)]))
    vals=[('-119,287,022.52','2,325,104,992.62'),('285,922,853.34','3,166,720,688.55'),('854,319,342.56','2,909,016,393.71')]
    for e,(profit,nav) in enumerate(vals,1):
        facts=[numeric(f'{2022+e}利润',profit,name(e),9),numeric(f'{2022+e}期末净资产',nav,name(e),9)]
        q=ext[e-1]['question']
        if e==3:
            q+=' 同时对比2023、2024年度的这两项指标，分别引用三年的年度报告；不能将期间利润当期末资产。'
            for j in (1,2):
                facts.extend([numeric(f'{2022+j}利润',vals[j-1][0],name(j),9),numeric(f'{2022+j}期末净资产',vals[j-1][1],name(j),9)])
        add(e,q,facts)
    lof=name(5)
    add(4,'对比易方达上证50ETF（510100）与上证50指数LOF（主代码502048）的2025年年度报告：列出ETF本期利润及期末基金资产净值，并分别列出LOF A/C本期利润，不混淆两种产品。',[
        numeric('ETF利润','749,726,811.27',name(4),9),numeric('ETF期末净资产','4,760,081,434.53',name(4),9),
        numeric('LOF主代码','502048',lof,7),numeric('LOF_A利润','35,649,895.78',lof,41),numeric('LOF_C利润','5,868,482.96',lof,41)])
    add(5,'易方达上证50指数LOF的2025年年报中，主代码、A/C交易代码、基金托管人及A/C本期利润分别是什么？',[
        numeric('主代码','502048',lof,7),numeric('C代码','012875',lof,7),fact('托管人','交通银行',lof,7,'交通银行股份有限公司'),
        numeric('A利润','35,649,895.78',lof,41),numeric('C利润','5,868,482.96',lof,41)])
    d=name(6)
    fee_items=['基金管理人的管理费','基金托管人的托管费','信息披露费用','会计师费','基金份额持有人大会费用','交易费用','银行汇划费用','证券账户开户费用','基金上市初费','收益分配中发生的费用','可以在基金财产中列支的其他费用']
    excluded=[('履约过失','未履行或未完全履行义务'),('无关事项','与基金运作无关'),('生效前','生效前'),('指数许可费','标的指数许可使用费'),('其他禁止项目','不得列入基金费用')]
    add(6,ext[5]['question'],[fact('费用'+str(i),re.escape(t),d,76,t) for i,t in enumerate(fee_items)]+
        [fact(label,re.escape(t),d,77,t) for label,t in excluded])
    add(7,ext[6]['question'],[
        fact('标的指数','中证卫星产业指数',d,1,'中证卫星产业指数'),
        fact('现金差额净值基数','最小申购[、，,]?赎回单位.*资产净值',d,9,'最小申购、赎回单位的资产净值'),
        fact('T日市值及现金替代','收盘价.*组合证券市值.*现金替代',d,9,'组合证券市值和现金替代之差')])
    d=name(8)
    add(8,ext[7]['question'],[fact('指数','中证全指证券公司指数',d,2,'中证全指证券公司指数'),
        fact('最小数量','最低数量',d,8,'最低数量'),fact('整数倍','整数倍',d,8,'整数倍')])
    add(9,ext[8]['question'],[
        fact('费用类别','管理费.*托管费',d,75,'基金托管人的托管费'),
        fact('划付期限','一个月内|1个月内',d,76,'一个月内由基金托管人从基金财产中划付'),
        fact('余额不足垫付','基金管理人.*(?:5|五)个工作日',d,76,'由基金管理人于基金合同生效之日起一个月后的5个工作日内进行垫付'),
        fact('托管人不垫付','(?:不承担|无).*垫付',d,76,'基金托管人不承担垫付开户费用义务')])
    d=name(10)
    add(10,ext[9]['question'],[fact('摊余成本','摊余成本',d,9,'货币市场基金采用摊余成本法核算'),
        fact('实现收益等于利润','(?:相等|一致|等于)',d,9,'本期已实现收益和本期利润的金额相等'),
        numeric('管理人报酬','28,195,206.42',d,32)])
    d=name(11)
    add(11,ext[10]['question'],[numeric('主代码','501222',d,7),numeric('C代码','020346',d,7),
        fact('托管人','招商银行',d,7,'招商银行股份有限公司'),numeric('管理人报酬','200,511.37',d,27),numeric('托管费','266,961.89',d,27)])
    d=name(12); link=next(n for n in docs if '联接发起式A）' in n); linkc=link.replace('A）','C）')
    add(12,'核查易方达沪深300自由现金流ETF（562170）的管理费、托管费和审计费用年金额及其预估属性；与化工ETF联接A/C管理费、托管费及C销售服务费对比，不能把审计年金额当费率。',[
        numeric('现金流管理费','0.15%',d,1),numeric('现金流托管费','0.05%',d,1),numeric('审计金额','45,400.00',d,2),
        fact('预估属性','预估|预计',d,2,'年费用金额为预估值'),numeric('化工A管理费','0.15%',link,2),numeric('化工A托管费','0.05%',link,2),
        numeric('化工C销售服务费','0.20%',linkc,2)])
    d=name(13); a500=next(n for n in docs if 'A500成长' in n)
    add(13,'对比兴业科创板人工智能ETF与易方达A500成长ETF的基金代码、管理费和托管费，并核对兴业产品的托管人。',[
        numeric('兴业代码','589450',d,0),fact('兴业托管人','中国农业银行',d,0,'中国农业银行股份有限公司'),
        numeric('兴业管理费','0.50%',d,2),numeric('兴业托管费','0.10%',d,2),numeric('A500代码','563420',a500,0),
        numeric('A500管理费','0.50%',a500,2),numeric('A500托管费','0.10%',a500,2)])
    d=name(14)
    add(14,ext[13]['question'],[
        fact('单基金比例','(?:净资产|资产净值).*?(?:10%|百分之十)',d,74,'其市值超过基金资产净值的百分之十'),
        fact('同管理人比例','同一基金管理人.*(?:10%|百分之十)',d,75,'同一基金管理人管理的全部基金'),
        fact('巨额赎回阈值','(?:净赎回|净赎).*超过.*(?:总份额|基金份额).*?(?:10%|百分之十)',d,55,'净赎回申请超过基金总份额的百分之十'),
        fact('特殊基金除外','特殊.*除外|另有规定',d,55,'中国证监会规定的特殊基金品种除外')])
    d=name(15)
    add(15,'《公开募集证券投资基金销售费用管理规定》中，主动偏股型认申购费上限、满七日少于三十日赎回费标准及例外、客户维护费计提比例上限是什么？并列施行日期与存量产品调整期限，不能直接据此判定所有旧产品当日违规。',[
        fact('申购上限','(?:不高于|上限|≤).*0\\.8%',d,2,'0.8%'),fact('赎回下限','(?:不低于|至少|≥).*1%',d,3,'不低于赎回金额1%'),
        fact('个人指数例外','个人.*(?:指数|债券)',d,3,'个人投资者持续持有期限满七日的指数型基金'),
        fact('ETF等例外','ETF|交易型开放式',d,3,'交易型开放式基金'),numeric('个人维护费上限','50%',d,4),
        numeric('非个人股混维护上限','30%',d,4),numeric('非个人其他维护上限','15%',d,4),
        fact('生效日期','2026年1月1日|2026-01-01',d,9,'2026年1月1日起施行'),fact('调整期','12个月|十二个月',d,9,'12个月内予以调整')])
    d=name(16); pub=next(n for n in docs if n=='公开募集证券投资基金信息披露内容与格式准则.pdf')
    add(16,'比较库内私募披露办法与公募定期报告准则：私募第十八条封闭式证券基金净值披露频率、第二十一条年度审计的五类情形分别是什么？两份规范各自适用主体和施行日期是什么，能否将私募条款直接用于公募？',[
        fact('封闭式频率','(?:每季度|每季|季度).*?(?:一次|1次)|(?:一次|1次).*?(?:每季度|每季|季度)',d,5,'至少每季度向投资者披露一次基金净值信息'),
        fact('受限资产审计','流动性受限资产',d,7,'主要投向流动性受限资产的'),fact('衍生资产审计','衍生品资产',d,7,'主要投向衍生品资产的'),
        fact('境外审计例外','境外.*(?:标准化资产|除外)',d,7,'直接投资于境外标准化资产的除外'),
        fact('其他管理人私募审计','其他私募基金管理人',d,7,'其他私募基金管理人管理的私募基金'),fact('证监会其他情形','其他情形',d,7,'中国证监会规定的其他情形'),
        fact('私募生效','2026年9月1日|2026-09-01',d,15,'2026年9月1日起施行'),
        fact('公募生效','2026年5月1日|2026-05-01',pub,9,'2026年5月1日起施行'),fact('公募主体','公开募集|公募',pub,0,'公开募集'),
        fact('不能直接套用','不能|不应|不可|不得',d,0,'私募基金信息')],extra_kbs=[PRIVATE,BASES['监管准则与合规依据']])
    # Static validation is a gate, never model-based grading.
    assert len(cases)==36 and sum(len(c['turns']) for c in cases)==40
    for case in cases:
        if case['fixture']=='isolated': continue
        for turn in case['turns']:
            for f in turn['expected_facts']:
                re.compile(f['pattern'])
                for e in f['evidence']:
                    if e.get('ordinal') is not None:
                        assert normalize(e['quote']) in normalize(docs[e['document']]['blocks'][e['ordinal']]['text']), (case['id'],f['label'])
    covered={e['document'] for c in cases for t in c['turns'] for f in t['expected_facts'] for e in f['evidence']}
    assert {d['name'] for d in docs.values() if not d['parse_error']}<=covered
    path=CASE_DIR/'cases_fund_union_36.json'; save(path,cases); load_cases(path)
    print('Validated 36 cases / 40 turns and evidence coverage of all 25 ready documents; no model calls')


if __name__=='__main__': build()
