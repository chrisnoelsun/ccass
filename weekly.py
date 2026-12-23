"""Build original weekly short-interest indicators, without copying source reports."""
import concurrent.futures
import csv
import datetime as dt
import io
import json
import math
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'weekly.json'
URL = 'https://www.sfc.hk/en/Regulatory-functions/Market/Short-position-reporting/Aggregated-reportable-short-positions-of-specified-shares'
HISTORY = 52
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; CCASS public data analysis; +https://chrisnoelsun.github.io/ccass/)', 'Accept': '*/*'}

def read(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS),timeout=25) as r:
                if urllib.parse.urlsplit(r.url).hostname != 'www.sfc.hk':
                    raise ValueError('Unexpected source host')
                return r.read(2500000).decode('utf-8-sig')
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 + attempt * 3)

def calendar():
    links = {}
    text = read(URL)
    for m in re.finditer(r'href="((?:https://www\.sfc\.hk)?/-/media/EN/pdf/spr/[^"]+?_([0-9]{8})\.csv(?:\?[^"]*)?)"',text,re.I):
        day = dt.datetime.strptime(m[2],'%Y%m%d').date().isoformat()
        remote = urllib.parse.urljoin(URL,m[1])
        if re.fullmatch(r'https://www\.sfc\.hk/-/media/EN/pdf/spr/[0-9/_A-Za-z.]+(?:\?rev=[a-fA-F0-9]+)?',remote):
            links[day] = remote
    dates = sorted(links, reverse=True)[:HISTORY+1]
    if len(dates)!=HISTORY+1 or any(not 1<=(dt.date.fromisoformat(a)-dt.date.fromisoformat(b)).days<=16 for a,b in zip(dates,dates[1:])):
        raise ValueError('Incomplete SFC calendar')
    return {d:links[d] for d in dates}

def one(item):
    day,url=item
    data={}
    rows=csv.reader(io.StringIO(read(url)))
    header=next(rows)
    if len(header)<5 or 'stock code' not in header[1].lower() or 'short' not in header[3].lower():
        raise ValueError('Unexpected SFC columns for '+day)
    for row in rows:
        if not row or not ''.join(row).strip():
            continue
        if len(row)<5 or not row[1].strip().isdigit():
            raise ValueError('Invalid row for '+day)
        if dt.datetime.strptime(row[0].strip(),'%d/%m/%Y').date().isoformat()!=day:
            raise ValueError('Date mismatch for '+day)
        code=row[1].strip().zfill(5)
        qty=int(row[3].replace(',','').strip())
        amount=row[4].replace(',','').strip()
        amount=None if amount.lower() in ('na','n.a.','n/a','-','') else float(amount)
        if not 0<int(code)<=99999 or qty<0 or code in data or (amount is not None and not (math.isfinite(amount) and amount>=0)):
            raise ValueError('Invalid quantity, duplicate, or value for '+day)
        data[code]=(qty,amount)
    if len(data)<500:
        raise ValueError('Incomplete report '+day)
    return day,data

def metrics(data,prior):
    # Output is an analytical view. Size buckets, weekly growth and cross-sectional ranks only.
    ordered=sorted((v for _,v in data.values() if v is not None and v>0),reverse=True)
    ranks={value:i+1 for i,value in reversed(list(enumerate(ordered)))}
    items={}
    for code,(n,value) in data.items():
        before=prior.get(code,(None,None))[0]
        pct=round(100*(n/before-1),2) if before else None
        # Size is a range: [k*step,(k+1)*step), using two significant digits.
        step=10**max(3,len(str(n))-2)
        bucket=n//step*step if n>=step else (1 if n else 0)
        items[code]=[bucket,step if n else 0,pct,ranks.get(value)]
    return items

def main():
    reports=calendar()
    dates=list(reports)
    old=json.loads(OUT.read_text(encoding='utf8')) if OUT.is_file() else {}
    if old and old['weeks'][0][0]>dates[0]:
        raise ValueError('Source went backwards')
    previous={w[0]:w for w in old.get('weeks',[])}
    versions=old.get('versions',{})
    todo=[i for i,d in enumerate(dates[:-1]) if i<2 or d not in previous or versions.get(d)!=reports[d].split('?rev=')[-1] or versions.get(dates[i+1])!=reports[dates[i+1]].split('?rev=')[-1]]
    fetch={dates[j]:reports[dates[j]] for i in todo for j in (i,i+1)}
    print(len(fetch),'reports to check through',dates[0],flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        fresh=dict(pool.map(one,fetch.items()))
    weeks=[]
    for i,d in enumerate(dates[:-1]):
        if i not in todo:
            weeks.append(previous[d])
        else:
            weeks.append([d,metrics(fresh[d],fresh[dates[i+1]])])
    payload={'version':1,'weeks':weeks,'versions':{d:u.split('?rev=')[-1] for d,u in reports.items()}}
    result=json.dumps(payload,separators=(',',':'),allow_nan=False)
    print('verified weeks',len(weeks),'latest',weeks[0][0],len(weeks[0][1]),'size',len(result),flush=True)
    if payload!=old:
        path=OUT.with_suffix('.tmp')
        path.write_text(result,encoding='ascii')
        path.replace(OUT)
if __name__=='__main__':
    main()
