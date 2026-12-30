"""Server-wide receiver assignments. Enumerate USB strings before capture starts."""
from collections import Counter
import ctypes
import json
import logging
import os
from pathlib import Path
import secrets
import tempfile
import time


def identify(index):
    from rtlsdr.librtlsdr import librtlsdr as lib
    product, serial = (ctypes.c_ubyte * 256)(), (ctypes.c_ubyte * 256)()
    def decode(buf):
        return bytes(buf).split(b'\0')[0].decode('utf8','replace').strip()
    if not lib.rtlsdr_get_device_usb_strings(index,None,product,serial):
        return decode(product) or 'RTL-SDR', decode(serial)
    return 'RTL-SDR', ''


SERVICES = {'web','iptv','rtsp','record','guide'}
ROLES = SERVICES | {'tv','radio','freeview','datv','plane','boat','spectrum','disabled'}


class Assignments:
    """Access under Hub.lock. Never probe USB strings on each channel change."""
    def __init__(self,data,describe=identify):
        self.path = data/'receivers.json'
        self.describe = describe
        self.usb_generation = None
        self.next_check = 0
        self.devices = []
        self.roles = {}
        self.labels = {}
        self.history = data/'receivers-first-seen.json'
        self.first_seen = {}
        try:
            times = json.loads(self.history.read_text(encoding='utf8'))
            self.first_seen = {k:t for k,t in times.items()
                               if k.startswith('serial:') and type(t) is int and 0<t<253402300800}
        except FileNotFoundError:
            pass
        except (OSError,ValueError,AttributeError):
            logging.warning('Could not read receiver connection dates')

        try:
            saved = json.loads(self.path.read_text(encoding='utf8'))
            for key,value in saved.items():
                # Older installations stored plain role strings.
                role = value
                if isinstance(value,dict):
                    role = value.get('role')
                    if key.startswith('serial:'):
                        self.labels[key] = self.label(value)
                if isinstance(role,str) and role in ROLES:
                    self.roles[key] = role
        except FileNotFoundError:
            pass
        except (OSError,ValueError,AttributeError):
            logging.warning('Could not load receiver assignments')

    def detect(self,total):
        # A fast unplug/replug can leave the total unchanged between polls.
        # Check USB node identity on Linux without opening a streaming dongle.
        changed = False
        if self.describe is identify and time.monotonic() >= self.next_check:
            self.next_check = time.monotonic()+2
            try:
                nodes = tuple(sorted((str(p),p.stat().st_ino) for p in Path('/dev/bus/usb').glob('*/*')))
                changed = nodes != self.usb_generation
                self.usb_generation = nodes
            except OSError:
                pass
        if len(self.devices)==total and not changed:
            return
        found = []
        for i in range(total):
            try:
                found.append(self.describe(i))
            except (OSError,ImportError,AttributeError):
                found.append(('RTL-SDR',''))
        counts = Counter(serial for _,serial in found)
        devices = []
        new_keys = {'serial:'+s for s,n in counts.items() if n==1 and s} - self.first_seen.keys()
        if new_keys:
            self.first_seen.update(dict.fromkeys(new_keys,int(time.time())))
            try:
                self._write(self.history,self.first_seen)
            except OSError:
                logging.warning('Could not persist receiver connection dates')

        for i,(name,serial) in enumerate(found):
            unique = bool(serial and counts[serial]==1)
            key = 'serial:'+serial if unique else f'index:{i}'
            # Do not let a stale explicit selection point at a replacement USB device.
            target = key if unique else 'port:'+secrets.token_hex(12)
            devices.append(dict(id=key,name=name,serial=serial,unique=unique,
                                spectrumKey=target,firstSeen=self.first_seen.get(key)))
        self.devices = devices

    def role(self,index):
        return self.roles.get(self.devices[index]['id'],'both')

    def candidates(self,kind,reverse=False,service=None):
        # Spend a dedicated receiver first so a shared one stays free.
        order = range(len(self.devices))
        if reverse:
            order = order[::-1]
        # Specialised devices before broader reservations, shared devices last.
        kinds = {'tv':('freeview','tv'), 'datv':('datv','tv')}.get(kind,(kind,))
        for role in (*kinds,service,'both') if kind in ('plane','boat','spectrum','datv') else (service,*kinds,'both'):
            yield from (i for i in order if self.role(i)==role)

    @staticmethod
    def label(values):
        result = {}
        for field,limit in (('alias',40),('note',140)):
            text = values.get(field,'')
            if (not isinstance(text,str) or len(text)>limit or
                    any(not char.isprintable() for char in text)):
                raise ValueError
            result[field] = text.strip()
        return result

    def save(self,changes):
        if not isinstance(changes,dict) or not changes:
            raise ValueError
        valid = {d['id'] for d in self.devices}
        updated = self.roles.copy()
        labels = self.labels.copy()
        for key,value in changes.items():
            if key not in valid:
                raise ValueError
            if isinstance(value,dict):
                if not value or value.keys()-{'role','alias','note'}:
                    raise ValueError
                if 'alias' in value or 'note' in value:
                    if not key.startswith('serial:'):
                        raise ValueError
                    label = self.label({**labels.get(key,{}),**value})
                    if any(label.values()):
                        labels[key] = label
                    else:
                        labels.pop(key,None)
                value = value.get('role',updated.get(key,'both'))
            if not isinstance(value,str) or value not in ROLES | {'both'}:
                raise ValueError
            if value=='both':
                updated.pop(key,None)
            else:
                updated[key] = value
        saved = dict(updated)
        for key,label in labels.items():
            saved[key] = dict(label,role=updated.get(key,'both'))
        self._write(self.path,saved)
        self.roles = updated
        self.labels = labels

    @staticmethod
    def _write(target,saved):
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_text(json.dumps(saved),encoding='utf8')
            os.replace(path,target)
        finally:
            path.unlink(missing_ok=True)
