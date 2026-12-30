"""Local browser host. Run with --open to start or reopen the scanner."""
import contextlib
import freeview
import iptv
import programme
import radio_guide
import recording
from remote_recording import Remote
from functools import partial
import logging
import ipaddress
import socket as net
import os
import json
import queue
import re
import sys
import threading
import time
import urllib.request
import webbrowser
import web_account
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if sys.platform=='win32':
    sys.path.insert(0, str(ROOT / '.runtime'))
from websockets.sync.server import serve
from websockets.exceptions import ConnectionClosed
from receiver import capture, DEFAULT_PLAN
from gain_memory import GainHistory
from national import open_store

CONTAINER = os.getenv('SCANNER_CONTAINER') == '1'
BRIDGE = '--helper' in sys.argv
EXTERNAL = not BRIDGE and ('--desktop' in sys.argv or os.getenv('SCANNER_RECEIVER') == 'helper')
ADDRESS = '0.0.0.0' if CONTAINER else '127.0.0.1'
PORT = 8787 if BRIDGE else 8080
HOST = f"127.0.0.1:{int(os.getenv('SCANNER_PORT', PORT)) if CONTAINER else PORT}"
URL = 'http://' + HOST
ORIGINS = ['http://127.0.0.1:8080', 'http://127.0.0.1:18085'] if BRIDGE else [URL]
READY = 'Easy SDR 4 ' + ('helper' if BRIDGE else 'docker' if CONTAINER else 'windows' if EXTERNAL else 'local')
STREAM = '127.0.0.1:8787' if EXTERNAL else HOST
DATA = ROOT/'.scanner-data'

def dashboard_origins(public, lan):
    # These are browser origins. The proxy can talk HTTP to both backends.
    origins = {}
    hosts = [(public,'https')]
    if lan:
        hosts.extend((name.strip(),'http') for name in lan.split(','))
    for host, scheme in hosts:
        if not host:
            continue
        if (host.lower() in (HOST,*origins) or
                not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]{1,5})?',host)):
            raise ValueError('Use distinct dashboard hostnames with optional ports, without a scheme or path.')
        origins[host.lower()] = scheme+'://'+host.lower()
    return origins


DASHBOARDS = dashboard_origins(os.getenv('SCANNER_PUBLIC_HOST'),os.getenv('SCANNER_LAN_HOST')) if CONTAINER else {}
ACCOUNT = None
if DASHBOARDS:
    if EXTERNAL or BRIDGE:
        raise ValueError('The LAN dashboard requires a direct receiver.')
    ORIGINS.extend(DASHBOARDS.values())


def page(demo=False):
    # Use the approved demo's exact markup and CSS. No simulation script is
    # included in the served page, even while the receiver is unavailable.
    source = (ROOT / 'Easy SDR Scanner.html').read_text(encoding='utf-8')
    if demo:
        return source.replace('<script>', '<script src="/demo.js"></script>').split('</script>',1)[0] + '</script></body></html>'
    markup, _ = source.split('<script>', 1)
    markup = (markup.replace('DEMO MODE', 'CONNECTING')
              .replace('Simulated waterfall', 'Live waterfall')
              .replace('Scanner demo', 'Scanner live').replace('Touch demo', 'Touch live'))
    manager = (ROOT/'presets.html').read_text(encoding='utf-8')
    tv = (ROOT/'freeview.html').read_text(encoding='utf-8')
    return markup + manager + tv + f'<script src="/presets.js"></script><script src="/search.js"></script><script src="/recording.js"></script><script src="/live.js" data-stream="{STREAM}"></script><script src="/freeview.js"></script></body></html>'


def local_redirect(host, path):
    # Only redirect entry pages. Never trust an alias as an account or socket
    # origin and never use the supplied Host as the redirect destination.
    if BRIDGE or path not in ('/', '/check', '/demo'):
        return None
    name, _, port = host.partition(':')
    if not name or len(name)>253 or not any(c.isalpha() for c in name):
        return None
    if '.' in name and not name.endswith(('.local','.lan','.home','.home.arpa',
                                          '.unifi','.internal','.localdomain','.localhost')):
        return None
    if not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',part)
               for part in name.split('.')):
        return None
    targets = DASHBOARDS.items() if DASHBOARDS else [(HOST,URL)]
    for address, origin in targets:
        if origin.startswith('http://') and (address.partition(':')[2] or '80')==(port or '80'):
            return origin+path
    return None


def request(conn, req):
    host = req.headers.get('Host','').lower()
    dashboard = DASHBOARDS.get(host)
    if host != HOST and not dashboard:
        target = local_redirect(host,req.path)
        if target and 'Upgrade' not in req.headers:
            response = conn.respond(302,'Opening Easy SDR')
            response.headers['Location'] = target
            response.headers['Cache-Control'] = 'no-store'
            return response
        return conn.respond(403, 'Local access only')
    assets = {'/app.webmanifest':'application/manifest+json','/worker.js':'text/javascript',
              '/icon-192.png':'image/png','/icon-512.png':'image/png','/icon-mask.png':'image/png'}
    if not BRIDGE and req.path in assets:
        response = conn.respond(200,'')
        response.body = (ROOT/req.path[1:]).read_bytes()
        for key in ('Content-Type','Content-Length'):
            del response.headers[key]
        response.headers['Content-Type'] = assets[req.path]
        response.headers['Content-Length'] = str(len(response.body))
        response.headers['Cache-Control'] = 'no-cache'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response
    if DASHBOARDS:
        origin = dashboard or URL
        if req.headers.get('Origin',origin)!=origin:
            return conn.respond(403,'Invalid origin')
        if req.path not in ('/ready','/account.js') and not ACCOUNT.valid(ACCOUNT.cookie(req.headers)):
            if req.path not in ('/','/check','/demo'):
                return conn.respond(401,'Sign in required')
            response = conn.respond(200,(ROOT/'login.html').read_text(encoding='utf8'))
            del response.headers['Content-Type']
            response.headers['Content-Type'] = 'text/html; charset=utf-8'
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Content-Security-Policy'] = ("default-src 'none'; img-src 'self'; manifest-src 'self'; worker-src 'self'; script-src 'self'; "
                "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            return response
    if not DASHBOARDS and not EXTERNAL and req.path=='/activity':
        if req.headers.get('Origin') not in ORIGINS:
            return conn.respond(403,'Local app only')
        return None
    if (not EXTERNAL and req.path in ('/home-tv','/remote-record','/receivers','/spectrum','/boats','/boats-online','/vessel-photo','/planes','/planes-online','/flight-info','/station','/airvoice')) or (not BRIDGE and req.path=='/record'):
        if req.headers.get('Origin') not in ORIGINS:
            return conn.respond(403,'Local app only')
        return None
    if (not EXTERNAL and req.path in ('/stream','/probe','/freeview')) or (not BRIDGE and req.path=='/library'):
        return None
    if req.path == '/ready':
        body, mime = READY, 'text/plain'
    elif BRIDGE:
        return conn.respond(404, 'Receiver helper only')
    elif req.path == '/':
        body, mime = page(), 'text/html'
        activity = (ROOT/'activity.html').read_text(encoding='utf8')
        scripts = ('<script src="/account.js"></script><script src="/activity.js"></script>'
                   if DASHBOARDS else f'<script src="/activity.js" data-receiver="{STREAM}"></script>')
        drive = (ROOT/'drive.html').read_text(encoding='utf8')
        spectrum_view = (ROOT/'spectrum.html').read_text(encoding='utf8')
        marine = (ROOT/'boat.html').read_text(encoding='utf8')
        aircraft = (ROOT/'plane.html').read_text(encoding='utf8')
        body = body.replace('</body>',activity+scripts+drive+'<script src="/drive.js"></script>'
                            +aircraft+'<script src="/plane.js"></script>'+marine+'<script src="/boat.js"></script>'+spectrum_view+'<script src="/spectrum.js"></script></body>')
    elif req.path=='/plane.json':
        response=conn.respond(200,'')
        response.body=(ROOT/'plane.json.gz').read_bytes()
        del response.headers['Content-Type']
        del response.headers['Content-Length']
        response.headers['Content-Type']='application/json'
        response.headers['Content-Encoding']='gzip'
        response.headers['Content-Length']=str(len(response.body))
        response.headers['Cache-Control']='private, max-age=86400'
        return response
    elif req.path=='/leaflet.css':
        body,mime=(ROOT/'leaflet.css').read_text(encoding='utf8'),'text/css'
    elif req.path in ('/activity.js','/drive.js','/plane.js','/boat.js','/spectrum.js','/leaflet.js') or (DASHBOARDS and req.path=='/account.js'):
        body, mime = (ROOT/req.path[1:]).read_text(encoding='utf8'),'text/javascript'
    elif req.path == '/radio-now':
        titles = radio_guide.now_playing(DATA,iptv.Catalogue(DATA).items.values())
        body, mime = json.dumps(titles), 'application/json'
    elif req.path == '/demo':
        body, mime = page(True), 'text/html'
    elif req.path == '/demo.js':
        body = (ROOT/'Easy SDR Scanner.html').read_text(encoding='utf-8').split('<script>',1)[1].split('</script>',1)[0]
        mime = 'text/javascript'
    elif req.path == '/check':
        body = (ROOT/'check.html').read_text(encoding='utf-8').replace('@@STREAM@@', STREAM)
        mime = 'text/html'
    elif req.path in ('/freeview.js', '/live.js', '/player.js', '/presets.js', '/check.js', '/search.js', '/recording.js'):
        body, mime = (ROOT/req.path[1:]).read_text(encoding='utf-8'), 'text/javascript'
    elif req.path == '/favicon.ico':
        return conn.respond(204, '')
    else:
        return conn.respond(404, 'Not found')
    if dashboard and mime=='text/html':
        body = body.replace(f'data-stream="{STREAM}"',f'data-stream="{host}"')
    response = conn.respond(200, body)
    del response.headers['Content-Type']
    response.headers['Content-Type'] = mime + '; charset=utf-8'
    response.headers['Cache-Control'] = 'no-store'
    endpoints = dashboard.replace('http','ws',1) if dashboard else f'ws://{HOST} ws://{STREAM}'
    response.headers['Content-Security-Policy'] = (
        "default-src 'none'; img-src 'self' data: https://airport-data.com/images/aircraft/thumbnails/ https://openvesselphotos.org/v1/mmsi/; manifest-src 'self'; worker-src 'self'; media-src 'self' blob:; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        f"connect-src 'self' {endpoints}; frame-ancestors 'none'; base-uri 'none'")
    return response


def parse_plan(message):
    items = json.loads(message)
    if not isinstance(items,list) or len(items) not in (16,40):
        raise ValueError('Expected 16 or 40 slots')
    result = []
    for item in items:
        if item is None:
            result.append(None)
        elif (isinstance(item,list) and (len(item)==2 or
              (len(item)==3 and item[2] is True and item[1] in ('NFM','AM','WFM')) or
              (len(item)==3 and item[1]=='DAB' and type(item[2]) is int and 0<=item[2]<=65535))
              and type(item[0]) is int
              and 25_000_000<=item[0]<=1_750_000_000 and item[1] in ('NFM','AM','WFM','DAB','RF')):
            result.append(tuple(item))
        else:
            raise ValueError('Invalid receiver channel')
    freqs = [v[0] for v in result if v]
    modes = {v[1] for v in result if v}
    if (modes & {'DAB','RF'} and len(freqs)!=1) or ('WFM' in modes and (len(modes)>1 or len(freqs)>5)):
        raise ValueError('Separate wideband and narrowband channels')
    # Narrowband: 440 kHz for the full US/CEPT CB plan. At 1 MS/s,
    # 440 + 31.25 kHz LO offset still leaves 28.75 kHz before Nyquist.
    span = 440_000 if modes <= {'AM','NFM'} else 400_000
    if not freqs or max(freqs)-min(freqs)>span or len(set(freqs))!=len(freqs):
        raise ValueError('Invalid receiver window')
    return tuple(result)


def parse_gain(value):
    if value == 'auto':
        return None
    gain = float(value)
    if not -20 <= gain <= 80:
        raise ValueError('Invalid RF gain')
    return gain


class Radio:
    """Share a single receiver. Discard stale blocks rather than queueing delay."""
    remote = None

    def __init__(self, source=None, data=DATA, index=0):
        self.data = data
        self.index = index
        self.gain_identity = f'index:{index}'
        self.others = {}
        self.wide_tabs = set()
        self.source = source or partial(capture, wide_requested=lambda:bool(self.wide_tabs),
                                        gain_request=self.current_gain, report_gain=self.report_gain,
                                        device_index=index,
                                        gain_history=lambda:GainHistory(self.data,self.gain_identity))
        self.gain_requests = {}
        self.gain_status = None
        self.tabs = {}
        self.tv_active = False
        self.cancel_use = threading.Event()
        self.cancel_guide = threading.Event()
        self.capturing = False
        self.monitors = set()
        self.lock = threading.Condition()
        self.remote = Remote(self,data,parse_plan,parse_gain)
        threading.Thread(target=self.run, daemon=True).start()

    def device(self,index):
        if not index:
            return self
        with self.lock:
            if index not in self.others:
                self.others[index] = Radio(data=self.data,index=index)
                self.others[index].remote = self.remote
            return self.others[index]

    @property
    def recording_tab(self):
        return self.remote.tab if self.remote and self.remote.radio is self else None

    def streaming(self):
        with self.lock:
            return bool(self.tv_active or any(r.tv_active for r in self.others.values()))

    def current_plan(self):
        with self.lock:
            if self.tv_active or not self.tabs:
                return None
            if self.recording_tab:
                return self.tabs[self.recording_tab]
            return next((p for p in reversed(self.tabs.values()) if p),DEFAULT_PLAN)

    def current_gain(self):
        # The browser controlling the current receiver window owns its gain.
        with self.lock:
            if self.recording_tab:
                return self.gain_requests.get(self.recording_tab)
            for tab, plan in reversed(self.tabs.items()):
                if plan:
                    return self.gain_requests.get(tab)
            return None

    def report_gain(self, control):
        with self.lock:
            self.gain_status = 'gain:'+json.dumps(dict(steps=control.gains, applied=control.setting,
                manual=control.manual is not None and bool(control.gains)))

    def broadcast(self, message, spectrum=None):
        with self.lock:
            if not self.tabs:
                return False
            for tab in self.tabs:
                if tab.full():
                    with contextlib.suppress(queue.Empty):
                        tab.get_nowait()
                tab.put_nowait((*message,spectrum) if spectrum is not None and tab in self.wide_tabs else message)
            return True

    def run(self):
        while True:
            with self.lock:
                self.lock.wait_for(lambda: self.tabs and not self.tv_active and not self.capturing)
                self.capturing = True
            try:
                self.source(self.broadcast, lambda: bool(self.monitors), self.current_plan)
            except Exception as error:
                logging.warning('Receiver: %s', error)
                self.broadcast(receiver_error(error))
                time.sleep(2)
            finally:
                with self.lock:
                    self.capturing = False
                    self.lock.notify_all()

    def refresh_guide(self, data, stopping):
        # Reserve the same capture slot as radio, at lower priority than every
        # listener. An exclusive TV request waits for the current USB read only.
        def interrupted():
            with self.lock:
                return bool(stopping.is_set() or self.cancel_guide.is_set() or self.tabs or self.tv_active)
        with self.lock:
            if self.capturing:
                return False
            self.cancel_guide = threading.Event()
            if interrupted():
                return False
            self.capturing = True
        try:
            self.guide_active = True
            interrupted.report = lambda hz:setattr(self,'scan_hz',hz)
            return freeview.refresh_guide(data,interrupted,device_index=self.index)
        finally:
            self.guide_active = False
            self.scan_hz = None
            with self.lock:
                self.capturing = False
                self.lock.notify_all()

    def guide_loop(self, data, stopping, sharing=None):
        delay = 30
        while not stopping.wait(delay):
            delay = 60
            try:
                target = sharing.hub.guide_device() if sharing else self
                if target and target.refresh_guide(data,stopping):
                    delay = 30*60
            except Exception as error:
                logging.info('Freeview guide refresh deferred: %s',error)
                delay = 300

    @contextlib.contextmanager
    def exclusive(self, owner):
        # Stop the radio at a normal USB block boundary. Wait for close()
        # before acquiring the same interface in DVB-T mode.
        with self.lock:
            if self.tv_active:
                raise iptv.Busy()
            self.cancel_use = threading.Event()
            self.tv_active = owner
            self.lock.notify_all()
        try:
            self.broadcast(owner+':pause')
            with self.lock:
                ready = self.lock.wait_for(lambda: not self.capturing, timeout=6)
            if not ready:
                raise iptv.Busy()
            yield
        finally:
            with self.lock:
                self.tv_active = False
                self.broadcast('tv:resume')
                self.lock.notify_all()

    def television(self, socket):
        try:
            with self.exclusive('tv'):
                freeview.session(socket, DATA/'freeview.json')
        except iptv.Busy:
            socket.send(json.dumps(dict(error='Receiver busy. Close other TV players to use Freeview.')))

    def probe(self, socket):
        # Listen for a real sample block without requesting a new frequency.
        tab = queue.Queue(maxsize=1)
        with self.lock:
            self.tabs[tab] = None
            self.lock.notify()
        try:
            message = tab.get(timeout=7)
            socket.send('live' if isinstance(message,tuple) else message)
        except queue.Empty:
            socket.send('No data yet. Reconnect the USB receiver and try again.')
        finally:
            with self.lock:
                self.tabs.pop(tab,None)

    def read_controls(self, socket, tab):
        # Apply one coherent update per batch. During a slow USB retune a
        # browser can send many stations, of which only the last is relevant.
        # Bound the work so a busy client cannot starve outgoing radio data.
        request = None
        monitor = gain = wide = None
        gain_changed = False
        for _ in range(64):
            try:
                control = socket.recv(timeout=0)
            except TimeoutError:
                break
            if control in ('waterfall:wide','waterfall:off'):
                wide = control=='waterfall:wide'
            elif control in ('monitor', 'squelch'):
                monitor = control == 'monitor'
            elif isinstance(control,str) and control.startswith('display:') and control[8:].isascii() and control[8:].isdigit() and len(control)<=18:
                tab.selected_hz=int(control[8:])
            elif isinstance(control,str) and control.startswith('gain:'):
                try:
                    gain = parse_gain(control[5:])
                except ValueError:
                    raise ValueError('Invalid RF gain') from None
                gain_changed = True
            elif isinstance(control,str) and control.startswith('tune:'):
                try:
                    request = parse_plan(control[5:])
                except ValueError:
                    raise ValueError('Invalid preset frequencies') from None
        with self.lock:
            if wide is not None:
                (self.wide_tabs.add if wide else self.wide_tabs.discard)(tab)
            if monitor is not None:
                (self.monitors.add if monitor else self.monitors.discard)(tab)
            if gain_changed:
                self.gain_requests[tab] = gain
            if request is not None:
                self.tabs.pop(tab)
                self.tabs[tab] = request
        return request, gain_changed

    def handle(self, socket, tab=None, allowed=lambda:True):
        if tab is None:
            tab = queue.Queue(maxsize=5)
            with self.lock:
                self.tabs[tab] = None
                self.lock.notify()
        acknowledged = None
        last_gain = None
        requested = None
        try:
            while True:
                if getattr(tab,'released',False):
                    socket.close(4001,'Stopped in Advanced settings')
                    return
                if not allowed():
                    socket.close(1012,'Receiver assignments changed')
                    return
                try:
                    message = tab.get(timeout=3)
                except queue.Empty:
                    message = str(self.tv_active)+':pause' if self.tv_active else 'Waiting for the USB receiver…'
                if getattr(tab,'released',False):
                    socket.close(4001,'Stopped in Advanced settings')
                    return
                if isinstance(message,tuple):
                    plan, data = message[:2]
                    if plan == (requested or DEFAULT_PLAN):
                        status = self.gain_status
                        if tab in self.gain_requests and status and status != last_gain:
                            socket.send(status)
                            last_gain = status
                        if requested and acknowledged != plan:
                            socket.send('tuned:'+json.dumps(plan,separators=(',',':')))
                            acknowledged = plan
                        socket.send(data)
                        if len(message)==3 and tab in self.wide_tabs:
                            socket.send(message[2])
                    elif requested and acknowledged != 'busy' and plan == self.current_plan() and not self.recording_tab:
                        socket.send('Another tab is using the receiver. Select a channel to resume.')
                        acknowledged = 'busy'
                else:
                    socket.send(message)
                    acknowledged = None
                try:
                    new_plan, gain_changed = self.read_controls(socket, tab)
                except ValueError as error:
                    socket.close(1008, str(error))
                    return
                if gain_changed:
                    last_gain = None
                if new_plan is not None:
                    requested = new_plan
                    acknowledged = None
        except ConnectionClosed:
            pass
        finally:
            with self.lock:
                self.wide_tabs.discard(tab)
                self.monitors.discard(tab)
                self.tabs.pop(tab,None)
                self.gain_requests.pop(tab,None)


def receiver_error(error):
    if isinstance(error, ImportError):
        return 'Receiver software missing. Run setup again.'
    if isinstance(error, FileNotFoundError):
        return 'No RTL-SDR found. Plug it in and check the driver.'
    if 'busy' in str(error).lower():
        return 'Receiver busy. Close SDR++ and other radio apps.'
    return 'Cannot read USB. Check the driver and close other radio apps.'


def already_running():
    try:
        with urllib.request.urlopen(URL+'/ready',timeout=1) as result:
            return result.read(100).decode() == READY
    except (OSError, ValueError):
        return False


def stop_on_request(server, initial, active, lock, stopping, sharing):
    # The Windows launcher can release both local ports before an update.
    while True:
        time.sleep(.4)
        if stop_marker()!=initial:
            # Closing the listener alone leaves existing browser streams and
            # their USB owner alive after a restart.
            with lock:
                stopping.set()
                clients = list(active)
            for client in clients:
                with contextlib.suppress(ConnectionClosed,OSError):
                    client.close(1001,'Scanner restarting')
            if sharing:
                sharing.close()
            server.shutdown()
            return


def stop_marker():
    try:
        return (DATA/'stop.local').stat().st_mtime_ns
    except FileNotFoundError:
        return None


def watch_receivers(sharing,stopping):
    # Notice arrivals even with the dashboard closed. Avoid querying the
    # RTL library until the set of USB nodes changes.
    nodes = None
    while not stopping.wait(1):
        try:
            current = sorted(str(p) for p in Path('/dev/bus/usb').glob('*/*'))
            if current != nodes:
                with sharing.lock:
                    hub = sharing.hub
                    with hub.lock:
                        hub.assignments.next_check = 0
                        hub.assignments.detect(hub.count())
                nodes = current
        except (OSError,RuntimeError):
            logging.warning('Receiver discovery temporarily unavailable')


def client_address(ws):
    """Use the connection peer unless our private nginx service set the header."""
    try:
        peer = str(ipaddress.ip_address(ws.remote_address[0]))
    except (AttributeError,ValueError,TypeError,IndexError):
        return ''
    if DASHBOARDS and CONTAINER:
        try:
            if peer == net.gethostbyname('easy-sdr-web'):
                header = ws.request.headers.get('X-Easy-SDR-Client','')
                return str(ipaddress.ip_address(header)) if '%' not in header else ''
        except (OSError,ValueError,KeyError):
            return ''
    return peer


def main():
    global ACCOUNT
    initial = stop_marker()
    launch = '--open' in sys.argv
    if already_running():
        if launch:
            webbrowser.open(URL)
        return
    logging.getLogger('websockets.server').setLevel(logging.CRITICAL)
    store = None if BRIDGE else open_store(DATA/'presets.json')
    radio = None if EXTERNAL else Radio()
    sharing = iptv.Sharing(radio,DATA) if radio else None
    from plane import Tracker, Online
    online = Online()
    aircraft = Tracker(sharing)
    import boat
    boats, marine = boat.Tracker(sharing), boat.Online()
    active,lock,stopping = set(),threading.Lock(),threading.Event()
    if DASHBOARDS:
        ACCOUNT = web_account.Account(Path('/data'),ORIGINS)
        accounts = web_account.start(ACCOUNT,ADDRESS,active,lock,stopping,DATA,sharing)
    elif not EXTERNAL:
        from activity import Activity
        recordings = Activity(DATA)
    def handle(socket):
        with lock:
            if stopping.is_set():
                return
            active.add(socket)
        try:
            if socket.request.path in ('/stream','/freeview','/remote-record','/spectrum','/planes','/boats'):
                socket.client_ip = client_address(socket)
            if socket.request.path=='/library':
                store.handle(socket)
            elif socket.request.path=='/activity' and not DASHBOARDS and not EXTERNAL:
                recordings.session(socket)
            elif socket.request.path=='/record':
                recording.session(socket, DATA)
            elif socket.request.path=='/remote-record':
                radio.remote.handle(socket,lambda config:sharing.configure_record(config,socket.client_ip))
            elif socket.request.path in ('/flight-info','/station','/vessel-photo'):
                import flights
                flights.session(socket,DATA)
            elif socket.request.path=='/airvoice':
                import airvoice
                airvoice.session(socket)
            elif socket.request.path=='/spectrum':
                import spectrum
                spectrum.session(socket,sharing)
            elif socket.request.path=='/boats':
                boats.session(socket)
            elif socket.request.path=='/boats-online':
                marine.session(socket)
            elif socket.request.path=='/planes-online':
                online.session(socket)
            elif socket.request.path=='/planes':
                aircraft.session(socket)
            elif socket.request.path=='/receivers':
                for action in socket:
                    try:
                        if not isinstance(action,str) or len(action)>65536:
                            raise ValueError
                        changes = None if action=='status' else json.loads(action)
                        if action!='status' and not isinstance(changes,dict):
                            raise ValueError
                        with sharing.lock:
                            if changes and set(changes)=={'release','session'}:
                                reply = sharing.hub.release_session(changes['release'],changes['session'])
                            else:
                                reply = sharing.hub.settings(changes)
                    except ValueError:
                        reply = dict(error='Check connected receivers and reopen Advanced settings.')
                    except OSError:
                        reply = dict(error='Unable to save receiver assignments. Check storage permissions.')
                    socket.send(json.dumps(reply))
            elif socket.request.path=='/home-tv':
                for action in socket:
                    if isinstance(action,str) and action.startswith('emby:') and len(action)<32:
                        socket.send(json.dumps(sharing.change('emby',action[5:])))
                        continue
                    if isinstance(action,str) and action.startswith('login:') and len(action)<512:
                        login = json.loads(action[6:])
                        socket.send(json.dumps(sharing.change('login',login.get('username'),login.get('password'))))
                        continue
                    if action not in ('status','enable','disable','reset','rtspOn','rtspOff','links','download','downloadPrompt'):
                        break
                    result = sharing.change(action)
                    if DASHBOARDS and accounts.remote and 'enabled' in result:
                        result['remoteLinks'] = True
                    socket.send(json.dumps(result))
            elif socket.request.path=='/freeview':
                freeview.session(socket,DATA/'freeview.json',sharing.hub)
            elif socket.request.path=='/probe':
                target = sharing.hub.radio_device()
                if target:
                    target.probe(socket)
                else:
                    socket.send('No free radio receiver. Check SDR assignments in Advanced settings.')
            else:
                sharing.hub.panel(socket)
        finally:
            with lock:
                active.discard(socket)
    with serve(handle, ADDRESS, PORT, process_request=request,
               origins=ORIGINS, compression=None, max_size=4*1024*1024,
               ping_interval=10, ping_timeout=10, close_timeout=1) as server:
        if radio:
            if sys.platform.startswith('linux') and Path('/dev/bus/usb').is_dir():
                threading.Thread(target=watch_receivers,args=(sharing,stopping),daemon=True).start()
            guide_worker = threading.Thread(target=radio.guide_loop,args=(DATA,stopping,sharing),daemon=True)
            guide_worker.start()
            art_worker = None
            radio_guide_worker = None
            if os.getenv('SCANNER_ONLINE_GUIDE','1')!='0':
                art_worker = threading.Thread(target=programme.worker,
                                               args=(DATA,stopping,radio.streaming),daemon=True)
                art_worker.start()
                radio_guide_worker = threading.Thread(target=radio_guide.worker,
                    args=(DATA,lambda:iptv.Catalogue(DATA).items.values(),stopping,
                          lambda:radio.streaming() or not sharing.server),daemon=True)
                radio_guide_worker.start()
        if not CONTAINER and sys.platform=='win32':
            threading.Thread(target=stop_on_request,args=(server,initial,active,lock,stopping,sharing),daemon=True).start()
        if launch:
            webbrowser.open(URL)
        try:
            server.serve_forever()
        finally:
            stopping.set()
            if DASHBOARDS:
                accounts.shutdown()
                accounts.server_close()
            if radio:
                radio.remote.stop()
                guide_worker.join(timeout=3)
                if art_worker:
                    art_worker.join(timeout=1)
                if radio_guide_worker:
                    radio_guide_worker.join(timeout=1)
            if sharing:
                sharing.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        if sys.platform == 'win32' and '--open' in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f'Could not start the scanner.\n{error}', 'Easy SDR', 16)
        raise
