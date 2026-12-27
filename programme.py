"""Best-effort guide enrichment. Only the background worker uses the Internet."""
import hashlib
import html
from http.client import HTTPException
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

import freeview

DAY = 86400
ART = re.compile(r'[0-9a-f]{64}\.(?:jpg|png)')
HOSTS = {'api.tvmaze.com','static.tvmaze.com','en.wikipedia.org',
         'upload.wikimedia.org','thumb.wikimedia.org'}
_next_wiki = 0
_retry = {}


def allowed(url):
    u = urlsplit(url)
    return u.scheme=='https' and u.netloc in HOSTS


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError('Unexpected redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url):
    global _next_wiki
    if not allowed(url):
        raise ValueError('Unexpected guide host')
    if urlsplit(url).hostname=='en.wikipedia.org':
        # A film may need several disambiguation requests. Pace those as well.
        time.sleep(max(0,_next_wiki-time.monotonic()))
        _next_wiki = time.monotonic()+1.25
    request = Request(url,headers={'User-Agent':'EasySDR-Guide/1.0 (home Freeview TV guide)'})
    with build_opener(Redirects).open(request,timeout=6) as response:
        payload = response.read(1_500_001)
        if len(payload)>1_500_000:
            raise ValueError('Guide response too large')
        return payload


def normal(title):
    return ''.join(c for c in title.casefold().replace('&','and') if c.isalnum())


def query(title,info):
    title = re.sub(r'^(?:(?:New|Live|Signed):|\*\*Visually Signed\*\*)\s*','',title,flags=re.I).strip()
    title = title.replace('\u2019',"'")
    # Some guides shorten a film title to the series name. Never repurpose a
    # numbered episode, even when its synopsis mentions a movie.
    if not info.get('episode') and normal(title) in (
            'theinbetweeners','theinbetweenersmovie','theinbetweeners2'):
        if normal(title)=='theinbetweeners2' or info.get('year')=='2014':
            return 'film:2014:The Inbetweeners 2'
        if normal(title)=='theinbetweenersmovie' or info.get('year')=='2011':
            return 'film:2011:The Inbetweeners Movie'
    # The BBC listing omits the year and the full stop in the film's name.
    if normal(title)=='mrsbrownsboysdmovie' and not info.get('episode'):
        return "film:2014:Mrs. Brown's Boys D'Movie"
    title = {
        'Two Pints of Lager and a Packet...':'Two Pints of Lager and a Packet of Crisps',
        "Ramsay's Kitchen Nightmares USA":'Kitchen Nightmares',
        "Ramsay's 24 Hours to Hell and Back":"Gordon Ramsay's 24 Hours to Hell and Back",
    }.get(title,title)
    if title.endswith('...'):
        # A truncated title is unsafe, unless the whole series name precedes a colon.
        if ':' not in title:
            return ''
        title = title.split(':',1)[0]
    if not title or title.casefold().startswith(('this is bbc','teleshopping','programmes start')):
        return ''
    if info.get('year') and not info.get('episode'):
        return 'film:'+str(info['year'])+':'+title
    if info.get('genre')=='Movie / Drama' and not info.get('episode'):
        return 'film::'+title
    # Use the parent series artwork for holiday specials. Preserve the actual
    # programme title and episode synopsis in the broadcast guide.
    title = re.sub(r'(?:\s*:\s*|\s+)(?:(?:Christmas|New Year|Festive) Special|at Christmas)(?: \d{4})?$',
                   '',title,flags=re.I)
    title = re.sub(r'\s+\[adult swim\]$','',title,flags=re.I)
    for series in ('Winterwatch','Deal or No Deal'):
        if title.startswith(series+':'):
            title = series
    if re.fullmatch(r'Big Fat Quiz of the Year \d{4}',title,re.I):
        title = 'The Big Fat Quiz'
    return 'tv:'+title


def show(title):
    results = json.loads(fetch('https://api.tvmaze.com/search/shows?'+urlencode({'q':title})))
    matches = [r['show'] for r in results if normal(r['show']['name'])==normal(title)
               and r['show'].get('language')=='English']
    if len(matches)>1:
        uk = [m for m in matches if ((m.get('network') or {}).get('country') or {}).get('code')=='GB']
        if len(uk)==1:
            matches = uk
        else:
            matches = [m for m in matches if (m.get('rating') or {}).get('average')]
    if len(matches)!=1:
        return {}
    m = matches[0]
    text = html.unescape(re.sub('<[^>]*>',' ',m.get('summary') or ''))
    genres = m.get('genres') or []
    if m.get('type') in ('Sports','News','Documentary'):
        genres = [m['type'],*genres]
    return dict(source=m['url'],image=(m.get('image') or {}).get('medium'),
                summary=' '.join(text.split())[:1200],genres=genres)


def film(title,year):
    # A year can differ between a festival premiere and the UK release.
    for suffix in ('',' (film)',f' ({year} film)' if year else None):
        if suffix is None:
            break
        slug = quote((title+suffix).replace(' ','_'),safe='()')
        try:
            page = json.loads(fetch('https://en.wikipedia.org/api/rest_v1/page/summary/'+slug))
        except HTTPError as e:
            if e.code!=404:
                raise
            continue
        desc = page.get('description') or ''
        page_title = re.sub(r' \((?:\d{4} )?film\)$','',page.get('title',''))
        date = re.search(r'\b((?:19|20)\d\d)\b',desc)
        if (normal(page_title)==normal(title) and re.search(r'\bfilm\b',desc,re.I)
                and date and (not year or abs(int(date[1])-int(year))<=1)):
            return dict(source='https://en.wikipedia.org/wiki/'+slug,
                        image=(page.get('thumbnail') or {}).get('source'),genres=['Movie'])
    return {}


def atomic(path,content):
    temp = path.with_suffix('.tmp')
    temp.write_bytes(content)
    temp.replace(path)


def lookup(key,folder):
    if key.startswith('film:'):
        _,year,title = key.split(':',2)
        match = film(title,year)
    else:
        match = show(key[3:])
    image = match.pop('image',None)
    if image:
        payload = fetch(image)
        if payload.startswith(b'\xff\xd8\xff'):
            suffix = '.jpg'
        elif payload.startswith(b'\x89PNG\r\n\x1a\n'):
            suffix = '.png'
        else:
            raise ValueError('Invalid poster')
        name = hashlib.sha256(payload).hexdigest()+suffix
        if not (folder/name).is_file():
            atomic(folder/name,payload)
        match['poster'] = name
    return match


def index(data):
    try:
        obj = json.loads((data/'programme-art'/'index.json').read_bytes())
        return {k:v for k,v in obj.items() if isinstance(v,dict)} if isinstance(obj,dict) else {}
    except (ValueError,OSError):
        return {}


def describe(node,info,match,base):
    """XMLTV order matters. The broadcast synopsis always takes precedence."""
    text = info.get('desc') or match.get('summary')
    if info.get('episode') and info.get('desc'):
        # UK listings commonly start with the episode title and a colon.
        subtitle,sep,rest = info['desc'].partition(': ')
        if sep and 1<len(subtitle)<=70 and rest and not re.search(
                r'^(?:New|Live|Signed|Repeat|Episode \d+|S\d+ Ep\d+)$|[.?!] ',subtitle,re.I):
            ET.SubElement(node,'sub-title',lang='en').text = subtitle
    if text:
        ET.SubElement(node,'desc',lang='en').text = ''.join(c for c in text if c.isprintable())
    if info.get('year') and not info.get('episode'):
        ET.SubElement(node,'date').text = info['year']
    categories = list(match.get('genres',[]))
    if info.get('episode'):
        categories = ['Series']+[v for v in categories if v!='Movie']
    elif info.get('year'):
        categories.insert(0,'Movie')
    if info.get('genre') and not (info['genre']=='Movie / Drama' and categories):
        categories.append(info['genre'])
    for category in dict.fromkeys(categories):
        ET.SubElement(node,'category',lang='en').text = category
    poster = match.get('poster','')
    if base and ART.fullmatch(poster):
        ET.SubElement(node,'icon',src=base+poster)
    if match.get('source'):
        ET.SubElement(node,'url').text = match['source']
    season,episode = info.get('season'),info.get('episode')
    if episode:
        # XMLTV numbers are zero-based. Empty season means unknown.
        number = f"{season-1 if season else ''}.{episode-1}."
        ET.SubElement(node,'episode-num',system='xmltv_ns').text = number
        label = (f'S{season:02}' if season else '')+f'E{episode:02}'
        ET.SubElement(node,'episode-num',system='onscreen').text = label
    if info.get('age'):
        rating = ET.SubElement(node,'rating',system='DVB')
        ET.SubElement(rating,'value').text = str(info['age'])+'+'


def wanted(data):
    """Every distinct title in the broadcast week, ordered by its next airing."""
    guide = freeview.Guide(freeview.load_channels(data/'freeview.json'),data/'freeview-guide.json')
    now = time.time()
    priority = {}
    for sid,events in guide.schedule(now).items():
        for position,(start,stop,title) in enumerate(events):
            key = query(title,guide.details.get((sid,start,title),{}))
            if key:
                # First cover now and next on every channel. Frequent repeats
                # must never displace a single upcoming broadcast.
                rank = (0 if start<=now else 1 if position<=1 else 2,start)
                if key not in priority or rank<priority[key]:
                    priority[key] = rank
    return sorted(priority,key=priority.get)


def refresh(data,stop,limit=250,busy=lambda:False):
    if busy():
        return True
    folder = data/'programme-art'
    folder.mkdir(parents=True,exist_ok=True)
    cache = index(data)
    keys = wanted(data)
    if not keys:
        return False
    now = time.time()
    deadline = time.monotonic()+90
    changed = False
    for key in keys:
        if busy():
            return True
        record = cache.get(key,{})
        if record.get('expires',0)>now and (not record.get('poster') or
                (ART.fullmatch(record['poster']) and (folder/record['poster']).is_file())):
            continue
        if stop.is_set() or limit<=0 or time.monotonic()>=deadline:
            break
        provider = key.split(':',1)[0]
        if _retry.get(provider,0)>time.monotonic():
            continue
        limit -= 1
        try:
            match = lookup(key,folder)
            if match or not record:
                record = match
            record['expires'] = int(now)+(30*DAY if record.get('poster') else 2*DAY)
        except (OSError,HTTPException,ValueError,KeyError,TypeError,AttributeError) as error:
            # Offline and provider failures must never erase previously saved art.
            if isinstance(error,HTTPError) and error.code==429:
                delay = error.headers.get('Retry-After','') if error.headers else ''
                pause = max(300,int(delay) if delay.isdecimal() else 0)
                _retry[provider] = time.monotonic()+pause
                # Avoid starving the queue if the same title repeatedly fails.
                cache[key] = dict(record,expires=int(time.time())+max(pause,1800))
                changed = True
                continue
            record['expires'] = int(now)+3600
            if isinstance(error,OSError) and not isinstance(error,HTTPError):
                _retry[provider] = time.monotonic()+120
                break
        cache[key] = record
        changed = True
        if record.get('poster') or limit%10==0:
            atomic(folder/'index.json',json.dumps(cache).encode())
        if stop.wait(.65):
            break
    if busy():
        return True
    # Keep entries across repeat broadcasts. Remove expired, unused files only.
    active = set(keys)
    keep = {k:v for k,v in cache.items() if k in active or v.get('expires',0)>now-7*DAY}
    if changed or len(keep)!=len(cache):
        atomic(folder/'index.json',json.dumps(keep).encode())
    referenced = {v.get('poster') for v in keep.values()}
    for file in folder.iterdir():
        if ART.fullmatch(file.name) and file.name not in referenced and file.stat().st_mtime<now-2*DAY:
            file.unlink()
    return any(cache.get(k,{}).get('expires',0)<=now and
               _retry.get(k.split(':',1)[0],0)<=time.monotonic() for k in keys)


def worker(data,stop,busy=lambda:False):
    """Defer online work while the dongle serves a TV client."""
    delay = 5
    while not stop.wait(delay):
        try:
            delay = 10 if refresh(data,stop,busy=busy) else 300
        except Exception as error:
            logging.info('Postponing guide artwork update: %s',type(error).__name__)
            delay = 300
