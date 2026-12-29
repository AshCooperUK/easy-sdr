"""Server-wide receiver assignments. Enumerate USB strings before capture starts."""
from collections import Counter
import ctypes
import json
import logging
import os
from pathlib import Path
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
ROLES = SERVICES | {'tv','radio'}


class Assignments:
    """Access under Hub.lock. Never probe USB strings on each channel change."""
    def __init__(self,data,describe=identify):
        self.path = data/'receivers.json'
        self.describe = describe
        self.usb_generation = None
        self.next_check = 0
        self.devices = []
        self.roles = {}
        try:
            saved = json.loads(self.path.read_text(encoding='utf8'))
            self.roles = {key:role for key,role in saved.items() if role in ROLES}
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
        for i,(name,serial) in enumerate(found):
            unique = bool(serial and counts[serial]==1)
            key = 'serial:'+serial if unique else f'index:{i}'
            devices.append(dict(id=key,name=name,serial=serial,unique=unique))
        self.devices = devices

    def role(self,index):
        return self.roles.get(self.devices[index]['id'],'both')

    def candidates(self,kind,reverse=False,service=None):
        # Spend a dedicated receiver first so a shared one stays free.
        order = range(len(self.devices))
        if reverse:
            order = order[::-1]
        for role in (service,kind,'both'):
            yield from (i for i in order if self.role(i)==role)

    def save(self,changes):
        if not isinstance(changes,dict) or not changes:
            raise ValueError
        valid = {d['id'] for d in self.devices}
        updated = self.roles.copy()
        for key,value in changes.items():
            if key not in valid or not isinstance(value,str) or value not in ROLES | {'both'}:
                raise ValueError
            if value=='both':
                updated.pop(key,None)
            else:
                updated[key] = value
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_text(json.dumps(updated),encoding='utf8')
            os.replace(path,self.path)
        finally:
            path.unlink(missing_ok=True)
        self.roles = updated
