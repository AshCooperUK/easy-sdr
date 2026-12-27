"""Freeview gain selection driven by transport errors, independent of the UI."""
import json
import logging
import threading
import time

AUTO = 'auto'
LOW = 'reduced'
HISTORY_WRITE = threading.Lock()


class Reception:
    """One monitor per multiplex capture, shared by all of its viewers."""
    WINDOW = 2
    WINDOWS = 3
    COOLDOWN = 120

    def __init__(self, data, hz):
        self.path = data/'freeview-gain.json' if data else None
        self.key = str(hz)
        self.history = {}
        if self.path:
            try:
                obj = json.loads(self.path.read_bytes())
                if isinstance(obj,dict):
                    self.history = obj
            except (OSError,ValueError):
                pass
        record = self.history.get(self.key)
        self.preferred = record.get('profile') if isinstance(record,dict) else None
        if self.preferred not in (AUTO,LOW):
            self.preferred = None
        self.profile = None
        self.baseline = None
        self.cooldown = 0
        self.started = None
        self.rates = []
        self.total = self.errors = 0
        self.usb_gap = False
        self.saved = False

    def remember(self, rate):
        if self.saved or not self.path or self.profile is None:
            return
        with HISTORY_WRITE:
            try:
                recent = json.loads(self.path.read_bytes())
                if isinstance(recent,dict):
                    self.history.update(recent)
            except (OSError,ValueError):
                pass
            self.history[self.key] = dict(profile=self.profile,error_rate=round(rate,8),
                                          verified=int(time.time()))
            tmp = self.path.with_suffix('.tmp')
            try:
                tmp.write_text(json.dumps(self.history,indent=2),encoding='utf8')
                tmp.replace(self.path)
                self.preferred = self.profile
            except OSError as exc:
                logging.warning('Freeview gain history unavailable: %s',exc)
        self.saved = True  # Never write per packet or retry on every frame.

    def begin(self,now):
        # Ignore partial and stale transfers during tuner settling.
        self.started = now+.75
        self.rates.clear()
        self.total = self.errors = 0
        self.usb_gap = False

    def observe(self,now,total,errors,usb_gap=False):
        """Return the profile to try, or None to leave capture running."""
        if self.profile is None or now<self.started:
            return None
        self.total += total
        self.errors += errors
        self.usb_gap |= usb_gap
        if now-self.started<self.WINDOW:
            return None
        rate = self.errors/self.total if self.total else 1.
        gap = self.usb_gap
        self.total = self.errors = 0
        self.usb_gap = False
        self.started = now
        if gap:
            # A missing host buffer is not evidence of poor RF reception.
            self.rates.clear()
            return None
        self.rates.append(rate)
        self.rates = self.rates[-self.WINDOWS:]
        if len(self.rates)<self.WINDOWS:
            return None
        score = sum(self.rates)/len(self.rates)
        if self.baseline is not None:
            previous,old_rate = self.baseline
            self.baseline = None
            self.cooldown = now+self.COOLDOWN
            if score>=old_rate*.75:
                logging.info('Freeview %s Hz reverting to %s (%.6f vs %.6f)',
                             self.key,previous,score,old_rate)
                return previous
            # Only persist a meaningful improvement with sustained reception.
            if score<.001:
                self.remember(score)
        elif not any(self.rates):
            self.remember(0)
        elif now>=self.cooldown and min(self.rates)>0:
            self.baseline = self.profile,score
            logging.info('Freeview %s Hz sustained transport errors %.6f',self.key,score)
            return LOW if self.profile==AUTO else AUTO
        return None

    def switched(self,profile):
        self.profile = profile
        self.saved = False
