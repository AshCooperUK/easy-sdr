"""UK DVB-T through the RTL2832U's transport stream mode, using the same USB driver."""
import contextlib
from functools import lru_cache
import math
from pathlib import Path
import json
import logging
import re
import queue
from reception import Reception, AUTO, LOW
import os
import shutil
import subprocess
import threading
import time

# UK UHF channels 21-48. Centres are in Hz, each multiplex is 8 MHz wide.
FREQUENCIES = tuple(range(474_000_000,691_000_000,8_000_000))
GUIDE_WRITE = threading.Lock()


def word(b, i):
    return (b[i]<<8) | b[i+1]


def valid_crc(section):
    crc = 0xffffffff
    for x in section:
        crc ^= x<<24
        for _ in range(8):
            crc = ((crc<<1) ^ (0x04c11db7 if crc>>31 else 0)) & 0xffffffff
    return crc == 0


def descriptors(data):
    i = 0
    while i+2 <= len(data):
        tag, size = data[i:i+2]
        i += 2
        if i+size > len(data):
            return
        yield tag, data[i:i+size]
        i += size


def label(raw):
    if raw.startswith(b'\x15'):
        text = raw[1:].decode('utf8','replace')
    else:
        if raw.startswith(b'\x10'):
            raw = raw[3:]
        text = raw.decode('latin1')
    return ' '.join(''.join(c for c in text if c.isprintable()).split())[:64]


class Directory:
    """Assemble DVB tables across USB reads. Only list clear, active TV services."""
    pids = (0,16,17)

    def __init__(self):
        self.tail = b''
        self.parts = {}
        self.tables = set()
        self.ts = None
        self.names = {}
        self.numbers = {}
        self.programs = {}
        self.video = set()

    def section(self, pid, b):
        key = (pid,b[:8])
        if key in self.tables or not b[5]&1 or not valid_crc(b):
            return
        self.tables.add(key)
        table, ident = b[0],word(b,3)
        b = b[:-4]
        if pid==0 and table==0:  # PAT
            self.ts = ident
            for i in range(8,len(b)-3,4):
                if word(b,i):
                    self.programs[word(b,i+2)&8191] = word(b,i)
        elif table==2 and self.programs.get(pid)==ident and len(b)>=12:  # PMT
            i = 12+(word(b,10)&4095)
            while i+5<=len(b):
                if b[i] in (1,2,0x1b,0x24):
                    self.video.add(ident)
                i += 5+(word(b,i+3)&4095)
        elif pid==17 and table==0x42:  # SDT actual
            i = 11
            while i+5<=len(b):
                sid = word(b,i)
                end = i+5+(word(b,i+3)&4095)
                if not (b[i+3]&0x10):
                    for tag,d in descriptors(b[i+5:end]):
                        if tag==0x48 and len(d)>=3:
                            n = 2+d[1]
                            if n<len(d):
                                name = label(d[n+1:n+1+d[n]])
                                if name:
                                    self.names[ident,sid] = name
                i = end
        elif pid==16 and table==0x40 and len(b)>=10:  # NIT actual
            i = 12+(word(b,8)&4095)
            while i+6<=len(b):
                ts = word(b,i)
                end = i+6+(word(b,i+4)&4095)
                for tag,d in descriptors(b[i+6:end]):
                    if tag==0x83:
                        for j in range(0,len(d)-3,4):
                            number = word(d,j+2)&1023
                            if number and d[j+2]&128:
                                self.numbers[ts,word(d,j)] = number
                i = end

    def push(self, pid, data):
        part = self.parts.setdefault(pid,bytearray())
        part.extend(data)
        while len(part)>=3:
            if part[0]==255:
                part.clear()
                break
            size = 3+(word(part,1)&4095)
            if size<12:
                part.clear()
                break
            if size>len(part):
                break
            self.section(pid,bytes(part[:size]))
            del part[:size]

    def feed(self, data):
        data = self.tail+data
        i = 0
        while i+188<=len(data):
            if data[i]!=71:
                i += 1
                continue
            p = i
            i += 188
            pid = word(data,p+1)&8191
            if pid not in self.pids and pid not in self.programs:
                continue
            if data[p+1]&128 or not data[p+3]&16:
                continue
            pos = p+4
            if data[p+3]&32:
                pos += data[pos]+1
            if pos>=i:
                continue
            if data[p+1]&64:
                start = pos+1+data[pos]
                if start>i:
                    continue
                if self.parts.get(pid):
                    self.push(pid,data[pos+1:start])
                self.parts[pid] = bytearray()
                self.push(pid,data[start:i])
            elif self.parts.get(pid):
                self.push(pid,data[pos:i])
        self.tail = data[i:]

    def services(self, hz):
        return [dict(name=self.names[self.ts,sid],hz=hz,sid=sid,
                     number=self.numbers.get((self.ts,sid)))
                for sid in sorted(self.video) if (self.ts,sid) in self.names]


def dvb_seconds(data, clock=False):
    """Decode the three BCD fields used for both start times and durations."""
    if len(data)!=3 or any(x>>4>9 or x&15>9 for x in data):
        return None
    hour, minute, second = ((x>>4)*10+(x&15) for x in data)
    if minute>=60 or second>=60 or (clock and hour>=24):
        return None
    return hour*3600 + minute*60 + second


def event_text(raw):
    if not raw or raw[0]==0x1f:
        return ''
    if raw[0]==0x11:
        text = raw[1:].decode('utf-16-be','replace')
    elif raw[0]==0x15:
        text = raw[1:].decode('utf8','replace')
    elif raw[0] in (0x10,0x01,0x05,0x0b):
        text = raw[3 if raw[0]==0x10 else 1:].decode('latin1')
    elif raw[0]>=32:
        text = raw.decode('latin1')
    else:
        return ''
    return ' '.join(''.join(c for c in text if c.isprintable()).split())


GENRES = ('','Movie / Drama','News','Entertainment','Sports','Children',
          'Music','Arts','Current affairs','Education','Lifestyle','Special')


def film_year(title,info):
    desc = info.get('desc','')
    if info.get('episode'):
        return
    # BBC appends [year], Channel 4 often prefixes (year), ITV uses ", year."
    year = re.search(r'[\[(]((?:19|20)\d{2})[\])]|,\s*((?:19|20)\d{2})\.',desc)
    if year and (info.get('genre')=='Movie / Drama' or desc.startswith('(')
                 or re.search(r'\bfilm\b|\bstarring\b',desc,re.I)):
        info['year'] = year[1] or year[2]
    # Distinguish the RSC production from other screen adaptations.
    elif title=='Hamlet' and 'David Tennant' in desc and 'Patrick Stewart' in desc:
        info['year'] = '2009'


def event_info(data):
    """DVB short/extended event, genre and UK minimum-age descriptors."""
    title,desc,language = '','',''
    extended,info = {},{}
    for tag,d in descriptors(data):
        if tag==0x4d and len(d)>=5:
            pos = 4+d[3]
            if pos>=len(d) or pos+1+d[pos]>len(d):
                continue
            name = event_text(d[4:pos])
            if name and (not title or d[:3]==b'eng'):
                title,language = name[:160],bytes(d[:3])
                desc = event_text(d[pos+1:pos+1+d[pos]])
        elif tag==0x4e and len(d)>=6:
            pos = 5+d[4]
            if pos<len(d) and pos+1+d[pos]<=len(d):
                extended.setdefault(bytes(d[1:4]),{})[d[0]>>4] = event_text(d[pos+1:pos+1+d[pos]])
        elif tag==0x54 and len(d)>=2 and 0<d[0]>>4<len(GENRES):
            info.setdefault('genre',GENRES[d[0]>>4])
        elif tag==0x55:
            for i in range(0,len(d)-3,4):
                if d[i:i+3]==b'GBR' and 1<=d[i+3]<=15:
                    info['age'] = 3+d[i+3]
    parts = extended.get(language,{})
    more = ' '.join(parts[k] for k in sorted(parts))
    if more and more!=desc:
        desc = (desc+' '+more).strip()
    if desc:
        info['desc'] = desc[:2000]
        episode = re.search(r'\bS(?:eries)?\s*(\d{1,3})\s*[,.:/-]?\s*E(?:p(?:isode)?)?\s*(\d{1,4})\b',desc,re.I)
        if episode:
            info['season'],info['episode'] = map(int,episode.groups())
        else:
            part = re.match(r'(\d{1,3})/(\d{1,3})\.\s',desc)
            if part and 0<int(part[1])<=int(part[2]):
                info['episode'] = int(part[1])
        film_year(title,info)
    return title,info


class Guide(Directory):
    """Read EIT from the same transport as playback, without retuning."""
    pids = (18,)

    def __init__(self, channels, path=None):
        super().__init__()
        self.path = path
        self.sids = {c['sid'] for c in channels}
        self.transports = {c['sid']:c.get('transport_id') for c in channels}
        self.pages = {}
        self.previous = {}
        self.cached = {}
        # Keep the existing three-field now/next protocol for the front panel.
        self.details = {}
        self.next_update = 0
        self.next_save = 0
        self.last_saved = {}
        if path:
            try:
                saved = json.loads(path.read_text(encoding='utf8'))
                if isinstance(saved,dict):
                    for sid in self.sids:
                        pair = saved.get(str(sid))
                        if isinstance(pair,list):
                            self.cached[sid] = []
                            for v in pair[:2048]:
                                if (isinstance(v,list) and len(v) in (3,4) and type(v[0]) is int
                                        and type(v[1]) is int and v[0]<v[1]
                                        and isinstance(v[2],str) and len(v[2])<=160):
                                    self.cached[sid].append(v[:3])
                                    if len(v)==4 and isinstance(v[3],dict):
                                        if 'year' not in v[3] and isinstance(v[3].get('desc'),str):
                                            film_year(v[2],v[3])
                                        self.details[sid,v[0],v[2]] = v[3]
            except (OSError,ValueError):
                pass

    def section(self, pid, b):
        # Present/following plus up to eight days of DVB schedule sections,
        # both on the current multiplex and on other Freeview multiplexes.
        if len(b)<18 or b[0] not in (0x4e,0x4f,0x50,0x51,0x60,0x61) or not b[5]&1:
            return
        sid = word(b,3)
        if sid not in self.sids or self.transports.get(sid) not in (None,word(b,8)):
            return
        key = (sid,b[0],b[6])
        if self.pages.get(key,(None,))[0]==b[-4:] or not valid_crc(b):
            return
        events = []
        i = 14
        while i+12<=len(b)-4:
            end = i+12+(word(b,i+10)&4095)
            if end>len(b)-4:
                return
            seconds = dvb_seconds(b[i+4:i+7],True)
            duration = dvb_seconds(b[i+7:i+10])
            if seconds is not None and duration and word(b,i+2)!=65535:
                start = (word(b,i+2)-40587)*86400+seconds  # MJD to Unix UTC
                title,info = event_info(b[i+12:end])
                if title:
                    if info:
                        self.details.setdefault((sid,start,title),{}).update(info)
                    events.append([start,start+duration,title])
            i = end
        self.pages[key] = (b[-4:],events)

    def snapshot(self, now):
        by_service = {}
        for (sid,table,section),(_,events) in self.pages.items():
            for item in events:
                if item[1]>now and item[0]<now+86400:
                    by_service.setdefault(sid,[]).append((table,item))
        result = {}
        for sid in self.sids:
            events = by_service.get(sid,[])
            events.extend((255,v) for v in self.cached.get(sid,[]) if v[1]>now and v[0]<now+86400)
            events.sort()
            current = next((v for _,v in events if v[0]<=now),None)
            after = current[1] if current else now+1
            following = next((v for _,v in events if v[0]>=after),None)
            if current or following:
                result[sid] = [current,following]
        return result

    def schedule(self, now):
        """XMLTV gets all received events. Prefer live now/next over stale schedules."""
        candidates = {}
        for sid,items in self.cached.items():
            candidates[sid] = {v[0]:(255,v) for v in items}
        for (sid,table,_),(_,items) in self.pages.items():
            slots = candidates.setdefault(sid,{})
            for v in items:
                if v[0] not in slots or table<slots[v[0]][0]:
                    slots[v[0]] = (table,v)
        result = {}
        for sid,slots in candidates.items():
            chosen = []
            for start,(priority,item) in sorted(slots.items()):
                if item[1]<=now or start>=now+7*86400:
                    continue
                # A late schedule change may move the whole event, including its start.
                while chosen and chosen[-1][1][1]>start and chosen[-1][0]>priority:
                    chosen.pop()
                if not chosen or chosen[-1][1][1]<=start:
                    chosen.append((priority,item))
            if chosen:
                result[sid] = [v for _,v in chosen]
        return result

    def update(self, block, publish):
        self.feed(block)
        if time.monotonic()<self.next_update:
            return
        self.next_update = time.monotonic()+1
        now = time.time()
        guide = self.snapshot(now)
        changed = guide!=self.previous
        if changed:
            self.previous = guide
            publish(guide)
        if self.path and (changed or time.monotonic()>=self.next_save):
            self.next_save = time.monotonic()+10
            self.save(now)

    def save(self, now):
        # Concurrent multiplexes each know different parts of the schedule.
        # Refresh the disk baseline before overlaying this tuner's live pages.
        with GUIDE_WRITE:
            if self.path and self.path.is_file() and self.pages:
                disk = Guide([dict(sid=sid) for sid in self.sids],self.path)
                self.cached.update(disk.cached)
                for key,value in disk.details.items():
                    self.details.setdefault(key,value)
            self._save(now)

    def _save(self, now):
        schedule = self.schedule(now)
        for sid,events in schedule.items():
            for i,event in enumerate(events):
                info = self.details.get((sid,event[0],event[2]))
                if info:
                    events[i] = [*event,dict(info)]
        if self.path and schedule!=self.last_saved:
            with contextlib.suppress(OSError):
                temp = self.path.with_suffix('.tmp')
                temp.write_text(json.dumps(schedule,ensure_ascii=False),encoding='utf8')
                temp.replace(self.path)
                self.last_saved = schedule


def refresh_guide(data, interrupted, seconds=40, device_index=0):
    """Collect EIT from saved multiplexes only. Never rescan or replace the lineup."""
    channels = load_channels(data/'freeview.json')
    if not channels or interrupted():
        return False
    from sdrnative import SDRNativeError
    class Stop:
        is_set = staticmethod(interrupted)
    path = data/'freeview-guide.json'
    received = False
    for hz in dict.fromkeys(c['hz'] for c in channels):
        if interrupted():
            return False
        guide = Guide(channels,path)
        try:
            if hasattr(interrupted,'report'):
                interrupted.report(hz)
            with tv_receiver(hz,Stop(),Reception(data,hz),device_index) as device:
                deadline = time.monotonic()+seconds
                while not interrupted() and time.monotonic()<deadline:
                    block = device.read(188*1024,timeout_ms=350)
                    if block:
                        guide.feed(block)
        except (SDRNativeError,RuntimeError):
            continue
        finally:
            if guide.pages:
                guide.save(time.time())
                received = True
    return received and not interrupted()


def tune(device, hz, first, timeout=1800):
    (device.dvbt_start if first else device.dvbt_tune)(hz,8_000_000)
    return wait_tv_lock(device, timeout)


def wait_tv_lock(device, timeout):
    from sdrnative import SDRNativeError
    try:
        return device.wait_lock(timeout)==11
    except SDRNativeError as e:
        if e.status==-12:
            return False
        raise


def inspect_mux(device, stop, seconds=3.6):
    directory = Directory()
    deadline = time.monotonic()+seconds
    while not stop.is_set() and time.monotonic()<deadline:
        chunk = device.read(188*1024,timeout_ms=350)
        if chunk:
            directory.feed(chunk)
    return directory


def supports_tv_gain(device):
    from sdrnative import TunerFamily, DemodFamily, version
    return (device.profile.demod_family==DemodFamily.RTL2832
            and device.profile.tuner_family==TunerFamily.R820T_FAMILY
            and version()=='0.1.0')


def regional_plan(data):
    """Rank UK DVB-T multiplexes locally. No postcode or coordinates leave the receiver."""
    if data is None:
        return {}
    try:
        lat,lon = json.loads((data/'receiver-location.json').read_bytes())
        if not (49<=lat<=61 and -9<=lon<=2.5):
            return {}
        return _nearby_tv(lat,lon)
    except (OSError,ValueError,TypeError,KeyError):
        return {}


@lru_cache(maxsize=8)
def _nearby_tv(lat,lon):
    # Ofcom PSB1, PSB2, COM4-6 and local TV. Distance and ERP are
    # tie-breakers for received services, never proof of actual coverage.
    sites = json.loads(Path(__file__).with_name('freeview-regions.json').read_bytes())['sites']
    results = {}
    for y,x,bbc,itv,muxes in sites:
        km = 111*math.hypot(y-lat,(x-lon)*math.cos(math.radians(lat)))
        if km>135:
            continue
        for i,mux in enumerate(muxes):
            if not mux:
                continue
            channel,kw = mux
            hz = (channel*8+306)*1000000
            score = (kw**.33)/(km+2)
            if hz in FREQUENCIES and score>results.get(hz,(0,))[0]:
                results[hz] = (score,bbc if i==0 else None,itv if i==1 else None)
    return dict(sorted(results.items(),key=lambda x:-x[1][0]))


def regional_channels(rows,plan):
    """Keep station IDs attached to guide entries when resolving LCN collisions."""
    def priority(row):
        score,bbc,itv = plan.get(row['hz'],(0,None,None))
        number = row.get('broadcast_number',row.get('number'))
        if number in (1,3):
            region = bbc if number==1 else itv
            field = 1 if number==1 else 2
            preferred = next((v[field] for v in plan.values() if v[field]),None)
            return (int(bool(region and region==preferred)),score)
        return (0,score)

    used,by_id,extra = set(),{},[]
    for original in sorted(rows,key=priority,reverse=True):
        if original['sid'] in by_id:
            continue
        row = dict(original)
        by_id[row['sid']] = row
        number = row.pop('broadcast_number',row.get('number'))
        if type(number) is int and number>0 and number not in used:
            row['number'] = number
            used.add(number)
        else:
            row['broadcast_number'] = number
            extra.append(row)
    slot = 800
    for row in extra:
        while slot in used:
            slot += 1
        row['number'] = slot
        used.add(slot)
    return sorted(by_id.values(),key=lambda r:r['number'])


def scan(stop, report, device_index=0, saved=(), data=None):
    from sdrnative import Device, DemodFamily, SDRNativeError
    numbers, found = {}, {}
    plan = regional_plan(data)
    local = set(list(plan)[:10])
    previous = {(c['hz'],c['sid']):c.get('broadcast_number',c.get('number')) for c in saved}
    known = {hz for hz,_ in previous}
    marginal = set()

    def collect(device, hz, step, profile):
        directory = inspect_mux(device,stop,5.5)
        if stop.is_set():
            return False
        quality = device.signal_quality()
        numbers.update(directory.numbers)
        services = directory.services(hz)
        if services and quality.ber:
            marginal.add(hz)
        elif services and quality.ber==0:
            marginal.discard(hz)
        for item in services:
            item['transport_id'] = directory.ts
            # Keep good tables from either gain and prefer the best transmitter.
            key = (directory.ts,item['sid'])
            score = quality.snr_db or 0
            if key not in found or score>found[key][0]:
                found[key] = (score,item)
        report(step,len(found))
        logging.info('Freeview scan %d Hz %s: %d services, SNR %s, BER %s',
                     hz,profile,len(services),quality.snr_db,quality.ber)
        return (not services or quality.fsm_stage!=11 or
                ((quality.strength_percent or 0)>=90 and
                 (quality.ber or (quality.snr_db or 0)<25)))

    with contextlib.ExitStack() as stack:
        device = None
        for step,hz in enumerate(FREQUENCIES,1):
            if stop.is_set():
                break
            report(step,len(found))
            first = device is None
            if first:
                device = stack.enter_context(Device.open(device_index))
            locked = tune(device,hz,first,4000 if hz in known or hz in local else 1800)
            if stop.is_set():
                break
            if locked:
                if device.profile.demod_family==DemodFamily.RTL2832:
                    with contextlib.suppress(SDRNativeError):
                        enable_tv_agc(device)
                retry = collect(device,hz,step,AUTO)
            else:
                retry = hz in known or hz in local
            if not retry or stop.is_set() or not supports_tv_gain(device):
                continue
            # Strong RF can lock while corrupting every service table. Reacquire
            # with reduced gain, then reopen before the next (possibly weak) mux.
            try:
                reduce_front_end_gain(device)
                if wait_tv_lock(device,3000) and not stop.is_set():
                    collect(device,hz,step,LOW)
            except SDRNativeError as exc:
                logging.warning('Freeview gain retry failed at %d Hz: %s',hz,exc)
            finally:
                stack.close()
                device = None
    channels = []
    for key,(_,item) in found.items():
        item['number'] = item.get('number') or numbers.get(key) or previous.get((item['hz'],item['sid']))
        channels.append(item)
    if not channels or stop.is_set():
        return []
    # Preserve previously tuned multiplexes during temporary reception loss.
    # A channel that moved to another frequency must never appear twice.
    received = {c['hz'] for c in channels}
    ids = {c['sid'] for c in channels}
    channels.extend(c for c in saved if (c['hz'] not in received or c['hz'] in marginal) and c['sid'] not in ids)
    return regional_channels(channels,plan)


def ffmpeg():
    if os.name!='nt' and shutil.which('ffmpeg'):
        return shutil.which('ffmpeg')
    from imageio_ffmpeg import get_ffmpeg_exe
    return get_ffmpeg_exe()


class TransportFilter:
    """Keep complete DVB packets across USB reads and skip uncorrectable ones."""
    def __init__(self):
        self.tail = b''
        self.aligned = False

    def feed(self, block):
        data = self.tail + block
        i = start = 0
        clean = bytearray()
        while i + 188 <= len(data):
            if not self.aligned or data[i] != 0x47:
                clean.extend(data[start:i])
                self.aligned = False
                # A byte inside a payload can also look like a sync marker.
                # Check the next two boundaries before trusting a new offset.
                while i + 376 < len(data):
                    if data[i] == data[i+188] == data[i+376] == 0x47:
                        self.aligned = True
                        break
                    i += 1
                start = i
                if not self.aligned:
                    break
            if data[i+1] & 0x80:  # Transport error indicator set by the demodulator
                clean.extend(data[start:i])
                start = i+188
            i += 188
        clean.extend(data[start:i])
        self.tail = data[i:]
        return clean


# RTL2832U datasheet §9.7. Radio IQ mode clears EN_DAGC. SDRNative
# initialises the target on DVB-T entry but may leave the enable bit clear.
def enable_tv_agc(device):
    value = device.demod_read(1,0x11)[0]
    if not value & 1:
        device.demod_write(1,0x11,bytes([value|1]))


def set_front_end_gain(device, profile):
    # SDRNative 0.1.0 R820T DVB-T register layout (r820t.c, sysfreq_dvbt).
    # Fix only the LNA and mixer indices. Leave IF and digital AGC running.
    # These are volatile tuner controls. Device.close puts the R820T into
    # standby and the next open initialises the tuner afresh.
    # AUTO restores the 0.1.0 DVB defaults after configure_dvbt and sysfreq_dvbt.
    lna,mixer = (0x19,0x68) if profile==LOW else (0x03,0x75)
    device.i2c_gate(True)
    try:
        device.i2c_write_reg(0x1a,0x05,bytes([lna]))
        device.i2c_write_reg(0x1a,0x07,bytes([mixer]))
    finally:
        device.i2c_gate(False)


def reduce_front_end_gain(device):
    set_front_end_gain(device,LOW)


def sample_reception(device, stop):
    # Drain the tuner transition before comparing transport errors. Track
    # partial packets so a short USB read isn't counted as reception loss.
    stream = TransportFilter()
    total = lost = 0
    for i in range(16):
        if stop.is_set():
            return None
        chunk = device.read(188*1024,timeout_ms=300)
        size = len(stream.tail)+len(chunk)
        kept = len(stream.feed(chunk))
        if i>=4:
            consumed = size-len(stream.tail)
            total += consumed
            lost += consumed-kept
    quality = device.signal_quality()
    if quality.fsm_stage!=11 or total < 8192*188:
        return None
    return lost/total, quality.snr_db or 0


def clean_reception(sample):
    # A strong signal reading alone can hide overload. Require both a clean
    # transport and a reasonable SNR margin before keeping the lower gain.
    return sample is not None and sample[0]==0 and sample[1]>=25


@contextlib.contextmanager
def tv_receiver(hz, stop, monitor=None, device_index=0):
    from sdrnative import Device, DemodFamily, SDRNativeError
    with contextlib.ExitStack() as stack:
        def open_tuner():
            dev = stack.enter_context(Device.open(device_index))
            if not tune(dev,hz,True,4000):
                raise RuntimeError('No TV signal here. Check the aerial or scan again.')
            return dev

        device = open_tuner()
        fallback = False
        try:
            profile = device.profile
            if profile.demod_family==DemodFamily.RTL2832 and not stop.is_set():
                enable_tv_agc(device)
                if supports_tv_gain(device):
                    q = device.signal_quality()
                    if q.strength_percent==0 and q.fsm_stage==11:
                        # Very weak QPSK can still lock with an indicated 0%.
                        # Attenuation here would lose the multiplex entirely.
                        if monitor is not None:
                            monitor.profile = None
                    elif monitor is not None and monitor.preferred==AUTO:
                        monitor.switched(AUTO)
                    else:
                        reduce_front_end_gain(device)
                        fallback = not clean_reception(sample_reception(device,stop))
                        if monitor is not None:
                            monitor.switched(AUTO if fallback else LOW)
        except SDRNativeError as exc:
            if monitor is not None:
                monitor.profile = None
            logging.warning('Freeview gain check unavailable: %s',exc)
            fallback = True

        if fallback and not stop.is_set():
            # Reopen to undo both gain writes, including partial USB failures.
            stack.close()
            device = open_tuner()
            with contextlib.suppress(SDRNativeError):
                if device.profile.demod_family==DemodFamily.RTL2832:
                    enable_tv_agc(device)
        yield device


def command(exe, sid):
    # Select one broadcaster programme and transcode SD MPEG-2 for the browser.
    # Only read stdin. No network input, playlist resolution or media on disk.
    return [exe,'-nostdin','-hide_banner','-loglevel','error',
        '-protocol_whitelist','pipe','-fflags','+genpts','-err_detect','careful',
        '-ec','guess_mvs+deblock+favor_inter',
        '-probesize','9000000','-analyzeduration','2300000','-f','mpegts','-i','pipe:0',
        # Tuning joins a live multiplex mid-GOP. Audio can precede the first
        # usable picture by over a second. Trim both on the same timeline
        # inside the probe window, so MP4 doesn't stretch its first frame.
        '-ss','2.0',
        '-map',f'0:p:{sid}:v:0','-map',f'0:p:{sid}:a:0?', '-map_metadata','-1',
        '-vf','yadif=mode=send_frame,scale=720:576,format=yuv420p',
        '-c:v','libx264','-preset','veryfast','-crf','19','-tune','zerolatency',
        '-profile:v','baseline','-level:v','3.0','-g','25','-threads','2',
        '-fps_mode:v','cfr','-r:v','25',
        '-af','aresample=async=1000','-c:a','aac','-ar','48000','-ac','2','-b:a','128k',
        '-movflags','empty_moov+default_base_moof+frag_keyframe',
        '-frag_duration','200000','-f','mp4','pipe:1']


class TVMeter:
    """Measure the validated share of incoming transport bytes without USB polling."""
    def __init__(self,report):
        self.report = report
        self.tuned = {}
        self.reset()

    def reset(self):
        self.deadline = time.monotonic()+1
        self.total = self.bad = 0
        self.gap = False

    def add(self,now,total,errors,gap):
        self.total += total
        self.bad += errors
        self.gap |= gap
        if now>=self.deadline:
            self.report(dict(self.tuned,total=self.total,bad=self.bad,gap=self.gap))
            self.reset()


def monitored_blocks(dev,stop,monitor,meter=None):
    """Never issue tuner commands during asynchronous USB transfers."""
    from sdrnative import AsyncConfig, SDRNativeError
    while not stop.is_set():
        transport = TransportFilter()
        previous = target = None
        monitor.begin(time.monotonic())
        with dev.async_stream(AsyncConfig(queue_depth=64),timeout_ms=400) as stream:
            while not stop.is_set():
                packet = stream.read()
                total = errors = 0
                gap = False
                clean = None
                if packet:
                    seq = packet.sequence
                    gap = previous is not None and seq not in (previous,(previous+1)%(1<<64))
                    previous = seq
                    if gap:
                        transport = TransportFilter()
                    size = len(transport.tail)+len(packet.data)
                    clean = transport.feed(packet.data)
                    total = size-len(transport.tail)
                    errors = total-len(clean)
                now = time.monotonic()
                if meter:
                    meter.add(now,total,errors,gap)
                if clean:
                    yield clean
                target = monitor.observe(now,total,errors,gap)
                if target or stop.is_set():
                    break
        if not target or stop.is_set():
            return
        try:
            set_front_end_gain(dev,target)
            monitor.switched(target)
        except SDRNativeError as exc:
            # A partial I2C write must not lead to repeated gain attempts.
            logging.warning('Freeview gain adjustment failed: %s',exc)
            set_front_end_gain(dev,monitor.profile)
            monitor.profile = None


@contextlib.contextmanager
def live_blocks(item,stop,report,data=None):
    from sdrnative import SDRNativeError
    monitor = Reception(data,item['hz'])
    with tv_receiver(item['hz'],stop,monitor,item.get('_tuner',0)) as dev:
        if stop.is_set():
            yield ()
            return
        meter = TVMeter(report)
        with contextlib.suppress(SDRNativeError):
            q = dev.signal_quality()
            if q.fsm_stage==11:
                meter.tuned = dict(rf=q.strength_percent,snr=q.snr_db)
        blocks = monitored_blocks(dev,stop,monitor,meter)
        with contextlib.closing(blocks):
            yield blocks


@contextlib.contextmanager
def live_guide(guide,publish):
    """Guide data is disposable. Never stall playback waiting for parsing or disk."""
    if guide is None:
        yield lambda block: None
        return
    pending = queue.Queue(maxsize=4)
    finished = threading.Event()

    def offer(block):
        if not pending.full():
            pending.put_nowait(block)

    def process():
        try:
            while not finished.is_set():
                block = pending.get()
                if block is None:
                    return
                guide.update(block,publish)
        except Exception as exc:
            logging.info('Freeview guide deferred: %s',type(exc).__name__)

    thread = threading.Thread(target=process,daemon=True)
    thread.start()
    try:
        yield offer
    finally:
        finished.set()
        with contextlib.suppress(queue.Full):
            pending.put_nowait(None)
        thread.join(timeout=1)


def play(item, stop, send, report, guide=None, publish=None, hub=None):
    exe = ffmpeg()
    data = guide.path.parent if guide and guide.path else None
    receive = hub.browser(item,stop,report) if hub else live_blocks(item,stop,report,data)
    with live_guide(guide,publish) as offer, receive as blocks:
        if stop.is_set():
            return
        with subprocess.Popen(command(exe,item['sid']),stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as process:
            last = time.monotonic()
            def guard():
                # An encoder blocked on its output can also block stdin.write().
                # Cancellation must release the USB receiver even in that case.
                while not stop.wait(.2):
                    if process.poll() is not None:
                        return
                    if time.monotonic()-last>12:
                        break
                if process.poll() is None:
                    process.kill()

            def output():
                nonlocal last
                try:
                    while not stop.is_set():
                        data = process.stdout.read1(65536)
                        if not data:
                            break
                        send(data)
                        last = time.monotonic()
                except Exception:
                    stop.set()

            reader = threading.Thread(target=output,daemon=True)
            reader.start()
            watcher = threading.Thread(target=guard,daemon=True)
            watcher.start()
            try:
                for clean in blocks:
                    if process.poll() is not None or time.monotonic()-last>12:
                        raise RuntimeError('No picture. Try another channel or scan again.')
                    process.stdin.write(clean)
                    offer(clean)
            except BrokenPipeError:
                if not stop.is_set():
                    raise RuntimeError('No picture. Try another channel or scan again.')
            finally:
                process.kill()
                process.wait()
                watcher.join()
                reader.join(timeout=2)


def load_channels(path):
    try:
        items = json.loads(path.read_text(encoding='utf8'))
        if isinstance(items,list):
            rows = [item for item in items if isinstance(item,dict)
                    and type(item.get('hz')) is int and item['hz'] in FREQUENCIES
                    and type(item.get('sid')) is int and 0<item['sid']<=65535
                    and isinstance(item.get('name'),str)]
            return regional_channels(rows,regional_plan(path.parent)) if any('broadcast_number' in c for c in rows) else rows
    except (OSError,ValueError):
        pass
    return []


def load_favourites(path):
    """Keep service IDs rather than positions so rescans can reorder stations."""
    try:
        slots = json.loads(path.read_text(encoding='utf8'))
        if isinstance(slots,list) and len(slots)==4:
            return [sid if type(sid) is int and 0<sid<=65535 else None for sid in slots]
    except (OSError,ValueError):
        pass
    return [None]*4


def save_favourite(path, channels, slot, sid):
    if type(slot) is not int or not 1<=slot<=4:
        raise ValueError('Invalid favourite button.')
    if sid is not None and (type(sid) is not int or not any(c['sid']==sid for c in channels)):
        raise ValueError('Choose a channel in the TV list.')
    slots = load_favourites(path)
    slots[slot-1] = sid
    path.parent.mkdir(exist_ok=True,parents=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(slots),encoding='utf8')
    temp.replace(path)
    return slots


class ReceiverBusy(RuntimeError):
    pass


class ReceiverStopped(RuntimeError):
    pass


def session(socket, path, hub=None):
    """A channel change joins this browser's previous worker."""
    from websockets.exceptions import ConnectionClosed
    channels = load_channels(path)
    favourites = path.with_name('freeview-favourites.json')
    guide_path = path.with_name('freeview-guide.json')
    amateur_path = path.with_name('datv.json')
    amateur = []
    worker = None
    stop = threading.Event()

    def send(**fields):
        socket.send(json.dumps(fields))

    def work(action, index, serial):
        kind = 'datv' if action.startswith('datv') else 'tv'
        ownership = (lambda:hub.exclusive(stop,kind)) if hub else contextlib.nullcontext
        try:
            if action in ('datvList','datvScan','datvPlay'):
                import datv
                if action=='datvPlay':
                    send(serial=serial,playing=index)
                    with ownership() as tuner:
                        datv.play(amateur[index],stop,socket.send,tuner or 0)
                elif action=='datvList':
                    amateur[:] = datv.load(amateur_path)
                    send(serial=serial,amateur=amateur)
                else:
                    def update(n,hz,count):
                        if hub and tuner is not None:
                            hub.device(tuner).scan_hz = hz
                        send(serial=serial,step=n,total=len(datv.CENTRES),hz=hz,found=count)
                    with ownership() as tuner:
                        found = datv.scan(stop,update,tuner or 0)
                    if not stop.is_set():
                        amateur[:] = datv.save(amateur_path,found)
                        send(serial=serial,amateur=amateur,found=len(found))
            elif action=='scan':
                def progress(n,count):
                    if hub and tuner is not None:
                        hub.device(tuner).scan_hz = FREQUENCIES[n-1]
                    send(serial=serial,step=n,total=len(FREQUENCIES),hz=FREQUENCIES[n-1],found=count)
                with ownership() as tuner:
                    result = scan(stop,progress,tuner or 0,channels,path.parent)
                if stop.is_set():
                    if getattr(stop,'released',False):
                        send(serial=serial,released=True)
                    return
                if not result:
                    send(serial=serial,error='No TV channels found. Check the aerial and try again.')
                    return
                path.parent.mkdir(exist_ok=True,parents=True)
                temp = path.with_suffix('.tmp')
                temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
                temp.replace(path)
                channels[:] = result
                send(serial=serial,channels=result)
            else:
                guide = Guide(channels,guide_path)
                if hub:
                    guide.path = None  # The shared capture writes the cache.
                started = False
                def video(data):
                    nonlocal started
                    if not started:
                        send(serial=serial,playing=index)
                        started = True
                    socket.send(data)
                while not stop.is_set():
                    try:
                        play(channels[index],stop,video,
                             lambda strength: send(serial=serial,strength=strength),
                             guide,lambda guide: send(serial=serial,guide=guide),hub)
                        break
                    except ReceiverBusy:
                        if hub.closed or stop.is_set():
                            return
                        started = False
                        send(serial=serial,waiting=hub.busy_rows())
                        stop.wait(.4)
            if getattr(stop,'released',False):
                send(serial=serial,released=True)
        except ReceiverStopped:
            send(serial=serial,released=True)
        except ConnectionClosed:
            pass
        except Exception as error:
            if stop.is_set():
                if getattr(stop,'released',False):
                    with contextlib.suppress(ConnectionClosed):
                        send(serial=serial,released=True)
                return
            if hub and hub.closed:
                socket.close(1001,'Streaming settings changed')
                return
            logging.warning('Freeview: %s',error)
            if isinstance(error,ImportError):
                message = 'TV components are missing. Update the receiver helper.'
            elif type(error) is RuntimeError:
                message = str(error)
            else:
                message = 'TV reception stopped. Check the aerial and USB receiver, then try again.'
            with contextlib.suppress(ConnectionClosed):
                send(serial=serial,error=message)

    try:
        send(channels=channels,favourites=load_favourites(favourites),
             guide=Guide(channels,guide_path).snapshot(time.time()))
        for raw in socket:
            if not isinstance(raw,str) or len(raw)>256:
                break
            try:
                msg = json.loads(raw)
            except ValueError:
                break
            if not isinstance(msg,dict) or type(msg.get('serial')) is not int:
                break
            action,index,serial = msg.get('action'),msg.get('index'),msg['serial']
            # Editing a shortcut must not stop playback or restart the tuner.
            if action=='favourite' and 'sid' in msg:
                try:
                    send(favourites=save_favourite(favourites,channels,msg.get('slot'),msg['sid']))
                except ValueError as error:
                    send(favouriteError=str(error))
                except OSError:
                    send(favouriteError='Could not save the TV favourite. Check folder permissions.')
                continue
            listing = amateur if action=='datvPlay' else channels
            if action not in ('scan','play','stop','datvScan','datvList','datvPlay') or (
                    action in ('play','datvPlay') and
                    (type(index) is not int or not 0<=index<len(listing))):
                break
            stop.set()
            if worker:
                worker.join()
            if action=='stop':
                send(serial=serial,channels=channels)
                continue
            stop = threading.Event()
            stop.client_ip = getattr(socket,'client_ip','')
            worker = threading.Thread(target=work,args=(action,index,serial),daemon=True)
            worker.start()
    finally:
        stop.set()
        if worker:
            worker.join()
