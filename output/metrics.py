"""Enrich US securities by listing venue and symbol."""
import json
import re
import urllib.request
from urllib.error import HTTPError
from datetime import datetime, timezone

FIELDS = [
    'type', 'subtype', 'sector', 'industry', 'currency', 'Value.Traded',
    'Value.Traded[1]', 'Value.Traded[2]', 'total_cash_dividends_paid_ttm',
    'free_cash_flow_ttm', 'cash_f_operating_activities_ttm', 'dividend_payout_ratio_ttm',
    'total_debt_to_ebitda_fq', 'earnings_per_share_diluted_ttm', 'dividends_yield', 'Volatility.M',
]

def market_data():
    request = urllib.request.Request('https://scanner.tradingview.com/america/scan',
        data=json.dumps({'columns': FIELDS, 'range': [0, 60000]}).encode(),
        headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.load(response)
    if len(payload['data']) != payload['totalCount'] or payload['totalCount'] < 5000:
        raise ValueError('Incomplete TradingView snapshot')
    return {item['s']: dict(zip(FIELDS, item['d'])) for item in payload['data']}

def annual_coverage(get):
    sec = json.loads(get('https://www.sec.gov/files/company_tickers_exchange.json'))
    tickers = {symbol: cik for cik, _, symbol, _ in sec['data']}
    coverage = {}
    year = datetime.now(timezone.utc).year
    for period in range(year, year-3, -1):
        def frame(tag):
            url = f'https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/CY{period}.json'
            try:
                return json.loads(get(url))['data']
            except HTTPError as error:
                if error.code in (403,404):
                    return []
                raise
        income = {(r['cik'], r['start'], r['end']): r['val'] for r in frame('OperatingIncomeLoss')}
        for r in frame('InterestExpense') + frame('InterestExpenseNonoperating'):
            key = (r['cik'], r['start'], r['end'])
            if r['cik'] not in coverage and key in income and r['val'] > 0:
                coverage[r['cik']] = (income[key] / r['val'], r['end'])
    if not coverage:
        raise ValueError('No SEC annual interest coverage data available')
    return {ticker: coverage[cik] for ticker, cik in tickers.items() if cik in coverage}

def security_type(row, name, quote, otc_type):
    if row[12]:
        return 'ETF'
    types = {'Foreign Ordinary Shares':'Common stock', 'Common Stock':'Common stock',
             'ADRs':'ADR', 'Warrants':'Warrant', 'Units':'Unit', 'Rights':'Right',
             'Preferred Stock':'Preferred stock', 'Fund':'Fund'}
    if otc_type:
        return types.get(otc_type, otc_type)
    for pattern, label in [(r'\bwarrants?\b','Warrant'),(r'\brights? to|subscription rights','Right'),
            (r'preferred|preference','Preferred stock'), (r'american depositary|american depository','ADR'),
            (r'\bunits?\b','Unit'), (r'\bnotes? due|debenture','Debt security')]:
        if re.search(pattern,name,re.I):
            return label
    if quote.get('type')=='dr': return 'ADR'
    if quote.get('type')=='fund': return 'Fund'
    if quote.get('subtype')=='preferred': return 'Preferred stock'
    if quote.get('subtype')=='common' or re.search('ordinary shares|common stock|common shares',name,re.I):
        return 'Common stock'
    return 'Unclassified'

def enrich(rows, names, otc_types, get):
    quotes = market_data()
    annual = annual_coverage(get)
    for row in rows:
        ticker, venue = row[0], row[10]
        symbol = ticker.replace('-', '.')
        venue_key = 'CBOE' if venue=='BATS' else venue
        q = quotes.get(f'{venue_key}:{ticker}', quotes.get(f'{venue_key}:{symbol.replace("$","/P")}', {}))
        kind = security_type(row, names.get(symbol,row[1]), q, otc_types.get(ticker))
        sector, industry = q.get('sector'), q.get('industry')
        sessions = [q.get(key) for key in FIELDS[5:8]]
        liquidity = sum(sessions)/3e6 if q.get('currency')=='USD' and all(v is not None and v>=0 for v in sessions) else None
        leverage = interest = period = payout = basis = None
        known_fail = []
        if kind in ('ADR','Common stock'):
            bank = 'bank' in (industry or '').lower()
            reit = 'real estate investment trust' in (industry or '').lower()
            if industry and not bank:
                leverage = q.get('total_debt_to_ebitda_fq')
                if leverage is not None and leverage < 0:
                    known_fail.append(17)
                    leverage = None
                interest, period = annual.get(ticker, annual.get(symbol,(None,None)))
            if bank:
                basis = 'Earnings'
                payout = q.get('dividend_payout_ratio_ttm')
                if payout is not None and payout < 0:
                    known_fail.append(19)
                    payout = None
            elif industry:
                basis = 'Operating cash flow' if reit else 'Free cash flow'
                flow = q.get('cash_f_operating_activities_ttm' if reit else 'free_cash_flow_ttm')
                dividends = q.get('total_cash_dividends_paid_ttm')
                if flow is not None and dividends is not None and dividends <= 0:
                    if flow > 0: payout = -100*dividends/flow
                    elif dividends < 0: known_fail.append(19)
            if row[6] is None and q.get('earnings_per_share_diluted_ttm') is not None and q['earnings_per_share_diluted_ttm']<=0:
                known_fail.append(6)
            if row[4] is None and q.get('dividends_yield')==0: row[4]=0
        row.extend([kind,sector,industry,liquidity,leverage,interest,payout,basis,period,known_fail,q.get('Volatility.M')])
