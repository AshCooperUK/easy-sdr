"""Receiver-owned radio recording. Browser sockets only control and observe it."""
import datetime as dt
import json
import logging
from pathlib import Path
import queue
import threading
import time

import numpy as np
from websockets.exceptions import ConnectionClosed

import recording


class Call:
    """Keep the onset, bridge short pauses and trim three seconds of quiet."""
    def __init__(self, data):
        self.root = data/'recordings'
        self.pending = []
        self.process = None
        self.saved = ''

    def finish(self):
        self.pending.clear()
        proc, self.process = self.process, None
        if proc:
            try:
                proc.stdin.close()
                if proc.wait(timeout=6):
                    raise OSError('MP3 encoding failed')
                self.saved = self.name
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def push(self, hz, pcm, offset):
        if pcm is None or np.mean(np.square(np.frombuffer(pcm, '<i2'), dtype=np.float32)) < 10000:
            if not self.process:
                self.pending.clear()
            else:
                self.pending.append(pcm or bytes(1600))
                if len(self.pending)>=94:
                    self.finish()
            return False
        if not self.process:
            if not self.pending:
                self.start = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=offset)
            if len(self.pending)<2:
                self.pending.append(pcm)
                return True
            freq, name = recording.filename(hz, self.start)
            with recording.create_file(self.root/freq, name) as file:
                self.name = Path(file.name).name
                self.process = recording.encoder(file)
        if self.pending:
            self.process.stdin.write(b''.join(self.pending))
            self.pending.clear()
        self.process.stdin.write(pcm)
        return True


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError
    return value


class Scan:
    """An immutable snapshot of the browser's receiver windows, plus a cursor."""
    def __init__(self, config, parse_plan, parse_gain):
        self.windows = []
        self.groups = []
        self.index = None
        self.gain = parse_gain(config.get('gain','auto'))
        self.squelch = integer(config['squelch'],5,50)
        self.offset = integer(config['offset'],-840,840)
        self.flags = {k:config.get(k) is True for k in
                      ('scanning','paused','tour','favourites','manual','fine')}
        for entry in config['windows']:
            group = entry['group']
            if not isinstance(group,str) or not 1<=len(group)<=36:
                raise ValueError
            plan = parse_plan(entry['plan'])
            numbers = {}
            for number in entry['numbers']:
                slot = (integer(number,1,1000000)-1)%40
                if slot>=len(plan) or not plan[slot] or slot in numbers:
                    raise ValueError
                numbers[slot] = number
                if group==config['group'] and number==config['number']:
                    self.index = len(self.windows)
                    self.slot = slot
            if not numbers:
                raise ValueError
            self.windows.append((group,plan,numbers))
            if group not in self.groups:
                self.groups.append(group)
        if self.index is None:
            raise ValueError
        self.position = list(self.windows[self.index][2]).index(self.slot)
        self.skip = config.get('skip')
        self.skip_until = time.monotonic()+4
        self.reset()

    def reset(self):
        self.age = self.quiet = self.held = 0
        self.gates = set()
        self.locked = False

    @property
    def plan(self):
        return self.windows[self.index][1]

    def state(self):
        group,plan,numbers = self.windows[self.index]
        return dict(group=group,number=numbers[self.slot],groups=self.groups,
                    channel=plan[self.slot],locked=self.locked,gain=self.gain,
                    squelch=self.squelch,**self.flags)

    def advance(self, call):
        call.finish()
        self.position += 1
        if self.position>=len(self.windows[self.index][2]):
            self.position = 0
            self.index = (self.index+1)%len(self.windows)
        self.slot = list(self.windows[self.index][2])[self.position]
        self.reset()

    def frame(self, data, call):
        group,plan,numbers = self.windows[self.index]
        size = len(plan)
        flags = data[size:2*size]
        end = 42*size+1600*sum(flags)
        levels = data[end:end+size]
        if len(levels)<size:
            levels = [v*6 for v in data[:size]]
        peak = max(levels)
        strong = sum(v>=12 for v in levels)
        previous,self.gates = self.gates,set()
        # Use the same relative squelch, adjacent spill and overload checks
        # as the front panel, including unstarred neighbours for comparison.
        for i in numbers:
            if not flags[i]:
                continue
            hz,mode = plan[i][:2]
            if mode=='DAB':
                self.gates.add(i)
                continue
            if mode=='RF' or levels[i]<2*max(6,self.squelch)-(5 if i in previous else 0):
                continue
            if (peak>=90 or (peak>=60 and strong>=3)) and peak>=levels[i]+36:
                continue
            if any(ch and j!=i and abs(ch[0]-hz)<=15000 and levels[j]>=max(40,levels[i]+24)
                   for j,ch in enumerate(plan)):
                continue
            self.gates.add(i)
        scanning = self.flags['scanning'] and not self.flags['paused']
        if scanning and not self.locked:
            self.age += 1
            candidates = self.gates & previous
            if self.skip and time.monotonic()<self.skip_until:
                candidates = {i for i in candidates if [group,numbers[i]]!=self.skip}
            if not candidates:
                if self.age >= (312 if plan[self.slot][1]=='DAB' else 9):
                    self.advance(call)
                return
            self.slot = max(candidates,key=lambda i:(levels[i],i==self.slot,-i))
            self.locked = True
        hz,mode = plan[self.slot][:2]
        pcm = None
        if self.slot in self.gates:
            start = 42*size+1600*sum(flags[:self.slot])
            pcm = bytes(data[start:start+1600])
        audible = call.push(hz,pcm,self.offset)
        if scanning:
            self.held += 1
            self.quiet = 0 if audible else self.quiet+1
            # Rotate continuously transmitting broadcast stations as in the UI.
            limit = {'WFM':188,'DAB':313}.get(mode)
            if self.quiet>=97 or (limit and self.held>=limit and len(self.windows)>1):
                self.advance(call)


class Remote:
    """A single background subscriber. Never run an encoder on the USB thread."""
    def __init__(self, radio, data, parse_plan, parse_gain):
        self.radio = radio
        self.parsers = parse_plan,parse_gain
        self.lock = threading.RLock()
        self.call = Call(data)
        self.scan = self.tab = None
        self.version = 0
        self.error = ''

    def status(self):
        with self.lock:
            info = self.scan.state() if self.scan else {}
            return dict(active=bool(self.scan),version=self.version,recording=bool(self.call.process),
                        saved=self.call.saved,error=self.error,**info)

    def stop(self):
        with self.lock:
            if not self.tab:
                return
            self.version += 1
            with self.radio.lock:
                self.radio.tabs.pop(self.tab,None)
                self.radio.gain_requests.pop(self.tab,None)
                self.tab = self.scan = None
                self.radio.lock.notify_all()
            self.call.finish()

    def configure(self, config):
        with self.lock:
            if config['version']!=self.version:
                return
            if config['action']=='stop':
                self.stop()
                return
            if config['action']!='set':
                raise ValueError
            scan = Scan(config,*self.parsers)
            old = self.scan
            if old and old.plan[old.slot]==scan.plan[scan.slot] and not scan.skip:
                scan.locked = old.locked and scan.flags['scanning']
                scan.gates = old.gates if old.plan==scan.plan else set()
            else:
                self.call.finish()
            self.version += 1
            self.error = ''
            with self.radio.lock:
                self.scan = scan
                first = self.tab is None
                if first:
                    self.tab = queue.Queue(maxsize=32)
                self.radio.tabs[self.tab] = scan.plan
                self.radio.gain_requests[self.tab] = scan.gain
                self.radio.lock.notify_all()
            if first:
                threading.Thread(target=self.run,args=(self.tab,),daemon=True).start()

    def run(self, tab):
        while self.tab is tab:
            try:
                message = tab.get(timeout=3)
            except queue.Empty:
                message = None
            with self.lock:
                if self.tab is not tab:
                    return
                try:
                    if not isinstance(message,tuple) or self.radio.tv_active:
                        self.call.finish()
                        self.scan.reset()
                        continue
                    plan,data = message
                    if self.scan.plan!=plan:
                        continue
                    self.scan.frame(data,self.call)
                    if self.scan.plan!=plan:
                        with self.radio.lock:
                            self.radio.tabs[tab] = self.scan.plan
                except Exception:
                    logging.exception('Remote recording stopped')
                    self.error = 'Remote recording stopped. Check the receiver and available storage.'
                    self.stop()
                    return

    def handle(self, socket, configure=None):
        last = None
        try:
            while True:
                state = self.status()
                if state!=last:
                    socket.send(json.dumps(state))
                    last = state
                try:
                    message = socket.recv(timeout=.1 if state['active'] else .5)
                except TimeoutError:
                    continue
                try:
                    (configure or self.configure)(json.loads(message))
                    last = None
                except (ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError):
                    socket.send(json.dumps(dict(self.status(),error='Invalid recording selection.')))
        except ConnectionClosed:
            pass
