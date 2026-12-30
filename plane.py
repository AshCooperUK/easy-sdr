"""One local ADS-B decoder shared by all open plane displays."""
from contextlib import ExitStack
import sys, flights
import json
import logging
import os
import http.client
from urllib.error import HTTPError
from urllib.request import Request,urlopen
import math
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import iptv
from websockets.exceptions import ConnectionClosed


def number(value, low, high):
    if type(value) in (int,float) and low <= value <= high and math.isfinite(value):
        return value


def traffic(data):
    rows=[]
    for raw in data['aircraft']:
        if not isinstance(raw,dict):
            continue
        addr=str(raw.get('hex','')).upper()
        seen=number(raw.get('seen'),0,60)
        if seen is None or not re.fullmatch(r'~?[A-F0-9]{6}',addr):
            continue
        flight=re.sub('[^A-Z0-9 -]','',str(raw.get('flight') or '').upper()).strip()[:8]
        alt=raw.get('alt_baro')
        if alt!='ground':alt=number(alt,-2000,100000)
        row=dict(id=addr,flight=flight,seen=round(seen,1),
                 alt='ground' if alt=='ground' else number(alt,-2000,100000),
                 speed=number(raw.get('gs'),0,2500),track=number(raw.get('track',raw.get('calc_track')),0,360),
                 climb=number(raw.get('baro_rate',raw.get('geom_rate')),-30000,30000))
        # Preserve the two altitude references separately, including a reported zero.
        for field,low,high in (
            ('alt_geom',-2000,100000),('geom_rate',-30000,30000),
            ('ias',0,2500),('tas',0,2500),('mach',0,5),
            ('wd',0,360),('ws',0,400),('oat',-120,80),('tat',-120,200),
            ('mag_heading',0,360),('true_heading',0,360),('roll',-180,180),
            ('nav_qnh',800,1100),('nav_altitude_mcp',-2000,100000),
            ('nav_altitude_fms',-2000,100000),('nav_heading',0,360)):
            val=number(raw.get(field),low,high)
            if val is not None:row[field]=val
        if alt is None and 'alt_geom' in row:
            row.update(alt=row['alt_geom'],geometric=True)
        kind=str(raw.get('type',''))
        mlat=raw.get('mlat')
        if kind=='mlat' or isinstance(mlat,list) and ('lat' in mlat or 'lon' in mlat):row['source']='MLAT'
        elif kind.startswith('adsb_'):row['source']='ADS-B'
        elif kind.startswith('tisb_'):row['source']='TIS-B'
        elif kind.startswith('adsr_'):row['source']='ADS-R'
        elif kind in ('mode_s','mode_ac','adsb','adsc'):row['source']={'mode_s':'Mode S','mode_ac':'Mode A/C','adsb':'ADS-B','adsc':'ADS-C'}[kind]
        age=number(raw.get('seen_pos'),0,30)
        lat,lon=number(raw.get('lat'),-85,85),number(raw.get('lon'),-180,180)
        if age is not None and lat is not None and lon is not None:
            row.update(pos=[lat,lon],age=round(age,1))
        if code:=flights.squawk(raw.get('squawk')):row['squawk']=code
        if number(raw.get('rssi'),-100,0) is not None:row['rssi']=raw['rssi']
        rows.append(flights.identify(row,raw))
    return rows


def decoder(index,folder):
    if sys.platform in ('win32','darwin'):
        return subprocess.Popen([sys.executable,str(Path(__file__).with_name('plane_windows.py')),str(index),str(folder)],
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    # No network receiver, provider account, remote feed or persistent flight log.
    return subprocess.Popen(['readsb','--device-type','rtlsdr','--device',str(index),
                             '--gain','58','--quiet','--write-json',str(folder),'--write-json-every','1'],
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def terminate(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


class Tracker:
    owner='plane'
    def __init__(self,sharing):
        self.sharing=sharing
        self.lock=threading.Lock()
        self.clients=0
        self.peers={}
        self.use=None
        self.stopped=False
        self.proc=None
        self.retry=0

    def release(self):
        if self.proc is not None:
            self.proc=None
            self.use=None
            self.resources.close()

    def acquire(self,hub):
        with hub.lock:
            count=hub.count()
            hub.assignments.detect(count)
            indexes=list(hub.assignments.candidates(self.owner,service='web'))
            if not indexes:
                return 'reserved' if count else 'missing'
            for i in indexes:
                radio=hub.device(i)
                if i in hub.priority or i in hub.feeds or i in hub.scans or radio.tv_active or radio.tabs:
                    continue
                # Reserve under the allocator's lock, including the USB close boundary.
                with ExitStack() as stack:
                    stack.enter_context(radio.exclusive(self.owner))
                    proc=self.start(i,stack,hub)
                    self.index=i
                    self.started=time.monotonic()
                    self.resources=stack.pop_all()
                    self.proc=proc
                    self.use=getattr(radio,'cancel_use',None)
                    self.update_peers()
                    return 'starting'
            return 'busy'

    def start(self,index,stack,hub):
        work='/dev/shm' if os.access('/dev/shm',os.W_OK) else hub.data
        folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='easy-plane-',dir=work))
        proc=decoder(index,folder)
        stack.callback(terminate,proc)
        self.path=Path(folder)/'aircraft.json'
        return proc

    def sample(self):
        hub=self.sharing.hub
        now=time.monotonic()
        if self.stopped:
            return dict(status='stopped')
        if now<self.retry:
            return dict(status='error')
        if self.proc is None:
            return dict(status=self.acquire(hub))
        with hub.lock:
            hub.assignments.detect(hub.count())
            cancel=getattr(hub.device(self.index),'cancel_use',None)
            if cancel is not None and cancel.is_set() is True:
                self.release()
                self.stopped=True
                return dict(status='stopped')
            if self.index in hub.priority or self.index not in hub.assignments.candidates(self.owner,service='web'):
                self.release()
                return dict(status='starting')
        if self.proc.poll() is not None:
            raise OSError('Decoder exited')
        return self.read(now)

    def read(self,now):
        try:
            age=time.time()-self.path.stat().st_mtime
            if age>6:
                raise OSError('ADS-B decoder stalled')
            data=json.loads(self.path.read_bytes())
        except FileNotFoundError:
            if now-self.started<10:
                return dict(status='starting')
            raise
        return dict(status='live',device=self.index+1,messages=data.get('messages',0),
                    aircraft=traffic(data))

    def snapshot(self):
        with self.lock:
            try:
                return self.sample()
            except (OSError,ValueError,KeyError,TypeError,iptv.Busy) as exc:
                logging.warning('%s mode: %s',self.owner,exc)
                self.release()
                self.retry=time.monotonic()+5
                return dict(status='error')

    def update_peers(self):
        if self.use is not None:
            self.use.clients=tuple(self.peers.values())

    def session(self,socket):
        with self.lock:
            self.clients+=1
            self.peers[id(socket)]=getattr(socket,'client_ip','')
            self.update_peers()
        try:
            while True:
                socket.send(json.dumps(self.snapshot(),separators=(',',':')))
                try:
                    socket.recv(timeout=1)
                    return  # read-only subscription
                except TimeoutError:
                    pass
        except ConnectionClosed:
            pass
        finally:
            with self.lock:
                self.clients-=1
                self.peers.pop(id(socket),None)
                self.update_peers()
                if not self.clients:
                    self.release()
                    self.retry=0
                    self.stopped=False


class Online:
    """Optional adsb.lol radius lookup, shared between viewers of the same area."""
    def __init__(self):
        self.lock=threading.Lock()
        self.cache={}
        self.next_request=0
        self.blocked=0

    def lookup(self,lat,lon):
        if number(lat,-85,85) is None or number(lon,-180,180) is None:
            raise ValueError
        centre=(round(lat,1),round(lon,1))
        with self.lock:
            now=time.monotonic()
            self.cache={k:v for k,v in self.cache.items() if now-v[0]<19}
            if centre in self.cache:
                return self.cache[centre][1]
            if now<self.blocked:
                return dict(status='limit',retry=int(self.blocked-now)+1)
            if now<self.next_request:
                return dict(status='delay',retry=2)
            self.next_request=now+1.2
            req=Request('https://api.adsb.lol/v2/point/%.1f/%.1f/85'%centre,
                        headers={'User-Agent':'Easy-SDR Plane mode/1.0','Accept':'application/json'})
            try:
                with urlopen(req,timeout=5) as res:
                    data=json.loads(res.read(4_000_000))
                stamp=float(data['now'])
                if stamp>1e11:
                    stamp/=1000
                if not math.isfinite(stamp) or abs(time.time()-stamp)>35:
                    return dict(status='delayed')
                result=dict(status='online',aircraft=traffic(dict(aircraft=data['ac'])),stamp=stamp)
                self.cache[centre]=(now,result)
                return result
            except HTTPError as exc:
                if exc.code==429:
                    value=exc.headers.get('Retry-After','')
                    delay=int(value) if value.isdecimal() and len(value)<9 else 600
                    self.blocked=now+max(delay,60)
                    return dict(status='limit',retry=max(delay,60))
                raise

    def session(self,socket):
        try:
            raw=socket.recv(timeout=6)
            if not isinstance(raw,str) or len(raw)>128:
                return
            point=json.loads(raw)
            result=flights.world() if point.get('world') is True else self.lookup(point['lat'],point['lon'])
        except ConnectionClosed:
            return
        except (OSError,ValueError,KeyError,TypeError,OverflowError,http.client.HTTPException):
            result=dict(status='unavailable')
        try:
            socket.send(json.dumps(result,separators=(',',':')))
        except ConnectionClosed:
            pass
