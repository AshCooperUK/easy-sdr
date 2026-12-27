"""Read the eight-character Programme Service name from analogue FM broadcasts."""
from collections import deque

import numpy as np

# RDS blocks are 16 data bits and a 10-bit check field. Compare the observed
# offset to the expected position, without attempting to correct damaged bits.
def _checks():
    words=np.arange(65536,dtype=np.uint32)<<10
    for shift in range(15,-1,-1):
        words ^= ((words>>(shift+10))&1)*(0x5b9<<shift)
    return words


_CHECK=_checks()
_WEIGHTS=1<<np.arange(25,-1,-1,dtype=np.uint32)
# 32 samples per data symbol. Mix and resample via the exact FFT bins
# of a 32 ms, 250 kHz discriminator block, rejecting pilot and stereo audio.
_BINS=np.arange(-75,76)
_SHAPE=np.cos(np.pi*_BINS/152)
_CHARSET=('áàéèíìóòúùÑÇŞß¡Ĳ' 'âäêëîïôöûüñçşğıĳ'
          'ªα©‰Ğěňőπ€£$←↑→↓' 'º¹²³±İńűμ¿÷°¼½¾§'
          'ÁÀÉÈÍÌÓÒÚÙŘČŠŽĐĿ' 'ÂÄÊËÎÏÔÖÛÜřčšžđŀ'
          'ÃÅÆŒŷÝÕØÞÐŔĆŚŹŦð' 'ãåæœŵýõøþðŕćśźŧ ')


def ps_text(data):
    if any(ch<32 and ch!=0 for ch in data):
        return ''
    return ''.join(_CHARSET[ch-128] if ch>=128 else ' ' if ch in (0,127) else chr(ch)
                   for ch in data).strip()


class ProgrammeService:
    def __init__(self):
        self.chunks=deque(maxlen=16)
        self.frames=0
        self.parts={}
        self.name=''

    def feed(self, phase):
        if self.name:
            return self.name
        spectrum=np.fft.fft(phase)
        base=np.zeros(38*32,dtype=complex)
        base[_BINS]=spectrum[1824+_BINS]*_SHAPE
        self.chunks.append(np.fft.ifft(base))
        self.frames+=1
        if self.frames<8 or self.frames%6:
            return ''
        x=np.concatenate(self.chunks)
        # Matched biphase filter. Choose the symbol timing that maximises
        # energy, then differentially demodulate to remove unknown phase.
        acc=np.cumsum(np.concatenate(([0],x)))
        y=2*acc[16:-16]-acc[:-32]-acc[32:]
        phases=y[:-1].reshape(-1,32)
        timing=np.argmax(np.mean(abs(phases)**2,axis=0))
        symbols=phases[:,timing]
        bits=(symbols[1:]*symbols[:-1].conj()).real<0
        self.read_bits(bits)
        return self.name

    def read_bits(self,bits):
        if len(bits)<104:
            return
        code=np.lib.stride_tricks.sliding_window_view(np.asarray(bits,dtype=np.uint32),26)@_WEIGHTS
        data=code>>10
        offset=_CHECK[data]^(code&1023)
        # Group 0A/0B. A carries PI, B the segment number, D two PS characters.
        for pos in np.flatnonzero((offset[:-78]==252)&(offset[26:-52]==408)&(offset[78:]==436)):
            pi,b,d=map(int,data[[pos,pos+26,pos+78]])
            if not pi or b>>12:
                continue
            if offset[pos+52]!=(848 if b&0x800 else 360):
                continue
            segment=b&3
            if len(self.parts)>=8 and pi not in self.parts:
                self.parts.clear()
            pieces=self.parts.setdefault(pi,{})
            pieces[segment]=d.to_bytes(2,'big')
            if len(pieces)==4:
                self.name=ps_text(b''.join(pieces[i] for i in range(4)))
                if self.name:
                    return
