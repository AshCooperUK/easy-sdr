"""Shared channel library. The receiver and browser settings are independent."""
import json
import os
import threading
import tempfile
from pathlib import Path

from websockets.exceptions import ConnectionClosed


def validate_groups(groups):
    if not isinstance(groups, list) or not groups:
        raise ValueError('At least one group is required.')
    clean = []
    names = set()
    assigned = set()
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError('Invalid group.')
        name, channels = group.get('name'), group.get('channels')
        if not isinstance(name, str) or not name.strip() or len(name)>36 or name.strip().casefold() in names:
            raise ValueError('Choose a unique name for each group.')
        names.add(name.strip().casefold())
        if not isinstance(channels, list) or not channels:
            raise ValueError('Each group needs a channel.')
        slots, seen = [], set()
        for ch in channels:
            if ch is None:
                slots.append(None)
                continue
            if not isinstance(ch, dict):
                raise ValueError('Invalid channel.')
            title, hz, mode = ch.get('name'), ch.get('hz'), ch.get('mode')
            sid = ch.get('sid')
            if 'sid' in ch and (mode!='DAB' or type(sid) is not int or not 1<=sid<=65535):
                raise ValueError('Invalid DAB station ID.')
            key = (hz,sid) if sid else hz
            if (not isinstance(title,str) or len(title)>40 or type(hz) is not int or
                    not 25_000_000<=hz<=1_750_000_000 or key in seen or mode not in ('NFM','AM','WFM','DAB','RF')):
                raise ValueError('Check channel names, modes and frequencies.')
            seen.add(key)
            item = dict(name=title.strip(),hz=hz,mode=mode,star=ch.get('star') is True)
            if sid:
                item['sid'] = sid
            quick = ch.get('quick', [])
            if not isinstance(quick, list):
                raise ValueError('Invalid quick buttons.')
            for key in quick:
                if type(key) is not int or key not in range(1, 5) or key in assigned:
                    raise ValueError('Each quick button must have one destination.')
                assigned.add(key)
            if quick:
                item['quick'] = sorted(quick)
            slots.append(item)
        if not seen:
            raise ValueError('Each group needs a channel.')
        while slots[-1] is None:
            slots.pop()
        clean.append(dict(name=name.strip(),channels=slots))
    return clean


def merge_legacy(groups, incoming):
    """Import once per old browser. Never overwrite an existing frequency list."""
    merged = list(groups)
    for source in incoming:
        name = source['name']
        suffix = 1
        while True:
            tail = f' ({suffix})' if suffix>1 else ''
            candidate = name[:36-len(tail)]+tail
            match = next((g for g in merged if g['name'].casefold()==candidate.casefold()),None)
            if not match:
                merged.append(dict(source,name=candidate))
                break
            if match['channels']==source['channels']:
                break
            # Merge old favourites on identical lists rather than duplicating PMR446.
            def frequencies(g):
                return [None if c is None else (c['hz'],c['name'],c['mode'],c.get('sid')) for c in g['channels']]
            if frequencies(match)==frequencies(source):
                channels = [dict(a,star=a['star'] or b['star']) if a else None
                            for a,b in zip(match['channels'],source['channels'])]
                merged[merged.index(match)] = dict(match,channels=channels)
                break
            suffix += 1
    return merged


class PresetStore:
    def __init__(self, path, defaults=None):
        self.path = Path(path)
        self.defaults = defaults
        self.lock = threading.Lock()
        self.clients = set()

    def check(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if self.path.exists():
            validate_groups(json.loads(self.path.read_text(encoding='utf-8'))['groups'])
        with tempfile.NamedTemporaryFile(dir=self.path.parent) as probe:
            probe.write(b'test')
            probe.flush()

    def transaction(self, req):
        if not isinstance(req,dict):
            raise ValueError('Invalid preset request.')
        old, revision = [], 0
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding='utf-8'))
            old, revision = validate_groups(data['groups']), data['revision']
        if req.get('action')=='join':
            if not old:
                groups = self.defaults() if self.defaults else validate_groups(req['groups'])
            elif req.get('migrate') and not self.defaults:
                groups = merge_legacy(old, validate_groups(req['groups']))
            else:
                groups = old
        elif req.get('action')=='save':
            if req.get('revision')!=revision:
                raise ValueError('Another browser saved changes. Cancel and reopen the editor before saving.')
            groups = validate_groups(req['groups'])
        else:
            raise ValueError('Invalid preset request.')
        changed = groups!=old
        snapshot = dict(groups=groups,revision=revision+int(changed))
        if changed:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            with tmp.open('w',encoding='utf-8') as out:
                json.dump(snapshot,out,ensure_ascii=False,indent=2)
                out.flush()
                os.fsync(out.fileno())
            tmp.replace(self.path)
        return snapshot, changed

    def handle(self, socket):
        try:
            for message in socket:
                with self.lock:
                    try:
                        req = json.loads(message)
                        if req == {'action':'check'}:
                            self.check()
                            socket.send('ok')
                            continue
                        snapshot,changed = self.transaction(req)
                    except (ValueError,KeyError,TypeError,OSError) as error:
                        socket.send(json.dumps(dict(error=str(error))))
                        continue
                    self.clients.add(socket)
                    socket.send(json.dumps(dict(snapshot,reply=True)))
                    if changed:
                        update = json.dumps(snapshot)
                        for client in self.clients-{socket}:
                            try:
                                client.send(update)
                            except ConnectionClosed:
                                self.clients.discard(client)
        except ConnectionClosed:
            pass
        finally:
            with self.lock:
                self.clients.discard(socket)
