"""RF telemetry and the 960 x 540 radio video for the existing IPTV transports."""
from collections import deque
from io import BytesIO
import logging
import os
import threading

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import channel_icons
import dab
from receiver import BLOCK, RATE

FPS = 10
WIDTH, HEIGHT = 960, 540
PLOT = 896, 154
MINT, INK, SUB = '#84eed1', '#edfaff', '#a8c4d2'
# Same cold blue -> cyan -> yellow scale as the main receiver.
_v = np.arange(256)/255
PALETTE = np.clip(np.column_stack((6+np.maximum(0,_v-.56)*530,
                22+_v*317,62+_v*285-np.maximum(0,_v-.61)*595)),0,255).astype('u1').tobytes()


def span(mode):
    return {'DAB':dab.RATE,'WFM':400000}.get(mode,50000)


class History:
    """One measurement per capture block. Rendering never runs on the USB thread."""
    def __init__(self,mode,hz):
        self.mode,self.hz = mode,hz
        self.digital = mode=='DAB'
        self.width = 1024 if self.digital else 800
        self.rows = deque(maxlen=PLOT[1])
        self.lock = threading.Lock()
        self.level = None
        self.gate = False
        self.count = 0
        self.center = None
        self.failed = False
        self.pending = np.zeros(self.width)
        self.energy = 0.
        self.floor = None

    def configure(self,receiver):
        self.center = receiver.center
        n,rate = (dab.BLOCK,dab.RATE) if self.digital else (BLOCK,RATE)
        middle = round((self.hz-self.center)*n/rate)
        half = round(span(self.mode)*n/(2*rate))
        self.bins = np.arange(middle-half,middle+half)%n
        self.group = len(self.bins)//self.width
        # Integrated power over the channel, referred to a full-scale complex
        # sinusoid. Account for window energy (Parseval), not just peak bin height.
        bandwidth = {'DAB':1536000,'WFM':200000}.get(self.mode,12500)
        radius = round(bandwidth*n/(2*rate))
        self.band = slice(half-radius,half+radius)
        window_power = n if self.digital else float(np.dot(receiver.window,receiver.window))
        self.scale = n*window_power*127.5**2

    def observe(self,receiver,packet):
        if self.failed:
            return
        try:
            if receiver.center!=self.center:
                self.configure(receiver)
            if self.digital:
                values = np.abs(receiver.waterfall_fft[self.bins])**2
                middle = len(values)//2
                values[middle] = (values[middle-1]+values[middle+1])*.5
            else:
                values = receiver.waterfall_power[self.bins]
            self.energy += float(values[self.band].sum())/self.scale
            self.pending += values.reshape(self.width,self.group).mean(axis=1)
            self.count += 1
            if self.count<3:
                return
            # Scale colours to the local noise floor. The meter stays absolute.
            floor = max(float(np.partition(self.pending,self.width//5)[self.width//5]),1e-12)
            self.floor = floor if self.floor is None else self.floor*.88+floor*.12
            pixels = np.clip(30+75*np.log10(self.pending/self.floor+1e-10),0,255).astype('u1')
            level = 10*np.log10(max(self.energy/self.count,1e-12))
            with self.lock:
                self.rows.appendleft(pixels.tobytes())
                self.level = level if self.level is None else max(level,self.level*.64+level*.36)
                self.gate = bool(packet[16])
            self.pending.fill(0)
            self.count = 0
            self.energy = 0.
        except Exception:
            # A display issue must never close the radio or mute its audio.
            self.failed = True
            logging.exception('Radio display telemetry unavailable')

    def snapshot(self):
        with self.lock:
            return self.level,self.gate,tuple(self.rows)


def frequency(hz):
    return f'{hz/1e6:.6f}'.rstrip('0').rstrip('.')


class Display:
    def __init__(self,item,picture,history):
        self.history = history
        self.base = Image.new('RGB',(WIDTH,HEIGHT),channel_icons.DARK)
        self.fonts = {px:ImageFont.truetype(BytesIO(channel_icons.FONT),px) for px in (18,20,21,23)}
        d = ImageDraw.Draw(self.base)
        mode = item['mode']
        self.digital = mode=='DAB'
        badge = bool(item.get('badge'))
        if picture:
            with Image.open(picture) as source:
                image = source.convert('RGBA')
                image.thumbnail((388,222 if badge else 164),Image.Resampling.LANCZOS)
                self.base.paste(image,((WIDTH-image.width)//2,(246 if badge else 208)//2-image.height//2),image)
        if not badge or not picture:
            channel_icons._text(d,item['name'],209 if picture else 123,26,562,INK,480)
        tag = {'WFM':'FM','DAB':'DAB'}.get(mode,mode)
        d.rounded_rectangle((32,26,121,64),10,fill='#163b40',outline='#30625f',width=2)
        d.text((77,45),tag,MINT,font=self.fonts[20],anchor='mm')
        d.rectangle((0,246,959,539),fill='#0b1b26')
        d.line((0,246,959,246),fill='#30505d',width=2)
        d.text((32,280),'Signal',INK,font=self.fonts[21],anchor='lm')
        d.rounded_rectangle((32,315,927,509),10,fill='#08162a')
        hz = item['hz']
        width = span(mode)
        for x,f,anchor in [(43,hz-width//2,'lm'),(480,hz,'mm'),(916,hz+width//2,'rm')]:
            d.text((x,335),frequency(f)+(' MHz' if f==hz else ''),MINT if f==hz else SUB,
                   font=self.fonts[20 if f==hz else 18],anchor=anchor)

    def frame(self):
        image = self.base.copy()
        d = ImageDraw.Draw(image)
        level,gate,rows = self.history.snapshot()
        if self.history.failed or level is None:
            state = 'No RF data' if self.history.failed else 'Tuning'
        elif self.digital:
            state = 'Decoding' if gate else 'Waiting'
        else:
            state = 'Receiving' if gate else 'Squelched'
        colour = MINT if gate else SUB
        font = self.fonts[20]
        d.text((927,45),state,colour,font=font,anchor='rm')
        x = round(908-font.getlength(state))
        d.ellipse((x-6,39,x+6,51),fill=colour)
        value = '—' if level is None else f'{level:.1f}'
        d.text((927,280),value+' dBFS',INK,font=self.fonts[21],anchor='rm')
        for i in range(40):
            active = level is not None and level > -100+2.5*i
            fill = ('#ff866e' if i>=37 else '#ffcf69' if i>=32 else MINT) if active else '#23414c'
            left = 130+i*16
            d.rounded_rectangle((left,271,left+11,289),2,fill=fill)
        # Newest RF row at the top, with no fabricated history on startup.
        w,h = self.history.width,PLOT[1]
        field = Image.frombytes('P',(w,h),b''.join(rows).ljust(w*h,b'\0'))
        field.putpalette(PALETTE)
        if w!=PLOT[0]:
            field = field.resize(PLOT,Image.Resampling.NEAREST)
        image.paste(field.convert('RGB'),(32,355))
        d.line((480,355,480,508),fill='#8ae6de',width=1)
        d.polygon([(472,351),(488,351),(480,361)],fill=MINT)
        return image.tobytes()


class PicturePipe:
    """Give FFmpeg an independent video input paced by the delivered PCM clock."""
    def __init__(self,display):
        self.display = display
        self.condition = threading.Condition()
        self.audio_bytes = 0
        self.closed = False
        self.reader,self.writer = os.pipe()
        self.worker = threading.Thread(target=self.send,daemon=True)

    def start(self):
        os.close(self.reader)
        self.reader = None
        self.worker.start()

    def advance(self,size):
        with self.condition:
            self.audio_bytes += size
            self.condition.notify()

    def finish(self):
        with self.condition:
            self.closed = True
            self.condition.notify()

    def send(self):
        count = 0
        try:
            with os.fdopen(self.writer,'wb') as out:
                while True:
                    with self.condition:
                        self.condition.wait_for(lambda:self.closed or count*50000 < self.audio_bytes*FPS)
                        if self.closed and count*50000 >= self.audio_bytes*FPS:
                            return
                    out.write(self.display.frame())
                    out.flush()
                    count += 1
        except (BrokenPipeError,ConnectionResetError):
            pass
        except Exception:
            logging.exception('Radio picture stopped')

    def close(self):
        self.finish()
        if self.reader is not None:
            os.close(self.reader)
        if self.worker.ident is None:
            os.close(self.writer)
        else:
            self.worker.join(timeout=1)
