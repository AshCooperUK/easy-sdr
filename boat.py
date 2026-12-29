"""Receive both AIS channels locally or read a bounded Open Waters snapshot."""
from datetime import datetime
import http.client
import sys
from pathlib import Path
import json
import math
import re
import subprocess
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from websockets.exceptions import ConnectionClosed
import plane
from plane import number

MAX_AGE=900

def clean(value,size=40):
    if not isinstance(value,str):return ''
    return ' '.join(value.replace('@',' ').split())[:size]

def identity(raw):
    mmsi=str(raw.get('mmsi',''))
    if re.fullmatch('[2-7][0-9]{8}',mmsi):return mmsi

def vessel_photo(mmsi,imo=None):
    """Only accept a photo published for the selected MMSI, never a related ship."""
    if not isinstance(mmsi,str) or identity({'mmsi':mmsi})!=mmsi:
        return {}
    if imo is not None and (type(imo) is not int or not 1000000<=imo<=9999999):
        return {}
    from flights import fetch
    base='https://openvesselphotos.org/v1/mmsi/'+mmsi
    try:
        record=fetch(base)
        if record.get('mmsi')!=mmsi:return {}
        reported=(record.get('wikidata') or {}).get('imo')
        if imo and reported and str(imo)!=str(reported):return {}
        for photo in record.get('photos') or []:
            n=photo.get('n')
            if type(n) is not int or not 1<=n<=9999:continue
            image=base+'/photos/'+str(n)+'.jpg'
            if (photo.get('urls') or {}).get('mmsi')!=image:continue
            credit=photo.get('attribution')
            if not isinstance(credit,str) or not 0<len(credit.strip())<=300:continue
            source=photo.get('source')
            if not isinstance(source,str) or not source.startswith('https://commons.wikimedia.org/wiki/File:'):
                source=image
            return dict(image=image+'?size=800',link=source,credit=credit.strip())
    except (ValueError,TypeError,AttributeError,OSError,http.client.HTTPException):
        pass
    return {}

def fields(r,local):
    # AIS reserves 511, 3600 and 1023 for unavailable heading, COG and SOG.
    info=dict(name=clean(r.get('shipname' if local else 'name')),
              type=number(r.get('shiptype' if local else 'type'),1,99),
              call=clean(r.get('callsign'),12),imo=number(r.get('imo'),1000000,9999999),
              dest=clean(r.get('destination')),flag=clean(r.get('country_code' if local else 'flag'),2),
              draught=number(r.get('draught'),.1,25.5))
    for key,first,last in [('length','to_bow','to_stern'),('beam','to_port','to_starboard')]:
        a,b=(number(r.get(k),0,511) for k in (first,last))
        info[key]=number(r.get(key),.1,1022) or (a+b if a and b else None)
    eta=clean(r.get('eta'),18)
    if local and all(type(r.get(k)) is int for k in ['month','day','hour','minute']):
        eta='{month:02}-{day:02} {hour:02}:{minute:02}'.format(**r)
    if re.fullmatch(r'(0[1-9]|1[012])-(0[1-9]|[12][0-9]|3[01]) ([01][0-9]|2[0-3]):[0-5][0-9]',eta):
        info['eta']=eta
    return {k:v for k,v in info.items() if v}

def position(r,lat,lon,stamp,local):
    if number(lat,-85,85) is None or number(lon,-180,180) is None:return {}
    return dict(pos=[lat,lon],stamp=stamp,
        course=number(r.get('course' if local else 'cog'),0,359.99),
        heading=number(r.get('heading'),0,359),
        speed=number(r.get('speed' if local else 'sog'),0,102.2),
        nav=number(r.get('status' if local else 'nav_status'),0,14))

class Reports:
    def __init__(self):
        self.lock=threading.Lock()
        self.ships={}
        self.messages=0

    def ingest(self,r,now):
        if not isinstance(r,dict) or r.get('type') not in (1,2,3,5,18,19,24,27):return
        key=identity(r)
        if not key:return
        info=fields(r,True)
        pos=position(r,r.get('lat'),r.get('lon'),now,True)
        with self.lock:
            self.messages+=1
            if key not in self.ships and len(self.ships)>=4096:
                del self.ships[next(iter(self.ships))]
            item=self.ships.setdefault(key,dict(id=key))
            item.update(info,seen=now)
            if pos:item.update(pos,channel=clean(r.get('channel'),1))

    def reader(self,pipe):
        with pipe:
            for line in pipe:
                try:self.ingest(json.loads(line),time.time())
                except (TypeError,ValueError,OverflowError):continue

    def result(self,now):
        with self.lock:
            self.ships={k:r for k,r in self.ships.items() if now-r['seen']<3600}
            rows=[r.copy() for r in self.ships.values() if 'stamp' in r and now-r['stamp']<MAX_AGE]
            return dict(messages=self.messages,vessels=rows,stamp=now)

def decoder():
    if sys.platform=='win32':
        return str(Path(__file__).resolve().parent/'.runtime'/'aiscatcher'/'AIS-catcher.exe')
    return 'AIS-catcher'

class Tracker(plane.Tracker):
    owner='boat'
    def start(self,index,stack,hub):
        self.reports=Reports()
        proc=subprocess.Popen([decoder(),'-d:'+str(index),'-c','AB','-o','5','-M','DT'],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        worker=threading.Thread(target=self.reports.reader,args=(proc.stdout,),daemon=True)
        stack.callback(worker.join,2)
        stack.callback(plane.terminate,proc)
        worker.start()
        self.worker=worker
        return proc

    def read(self,now):
        if not self.worker.is_alive():raise OSError('AIS stream ended')
        return dict(status='live',device=self.index+1,**self.reports.result(time.time()))

def vessels(data,now):
    rows={}
    for f in data.get('features',[]):
        try:
            r=f['properties']
            key=identity(r)
            if not key or r.get('kind','vessel')!='vessel':continue
            stamp=datetime.fromisoformat(r['position_at'].replace('Z','+00:00')).timestamp()
            if not -20<=now-stamp<MAX_AGE:continue
            lon,lat=f['geometry']['coordinates']
            pos=position(r,lat,lon,min(now,stamp),False)
            if not pos or key in rows and rows[key]['stamp']>=stamp:continue
            rows[key]=dict(id=key,**pos,**fields(r,False))
        except (TypeError,ValueError,AttributeError,KeyError,OverflowError):continue
    credits=data.get('attribution',{})
    return dict(status='online',stamp=now,vessels=list(rows.values()),credits=list(dict.fromkeys(
        clean(v,500) for v in credits.values() if isinstance(v,str))) if isinstance(credits,dict) else [])

class Online:
    """Share anonymous area requests across clients. Never publish local messages."""
    def __init__(self):
        self.lock=threading.Lock()
        self.cache={}
        self.next=0
    def lookup(self,box):
        if not isinstance(box,list) or len(box)!=4:raise ValueError
        if any(number(v,-180,180) is None for v in box):raise ValueError
        area=tuple(round(v,2) for v in box)
        s,w,n,e=area
        if not (-85<=s<n<=85 and w<e and (n-s)*(e-w)<=100):raise ValueError
        with self.lock:
            now=time.monotonic()
            self.cache={k:v for k,v in self.cache.items() if now-v[0]<18}
            if area in self.cache:return self.cache[area][1]
            if now<self.next:return dict(status='delay',retry=math.ceil(self.next-now))
            self.next=now+3.5
            url='https://ais.openwaters.io/v1/vessels?kind=vessel&max_age=15m&bbox='+','.join(map(str,area))
            request=Request(url,headers={'User-Agent':'Easy-SDR/1.3 (https://github.com/AshCooperUK/easy-sdr)'})
            try:
                with urlopen(request,timeout=7) as r:
                    data=json.loads(r.read(4000000))
                result=vessels(data,time.time())
            except HTTPError as exc:
                if exc.code!=429:raise
                self.next=now+90
                return dict(status='limit',retry=90)
            self.cache[area]=(now,result)
            return result

    def session(self,socket):
        try:
            raw=socket.recv(timeout=6)
            if not isinstance(raw,str) or len(raw)>160:return
            result=self.lookup(json.loads(raw))
        except ConnectionClosed:return
        except (OSError,ValueError,KeyError,TypeError,OverflowError,AttributeError,http.client.HTTPException):
            result=dict(status='unavailable')
        try:socket.send(json.dumps(result,separators=(',',':')))
        except ConnectionClosed:pass
