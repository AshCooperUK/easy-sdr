"""Local, read-only Xtream live service. Only the loopback helper can configure it."""
import base64
from collections import Counter, deque
import contextlib
from functools import lru_cache
import hashlib
import hmac
import ipaddress
import json
import logging
import os
from pathlib import Path
import queue
import re
import secrets
import select
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import channel_icons
import freeview
import programme
import radio_guide
import radio_display
import rtsp
import tuners
from preset_store import validate_groups
from receiver import capture, device_count

PORT = 8790
RTSP_PORT = 8554
USER = 'easysdr'
PRIVATE = [ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')]


def address():
    host = os.getenv('SCANNER_IPTV_IP')
    try:
        addresses = [host] if host else socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in addresses:
            if any(ipaddress.IPv4Address(ip) in network for network in PRIVATE):
                return ip
    except (ValueError,OSError):
        pass
    return None


def stable_id(parts):
    # Independent of display order and programme title. Leave 1..65535 for TV SIDs.
    raw = json.dumps(parts,separators=(',',':')).encode()
    return 100000+int.from_bytes(hashlib.blake2s(raw,digest_size=4).digest(),'big')%2000000000


class Catalogue:
    def __init__(self, data):
        self.data = data
        self.tv = freeview.load_channels(data/'freeview.json')
        self.categories = {}
        self.items = {}
        self.badges = {}
        self.group_files = {}
        if self.tv:
            self.categories['1'] = 'UK Freeview TV'
        for c in self.tv:
            self.items[c['sid']] = dict(c,category='1',mode='TV')
        try:
            groups = validate_groups(json.loads((data/'presets.json').read_text(encoding='utf8'))['groups'])
        except (KeyError,TypeError,ValueError,OSError):
            groups = []
        for group in groups:
            category = str(stable_id(group['name']))
            for number,c in enumerate(group['channels'],1):
                if not c or c['mode']=='RF' or (c['mode']=='DAB' and not c.get('sid')):
                    continue
                self.categories[category] = group['name']
                key = stable_id([category,c['mode'],c['hz'],c.get('sid')])
                self.items[key] = dict(c,category=category,number=number)

        # Reserve broadcast logical channel numbers, including gaps. Preset
        # channel 1 can exist in multiple groups, so give radio a separate range.
        used = {c['number'] for c in self.tv if type(c.get('number')) is int and c['number']>0}
        assigned = set()
        next_tv,next_radio = 1,1001
        for c in self.items.values():
            number = c.get('number')
            if c['mode']!='TV':
                while next_radio in used or next_radio in assigned:
                    next_radio += 1
                number = next_radio
                next_radio += 1
            elif type(number) is not int or number<=0 or number in assigned:
                while next_tv in used or next_tv in assigned:
                    next_tv += 1
                number = next_tv
                next_tv += 1
            assigned.add(number)
            c['channel_number'] = number
            logo = channel_icons.station_logo(c)
            if not logo:
                title = self.categories[c['category']]
                # Use the same exact integer-Hz conversion in badges and titles.
                mhz = f"{c['hz']//1000000}.{c['hz']%1000000:06d}".rstrip('0').rstrip('.')
                label = c['name']
                slot = number if c['mode']=='TV' else c['number']
                if not label:
                    c['name'] = f'{title} CH {slot:02} · {mhz} MHz'
                if label in (f'{mhz} MHz',f'{mhz} FM'):
                    label = ''
                badge = channel_icons.Badge(title,slot,label,mhz+' MHz',c['mode'])
                logo = badge.filename
                c['badge'] = badge
                self.badges[logo] = badge
            c['logo'] = logo

        counts = Counter(c['category'] for c in self.items.values())
        for category,title in self.categories.items():
            file = channel_icons.GROUPS.get(title)
            if not file:
                badge = channel_icons.Badge(title,counts[category])
                file = badge.filename
                self.badges[file] = badge
            self.group_files[category] = file

    def icon(self,c,host):
        return f'http://{host}:{PORT}/icons/{c["logo"]}' if host else ''

    def group_icon(self,category,host):
        return f'http://{host}:{PORT}/groups/{self.group_files[category]}' if host else ''

    def live_categories(self,host):
        return [dict(category_id=k,category_name=name,parent_id=0,
                     category_icon=self.group_icon(k,host),icon=self.group_icon(k,host))
                for k,name in self.categories.items()]

    def streams(self, category, host=None):
        return [dict(num=c['channel_number'],name=c['name'],stream_type='live',stream_id=key,
                     stream_icon=self.icon(c,host),epg_channel_id=str(key),added='0',is_adult='0',
                     category_id=c['category'],category_ids=[int(c['category'])],
                     custom_sid='',tv_archive=0,direct_source='',tv_archive_duration=0)
                for key,c in self.items.items()
                if category in ('','0','-1',c['category'])]

    def playlist(self,server,include_key=True,*,emby=False):
        lines = [f'#EXTM3U url-tvg="http://{server.host}:{PORT}/tv.xml"']
        def clean(text):
            return ' '.join(text.replace('"',"'").split())
        # Optional M3U extensions. Never replace the channel's own tvg-logo.
        badges = {}
        for category in self.categories:
            url = self.group_icon(category,server.host)
            if url:
                badges[category] = f' tvg-group-logo="{url}" group-logo="{url}"'
        for key,c in self.items.items():
            group = clean(self.categories[c['category']])
            badge = badges.get(c['category'],'')
            name = clean(c['name'])
            lcn = f' tvg-chno="{c["channel_number"]}"'
            icon = self.icon(c,server.host)
            if icon:
                lcn += f' tvg-logo="{icon}"'
            lines.append(f'#EXTINF:-1 tvg-id="{key}" tvg-name="{name}"{lcn} '
                         f'tvg-group="{group}" group-title="{group}"{badge},{name}')
            # Emby can open HTTP transport streams directly. Retain the
            # original RTSP addresses for VLC, downloads and existing clients.
            if emby and include_key and (c['mode']=='TV' or c.get('logo')):
                kind = 'tv' if c['mode']=='TV' else 'radio'
                token = server.token(kind+':'+str(key))
                lines.append(f'http://{server.host}:{PORT}/emby-{kind}/{token}/{key}.ts')
                continue
            lines.append('#EXTVLCOPT:rtsp-tcp')
            url = f'rtsp://{server.host}:{RTSP_PORT}/live/{key}'
            lines.append(url+('/'+server.token(str(key)) if include_key else ''))
        return ('\n'.join(lines)+'\n').encode()

    def epg(self, key):
        listings = []
        guide = freeview.Guide(self.tv,self.data/'freeview-guide.json')
        now = time.time()
        events = guide.snapshot(now).get(key)
        details = guide.details
        item = self.items.get(key)
        if not events and item and item['mode']!='TV':
            details = {}
            events = []
            for start,end,title,info in radio_guide.slots(radio_guide.load(self.data),item,now):
                if end>now:
                    events.append((start,end,title))
                    details[key,start,title] = info
                    if len(events)==2:
                        break
        for event in events or ():
            if not event:
                continue
            start,end,title = event
            stamp = lambda t: time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(t))
            desc = details.get((key,start,title),{}).get('desc','')
            listings.append(dict(id=str(start),epg_id=str(key),channel_id=str(key),lang='en',
                title=base64.b64encode(title.encode()).decode(),description=base64.b64encode(desc.encode()).decode(),
                start=stamp(start),end=stamp(end),start_timestamp=str(start),stop_timestamp=str(end),
                stream_id=str(key),now_playing=int(start<=now<end),has_archive=0))
        return dict(epg_listings=listings)

    def xml(self,host=None):
        root = ET.Element('tv')
        for key,c in self.items.items():
            node = ET.SubElement(root,'channel',id=str(key))
            ET.SubElement(node,'display-name').text = c['name']
            icon = self.icon(c,host)
            if icon:
                ET.SubElement(node,'icon',src=icon)
        stamp = lambda t: time.strftime('%Y%m%d%H%M%S +0000',time.gmtime(t))
        guide = freeview.Guide(self.tv,self.data/'freeview-guide.json')
        artwork = programme.index(self.data)
        base = f'http://{host}:{PORT}/art/' if host else ''
        now = time.time()
        schedule = guide.schedule(now)
        for sid,events in schedule.items():
            for event in events:
                if event:
                    start,end,title = event
                    node = ET.SubElement(root,'programme',channel=str(sid),start=stamp(start),stop=stamp(end))
                    ET.SubElement(node,'title',lang='en').text = title
                    info = guide.details.get((sid,start,title),{})
                    programme.describe(node,info,programme.metadata(artwork,sid,start,title,info),base)
        # Cover a full day between playlist refreshes, including this partial
        # hour. All radio metadata and artwork are local during guide export.
        radio = radio_guide.load(self.data)
        photos = radio_guide.artwork(self.data)
        for key,item in self.items.items():
            if item['mode']=='TV' or schedule.get(key):
                continue
            icon = self.icon(item,host)
            for start,end,title,info in radio_guide.slots(radio,item,now):
                node = ET.SubElement(root,'programme',channel=str(key),start=stamp(start),stop=stamp(end))
                ET.SubElement(node,'title',lang='en').text = title
                if info.get('subtitle'):
                    ET.SubElement(node,'sub-title',lang='en').text = info['subtitle']
                if info.get('desc'):
                    ET.SubElement(node,'desc',lang='en').text = info['desc']
                picture = photos.get(radio_guide.picture_name(info['image'])) if info.get('image') else None
                if host and picture:
                    ET.SubElement(node,'icon',src=f'http://{host}:{PORT}/radio-art/{picture}')
                elif icon:
                    ET.SubElement(node,'icon',src=icon)
        return ET.tostring(root,encoding='utf-8',xml_declaration=True)


@lru_cache(maxsize=2)
def _badge_index(data,revision):
    # The revision invalidates the lookup on a save or rescan. Don't parse
    # a whole library for every thumbnail in a client's batch of requests.
    return Catalogue(data).badges


def artwork(data,folder,file):
    if file in channel_icons.FILES:
        return channel_icons.FILES[file]
    if not re.fullmatch(r'[0-9a-f]{24}\.png',file):
        return None
    def revision(path):
        try:
            stat = path.stat()
            return stat.st_ino,stat.st_mtime_ns,stat.st_size
        except FileNotFoundError:
            return None
    version = (revision(data/'presets.json'),revision(data/'freeview.json'))
    badge = _badge_index(data,version).get(file)
    if badge and folder==('icons' if badge.mode else 'groups'):
        return channel_icons.render(badge)
    return None


class Busy(Exception):
    pass


def tune_key(item):
    # DVB-T supplies the whole multiplex. Radio supplies one decoded service.
    return (item['mode'],item['hz'],None if item['mode']=='TV' else item.get('sid'))


def pcm(packet):
    # A one-station plan in slot zero, 16 slots, 40 waterfall bytes per slot.
    # Insert silence through squelch closures so the IPTV clock keeps running.
    return packet[672:2272] if packet[16] and len(packet)>=2272 else bytes(1600)


def source(item, data, stop, publish, report):
    if item['mode']=='TV':
        guide = freeview.Guide(freeview.load_channels(data/'freeview.json'),data/'freeview-guide.json')
        with freeview.live_guide(guide,lambda _: None) as offer, freeview.live_blocks(item,stop,report,data) as blocks:
            for clean in blocks:
                publish(clean)
                offer(clean)
    else:
        ch = (item['hz'],item['mode'])
        if item['mode']=='DAB':
            ch += (item['sid'],)
        plan = (ch,)+(None,)*15
        def audio(message):
            publish(pcm(message[1]))
            return not stop.is_set()
        capture(audio,lambda:False,lambda:None if stop.is_set() else plan,device_index=item.get("_tuner",0),
                rf_observer=getattr(item.get('_history'),'observe',None))


class Feed:
    """One USB capture, shared only by compatible viewers."""
    def __init__(self,index,key):
        self.index = index
        self.key = key
        self.stop = threading.Event()
        self.preempted = self.released = False
        self.pipes = set()
        self.strength = None
        self.history = None if key[0]=='TV' else radio_display.History(key[0],key[1])

    def publish(self,block):
        for pipe in self.pipes:
            if pipe.full():
                with contextlib.suppress(queue.Empty):
                    pipe.get_nowait()
            pipe.put_nowait(block)


class Hub:
    """Reserve a dongle under one lock, then open and read USB outside it."""
    def __init__(self,radio,data,count=device_count,assignments=None):
        self.radio,self.data = radio,data
        self.count = count
        self.lock = threading.Condition()
        self.viewers = {}
        self.feeds = {}
        self.priority = set()
        self.scan_stops = {}
        self.scan_kinds = {}
        self.leases = {}
        self.scans = set()
        self.closed = False
        self.browser_pipes = set()
        self.assignments = assignments or tuners.Assignments(data)
        self.assignments.detect(count())

    def client_labels(self,i,radio,feed):
        # The peer of a relay is the server. Never infer the downstream viewer.
        def describe(service,ip):
            try:
                addr = ipaddress.ip_address(ip)
            except (ValueError,TypeError):
                return service
            return service+' · '+('This server' if addr.is_loopback else str(addr))
        if feed:
            apps = {'web':'Browser','rtsp':'RTSP','iptv':'IPTV'}
            labels = [describe('Remote HTTPS' if getattr(pipe,'remote_https',False) else
                               'Emby server' if getattr(pipe,'emby',False) else apps.get(pipe.service,'Stream'),
                               getattr(pipe,'client_ip','')) for pipe in feed.pipes]
        elif i in self.scan_stops:
            labels = [describe('Browser',getattr(self.scan_stops[i],'client_ip',''))]
        elif radio.tv_active:
            peers = getattr(getattr(radio,'cancel_use',None),'clients',())
            labels = [describe('Browser',ip) for ip in peers] if isinstance(peers,tuple) else []
        elif getattr(radio,'guide_active',False) is True:
            labels = ['Server · Automatic guide update']
        else:
            labels = [describe('Recording started by' if tab is radio.recording_tab else 'Browser',
                               getattr(tab,'client_ip','')) for tab in tuple(radio.tabs)]
        return [label+(f' ×{n}' if n>1 else '') for label,n in sorted(Counter(labels).items())]

    def settings(self,changes=None):
        with self.lock:
            self.assignments.detect(self.count())
            if changes is not None:
                self.assignments.save(changes)
                self.lock.notify_all()
            rows = []
            for index in list(self.leases):
                if index>=len(self.assignments.devices):
                    self.leases.pop(index,None)
            for i,device in enumerate(self.assignments.devices):
                radio = self.device(i)
                feed = self.feeds.get(i)
                activity = ('TV' if feed.key[0]=='TV' else 'Radio') if feed else (
                    'TV scan' if i in self.scans else 'Radio' if radio.tabs else 'Idle')
                hz = []
                services = set()
                if feed:
                    hz = [feed.key[1]]
                    services = {p.service for p in feed.pipes}
                elif radio.tv_active=='spectrum':
                    activity='Spectrum analyser'
                    hz=[radio.spectrum_hz] if getattr(radio,'spectrum_hz',None) else []
                    services.add('web')
                elif radio.tv_active=='boat':
                    activity='Boat mode'
                    hz=[161975000,162025000]
                    services.add('web')
                elif radio.tv_active=='plane':
                    activity='Plane mode'
                    hz=[1090000000]
                    services.add('web')
                elif i in self.scans:
                    if self.scan_kinds.get(i)=='datv':
                        activity = 'Amateur TV'
                    services.add('web')
                    if getattr(radio,'scan_hz',None):
                        hz = [radio.scan_hz]
                elif getattr(radio,'guide_active',False) is True:
                    activity='Guide refresh'
                    services.add('guide')
                    if getattr(radio,'scan_hz',None):
                        hz = [radio.scan_hz]
                elif radio.tabs:
                    tabs = tuple(radio.tabs)
                    plan = radio.current_plan()
                    if isinstance(plan,(list,tuple)):
                        hz = sorted({c[0] for c in plan if c})
                    if radio.recording_tab is not None:
                        services.add('record')
                        activity='Recording' if getattr(radio.remote.call,'recording',False) is True else 'Recording armed'
                    if any(t is not radio.recording_tab for t in tabs):
                        services.add('web')
                    selected = next((getattr(t,'selected_hz',0) for t in reversed(tabs)
                                     if getattr(t,'selected_hz',0) in hz),None)
                    if selected:
                        hz = [selected] + [v for v in hz if v!=selected]
                names = sorted({self.viewers[p] for p in feed.pipes if p in self.viewers}) if feed else []
                clients = self.client_labels(i,radio,feed)
                token = self.lease(i,device,radio,feed,clients)
                rows.append(dict(device,session=token,channels=names,clients=clients,
                                 emby=bool(feed and any(getattr(p,'emby',False) for p in feed.pipes)),**self.assignments.labels.get(device['id'],{}),
                                 role=self.assignments.role(i),activity=activity,
                                 frequencies=hz,services=sorted(services)))
            return dict(receivers=rows)

    def lease(self,i,device,radio,feed,clients):
        # Only the exact activity shown to the operator may be stopped.
        if feed and feed.stop.is_set():
            return None
        if feed:
            job = ('feed',feed,frozenset(feed.pipes))
        elif i in self.scan_stops:
            job = ('scan',self.scan_stops[i])
        elif radio.tv_active:
            job = ('exclusive',radio.tv_active,getattr(radio,'cancel_use',None))
        elif getattr(radio,'guide_active',False) is True:
            job = ('guide',radio.cancel_guide)
        elif radio.tabs:
            job = ('radio',frozenset(radio.tabs))
        else:
            self.leases.pop(i,None)
            return None
        signature = (device['spectrumKey'],job,tuple(clients))
        if self.leases.get(i,(None,))[0]!=signature:
            self.leases[i] = signature,secrets.token_hex(16)
        return self.leases[i][1]

    def release_session(self,device_id,token):
        with self.lock:
            rows = self.settings()['receivers']
            for i,row in enumerate(rows):
                if row['id']!=device_id or not token or row['session']!=token:
                    continue
                job = self.leases.pop(i)[0][1]
                radio = self.device(i)
                if job[0]=='feed':
                    feed = job[1]
                    feed.released = True
                    feed.preempted = False
                    feed.stop.set()
                elif job[0]=='scan':
                    job[1].released = True
                    job[1].set()
                elif job[0]=='exclusive':
                    if not job[2]:
                        break
                    job[2].set()
                elif job[0]=='guide':
                    job[1].set()
                else:
                    if radio.recording_tab in job[1]:
                        radio.remote.stop()
                    with radio.lock:
                        for tab in job[1]:
                            if tab in radio.tabs:
                                tab.released = True
                                with contextlib.suppress(queue.Full):
                                    tab.put_nowait('released')
                        radio.lock.notify_all()
                self.lock.notify_all()
                return dict(stopping=True)
            return dict(error='Receiver activity changed. Check the dashboard and try again.')

    def busy_rows(self):
        # Only display names and activity may leave the settings dashboard.
        roles = dict(tv='TV only',radio='Radio only',guide='TV guide',record='Recording',
                     spectrum='Signal analyser',plane='Aircraft',boat='Boats',web='Easy SDR',
                     freeview='Freeview',datv='Amateur TV',iptv='HTTP & Xtream',rtsp='RTSP',
                     disabled='Disabled',both='Automatic')
        services = dict(iptv='IPTV',rtsp='RTSP',web='Easy SDR',record='Recorder')
        out = []
        for i,r in enumerate(self.settings()['receivers'],1):
            name = 'SDR '+str(i)+' · '+(r.get('alias') or r['name'])
            activity = r['activity']
            if activity=='Idle':
                detail = ('Idle · Automatic' if r['role']=='both' else 'Disabled' if r['role']=='disabled'
                          else 'Reserved · '+roles.get(r['role'],'Other use'))
            else:
                parts = [activity]
                apps = ['Emby' if s=='iptv' and r['emby'] else services[s]
                        for s in r['services'] if s in services]
                if apps:
                    parts.append(' / '.join(apps))
                channels = r['channels']
                if channels:
                    parts.append(channels[0]+(f' +{len(channels)-1}' if len(channels)>1 else ''))
                if r['frequencies']:
                    parts.append(f"{r['frequencies'][0]/1e6:.6f}".rstrip('0').rstrip('.')+' MHz')
                detail = ' · '.join(parts)
            out.append((name,detail))
        return tuple(out)

    def radio_device(self,record=False):
        """A probe or server recording may follow an existing radio panel."""
        with self.lock:
            self.assignments.detect(self.count())
            service = 'record' if record else 'web'
            options = [i for i in self.assignments.candidates('radio',service=service)
                       if i not in self.priority and i not in self.scans and i not in self.feeds and not self.device(i).tv_active]
            if record:
                # Continue the panel's existing capture when the browser closes.
                options.sort(key=lambda i:(self.assignments.role(i)!='record',not self.device(i).tabs))
            return self.device(options[0]) if options else None

    def guide_device(self):
        with self.lock:
            self.assignments.detect(self.count())
            for i in self.assignments.candidates('tv',service='guide'):
                radio = self.device(i)
                if i not in self.priority and i not in self.scans and i not in self.feeds and not radio.tabs and not radio.tv_active:
                    return radio

    def device(self,index):
        radio = self.radio.device(index) if index else self.radio
        # Reuse the assignment identity (unique USB serial, otherwise index).
        # Never enumerate USB devices in the radio capture callback.
        if index<len(self.assignments.devices):
            device = self.assignments.devices[index]
            radio.gain_identity = device['name']+'/'+device['id']
        return radio

    def panel(self,socket):
        """Reserve an independent radio before the browser's first tune arrives."""
        tab = queue.Queue(maxsize=5)
        tab.client_ip = getattr(socket,'client_ip','')
        with self.lock:
            total = self.count()
            self.assignments.detect(total)
            eligible = list(self.assignments.candidates('radio',service='web'))
            for index in eligible:
                radio = self.device(index)
                if index in self.priority or index in self.feeds or index in self.scans or radio.tv_active or radio.tabs:
                    continue
                break
            else:
                # A disabled or dedicated dongle is not a spare radio. Wait on the
                # one eligible device so an existing stream can release it normally.
                radio = self.device(eligible[0]) if len(eligible)==1 else None
            if radio:
                with radio.lock:
                    radio.tabs[tab] = None
                    if radio.tv_active:
                        tab.put_nowait(str(radio.tv_active)+':pause')
                    radio.lock.notify_all()
        if radio is None:
            reason = ('All radio receivers are busy. Retrying automatically.' if eligible else
                      'No SDR assigned to radio. Check Advanced settings.' if total else
                      'No RTL-SDR found. Plug it in and check the driver.')
            socket.close(1013,reason)
            return
        try:
            def allowed():
                with self.lock:
                    return (not self.closed and radio.index<len(self.assignments.devices)
                            and self.assignments.role(radio.index) in ('web','radio','both'))
            radio.handle(socket,tab,allowed)
        finally:
            with self.lock:
                self.lock.notify_all()

    def available(self,total,kind='tv',service='web'):
        # Leave the first device available to the panel, recorder and guide
        # whenever possible. Keep the original pause/resume on single SDRs.
        self.assignments.detect(total)
        # Count receivers that can actually serve this request. A TV-only
        # dongle cannot act as a second radio (and vice versa).
        eligible = list(self.assignments.candidates(kind,reverse=True,service=service))
        for i in eligible:
            if i in self.priority or i in self.feeds or i in self.scans:
                continue
            radio = self.device(i)
            if not radio.tv_active and (not radio.tabs or (len(eligible)==1 and radio.recording_tab is None)):
                return i
        return None

    def choose(self,key,total,service='iptv'):
        kind = 'tv' if key[0]=='TV' else 'radio'
        self.assignments.detect(total)
        for feed in self.feeds.values():
            if (feed.key==key and not feed.stop.is_set() and feed.index<total
                    and feed.index in self.assignments.candidates(kind,service=service)):
                return feed
        # Wait for a closing feed rather than opening the same signal twice.
        if any(feed.key==key and feed.stop.is_set() for feed in self.feeds.values()):
            return None
        index = self.available(total,kind,service)
        return Feed(index,key) if index is not None else None

    def run(self,feed,item,owner):
        def publish(block):
            with self.lock:
                feed.publish(block)
        try:
            with self.device(feed.index).exclusive(owner):
                if not feed.stop.is_set():
                    source(dict(item,_tuner=feed.index,_history=feed.history),self.data,feed.stop,publish,
                           lambda n:setattr(feed,'strength',n))
        except Exception as exc:
            logging.warning('Home TV receiver %s: %s',feed.index,exc)
        finally:
            with self.lock:
                feed.publish(None)
                for pipe in feed.pipes:
                    self.viewers.pop(pipe,None)
                    self.browser_pipes.discard(pipe)
                del self.feeds[feed.index]
                self.leases.pop(feed.index,None)
                self.lock.notify_all()

    @contextlib.contextmanager
    def subscribe(self,item,browser=False,timeout=2.5,cancelled=lambda:False,service='iptv',client_ip=''):
        if browser:
            service = 'web'
        key = tune_key(item)
        pipe = queue.Queue(maxsize=48)
        with self.lock:
            feed = self.lock.wait_for(lambda:self.closed or cancelled() or self.choose(key,self.count(),service),timeout=timeout)
            if not isinstance(feed,Feed):
                raise Busy()
            self.viewers[pipe] = item['name']
            pipe.service = service
            pipe.client_ip = client_ip
            pipe.remote_https = bool(item.get('remote_https'))
            pipe.emby = bool(item.get('emby_tv') or item.get('emby_radio'))
            feed.pipes.add(pipe)
            if browser:
                self.browser_pipes.add(pipe)
            pipe.feed = feed
            if feed.index not in self.feeds:
                self.feeds[feed.index] = feed
                threading.Thread(target=self.run,args=(feed,item,'tv' if browser else 'iptv'),
                                 daemon=True).start()
        try:
            yield pipe
        finally:
            with self.lock:
                self.browser_pipes.discard(pipe)
                self.viewers.pop(pipe,None)
                feed.pipes.discard(pipe)
                if self.feeds.get(feed.index) is feed:
                    self.leases.pop(feed.index,None)
                if not feed.pipes:
                    feed.stop.set()
                self.lock.notify_all()

    def play(self,item,write,disconnected=lambda:False,service='iptv',client_ip=''):
        """Wait on the original network connection. Only capacity failures get a notice."""
        def stopped():
            return self.closed or disconnected()
        offset = 0
        interrupted = False
        while not stopped():
            # Drop the previous subscription before reserving a replacement.
            # Keep the HTTP response / RTSP session open across takeovers.
            with contextlib.ExitStack() as stack:
                def acquire(**options):
                    try:
                        return stack.enter_context(self.subscribe(item,
                            cancelled=disconnected,service=service,client_ip=client_ip,**options))
                    except Busy:
                        return None
                pipe = acquire(timeout=0) if interrupted else acquire()
                if pipe is None and not stopped():
                    pipe,offset = wait_for_tuner(item,write,lambda:acquire(timeout=0),stopped,offset,self.busy_rows)
                if pipe is None or stopped():
                    return
                offset = stream(pipe,item,write,stopped,offset)
                if not pipe.feed.preempted:
                    return
                interrupted = True

    @contextlib.contextmanager
    def browser(self,item,stop,report):
        try:
            with self.subscribe(dict(item,mode='TV'),browser=True,timeout=.65,cancelled=stop.is_set,
                                client_ip=getattr(stop,'client_ip','')) as pipe:
                def blocks():
                    reported = None
                    while not stop.is_set():
                        try:
                            block = pipe.get(timeout=.25)
                        except queue.Empty:
                            continue
                        if block is None:
                            if pipe.feed.released:
                                raise freeview.ReceiverStopped()
                            if pipe.feed.preempted:
                                raise freeview.ReceiverBusy()
                            raise RuntimeError('Freeview signal lost.')
                        reading = pipe.feed.strength
                        if reading is not None and reading is not reported:
                            reported = reading
                            report(reading)
                        yield block
                yield blocks()
        except Busy:
            raise freeview.ReceiverBusy('All receivers are in use.')

    @contextlib.contextmanager
    def exclusive(self,stop=None,kind='tv'):
        with self.lock:
            self.lock.wait_for(lambda:self.closed or self.available(self.count(),kind) is not None,timeout=1.5)
            index = self.available(self.count(),kind)
            if self.closed or index is None:
                raise RuntimeError('All receivers are in use.')
            self.scans.add(index)
            self.scan_kinds[index] = kind
            if stop is not None:
                self.scan_stops[index]=stop
        try:
            with self.device(index).exclusive('tv'):
                yield index
        except Busy:
            raise RuntimeError('Another TV is using the receiver.')
        finally:
            with self.lock:
                self.device(index).scan_hz = None
                self.scan_stops.pop(index,None)
                self.scans.discard(index)
                self.scan_kinds.pop(index,None)
                self.lock.notify_all()

    def close(self):
        with self.lock:
            self.closed = True
            for feed in self.feeds.values():
                feed.stop.set()
                feed.publish(None)
            self.lock.notify_all()
            self.lock.wait_for(lambda:not self.feeds,timeout=6)


@contextlib.contextmanager
def station_picture(item):
    """Pass only bundled artwork to FFmpeg. The USB audio still owns stdin."""
    name = item.get('logo')
    if item['mode']=='TV':
        yield None
        return
    image = channel_icons.render(item['badge']) if item.get('badge') else channel_icons.FILES.get(name)
    if not image:
        yield None
        return
    # The Docker root filesystem is read-only. Use the mounted data directory.
    with contextlib.ExitStack() as stack:
        try:
            directory = Path(__file__).resolve().parent/'.scanner-data'
            directory.mkdir(exist_ok=True)
            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=directory))
            path = Path(tmp)/name
            path.write_bytes(image)
        except OSError:
            path = None  # Still provide audio when storage is unavailable.
        yield path


def command(item,picture=None,video_fd=None):
    exe = freeview.ffmpeg()
    if item['mode']=='TV':
        # Keep the browser's H.264/AAC settings, but use live transport packets.
        args = freeview.command(exe,item['sid'])
        args = args[:args.index('-movflags')]
        args[args.index('-analyzeduration')+1] = '1300000'
        args[args.index('-ss')+1] = '0'
        if item.get('emby_tv'):
            # Emby's H.264 reader rejects the anamorphic 64:45 pixel aspect
            # on BBC SD. Preserve the broadcast display ratio with square
            # pixels. Pad narrower material rather than stretching it.
            args[args.index('-vf')+1] = (
                "yadif=mode=send_frame,scale='min(1024,2*round(288*dar))':"
                "'min(576,2*round(512/dar))',setsar=1,"
                "pad=1024:576:(ow-iw)/2:(oh-ih)/2,format=yuv420p")
            args[args.index('-level:v')+1] = '3.1'
            # Keep three-second HLS cuts on exact one-second IDRs even on
            # scene changes. Each cut can be decoded without the previous one.
            args += ['-sc_threshold','0','-flags:v','+cgop',
                     '-x264-params','repeat-headers=1:aud=1',
                     '-maxrate:v','4500k','-bufsize:v','4500k']
    else:
        args = [exe,'-nostdin','-loglevel','error','-protocol_whitelist','pipe',
                '-f','s16le','-ar','25000','-ac','1','-probesize','4096',
                '-analyzeduration','0','-i','pipe:0']
        if video_fd is not None:
            # Preserve the advertised codec, stream order and 25 fps keyframe
            # cadence used by Emby and VLC. Only the RF display needs 10 fps.
            video = '1:v:0'
            tracks = (video,'0:a:0') if item.get('emby_radio') else ('0:a:0',video)
            args += ['-protocol_whitelist','pipe','-f','rawvideo','-pixel_format','rgb24',
                     '-video_size','960x540','-framerate',str(radio_display.FPS),
                     '-probesize','32','-analyzeduration','0','-i',f'pipe:{video_fd}',
                     '-map',tracks[0],'-map',tracks[1],'-filter_threads','1',
                     '-vf','format=yuv420p,fps=25','-c:v','libx264','-preset','veryfast',
                     '-crf','18','-tune','zerolatency','-profile:v','baseline','-threads:v','1',
                     '-g','25','-sc_threshold','0','-shortest']
        elif picture:
            # Composite one frame, then repeat that frame in memory. Stop with
            # the live audio and insert a keyframe each second for late joiners.
            # Emby probes a run of frames on every attempt, including software
            # fallback. At 10 fps the two probes can exhaust Edge's HLS timeout.
            fps = 25
            graph = ('[1:v]scale=640:324:force_original_aspect_ratio=decrease:'
                     'force_divisible_by=2,setsar=1,format=rgba[logo];'
                     f'color=c=0x10252e:s=960x540:r={fps}:d=0.1[bg];'
                     '[bg][logo]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p,'
                     f'loop=loop=-1:size=1:start=0,setpts=N/({fps}*TB)[v]')
            # New Emby TS URLs match Freeview's video-first stream layout.
            # Existing clients can have cached "-map 0:0 -vn" for older URLs.
            tracks = ['[v]','0:a:0'] if item.get('emby_radio') else ['0:a:0','[v]']
            args += ['-protocol_whitelist','file','-framerate',str(fps),'-i',str(picture),
                     '-filter_complex_threads','1','-filter_complex',graph,'-map',tracks[0],'-map',tracks[1],
                     '-c:v','libx264','-preset','veryfast','-crf','18','-tune','zerolatency',
                     '-profile:v','baseline','-threads:v','1','-g',str(fps),'-shortest']
        args += ['-c:a','aac','-ar','48000','-ac','2','-b:a','128k']
    return args+['-muxdelay','0','-muxpreload','0','-flush_packets','1','-f','mpegts','pipe:1']


def notice_command(item):
    # Pre-encoded H.264 and two AAC tracks. Remux at live speed with continuous
    # timestamps so each viewer costs no tuner and no video encoder.
    tv = item['mode']=='TV'
    audio = '0:a:1' if tv else '0:a:0'
    video = '0:v:0' if tv else '0:v:1'
    tracks = (video,audio) if tv or item.get('emby_radio') else (audio,video)
    return [freeview.ffmpeg(),'-nostdin','-loglevel','error','-stream_loop','-1','-re',
            '-i',str(Path(__file__).with_name('receiver-busy.mp4')),
            '-map',tracks[0],'-map',tracks[1],'-c','copy','-muxdelay','0','-muxpreload','0',
            '-flush_packets','1','-f','mpegts','pipe:1']


def browser_mux(args):
    # Same encoders and receiver as the transport stream. Start each handover
    # with fresh MP4 decoder configuration for the new picture and audio.
    return args[:args.index('-muxdelay')]+[
        '-movflags','empty_moov+default_base_moof+frag_keyframe',
        '-frag_duration','250000','-flush_packets','1','-f','mp4','pipe:1']


def media_chunk(out,mp4):
    if not mp4:
        return out.read1(65536)
    # Never switch sources in the middle of an MP4 box. These are small
    # non-extended boxes from our own fragmented FFmpeg output.
    header = out.read(8)
    size = int.from_bytes(header[:4],'big')
    if len(header)!=8 or not 8<=size<=8388608:
        return b''
    body = out.read(size-8)
    return header+body if len(body)==size-8 else b''


def continue_mux(args,offset):
    if offset:
        # A fresh muxer restarts the counters on the same stream IDs.
        args[-1:-1] = ['-output_ts_offset',str(offset),'-mpegts_flags','+initial_discontinuity']
    return args


def packet_pts(data,pos,video_only=False):
    """Read a presentation timestamp at a TS payload start, in 90 kHz ticks."""
    if not data[pos+1]&0x40 or not data[pos+3]&0x10:
        return None
    start = pos+4+(1+data[pos+4] if data[pos+3]&0x20 else 0)
    if start+14>pos+188 or data[start:start+3]!=b'\x00\x00\x01':
        return None
    if data[start+3]!=0xe0 and (video_only or data[start+3]!=0xc0):
        return None
    if not data[start+7]&0x80:
        return None
    a,b,c,d,e = data[start+9:start+14]
    return ((a&14)<<29)|(b<<22)|((c>>1)<<15)|(d<<7)|(e>>1)


def busy_command(item):
    # Feed rendered status through a pipe. User names never become filter text.
    args = notice_command(item)
    first = args.index('-map')
    for i in (first+1, first+3):
        if args[i].startswith('0:v:'):
            args[i] = '1:v:0'
    args[first:first] = ['-f','image2pipe','-framerate','2','-vcodec','png',
                         '-probesize','32','-analyzeduration','1','-i','pipe:0']
    pos = args.index('-c')
    args[pos:pos+2] = ['-c:a','copy','-vf','fps=25,format=yuv420p','-c:v','libx264',
                       '-threads:v','1','-preset','veryfast','-tune','zerolatency',
                       '-profile:v','baseline','-g','25','-sc_threshold','0']
    return args


def wait_for_tuner(item,write,retry,stopped,offset=0,receivers=None):
    """Cut at a video PES boundary and resume the same MPEG-TS presentation clock."""
    options = dict(stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    command = notice_command(item)
    if receivers:
        command = busy_command(item)
        options['stdin'] = subprocess.PIPE
    mp4 = item.get('browser_mp4')
    args = browser_mux(command) if mp4 else continue_mux(command,offset)
    with subprocess.Popen(args,**options) as process:
        def cards():
            start = time.monotonic()
            try:
                while process.poll() is None:
                    rows = receivers()
                    page = int((time.monotonic()-start)//5)%max(1,(len(rows)+2)//3)
                    process.stdin.write(channel_icons.busy_card(rows,item['mode']=='TV',page))
                    process.stdin.flush()
            except (ValueError,OSError):
                pass
            finally:
                with contextlib.suppress(OSError,ValueError):
                    process.stdin.close()
        if receivers:
            writer = threading.Thread(target=cards,daemon=True)
            writer.start()
        pending = b''
        pipe = None
        check = time.monotonic()+.5
        try:
            while not stopped() and (chunk:=media_chunk(process.stdout,mp4)):
                if mp4:
                    if time.monotonic()>=check:
                        pipe = retry()
                        if pipe is not None:
                            return pipe,0
                        check = time.monotonic()+.5
                    write(chunk)
                    continue
                data = pending+chunk
                end = len(data)//188*188
                pending = data[end:]
                if not end:
                    continue
                if pipe is None and time.monotonic()>=check:
                    pipe = retry()
                    check = time.monotonic()+.5
                if pipe is not None:
                    # Don't split a frame or splice in the middle of a TS packet.
                    # The bundled notice has no B frames. Read the next video
                    # timestamp, accounting for the optional adaptation field.
                    for pos in range(0,end,188):
                        pts = packet_pts(data,pos,video_only=True)
                        if pts is None:
                            continue
                        if pos:
                            write(data[:pos])
                        return pipe,pts/90000+.04
                write(data[:end])
        finally:
            process.kill()
            if receivers:
                writer.join(timeout=1)
    return None,0


def stream(pipe,item,write,stopped=lambda:False,offset=0):
    options = dict(stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    with station_picture(item) as picture, contextlib.ExitStack() as stack:
        mp4 = item.get('browser_mp4')
        video = None
        if os.name=='posix' and item['mode']!='TV' and getattr(pipe.feed,'history',None) is not None:
            try:
                display = radio_display.Display(item,picture,pipe.feed.history)
                video = radio_display.PicturePipe(display)
                stack.callback(video.close)
                options['pass_fds'] = (video.reader,)
            except (OSError,ValueError):
                logging.warning('Could not open live radio display, using station picture')
        args = command(item,picture,video.reader if video else None)
        args = browser_mux(args) if mp4 else continue_mux(args,offset)
        process = stack.enter_context(subprocess.Popen(args,**options))
        if video:
            video.start()
        done = threading.Event()
        last = time.monotonic()
        def feed():
            try:
                while not done.is_set():
                    block = pipe.get(timeout=10)
                    if block is None:
                        break
                    if video:
                        video.advance(len(block))
                    process.stdin.write(block)
                    if picture or video:
                        process.stdin.flush()
            except (OSError,queue.Empty):
                pass
            finally:
                if video:
                    video.finish()
                with contextlib.suppress(OSError):
                    process.stdin.close()
                # Drain the last encoded frame before changing to the notice.
                if not pipe.feed.preempted:
                    process.kill()

        def guard():
            while not done.wait(.5):
                if stopped() or time.monotonic()-last>18:
                    process.kill()
                    break

        writer = threading.Thread(target=feed,daemon=True)
        writer.start()
        threading.Thread(target=guard,daemon=True).start()
        pending = b''
        latest = None
        try:
            while chunk:=media_chunk(process.stdout,mp4):
                if mp4:
                    write(chunk)
                    last = time.monotonic()
                    continue
                data = pending+chunk
                end = len(data)//188*188
                pending = data[end:]
                if not end:
                    continue
                for pos in range(0,end,188):
                    pts = packet_pts(data,pos)
                    if pts is not None and (latest is None or (pts-latest)%(1<<33)<(1<<32)):
                        latest = pts
                write(data[:end])
                last = time.monotonic()
            # Leave room for one 25 fps frame and AAC encoder priming.
            return offset if latest is None else latest/90000+.064
        finally:
            done.set()
            process.kill()
            writer.join(timeout=.4)


class Handler(BaseHTTPRequestHandler):
    server_version = 'EasySDR'
    sys_version = ''

    def log_message(self,*args):
        pass  # Never log URLs containing credentials.

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def record(self,event):
        # No request targets, headers, user agents, credentials or link keys.
        self.server.note(self.client_address[0],event)

    def reply(self,status,obj,mime='application/json'):
        payload = obj if isinstance(obj,bytes) else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Cache-Control','public, max-age=86400' if mime.startswith('image/') else 'no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(payload)

    def serve_stream(self,item):
        server = self.server
        if self.command=='HEAD':
            return self.reply(200,b'','video/mp2t')
        started = False
        def output(chunk):
            nonlocal started
            if not started:
                self.send_response(200)
                self.send_header('Content-Type','video/mp2t')
                self.send_header('Cache-Control','no-store')
                self.send_header('Connection','close')
                self.end_headers()
                started = True
            self.wfile.write(chunk)
        def disconnected():
            # Emby can abandon its probe before a receiver becomes free.
            # An EOF must cancel the pending reservation even between writes.
            try:
                return bool(select.select([self.connection],[],[],0)[0]) and not self.connection.recv(1,socket.MSG_PEEK)
            except OSError:
                return True
        server.hub.play(item,output,disconnected,client_ip=self.client_address[0])
        if not started:
            self.reply(503,dict(error='No signal'))

    def handle_request(self):
        server = self.server
        if (self.headers.get('Host','') not in (server.host,server.host+':'+str(PORT))
                or len(self.path)>4096):
            self.record('Address rejected')
            return self.reply(403,{})
        url = urlsplit(self.path)
        path = url.path.rstrip('/') or '/'
        query = url.query
        if self.command in ('GET','HEAD') and path.startswith(('/art/','/radio-art/')):
            _,directory,name = path.split('/',2)
            folder = 'radio-art' if directory=='radio-art' else 'programme-art'
            if not programme.ART.fullmatch(name):
                return self.reply(404,{})
            try:
                image = (server.hub.data/folder/name).read_bytes()
            except OSError:
                return self.reply(404,{})
            return self.reply(200,image,'image/png' if name.endswith('.png') else 'image/jpeg')
        if self.command in ('GET','HEAD') and path.startswith(('/icons/','/groups/')):
            _,folder,file = path.split('/',2)
            image = artwork(server.hub.data,folder,file)
            if not image:
                return self.reply(404,{})
            if path.startswith('/groups/') and self.client_address[0]==server.emby:
                server.emby_group_request = int(time.time())
            return self.reply(200,image,'image/png' if path.endswith('.png') else 'image/jpeg')
        if self.command in ('GET','HEAD') and path=='/' and not query:
            self.record('Server check')
            return self.reply(200,b'Easy SDR','text/plain')
        if self.command=='OPTIONS':
            self.record('Connection check')
            return self.reply(204,b'')
        emby_stream = re.fullmatch(r'/emby-(radio|tv)/([a-f0-9]{32})/([0-9]{1,10})\.ts',path)
        if emby_stream:
            kind,token,key = emby_stream.groups()
            if (self.command not in ('GET','HEAD') or not server.rtsp_enabled
                    or self.client_address[0]!=server.emby
                    or not hmac.compare_digest(token,server.token(kind+':'+key))):
                return self.reply(403,{})
            item = server.catalogue().items.get(int(key))
            if not item or (item['mode']=='TV')!=(kind=='tv'):
                return self.reply(404,{})
            return self.serve_stream(dict(item,emby_radio=kind=='radio',emby_tv=kind=='tv'))
        params = {}
        if self.command=='POST':
            length = int(self.headers.get('Content-Length','0'))
            if not 0<=length<=4096 or 'Transfer-Encoding' in self.headers:
                return self.reply(400,{})
            body = self.rfile.read(length).decode()
            if body and self.headers.get_content_type()=='application/json':
                obj = json.loads(body)
                if not isinstance(obj,dict):
                    raise ValueError()
                params = {k:str(v) for k,v in obj.items() if type(v) in (str,int)}
            else:
                query += '&'+body
        params.update((k,v[-1]) for k,v in parse_qs(query,max_num_fields=40).items())
        user,password = params.get('username',''),params.get('password','')
        parts = unquote(url.path).strip('/').split('/')
        if path in ('/tv.m3u','/tv.xml'):
            # Direct Emby links require a trusted source IP. Never trust forwarding headers.
            if not server.rtsp_enabled or self.client_address[0] not in (server.host,server.emby):
                return self.reply(403,{})
            if path=='/tv.xml':
                return self.reply(200,server.catalogue().xml(server.host),'application/xml; charset=utf-8')
            emby = self.client_address[0]==server.emby
            if emby:
                server.emby_playlist_request = int(time.time())
            return self.reply(200,server.catalogue().playlist(server,emby=emby),
                              'audio/x-mpegurl; charset=utf-8')
        if parts[0]=='live':
            parts = parts[1:]
        if parts[0]=='playlist':
            return self.reply(404,{})
        live = len(parts)==3
        if live:
            user,password,file = parts
        api = path in ('/player_api.php','/panel_api.php','/')
        if user!=server.username or not hmac.compare_digest(password.encode(),server.password.encode()):
            self.record(('Xtream' if api else 'HTTP')+(' · login rejected' if user or password else ' · no login sent'))
            return self.reply(401,dict(user_info=dict(auth=0)))
        if api:
            listing = params.get('action') not in (None,'','get_user_info','user_info','auth')
            self.record('Xtream · '+('list requested' if listing else 'login accepted'))
        catalogue = Catalogue(server.hub.data)
        if live:
            key,_,suffix = file.partition('.')
            item = catalogue.items.get(int(key)) if key.isdecimal() else None
            if not item or suffix not in ('','ts'):
                return self.reply(404,{})
            return self.serve_stream(item)
        if url.path=='/xmltv.php':
            return self.reply(200,catalogue.xml(server.host),'application/xml; charset=utf-8')
        if not api:
            return self.reply(404,{})
        action = params.get('action')
        if not action or action in ('get_user_info','user_info','auth'):
            now = int(time.time())
            self.reply(200,dict(user_info=dict(username=server.username,password=password,auth=1,status='Active',
                message='Easy SDR',exp_date=None,is_trial='0',active_cons=str(len(server.hub.viewers)),
                created_at='0',max_connections='0',allowed_output_formats=['ts']),
                server_info=dict(url=server.host,port=str(PORT),https_port='0',server_protocol='http',
                rtmp_port='0',timezone='UTC',timestamp_now=now,
                time_now=time.strftime('%Y-%m-%d %H:%M:%S',time.gmtime(now)))))
        elif action=='get_live_categories':
            self.reply(200,catalogue.live_categories(server.host))
        elif action=='get_live_streams':
            self.reply(200,catalogue.streams(params.get('category_id',''),server.host))
        elif action in ('get_short_epg','get_simple_data_table'):
            self.reply(200,catalogue.epg(int(params.get('stream_id','0'))))
        else:
            self.reply(200,[])  # No VOD or series.

    def do_GET(self):
        try:
            self.handle_request()
        except (ValueError,UnicodeError):
            self.reply(400,{})
        except OSError:
            pass

    do_OPTIONS = do_HEAD = do_POST = do_GET


class Server(ThreadingHTTPServer):
    emby = ''
    emby_playlist_request = emby_group_request = 0

    def __init__(self,*args,**kwargs):
        self.recent = deque(maxlen=8)
        super().__init__(*args,**kwargs)

    def note(self,ip,event):
        if ip!=self.host and not ipaddress.ip_address(ip).is_loopback:
            self.recent.append(time.strftime('%H:%M:%S')+' · '+ip+' · '+event)

    def verify_request(self,request,client_address):
        allowed = ipaddress.ip_address(client_address[0]) in self.network
        if not allowed:
            self.note(client_address[0],'Outside home subnet')
        elif not ipaddress.ip_address(client_address[0]).is_loopback:
            self.note(client_address[0],'Connected')
        return allowed


def valid_login(username,password):
    return (isinstance(username,str) and isinstance(password,str)
            and re.fullmatch(r'[A-Za-z0-9_.-]{1,48}',username)
            and re.fullmatch(r'[A-Za-z0-9_.!~-]{12,96}',password))


class Sharing:
    def __init__(self,radio,data):
        self.radio,self.data = radio,data
        self.hub = Hub(radio,data)
        self.path = data/'home-tv.json'
        self.lock = threading.Lock()
        self.server = None
        self.error = ''
        self.host = None
        self.username = USER
        self.password = ''
        self.rtsp = None
        self.rtsp_enabled = False
        self.emby = ''
        self.secret = secrets.token_hex(32)
        if self.path.is_file():
            try:
                saved = json.loads(self.path.read_text(encoding='utf8'))
                self.host,self.password = saved['host'],saved['password']
                self.username = saved.get('username',USER)
                self.rtsp_enabled = bool(saved.get('rtsp',False))
                self.secret = saved.get('secret',self.secret)
                self.emby = saved.get('emby','')
                if saved['enabled']:
                    self.start()
            except (OSError,ValueError,KeyError,TypeError):
                self.error = 'Check the home network address and restart sharing.'

    def configure_record(self,config,client_ip=""):
        # The remote control socket can outlive both a browser and a tuner change.
        recorder = self.radio.remote
        with self.lock, self.hub.lock, recorder.lock:
            if config.get('action')=='set' and not recorder.tab and config.get('version')==recorder.version:
                target = self.hub.radio_device(record=True)
                if not target:
                    recorder.error = 'No free SDR assigned to radio. Check Advanced settings.'
                    return
                recorder.radio = target
            original = recorder.tab
            recorder.configure(config)
            if recorder.tab is not None and recorder.tab is not original:
                recorder.tab.client_ip = client_ip

    def token(self,key):
        return hmac.digest(self.secret.encode(),key.encode(),'sha256').hex()[:32]

    def start(self):
        if not self.host or self.host!=address() or not valid_login(self.username,self.password):
            raise ValueError('Network changed')
        bind = '0.0.0.0' if os.getenv('SCANNER_CONTAINER')=='1' else self.host
        server = Server((bind,PORT),Handler)
        server.username = self.username
        server.emby = self.emby
        server.host,server.password = self.host,self.password
        server.network = ipaddress.ip_network(self.host+'/24',strict=False)
        server.hub = self.hub
        server.token = self.token
        server.catalogue = lambda: Catalogue(self.data)
        server.rtsp_enabled = False
        self.server = server
        threading.Thread(target=server.serve_forever,daemon=True).start()
        if self.rtsp_enabled:
            try:
                device = rtsp.Server((bind,RTSP_PORT),rtsp.Handler)
            except OSError:
                self.error = 'RTSP could not start. Check TCP port 8554.'
                return
            device.host,device.network = server.host,server.network
            device.username,device.password = self.username,self.password
            device.hub,device.catalogue = server.hub,server.catalogue
            device.token = self.token
            self.rtsp = device
            server.rtsp_enabled = True
            threading.Thread(target=device.serve_forever,daemon=True).start()

    def close(self):
        if self.rtsp:
            self.rtsp.shutdown()
            self.rtsp.server_close()
            self.rtsp = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server.hub.close()
            self.hub = Hub(self.radio,self.data,assignments=self.hub.assignments)
            self.server = None

    def save(self,enabled):
        self.data.mkdir(exist_ok=True,parents=True)
        temp = self.path.with_suffix('.tmp')
        with os.fdopen(os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600),'w') as file:
            json.dump(dict(host=self.host,username=self.username,password=self.password,enabled=enabled,
                           rtsp=self.rtsp_enabled,secret=self.secret,
                           emby=self.emby),file)
        temp.replace(self.path)

    def change(self,action,username='',password=''):
        with self.lock:
            if action=='emby':
                previous = self.emby
                try:
                    if not self.server or not isinstance(username,str):
                        raise ValueError()
                    if username and ipaddress.IPv4Address(username) not in self.server.network:
                        raise ValueError()
                    self.emby = username
                    self.save(True)
                    if previous!=username:
                        self.server.emby_playlist_request = self.server.emby_group_request = 0
                    self.server.emby = username
                except (ValueError,OSError):
                    self.emby = previous
                    return dict(invalid=True,error='Enter an IPv4 address on this home network or clear it.')
            if action=='login':
                if not valid_login(username,password):
                    return dict(invalid=True,error='Enter a valid username and a password of at least 12 characters.')
                self.username,self.password = username,password
            if action in ('download','downloadPrompt') and self.rtsp:
                return dict(m3u=Catalogue(self.data).playlist(self.server,action=='download').decode())
            if action=='links' and self.rtsp:
                cat = Catalogue(self.data)
                return dict(links=[[key,cat.categories[c['category']],c['name'],self.token(str(key))]
                                   for key,c in cat.items.items()])
            if action in ('rtspOn','rtspOff'):
                self.rtsp_enabled = action=='rtspOn'
            if action in ('enable','disable','reset','login','rtspOn','rtspOff'):
                if action in ('reset','login','disable','rtspOff'):
                    self.secret = secrets.token_hex(32)
                self.close()
                self.error = ''
                try:
                    self.host = address()
                    if not self.password or action=='reset':
                        self.password = ''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(16))
                    enabled = action!='disable'
                    self.save(enabled)
                    if enabled:
                        self.start()
                except (OSError,ValueError):
                    self.error = 'Unable to save or start sharing. Check the LAN address, folder and port 8790.'
            active = self.server
            viewers = []
            if active:
                with active.hub.lock:
                    viewers = [v for p,v in active.hub.viewers.items() if p not in active.hub.browser_pipes]
            return dict(recent=list(active.recent) if active else [],emby=self.emby,
                        embyPlaylistRequest=active.emby_playlist_request if active else 0,
                        embyGroupRequest=active.emby_group_request if active else 0,
                        enabled=bool(active),saved=action=='login',rtsp=bool(self.rtsp),host=self.host,rtspPort=RTSP_PORT,
                        embySaved=action=='emby',url=f'http://{self.host}:{PORT}' if active else '',
                        username=self.username,password=self.password if active else '',error=self.error,viewers=viewers)
