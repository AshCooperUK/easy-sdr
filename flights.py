"""Optional plane lookups. Only the selected flight or requested postcode goes out."""
from pathlib import Path
from functools import lru_cache
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from websockets.exceptions import ConnectionClosed
import zipfile
import base64, bisect, gzip, http.client, json, math, os, re, tempfile, threading, time

ROOT=Path(__file__).resolve().parent
errors=(ValueError,TypeError,OSError,IndexError,KeyError,AttributeError,http.client.HTTPException)
def get(url,limit=512000,png=False):
    with urlopen(Request(url,headers={'User-Agent':'Easy-SDR Plane/1.3','Accept-Encoding':'gzip'}),timeout=6) as r:
        body=r.read(limit+1)
        if body.startswith(b'\x1f\x8b'):
            import io
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as f:body=f.read(limit+1)
        if len(body)>limit:raise ValueError
        return body if png else json.loads(body)

@lru_cache(maxsize=1)
def database():
    with gzip.open(ROOT/'airframes.gz') as f:return f.read()

@lru_cache(maxsize=50000)
def airframe(addr):
    data=database()
    key=addr.encode()
    i=bisect.bisect_left(range(len(data)//11),key,key=lambda j:data[j*11:j*11+6])*11
    if data[i:i+6]==key:return data[i+6:i+10].decode().strip(),data[i+10]==77
    return '',False

def squawk(value):
    if type(value) is int and 0<=value<=7777:
        value=str(value).zfill(4)
    if isinstance(value,str) and re.fullmatch('[0-7]{4}',value):
        return value

def identify(a,raw=None):
    code,mil=airframe(a['id'])
    raw=raw or {}
    # Keep unknown distinct from a known record with its military bit clear.
    flags=raw.get('dbFlags')
    if code or (type(flags) is int and flags>=0):
        a['mil']=bool(mil or (type(flags) is int and flags>=0 and flags&1))
    if re.fullmatch('[A-Z0-9]{1,4}',str(raw.get('t') or '')):code=raw['t']
    if code:a['type']=code
    if re.fullmatch('[AB][0-7]',str(raw.get('category',''))):a['category']=raw['category']
    if raw.get('r'):a['reg']=str(raw['r'])[:12]
    return a

def world_rows(data):
    stamp=data['time']
    def unit(v,scale):
        if type(v) in (int,float) and math.isfinite(v):return round(v*scale)
    for s in data['states'] or ():
        if len(s)<12 or not re.fullmatch('[a-fA-F0-9]{6}',str(s[0])):continue
        if any(type(s[i]) not in (int,float) for i in (3,5,6)):continue
        if not -85<=s[6]<=85 or not -180<=s[5]<=180 or not -15<=stamp-s[3]<=180:continue
        a=dict(id=s[0].upper(),flight=str(s[1] or '').strip()[:10],pos=[s[6],s[5]],age=max(0,stamp-s[3]),
               alt='ground' if s[8] else unit(s[7],3.28084),speed=unit(s[9],1.943844),track=unit(s[10],1),climb=unit(s[11],196.85))
        if len(s)>17 and type(s[17])==int and 2<=s[17]<=8:a['category']='A'+str(s[17]-1)
        if len(s)>14 and (code:=squawk(s[14])):a['squawk']=code
        if len(s)>13 and (geo:=unit(s[13],3.28084)) is not None and -2000<=geo<=100000:
            a['alt_geom']=geo
            if a['alt'] is None:a.update(alt=geo,geometric=True)
        if len(s)>16 and type(s[16]) is int and 0<=s[16]<=3:
            a['source']=('ADS-B','ASTERIX','MLAT','FLARM')[s[16]]
        yield identify(a)

world_lock=threading.Lock()
world_result={}
next_world=0
def world():
    global next_world,world_result
    with world_lock:
        now=time.monotonic()
        if now>=next_world:
            delay=120
            try:
                d=get('https://opensky-network.org/api/states/all?extended=1',16000000)
                if abs(time.time()-d['time'])>90:raise ValueError
                world_result=dict(status='online',world=True,stamp=d['time'],aircraft=list(world_rows(d)))
            except HTTPError as exc:
                delay=600
                if exc.code==429:
                    wait=exc.headers.get('X-Rate-Limit-Retry-After-Seconds',exc.headers.get('Retry-After',''))
                    delay=max(600,int(wait)) if wait.isdigit() and len(wait)<8 else 3600
                world_result=dict(status='limit' if exc.code==429 else 'unavailable',world=True)
            except errors:world_result=dict(status='unavailable',world=True)
            next_world=now+delay
        return dict(world_result,retry=max(5,math.ceil(next_world-time.monotonic())))

@lru_cache(maxsize=1)
def airports():
    with gzip.open(ROOT/'airports.json.gz') as f:return json.load(f)
@lru_cache(maxsize=1024)
def lookup(url,period):
    try:return get(url)
    except errors:return {}
def fetch(url):
    return lookup(url,int(time.time()//1800))

@lru_cache(maxsize=160)
def logo(code,period):
    if not re.fullmatch('[A-Z0-9]{2}',code):return None
    try:
        b=get('https://images.kiwi.com/airlines/64/'+code+'.png',50000,True)
        if b.startswith(b'\x89PNG\r\n\x1a\n'):return base64.b64encode(b).decode()
    except errors:pass

@lru_cache(maxsize=5)
def register_page(prefix):
    with zipfile.ZipFile(ROOT/'registry.zip') as archive:
        return json.loads(archive.read(prefix))

def register(addr):
    if not re.fullmatch('[A-F0-9]{6}',addr):raise ValueError
    try:
        reg,serial,year,code,engines=register_page(addr[:2])[addr]
    except (OSError,KeyError,ValueError,zipfile.BadZipFile):
        return {}
    return dict(reg=reg,serial=serial,year=year,code=code,engines=engines)

def aircraft_photo(addr):
    """Look up one selected transponder. Cache metadata only via fetch()."""
    if not isinstance(addr,str) or not re.fullmatch('[A-F0-9]{6}',addr) or addr=='000000':
        return {}
    try:
        result=fetch('https://airport-data.com/api/ac_thumb.json?m='+addr)
        if result.get('status')!=200:return {}
        photo=result['data'][0]
        image,link,author=photo['image'],photo['link'],photo['photographer'].strip()
        if (not re.fullmatch(r'https://airport-data\.com/images/aircraft/thumbnails/\d{3}/\d{3}/\d{1,12}\.jpg',image)
                or not re.fullmatch(r'https://airport-data\.com/aircraft/photo/\d{1,12}',link)
                or not author or len(author)>100):
            return {}
        return dict(image=image,link=link,author=author)
    except errors:
        return {}

def details(addr,call):
    if not re.fullmatch('[A-F0-9]{6}',addr) or not re.fullmatch('[A-Z0-9]{0,10}',call):raise ValueError
    out={}
    frame=fetch('https://hexdb.io/api/v1/aircraft/'+addr)
    if frame.get('Type'):
        out.update(model=' '.join(filter(None,[frame.get('Manufacturer'),frame.get('Type')])),reg=frame.get('Registration'))
    else:
        a=fetch('https://api.adsbdb.com/v0/aircraft/'+addr).get('response')
        if isinstance(a,dict) and (a:=a.get('aircraft')):
            out.update(model=' '.join(filter(None,[a.get('manufacturer'),a.get('type')])),reg=a.get('registration'))
    if not re.fullmatch('[A-Z]{3}[0-9][A-Z0-9]*',call):return out
    route=fetch('https://hexdb.io/api/v1/route/icao/'+call)
    codes=str(route.get('route','')).split('-')
    routes=[]
    def candidate(pair,source):
        if len(pair)==2 and all(c in airports() for c in pair) and pair[0]!=pair[1]:
            routes.append(dict(ports=[airports()[c] for c in pair],source=source))
    # Airport-published regular sectors. Always cross-check against the current fix.
    # https://www.airport-mia.com/miami-flight-status?departure=QR8140
    sectors={'QTR8140':('KMIA','OTHH')}
    if call in sectors:candidate(sectors[call],'Miami airport listing')
    if len(codes)==2:candidate(codes,'HexDB')
    a=fetch('https://api.adsbdb.com/v0/callsign/'+call).get('response')
    if isinstance(a,dict) and (a:=a.get('flightroute')):
        out['number']=a.get('callsign_iata')
        pair=[a[k].get('icao_code') for k in ('origin','destination')]
        candidate(pair,'ADSBdb')
    if routes:
        out.update(route=routes[0]['ports'],routes=routes)
    airline=fetch('https://api.adsbdb.com/v0/airline/'+call[:3]).get('response')
    if isinstance(airline,list):
        for op in airline:
            if op.get('icao')==call[:3]:
                out.update(airline=op.get('name'),country=op.get('country'),radio=op.get('callsign'),logo=logo(op.get('iata') or '',int(time.time()//86400)))
                break
    return out

@lru_cache(maxsize=1)
def airband_catalog():
    with gzip.open(ROOT/'airband.json.gz') as f:
        return json.load(f)

def carrier_hz(khz):
    # ICAO 8.33 kHz designators, rounded only at the receiver's 1 Hz resolution.
    block,offset=divmod(khz,25)
    return block*25000 + {0:0,5:0,10:8333,15:16667}[offset]

def nearby(point,radius=50):
    lat,lon=map(math.radians,point)
    result=[]
    for code,name,y,x,channels in airband_catalog():
        y,x=math.radians(y),math.radians(x)
        hav=math.sin((lat-y)/2)**2+math.cos(lat)*math.cos(y)*math.sin((lon-x)/2)**2
        distance=2*3440.065*math.asin(math.sqrt(min(1,hav)))
        if distance<=radius:
            result.append(dict(code=code,name=name,nm=round(distance,1),
                               channels=[[ch,label,carrier_hz(ch)] for ch,label in channels]))
    return sorted(result,key=lambda r:(r['nm'],r['name']))

station_lock=threading.Lock()
def station(root,q):
    path=root/'receiver-location.json'
    action=q['action']
    if action=='set':
        code=re.sub(' ','',q['postcode'].upper())
        if not re.fullmatch('[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}',code):raise ValueError
        data=get('https://api.postcodes.io/postcodes/'+code)['result']
        point=[data['latitude'],data['longitude']]
        if not 49<=point[0]<=61 or not -9<=point[1]<=2.5:raise ValueError
    with station_lock:
        if action=='set':
            with tempfile.NamedTemporaryFile(mode='w',dir=root,delete=False) as f:json.dump(point,f)
            os.replace(f.name,path)
        elif action=='remove':path.unlink(missing_ok=True)
        point=json.loads(path.read_text()) if path.exists() else None
    reply=dict(pos=point)
    if q.get('airband') is True:
        try:
            reply['nearby']=nearby(point) if point else []
        except errors:
            reply['nearby']=None
    return reply

slots=threading.BoundedSemaphore(5)
def session(sock,root):
    try:
        try:
            raw=sock.recv(timeout=7)
            if not isinstance(raw,str) or len(raw)>256:return
            q=json.loads(raw)
            if not slots.acquire(timeout=1):raise ValueError
            try:
                if sock.request.path=='/station':result=station(root,q)
                elif sock.request.path=='/vessel-photo':
                    from boat import vessel_photo
                    result=vessel_photo(q['id'],q.get('imo'))
                elif q.get('local') is True:result=register(q['id'])
                elif q.get('photo') is True:result=aircraft_photo(q['id'])
                else:result=details(q['id'],q['call'])
            finally:slots.release()
        except errors:result={'error':True}
        sock.send(json.dumps(result))
    except ConnectionClosed:pass
