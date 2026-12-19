"""Run python3 refresh.py beside index.html to update the embedded snapshot."""
import csv,json,datetime,pathlib,urllib.request,math
base=pathlib.Path(__file__).parent
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=45) as f:
        return f.read().decode('utf-8-sig')
def num(x):
    try:
        v=float(x.strip('$% ').replace(',',''))
        if math.isfinite(v): return v
    except (ValueError,AttributeError): pass
import io
def load(path,field):
    rows=csv.reader(io.StringIO(get('https://companiesmarketcap.com/'+path+'?download=csv')))
    if next(rows)[3]!=field: raise ValueError('Unexpected header for '+field)
    result={r[2]:r for r in rows if len(r)==6 and r[2]}
    if len(result)<9000: raise ValueError('Incomplete data for '+field)
    return result
universe=load('','marketcap')
sources=[load(path+'/',field) for path,field in [
 ('top-companies-by-dividend-yield','dividend_yield_ttm'),('top-companies-by-pe-ratio','pe_ratio_ttm'),
 ('companies-with-lowest-pb-ratio','pb_ratio'),('top-companies-by-operating-margin','operating_margin_ttm'),('largest-companies-by-revenue','revenue_ttm')]]
stocks=[]
for t,(_,name,_,cap,price,country) in universe.items():
    cap,price=num(cap),num(price)
    if not cap or cap<=0 or not price or price<=0: continue
    y,pe,pb,m,sales=[num(d[t][3]) if t in d and d[t][5]==country and d[t][1]==name else None for d in sources]
    stocks.append([t,name,country,price,y/100 if y and y>0 else None,cap/1e9,pe if pe and pe>0 else None,pb if pb and pb>0 else None,m/100 if m!=None else None,sales/1e9 if sales else None])
for i in [4,6,7,8,9]:
    if sum(r[i]!=None for r in stocks)<3000: raise ValueError('Insufficient data')
import re
def directory(file):
    raw=get('https://www.nasdaqtrader.com/dynamic/SymDir/'+file+'.txt')
    return csv.DictReader(io.StringIO(raw),delimiter='|')
markets={}
names={}
etfs=set()
other=list(directory('otherlisted'))
for source,key,market in [(directory('nasdaqlisted'),'Symbol','NASDAQ'),(other,'ACT Symbol','NYSE')]:
    for row in source:
        if row['Test Issue']!='N' or row.get('Exchange','N')!='N': continue
        t=row[key]
        markets[t]=market
        names[t]=row['Security Name'].strip()
        if row['ETF']=='Y': etfs.add(t)
if sum(x=='NASDAQ' for x in markets.values())<3500 or sum(x=='NYSE' for x in markets.values())<2000:
    raise ValueError('Incomplete exchange directory')
def indexlist(name,size):
    raw=get('https://www.slickcharts.com/'+name)
    symbols=set()
    for tr in re.findall(r'<tr\b[^>]*>(.*?)</tr>',raw.split('</table>')[0],re.S|re.I):
        cells=re.findall(r'<td\b[^>]*>(.*?)</td>',tr,re.S|re.I)
        if len(cells)>2: symbols.add(re.sub('<[^>]+>','',cells[2]).strip().replace('-','.'))
    if not size<=len(symbols)<=size+3: raise ValueError((name,len(symbols)))
    return symbols
sp={r['Symbol'] for r in csv.DictReader(io.StringIO(get('https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv')))}
dow=indexlist('dowjones',30)
ndx=indexlist('nasdaq100',100)
for row in other:
    if row['Exchange']=='Z' and row['ACT Symbol'] in sp:
        markets[row['ACT Symbol']]='BATS'
        names[row['ACT Symbol']]=row['Security Name'].strip()
if len(sp)<490 or len(markets)<4000: raise ValueError('Incomplete US market lists')
print(len(markets),len(sp),len(dow),len(ndx))
def us_only(stocks):
    results={}
    for row in stocks:
        t=row[0].replace('-','.')
        if t in markets and t not in etfs and '.' not in row[0]:
            row[1]=' '.join(row[1].split())
            results[t]=row
    missing=markets.keys()-results.keys()
    if missing:
        raw=json.loads(get('https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&offset=0&download=true'))
        for q in raw['data']['rows']:
            t=q['symbol'].replace('/','.').replace('^','$')
            if t not in missing or t not in markets: continue
            price,cap=num(q['lastsale']),num(q['marketCap'])
            if t=='BF.B' and not cap and 'BF.A' in results:
                cap=results['BF.A'][5]*1e9
            if price and price>0:
                results[t]=[t,q['name'].strip(),q['country'] or 'Unknown',price,None,cap/1e9 if cap and cap>0 else None,None,None,None,None]
    for t in sorted(missing-results.keys()):
        results[t]=[t,names[t],'Unknown']+[None]*7
    assert set(results)==set(markets)
    for t,row in results.items():
        row.extend([markets[t],', '.join(name for name,group in [('S&P 500',sp),('Dow 30',dow),('Nasdaq-100',ndx)] if t in group),t in etfs])
    if len(results)<3000: raise ValueError('Incomplete US coverage')
    print('Unavailable members:',(sp|dow|ndx)-results.keys())
    return list(results.values())

otc_types = {}
def otc_listings(financials, listed_symbols):
    csv_text = get('https://www.otcmarkets.com/research/stock-screener/api/downloadCSV')
    reader = csv.DictReader(io.StringIO(csv_text))
    columns = {'Symbol', 'Security Name', 'Sec Type', 'Price', 'Country'}
    if not columns.issubset(reader.fieldnames or []):
        raise ValueError('Unexpected OTC Markets columns')
    listings = {}
    for security in reader:
        symbol = security['Symbol'].strip().upper()
        if not symbol or symbol in listed_symbols:
            continue
        otc_types[symbol] = security['Sec Type'].strip()
        name = security['Security Name'].strip()
        is_etf = security['Sec Type'].strip().upper() in {'ETF', 'ETFS'}
        price = num(security['Price'])
        country = security['Country'].strip() or 'Unknown'
        if country == 'USA':
            country = 'United States'
        values = financials.get(symbol)
        row = list(values) if values and not is_etf else [symbol, name, country] + [None] * 7
        if price and price > 0:
            row[3] = price
        listings[symbol] = row[:10] + ['OTC', '', is_etf]
    if len(listings) < 5000:
        raise ValueError('Incomplete OTC Markets directory')
    return list(listings.values())

financials = {row[0]: row[:10] for row in stocks}
stocks = us_only(stocks)
# Give exchange listings priority if directories overlap during a listing change.
exchange_symbols = set(markets) | {row['ACT Symbol'] for row in other}
stocks.extend(otc_listings(financials, exchange_symbols))
from metrics import enrich
enrich(stocks, names, otc_types, get)
page=base/'index.html'
a,old,b=page.read_text(encoding='utf8').split('/*snapshot*/')
previous_date, previous_rows, *_ = json.loads(old)
if not previous_rows or len(previous_rows[0]) < 23:
    previous_date, previous_rows = None, []
data=json.dumps([datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:00Z'),stocks,previous_date,previous_rows],allow_nan=False,ensure_ascii=False).replace('<','\\u003c')
tmp=base/'index.tmp'
tmp.write_text(a+'/*snapshot*/'+data+'/*snapshot*/'+b,encoding='utf8')
tmp.replace(page)
print(len(stocks),'companies updated')
