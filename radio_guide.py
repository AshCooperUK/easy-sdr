"""Public station schedules and programme images. No listening or tuning required."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import gzip
import hashlib
import html
import json
import logging
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

import programme

HOUR = 3600
UTC = dt.timezone.utc
SOURCES = {}


def register(provider, rows):
    for key, names in rows.items():
        for name in names.split('|'):
            SOURCES[programme.normal(name)] = (provider,key)


register('bbc',{
    'bbc_radio_one':'BBC Radio 1|BBC R1',
    'bbc_radio_one_dance':'BBC Radio 1 Dance',
    'bbc_radio_one_anthems':'BBC Radio 1 Anthms|BBC Radio 1 Anthems',
    'bbc_1xtra':'BBC Radio 1Xtra|BBC 1Xtra',
    'bbc_radio_two':'BBC Radio 2|BBC R2',
    'bbc_radio_three':'BBC Radio 3|BBC R3',
    'bbc_radio_three_unwind':'BBC Radio 3 Unwind',
    'bbc_radio_fourfm':'BBC Radio 4|BBC R4|BBC Radio 4 FM',
    'bbc_radio_four_extra':'BBC Radio 4 Extra|BBC R4 Extra',
    'bbc_radio_five_live':'BBC Radio 5 Live|BBC 5 Live',
    'bbc_radio_five_live_sports_extra':'BBC Radio 5SX|BBC Radio 5 Live Sports Extra|BBC Radio 5 Sports Extra',
    'bbc_6music':'BBC Radio 6 Music|BBC 6 Music',
    'bbc_asian_network':'BBC Asian Network',
    'bbc_world_service':'BBC World Service',
    'bbc_radio_norfolk':'BBC Nrfk',
    'bbc_london':'BBC Radio London|BBC London',
    'bbc_radio_scotland_fm':'BBC Radio Scotland',
    'bbc_radio_wales_fm':'BBC Radio Wales',
    'bbc_wm':'BBC WM|BBC Radio WM',
    'bbc_tees':'BBC Tees|BBC Radio Tees',
    'bbc_three_counties_radio':'BBC Three Counties Radio|BBC 3CR',
    'bbc_radio_somerset_sound':'BBC Somerset|BBC Radio Somerset',
    'cbeebies_radio':'CBeebies Radio',
})
for county in ('berkshire bristol cambridge cornwall coventry_warwickshire cumbria cymru derby devon '
               'essex foyle gloucestershire guernsey hereford_worcester humberside jersey kent lancashire '
               'leeds leicester lincolnshire manchester merseyside newcastle norfolk northampton nottingham '
               'orkney oxford sheffield shetland shropshire solent stoke suffolk surrey sussex ulster '
               'wiltshire york').split():
    register('bbc',{'bbc_radio_'+county:f'BBC Radio {county}|BBC {county}'})

# Rayo station slug and broadcaster code. Reject regional redirects.
register('rayo',{
    'absolute-radio:abr':'Absolute Radio','absolute-80s:ab8':'Absolute 80s',
    'absolute-radio-00s:ab0':'Absolute 00s','absolute-radio-90s:ab9':'Absolute 90s',
    'absolute-radio-70s:ab7':'Absolute 70s','absolute-radio-country:abk':'Absolute Country|Absolute Radio Country',
    'absolute-classic-rock:abc':'Absolute Rock|Absolute Classic Rock',
    'greatest-hits:gh0':'Greatest Hits Radio|Grt Hits',
    'greatest-hits/norfolk:gaa':'Grt Hits Norfolk|Greatest Hits Radio Norfolk',
    'greatest-hits/suffolk:gba':'Grt Hits Suffolk|Greatest Hits Radio Suffolk',
    'greatest-hits-60s:g6s':'Grt Hits Rad 60s|Greatest Hits Radio 60s',
    'greatest-hits-radio-70s:70s':'Grt Hits Rad 70s|Greatest Hits Radio 70s',
    'greatest-hits-radio-80s:80s':'Grt Hits Rad 80s|Greatest Hits Radio 80s',
    'hits-radio:hit':'Hits Radio','hits-radio/norfolk:hro':'Hits Radio Nflk|Hits Radio Norfolk',
    'hits-radio/suffolk:hi5':'Hits Radio Suflk|Hits Radio Suffolk',
    'hits-radio-00s:h00':'Hits Radio 00s','hits-radio-90s:h90':'Hits Radio 90s',
    'hits-radio-chilled:hch':'Hits Radio Chil|Hits Radio Chilled','hits-radio-pride:hi4':'Hits Radio Pride',
    'jazz-fm:jaz':'Jazz FM','kerrang:ker':'Kerrang|Kerrang Radio','kiss:ki1':'KISS|KISS FM',
    'kiss-dance:ki5':'KISS DANCE','kisstory:ki2':'KISSTORY','kisstory-rnb:ktb':'KISSTORY R&B',
    'kiss-xtra:ki3':'KISS XTRA','magic-classical:mrs':'Magic Classical',
    'magic-musicals:mmu':'Magic Musicals','magic:mag':'Magic Radio|Magic',
    'magic-soul:mso':'Magic Soul','magic-christmas:mca':'Magic Xmas|Magic Christmas',
    'mellow-magic:mel':'Mellow Magic','planet-rock:pln':'Planet Rock',
})
register('global',{
    'classicfm.com':'Classic FM|Classic',
    'heart.co.uk/digital':'Heart UK|Heart','heart.co.uk/norfolk':'Heart Norfolk',
    'heart.co.uk/suffolk':'Heart Suffolk','heart.co.uk/london':'Heart London',
    'smoothradio.com/digital':'Smooth UK|Smooth|Smooth Radio',
    'smoothradio.com/norfolk':'Smooth Norfolk','smoothradio.com/suffolk':'Smooth Suffolk',
    'smoothradio.com/chill':'Smooth Chill','smoothradio.com/country':'Smooth Country',
    'capitalfm.com/digital':'Capital UK|Capital FM|Capital',
    'capitalxtra.com':'Capital XTRA','capitalxtra.com/reloaded':'CapXtra Reloaded|Capital Xtra Reloaded',
    'goldradio.com':'Gold Radio UK|Gold Radio','radiox.co.uk':'Radio X|Radio X UK',
    **{'heart.co.uk/'+v:'Heart '+v for v in ('70s','80s','90s','00s','10s','dance','musicals','love','xmas')},
})
register('lbc',{'lbc':'LBC','lbc-news':'LBC News'})
register('news',{'talksport':'talkSPORT','talksport2':'talkSPORT 2','talkradio':'Talk|talkRADIO',
                 'virginradiouk':'Virgin Radio|Virgin Radio UK',
                 'virginradiochilled':'Virgin Chilled|Virgin Radio Chilled',
                 'virginradiolegends':'Virgin Legends|Virgin Radio Legends'})
register('times',{'times':'Times Radio'})
register('ucb',{'ucb1':'UCB 1','ucb2':'UCB 2'})
register('aiir',{'fixradio.co.uk/listen/schedule':'Fix Radio',
                 'nationplayer.com/nation-radio-suffolk/on-air':'Nation Suffolk|Nation Radio Suffolk',
                 **{f'nationplayer.com/nation-{v}s/on-air':f'Nation {v}s' for v in (70,80,90)}})
register('uk',{'boom-radio':'Boom Radio UK|Boom Radio','fun-kids':'Fun Kids',
               'capital-dance':'Capital Dance','capital-chill':'Capital Chill',
               'gb-news-radio':'GB News Radio','premier-christian-radio':'PremierChristian|Premier Christian Radio',
               'sunrise-radio':'Sunrise Radio UK|Sunrise Radio','radio-caroline':'Radio Caroline'})


def station(item):
    if item.get('mode')=='DAB' or (item.get('mode')=='WFM' and 87500000<=item['hz']<=108000000):
        return SOURCES.get(programme.normal(item['name']))


HOSTS = {'rms.api.bbc.co.uk','ichef.bbci.co.uk','www.hellorayo.co.uk','media.bauerradio.com',
         'mediaweb.musicradio.com','www.lbc.co.uk','images.musicrad.io','talksport.com',
         'talk.tv','cms.talk.tv','virginradio.co.uk','cms.virginradio.co.uk','www.thetimes.com',
         'www.thetimes.co.uk','ukradiolive.com','www.ucb.co.uk','mmo.aiircdn.com','mm.aiircdn.com'}
HOSTS.update('www.'+key.split('/')[0] for provider,key in SOURCES.values() if provider in ('global','aiir'))


def allowed(url):
    u = urlsplit(url)
    return u.scheme=='https' and u.netloc in HOSTS


class Redirects(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not allowed(newurl):
            raise ValueError('Unexpected redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url,image=False):
    if not allowed(url):
        raise ValueError('Unexpected radio guide host')
    limit = 1500000 if image else 6500000
    req = Request(url,headers={'User-Agent':'EasySDR-Guide/1.0 (home radio guide)','Accept-Encoding':'gzip'})
    with build_opener(Redirects).open(req,timeout=8) as r:
        body = gzip.GzipFile(fileobj=r) if r.headers.get('Content-Encoding')=='gzip' else r
        if req.host=='www.hellorayo.co.uk' and not image:
            # The schedule comes before a large station directory. Stop
            # reading once the complete schedule object has arrived.
            data = bytearray()
            while len(data)<limit:
                chunk = body.read(131072)
                if not chunk:
                    break
                data.extend(chunk)
                pos = data.find(b'"schedule":{"data":')
                if pos>=0 and b'"timeend":' in data[pos:] and b'}' in data[data.find(b'"timeend":',pos):]:
                    break
            return data.decode('utf8',errors='ignore')
        data = body.read(limit+1)
        if len(data)>limit:
            raise ValueError('Oversize guide response')
        return data if image else data.decode('utf8')


def stamp(text):
    value = dt.datetime.fromisoformat(text.replace('Z','+00:00'))
    if value.tzinfo is None:
        raise ValueError('Missing time offset')
    return int(value.timestamp())


def bst(utc):
    # The portable Windows runtime has no IANA time zone database. UK clock
    # changes are at 01:00 UTC on the last Sundays of March and October.
    def change(month):
        last = dt.date(utc.year,month,31)
        return dt.datetime.combine(last-dt.timedelta(days=(last.weekday()+1)%7),dt.time(1),UTC)
    return change(3)<=utc<change(10)


def local_time(day,text):
    match = re.fullmatch(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?',text.strip().lower())
    h,m,period = match.groups()
    hours = int(h)%12+(12 if period=='pm' else 0) if period else int(h)
    value = dt.datetime.combine(day,dt.time(hours,int(m or 0)),UTC)
    return int(value.timestamp())-HOUR*bst(value)


def plain(text):
    return ' '.join(html.unescape(re.sub('<[^>]*>','',text or '')).split())


def timed(day,slot,first):
    a,b = re.findall(r'\d{1,2}(?::\d{2})?\s*(?:am|pm)',plain(slot).lower())
    start,end = local_time(day,a),local_time(day,b)
    if start>=end:
        if first:
            start = local_time(day-dt.timedelta(days=1),a)
        else:
            end = local_time(day+dt.timedelta(days=1),b)
    return start,end


def rows(provider,key,day):
    if provider=='bbc':
        text = fetch(f'https://rms.api.bbc.co.uk/v2/broadcasts/schedules/{key}/{day}')
        for e in json.loads(text)['data']:
            if e['service_id']!=key:
                continue
            titles = e['titles']
            syn = e.get('synopses') or {}
            yield (stamp(e['start']),stamp(e['end']),titles['primary'],
                   syn.get('medium') or syn.get('short'),(e.get('image_url') or '').replace('{recipe}','480x480'),
                   titles.get('secondary'))
    elif provider=='rayo':
        slug,code = key.split(':')
        text = fetch('https://www.hellorayo.co.uk/'+slug)
        pos = text.index('"schedule":{"data":')+len('"schedule":')
        sched,_ = json.JSONDecoder().raw_decode(text,pos)
        if sched['stationCode']==code:
            for shows in sched['data'].values():
                for e in shows:
                    start = stamp(e['start'])
                    yield start,start+int(e['duration']),e['title'],e.get('shortdesc'),e.get('image_url'),''
    elif provider=='global':
        text = fetch('https://www.'+key+'/radio/schedule/')
        for section in text.split('<div class="day">')[1:]:
            label = re.search(r'<h2[^>]*>\w+ (\d+ \w+)</h2>',section)
            if not label:
                continue
            days = (day+dt.timedelta(days=i) for i in range(-1,8))
            date = next((d for d in days if d.strftime('%d %B').lstrip('0')==label[1].lstrip('0')),None)
            if date is None:
                continue
            for i,part in enumerate(section.split('<li class="show')[1:]):
                block = part.split('</li>',1)[0]
                def field(kind):
                    m = re.search(r'class="'+kind+r'(?: [^"]*)?">(.*?)</(?:p|div)>',block,re.S)
                    return plain(m[1]) if m else ''
                try:
                    start,end = timed(date,field('time'),i==0)
                except (ValueError,AttributeError):
                    continue
                image = re.search('data-src="(//mediaweb.musicradio.com/[^"]+)"',block)
                yield start,end,field('name'),field('description'),'https:'+html.unescape(image[1]) if image else '',''
    elif provider=='news':
        domain = 'virginradio.co.uk' if key.startswith('virgin') else 'talk.tv' if key=='talkradio' else 'talksport.com'
        text = fetch(f'https://{domain}/play/{key}')
        decoder = json.JSONDecoder()
        for chunk in re.finditer(r'self\.__next_f\.push\(\[1,(".*?")\]\)',text,re.S):
            data = json.loads(chunk[1])
            for m in re.finditer(r'\{"id":"\d{8}-',data):
                try:
                    e,_ = decoder.raw_decode(data,m.start())
                except ValueError:
                    continue
                if e.get('stationSlug')==key and e.get('startTime') and e.get('endTime'):
                    yield stamp(e['startTime']),stamp(e['endTime']),e['title'],e.get('description'),(e.get('images') or {}).get('thumbnail'),''
    elif provider=='times':
        text = json.loads(fetch('https://www.thetimes.com/wp-json/tm-wp-radio/v1/schedule?date='+str(day)))['html']
        for i,part in enumerate(text.split('<li class="tm-wp-radio-schedule__item">')[1:]):
            def field(name):
                m = re.search(r'__'+name+r'">([^<]+)',part)
                return plain(m[1]) if m else ''
            image = re.search(r'<img [^>]*src="([^"]+)"',part)
            try:
                start,end = timed(day,field('time'),i==0)
            except (ValueError,AttributeError):
                continue
            yield start,end,field('title'),field('description-content'),image[1] if image else '',''
    elif provider=='lbc':
        text = html.unescape(fetch(f'https://www.lbc.co.uk/radio/schedule/{key}/'))
        for m in re.finditer(r'\{"title":\[0,"[^"]*"\],"start_date":',text):
            e,_ = json.JSONDecoder().raw_decode(text,m.start())
            yield stamp(e['start_date'][1]),stamp(e['end_date'][1]),e['title'][1],'',e['image'][1]['url'][1],''
    elif provider=='ucb':
        for part in fetch(f'https://www.ucb.co.uk/{key}').split('class="schedule-holder"')[1:]:
            times = re.findall('datatype="xsd:dateTime" content="([^"]+)"',part)
            show = re.search('<h3 class="show">(.*?)</h3>',part,re.S)
            image = re.search('<img [^>]*src="([^"]+)"',part)
            if show and len(times)>=2:
                yield stamp(times[0]),stamp(times[1]),plain(show[1]),'',image[1] if image else '',''
    elif provider=='aiir':
        page = fetch(f'https://www.{key}/{day:%Y/%m/%d}/')
        entries = []
        for part in page.split('<li class="showItem')[1:]:
            clock = re.search(r'<span>(\d\d:\d\d)</span>',part)
            title = re.search(r'class="gm-sec-title">(.*?)</h3>',part,re.S)
            image = re.search('<img [^>]*src="([^"]+)"',part)
            desc = re.search(r'<p>(.*?)</p>',part,re.S)
            if clock and title:
                entries.append((local_time(day,clock[1]),plain(title[1]),plain(desc[1]) if desc else '',
                                image[1] if image else '',''))
        end = local_time(day+dt.timedelta(days=1),'00:00')
        for entry in reversed(entries):
            yield entry[0],end,*entry[1:]
            end = entry[0]
    elif provider=='uk':
        text = fetch(f'https://ukradiolive.com/{key}/schedule')
        for part in text.split('class="schedule-program-row"')[1:]:
            times = re.findall('itemprop="(?:start|end)Date" content="([^"]+)"',part)
            title = re.search('itemprop="name">([^<]+)',part)
            desc = re.search('itemprop="description">(.*?)</div>',part,re.S)
            if len(times)==2 and title:
                end = stamp(times[1])
                yield stamp(times[0]),end+int(end%60==59),plain(title[1]),plain(desc[1]) if desc else '','',''


def clean(text,limit):
    return ' '.join(str(text or '').split())[:limit]


def station_key(item):
    match = station(item)
    return ':'.join(match) if match else ''


def update(key,previous,now,stop,busy):
    provider,code = key.split(':',1)
    utc = dt.datetime.fromtimestamp(now,UTC)
    today = (utc+dt.timedelta(hours=int(bst(utc)))).date()
    days = [today]
    if provider in ('bbc','times','aiir'):
        days.append(today+dt.timedelta(days=1))
    events = {}
    for day in days:
        if busy() or stop.is_set():
            return previous
        try:
            for start,end,title,desc,image,subtitle in rows(provider,code,day):
                if not (now-HOUR<end and start<now+50*HOUR and 0<end-start<=86400 and clean(title,160)):
                    continue
                entry = dict(start=start,end=end,title=clean(title,160))
                if desc:
                    entry['desc'] = clean(desc,800)
                if subtitle and subtitle!=title:
                    entry['subtitle'] = clean(subtitle,180)
                if image and len(image)<1500 and allowed(image):
                    entry['image'] = image
                events[start] = entry
        except (OSError,ValueError,LookupError,TypeError,AttributeError,EOFError,programme.HTTPException) as exc:
            logging.debug('Radio timetable %s: %s',provider,type(exc).__name__)
        if stop.wait(.2):
            return previous
    # Keep a cached overnight show or tomorrow's schedule if only part of
    # the upstream response was available. New timings take precedence.
    fresh = list(events.values())
    for old in previous.get('events',[]):
        if old['end']>now and not any(e['start']<old['end'] and e['end']>old['start'] for e in fresh):
            events[old['start']] = old
    return dict(expires=now+(6*HOUR if fresh else HOUR),events=[events[s] for s in sorted(events)])


def load(data):
    try:
        result = json.loads((data/'radio-guide.json').read_bytes())
        if isinstance(result,dict):
            return {k:v for k,v in result.items() if isinstance(v,dict)
                    and isinstance(v.get('events'),list) and isinstance(v.get('expires'),int)
                    and all(isinstance(e,dict) and isinstance(e.get('start'),int)
                            and isinstance(e.get('end'),int) and e['start']<e['end']
                            and all(isinstance(e.get(f,''),str) for f in ('title','image','desc','subtitle'))
                            and e.get('title') for e in v['events'])}
    except (OSError,ValueError):
        pass
    return {}


def now_playing(data,items):
    """Current programme titles for the radio menu, from the local cache only."""
    schedule = load(data)
    now = time.time()
    titles = {}
    for item in items:
        events = schedule.get(station_key(item),{}).get('events',[])
        for event in events:
            if event['start']<=now<event['end']:
                titles[item['name']] = event['title']
                break
    return titles


def slots(schedule,item,now,hours=25):
    """Fill only uncovered intervals, aligned to UTC hours even across DST."""
    cursor = int(now)//HOUR*HOUR
    limit = cursor+hours*HOUR
    def gaps(end):
        nonlocal cursor
        while cursor<end:
            start = cursor
            cursor = min(end,(cursor//HOUR+1)*HOUR)
            yield start,cursor,item['name'],{}
    for e in schedule.get(station_key(item),{}).get('events',[]):
        start,end = e['start'],e['end']
        if start>=limit or end<=cursor or (start<cursor and cursor!=int(now)//HOUR*HOUR):
            continue
        yield from gaps(start)
        yield start,end,e['title'],e
        cursor = end
    yield from gaps(limit)


def picture_name(url):
    return hashlib.sha256(url.encode()).hexdigest()


def artwork(data):
    folder = data/'radio-art'
    try:
        return {f.stem:f.name for f in folder.iterdir() if programme.ART.fullmatch(f.name)}
    except OSError:
        return {}


def save_picture(folder,url):
    payload = fetch(url,image=True)
    if payload.startswith(b'\xff\xd8\xff'):
        suffix = '.jpg'
    elif payload.startswith(b'\x89PNG\r\n\x1a\n'):
        suffix = '.png'
    else:
        raise ValueError('Unexpected artwork format')
    programme.atomic(folder/(picture_name(url)+suffix),payload)


def refresh(data,items,stop,busy=lambda:False):
    now = int(time.time())
    keys = sorted({station_key(c) for c in items}-{''})
    if not keys or busy() or stop.is_set():
        return
    data.mkdir(exist_ok=True,parents=True)
    path = data/'radio-guide.json'
    cache = load(data)
    changed = False
    due = [k for k in keys if cache.get(k,{}).get('expires',0)<=now]
    # Share downloads across FM and DAB. Limit concurrency and pause between
    # requests so neither slow websites nor the first import hold up playback.
    def get(key):
        return key,update(key,cache.get(key,{}),now,stop,busy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0,len(due),2):
            if busy() or stop.is_set():
                return
            for key,record in pool.map(get,due[i:i+2]):
                if record:
                    cache[key] = record
                    changed = True
            if changed:
                programme.atomic(path,json.dumps(cache,separators=(',',':')).encode())
    if busy() or stop.is_set():
        return
    keep = {k:v for k,v in cache.items() if k in keys or v['expires']>now-86400}
    if len(keep)!=len(cache):
        programme.atomic(path,json.dumps(keep,separators=(',',':')).encode())
    folder = data/'radio-art'
    folder.mkdir(exist_ok=True)
    saved = artwork(data)
    events = sorted((e for k in keys for e in cache.get(k,{}).get('events',[])
                     if e.get('image') and e['end']>now and e['start']<now+25*HOUR),
                    key=lambda e:e['start'])
    urls = list(dict.fromkeys(e['image'] for e in events))
    active = {picture_name(u) for u in urls}
    def download(url):
        try:
            if not stop.wait(.3) and not busy():
                save_picture(folder,url)
        except (OSError,ValueError,EOFError,programme.HTTPException):
            pass
    missing = [url for url in urls if picture_name(url) not in saved]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0,len(missing),2):
            if busy() or stop.is_set():
                return
            list(pool.map(download,missing[i:i+2]))
    for key,name in saved.items():
        file = folder/name
        if key not in active and file.stat().st_mtime<now-7*86400:
            file.unlink(missing_ok=True)


def worker(data,items,stop,busy):
    delay = 4
    while not stop.wait(delay):
        try:
            if not busy():
                refresh(data,items(),stop,busy)
        except Exception as exc:
            logging.info('Postponing radio guide: %s',type(exc).__name__)
        delay = 60 if busy() else 300
