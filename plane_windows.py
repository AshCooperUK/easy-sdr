"""Native Windows and macOS ADS-B worker using the installed RTL-SDR library."""
import sys
import json
import os
from pathlib import Path
import time
import numpy as np

ROOT=Path(__file__).resolve().parent
for location in [ROOT/'.runtime'/'pymodes.whl',ROOT/'pymodes.whl',Path(sys.executable).parent/'pymodes.whl']:
    if location.is_file():
        sys.path.insert(0,str(location))
        break


class Receiver:
    def __init__(self):
        from pyModeS import PipeDecoder
        self.decoder=PipeDecoder()
        self.squares=(np.arange(256,dtype=np.float32)-127.5)**2
        self.tail=np.zeros(239,dtype=np.float32)
        self.traffic={}
        self.messages=0

    def consume(self,block):
        # 2 MS/s, one power sample per half-bit. Keep the last frame across reads.
        iq=np.frombuffer(block,dtype=np.uint8)
        p=self.squares[iq]
        power=np.concatenate([self.tail,p[::2]+p[1::2]])
        self.tail=power[-239:].copy()
        n=len(power)-239
        def at(k):return power[k:k+n]
        # Narrow to plausible preambles before evaluating the 112 data bits.
        hi=np.minimum(np.minimum(at(0),at(2)),np.minimum(at(7),at(9)))
        candidate=np.flatnonzero((hi>at(1)*1.5)&(hi>at(5)*1.5)&(hi>at(12)*1.5)&(hi>at(14)*1.5))
        if not len(candidate):return
        mask=np.ones(len(candidate),bool)
        for k in (3,4,6,8,10,11,13,15):
            mask &= power[candidate+k]<hi[candidate]
        pos=candidate[mask]
        if not len(pos):return
        frames=np.lib.stride_tricks.sliding_window_view(power,240)[pos,16:]
        bits=frames[:,::2]>frames[:,1::2]
        packed=np.packbits(bits,axis=1)
        now=time.monotonic()
        for row in packed[packed[:,0]>>3==17]:
            try:
                a=self.decoder.decode(row.tobytes().hex().upper(),timestamp=now)
            except ValueError:
                continue
            if not a.get('crc_valid'):continue
            self.update(a,now)

    def update(self,a,now):
        self.messages+=1
        key=a['icao']
        t=self.traffic.setdefault(key,dict(hex=key,type='adsb_icao'))
        t['_last']=now
        if a.get('latitude') is not None and a.get('longitude') is not None:
            t.update(lat=a['latitude'],lon=a['longitude'],_pos=now)

        def store(name,value):
            if value is not None:
                t[name]=value
                t['_'+name]=now

        tc=a.get('typecode')
        if tc in (3,4) and a.get('category') in range(8):
            store('category',('A' if tc==4 else 'B')+str(a['category']))
        if tc in (5,6,7,8):
            store('alt_baro','ground')
        if tc in (20,21,22):
            store('alt_geom',a.get('altitude'))
        elif tc in range(9,19):
            store('alt_baro',a.get('altitude'))
        if a.get('airspeed_type') in ('IAS','TAS'):
            store(a['airspeed_type'].lower(),a.get('airspeed'))
        for field,name in [('callsign','flight'),('groundspeed','gs'),('track','track'),
                          ('squawk','squawk'),('geo_minus_baro','difference'),
                          ('vertical_rate','geom_rate' if a.get('vr_source')=='GNSS' else 'baro_rate'),
                          ('baro_pressure_setting','nav_qnh'),('selected_heading','nav_heading'),
                          ('selected_altitude','nav_altitude_fms' if a.get('selected_altitude_source')=='FMS' else 'nav_altitude_mcp')]:
            store(name,a.get(field))

    def snapshot(self):
        now=time.monotonic()
        rows=[]
        for k,t in list(self.traffic.items()):
            if now-t['_last']>60:
                del self.traffic[k]
                continue
            row={key:value for key,value in t.items() if not key.startswith('_') and
                 (key in ('flight','hex') or now-t.get('_'+key,now)<45)}
            diff=row.pop('difference',None)
            if (isinstance(row.get('alt_baro'),(int,float)) and diff is not None
                    and now-t['_difference']<10 and now-t['_alt_baro']<10
                    and t.get('_alt_geom',-1)<t['_difference']):
                row['alt_geom']=row['alt_baro']+diff
            row['seen']=now-t['_last']
            if '_pos' in t:row['seen_pos']=now-t['_pos']
            rows.append(row)
        return dict(messages=self.messages,aircraft=rows)


def run(index,folder):
    from rtlsdr import RtlSdr
    receiver=Receiver()
    device=RtlSdr(device_index=index)
    try:
        device.sample_rate=2_000_000
        device.center_freq=1_090_000_000
        device.gain='auto'
        next_write=0
        while True:
            receiver.consume(device.read_bytes(262144))
            if time.monotonic()>=next_write:
                tmp=folder/'aircraft.tmp'
                tmp.write_text(json.dumps(receiver.snapshot()),encoding='utf8')
                try:os.replace(tmp,folder/'aircraft.json')
                except PermissionError:continue
                next_write=time.monotonic()+.9
    finally:
        device.close()


if __name__=='__main__':
    run(int(sys.argv[1]),Path(sys.argv[2]))
