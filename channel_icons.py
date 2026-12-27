"""Local, public station artwork. Never use preset text as a file path."""
import hashlib
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile


def _read():
    try:
        with ZipFile(Path(__file__).with_name('channel-icons.zip')) as bundle:
            index = json.loads(bundle.read('index.json'))
            files = {k: bundle.read(k) for k in set(index.values())
                     if re.fullmatch(r'[a-f0-9]{16}\.(png|jpg)',k)}
            return index,files
    except (BadZipFile,OSError,KeyError,ValueError):
        # A missing optional asset pack must not take down the scanner.
        return {},{}


INDEX,FILES = _read()


def _groups():
    folder = Path(__file__).with_name('Emby tags')
    groups = {}
    try:
        rows = (folder/'groups.txt').read_text(encoding='utf-8-sig').splitlines()
    except (OSError,UnicodeError):
        return groups
    for row in rows:
        file,_,name = row.partition('  ')
        if not name or not re.fullmatch(r'[0-9]{2}\.png',file):
            continue
        try:
            image = (folder/file).read_bytes()
        except OSError:
            continue
        if image.startswith(b'\x89PNG\r\n\x1a\n'):
            key = hashlib.sha256(image).hexdigest()[:16]+'.png'
            FILES[key] = image
            groups[name] = key
    return groups


GROUPS = _groups()


def filename(item, group):
    mode = item['mode']
    name = re.sub('[^a-z0-9+]','',item['name'].lower())
    if mode=='TV':
        name = name.removesuffix('hd')
        for channel in ('bbcone','bbctwo'):
            if name.startswith(channel) and '+' not in name:
                name = channel
        key = 'tv:'+name
    elif mode in ('WFM','DAB'):
        key = 'radio:'+name
        if mode=='WFM' and key not in INDEX:
            key = 'fm:'+str(item['hz'])
    else:
        key = f"{group}:{item['number']}:{item['hz']}:{mode}"
    return INDEX.get(key) or INDEX.get(mode)
