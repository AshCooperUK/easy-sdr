"""Read UK Freeview-EPG artwork only. Broadcast schedules remain authoritative."""
import datetime as dt
import gzip
import io
import json
import re
import time
import xml.etree.ElementTree as ET
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image

FEED = 'https://raw.githubusercontent.com/dp247/Freeview-EPG/master/epg.xml'
MAX_FEED = 48*1024*1024
MAX_IMAGE = 1500000


def channel(name):
    name = re.sub(r'\s+HD$', '', name.strip(), flags=re.I)
    name = re.sub('[^a-z0-9+]', '', name.casefold())
    # Do not merge a timeshift channel into its parent.
    name = re.sub(r'^itv(?=\+1|$)', 'itv1', name)
    name = re.sub(r'^(itv1|channel4)(\+1)?[a-z]+$', r'\1\2', name)
    return {'channel5':'5','bbcrb1':'bbcredbutton1'}.get(name,name)


def title(text):
    text = re.sub(r'^(?:(?:New|Live|Signed):|\*\*Visually Signed\*\*)\s*','',text.strip(),flags=re.I)
    return ''.join(c for c in text.casefold().replace('&','and') if c.isalnum())


def image_url(url):
    # Never follow arbitrary image URLs from a downloaded listing.
    if re.fullmatch(r'https://images\.metadata\.sky\.com/pd-image/[0-9a-f-]{36}/cover',url):
        return url+'?w=480'
    if re.fullmatch(r'https?://img\.freeviewplay\.(?:net|tv)/[0-9a-f]{32,40}\?w=\d+',url):
        return 'https://'+url.split('://')[1]
    if re.fullmatch(r'https://images\.immediate\.co\.uk/remote/ichef\.bbci\.co\.uk/images/ic/[\w/-]+\.jpg',url):
        return url
    return ''


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self,*args):
        raise ValueError('Unexpected guide redirect')


def download(url,paused):
    feed = url==FEED
    if not feed and (not url or image_url(url.removesuffix('?w=480'))!=url):
        raise ValueError('Unexpected artwork address')
    limit = MAX_FEED if feed else MAX_IMAGE
    req = Request(url,headers={'User-Agent':'EasySDR-Guide/1.0 (home Freeview TV guide)',
                               'Accept-Encoding':'gzip' if feed else 'identity'})
    data = bytearray()
    with build_opener(NoRedirects).open(req,timeout=12) as response:
        stream = gzip.GzipFile(fileobj=response) if response.headers.get('Content-Encoding')=='gzip' else response
        while not paused():
            chunk = stream.read(65536)
            if not chunk:
                return bytes(data)
            data.extend(chunk)
            if len(data)>limit:
                raise ValueError('Artwork response too large')
    raise InterruptedError()


def listings(payload,channels,paused):
    """Retain only candidate covers for tuned stations, grouped by UTC time."""
    if len(payload)>MAX_FEED or b'<!DOCTYPE' in payload or b'\0' in payload:
        raise ValueError('Unexpected XMLTV format')
    names,rows = {},{}
    parser = ET.iterparse(io.BytesIO(payload),events=('start','end'))
    _,root = next(parser)
    if root.tag!='tv':
        raise ValueError('Missing XMLTV root')
    for action,node in parser:
        if action!='end' or node.tag not in ('channel','programme'):
            continue
        if paused():
            raise InterruptedError()
        if node.tag=='channel':
            name = channel(node.findtext('display-name',''))
            if name in channels and node.get('id','').endswith('.uk'):
                names[node.get('id')] = name
        elif node.get('channel') in names:
            name = names[node.get('channel')]
            icon = node.find('icon')
            url = image_url(icon.get('src','')) if icon is not None else ''
            text = node.findtext('title','').strip()
            if url and text:
                try:
                    stamp = int(dt.datetime.strptime(node.get('start',''),'%Y%m%d%H%M%S %z').timestamp())
                except ValueError:
                    continue
                row = [title(text),text.endswith(('...','…')),url]
                bucket = rows.setdefault(name,{}).setdefault(str(stamp),[])
                if row not in bucket:
                    bucket.append(row)
        root.clear()
    return rows


def match(rows,name,start,text):
    station = rows.get(channel(name),{})
    key = title(text)
    if not key:
        return
    # A DVB title can be shorter than its online counterpart. Only allow
    # a long prefix with an explicit ellipsis and the same transmission time.
    urls = {url for other,short,url in station.get(str(start),[])
            if other==key or (text.endswith(('...','…')) and len(key)>=12 and other.startswith(key))
            or (short and len(other)>=12 and key.startswith(other))}
    if len(urls)==1:
        return urls.pop()


def schedule(folder,channels,paused):
    path = folder/'freeview-covers.json'
    names = sorted({channel(c['name']) for c in channels})
    try:
        cached = json.loads(path.read_bytes())
        if cached['channels']==names and time.time()-cached['saved']<6*3600:
            return cached['rows']
    except (OSError,ValueError,TypeError,KeyError):
        pass
    rows = listings(download(FEED,paused),set(names),paused)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(saved=int(time.time()),channels=names,rows=rows)),encoding='utf8')
    temp.replace(path)
    return rows


def image(url,paused):
    payload = download(url,paused)
    try:
        with Image.open(io.BytesIO(payload),formats=('JPEG','PNG')) as picture:
            if picture.width*picture.height>9000000 or min(picture.size)<80:
                raise ValueError('Invalid cover dimensions')
            picture.load()
    except (OSError,SyntaxError,Image.DecompressionBombError) as error:
        raise ValueError('Unreadable cover') from error
    return payload
