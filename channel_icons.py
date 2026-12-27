"""Bundled logos and on-demand artwork shared by IPTV, XMLTV and radio video."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageDraw, ImageFont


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


@dataclass(frozen=True)
class Badge:
    group: str
    number: int  # Channel slot, or streamable channel count for a group.
    title: str = ''
    frequency: str = ''
    mode: str = ''

    @property
    def filename(self):
        # Version the design as well as its text so cached images stay valid.
        spec = json.dumps(['badge-v1', self.group, self.number, self.title,
                           self.frequency, self.mode], separators=(',', ':'))
        return hashlib.sha256(spec.encode()).hexdigest()[:24]+'.png'


def station_logo(item):
    """The original pack also contains static 384x256 text placeholders."""
    mode = item['mode']
    name = re.sub('[^a-z0-9+]','',item['name'].lower())
    if mode=='TV':
        name = name.removesuffix('hd')
        for channel in ('bbcone','bbctwo'):
            if name.startswith(channel) and '+' not in name:
                name = channel
        return INDEX.get('tv:'+name)
    elif mode in ('WFM','DAB'):
        key = INDEX.get('radio:'+name)
        if key and key not in PLACEHOLDERS:
            return key
    return None


def _placeholder(file):
    if not file.endswith('.png'):
        return False
    with Image.open(BytesIO(FILES[file])) as im:
        return im.size==(384,256) and im.getpixel((0,0))==(16,37,46)


PLACEHOLDERS = {v for k,v in INDEX.items() if k.startswith('radio:') and _placeholder(v)}
FONT = Path(__file__).with_name('DejaVuSans-Bold.ttf').read_bytes()
MINT, WHITE, DARK = '#87e6c1', '#edfcff', '#10252e'


def _text(draw, text, y, size, width, colour, x):
    # Keep all the digits of a frequency, even on long names. Use independent
    # font instances for concurrent playlist clients on Windows and Linux.
    text = ' '.join(text.split())
    if not text:
        return
    def font_at(px):
        return ImageFont.truetype(BytesIO(FONT),px)
    font = font_at(size)
    measured = font.getlength(text)
    if measured > width:
        font = font_at(max(1,int(size*width/measured)))
    draw.text((x,y),text,fill=colour,font=font,anchor='mm')


def _title(draw, text, y, size, width, colour, x):
    """Wrap long labels near their midpoint before fitting each line."""
    text = ' '.join(text.split())
    if len(text)<=18:
        _text(draw,text,y,size,width,colour,x)
        return
    middle = len(text)//2
    breaks = [i for i,c in enumerate(text) if c==' ' and abs(i-middle)<=len(text)//5]
    cut = min(breaks,key=lambda i:abs(i-middle),default=middle)
    for line,dy in ((text[:cut],-1),(text[cut:],1)):
        _text(draw,line,y+dy*size//3,size*3//5,width,colour,x)


def _channel(b):
    image = Image.new('RGB',(768,512),DARK)
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((10,10,757,501),radius=52,outline=MINT,width=7)
    _title(d,b.group,77,54,672,MINT,384)
    if b.title:
        label = f'CH {b.number:02}   ·   {b.mode}'
        _text(d,label,174,37,664,MINT,384)
        _title(d,b.title,290,89,692,WHITE,384)
    else:
        _text(d,f'{b.number:02}',247,176,672,WHITE,384)
    _text(d,b.frequency,428,54,682,MINT,384)
    return image


def _group(b):
    image = Image.new('RGB',(600,600),DARK)
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((22,22,577,577),radius=45,outline='#40695d',width=4)
    # Radio mast and two pairs of arcs, independent of the first station.
    for r in (69,111):
        box = (300-r,164-r,300+r,164+r)
        for start in (-44,136):
            d.arc(box,start,start+88,fill=MINT,width=14)
    d.ellipse((274,138,326,190),fill=MINT)
    d.line([(254,276),(300,166),(346,276)],fill=MINT,width=14)
    d.line((270,248,330,248),fill=MINT,width=13)
    _title(d,b.group,383,84,500,WHITE,300)
    _text(d,f'{b.number} CHANNEL'+('S' if b.number!=1 else ''),496,32,490,MINT,300)
    return image


@lru_cache(maxsize=512)
def render(badge):
    image = _channel(badge) if badge.mode else _group(badge)
    buffer = BytesIO()
    image.save(buffer,'PNG',compress_level=3)
    return buffer.getvalue()
