"""Read-only RTSP 1.0, interleaved RTP/MP2T over a single TCP connection."""
import base64
import contextlib
import hmac
import ipaddress
import queue
import re
import secrets
import select
import socket
import socketserver
import struct
import threading
import time
from urllib.parse import urlsplit


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def verify_request(self,request,client_address):
        return ipaddress.ip_address(client_address[0]) in self.network


class Packets:
    """RFC 2250. Carry only whole 188 byte TS packets in each RTP packet."""
    def __init__(self,channel,send):
        self.channel,self.send = channel,send
        self.sequence = secrets.randbits(16)
        self.ssrc = secrets.randbits(32)
        self.pending = b''

    def write(self,data):
        data = self.pending+data
        pos = 0
        out = bytearray()
        while pos+188<=len(data):
            length = min(7,(len(data)-pos)//188)*188
            stamp = int(time.monotonic()*90000)&0xffffffff
            out.extend(struct.pack('!BBHBBHII',36,self.channel,length+12,128,33,
                                   self.sequence,stamp,self.ssrc))
            out.extend(data[pos:pos+length])
            pos += length
            self.sequence = (self.sequence+1)&65535
        self.pending = data[pos:]
        if out:
            self.send(out)


class Handler(socketserver.StreamRequestHandler):
    timeout = 15

    def send(self,data):
        with self.lock:
            self.connection.sendall(data)

    def reply(self,status='200 OK',extra='',body=''):
        payload = body.encode()
        session = f'Session: {self.session};timeout=120\r\n' if self.session else ''
        msg = (f'RTSP/1.0 {status}\r\nCSeq: {self.seq}\r\n{session}{extra}'
               f'Content-Length: {len(payload)}\r\n\r\n')
        self.send(msg.encode()+payload)

    def read_request(self):
        first = self.rfile.read(1)
        while first==b'$':  # Skip client RTCP, including receiver reports.
            _,size = struct.unpack('!BH',self.rfile.read(3))
            self.rfile.read(size)
            first = self.rfile.read(1)
        if not first:
            raise EOFError()
        method,url,version = (first+self.rfile.readline(2048)).decode('ascii').split()
        if version!='RTSP/1.0':
            raise ValueError()
        headers = {}
        for _ in range(48):
            line = self.rfile.readline(2048)
            if line in (b'\r\n',b'\n'):
                break
            k,v = line.decode('ascii').split(':',1)
            headers[k.lower()] = v.strip()
        else:
            raise ValueError()
        self.seq = int(headers['cseq'])
        length = int(headers.get('content-length',0))
        if not 0<=length<=4096:
            raise ValueError()
        self.rfile.read(length)
        return method,url,headers

    def handle(self):
        self.lock = threading.Lock()
        self.session = ''
        self.pipe = None
        self.worker = None
        try:
            self.serve()
        except (EOFError,KeyError,OSError,UnicodeError,ValueError,struct.error):
            pass
        finally:
            if self.pipe is not None:
                with contextlib.suppress(queue.Full):
                    self.pipe.put_nowait(None)
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)
                if self.worker and self.worker.ident:
                    self.worker.join(timeout=2)
                self.subscription.__exit__(None,None,None)

    def pump(self):
        try:
            self.server.stream(self.pipe,self.item,self.packets.write)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)

    def serve(self):
        server = self.server
        auth = 'Basic '+base64.b64encode((server.username+':'+server.password).encode()).decode()
        while True:
            if self.worker and not self.rfile.closed:
                select.select([self.connection],[],[])
            method,url,headers = self.read_request()
            if method=='OPTIONS':
                self.reply(extra='Public: OPTIONS, DESCRIBE, SETUP, PLAY, GET_PARAMETER, TEARDOWN\r\n')
                continue
            match = re.fullmatch(r'/live/([0-9]{1,10})(?:/([a-f0-9]{32}))?(?:/trackID=0)?/?',urlsplit(url).path)
            scoped = match and match[2] and hmac.compare_digest(match[2],server.token(match[1]))
            if not self.session and not scoped and not hmac.compare_digest(headers.get('authorization',''),auth):
                self.reply('401 Unauthorized','WWW-Authenticate: Basic realm="Easy SDR"\r\n')
                continue
            if self.session and headers.get('session','').split(';')[0]!=self.session:
                self.reply('454 Session Not Found')
                continue
            if method in ('DESCRIBE','SETUP') and not self.session:
                item = server.catalogue().items.get(int(match[1])) if match else None
                if not item:
                    self.reply('404 Not Found')
                    continue
                if method=='DESCRIBE':
                    base = f'rtsp://{server.host}:{server.server_address[1]}/live/{match[1]}/'
                    if scoped:
                        base += match[2]+'/'
                    sdp = ('v=0\r\no=- 1 1 IN IP4 '+server.host+'\r\ns=Easy SDR\r\n'
                           'c=IN IP4 0.0.0.0\r\nt=0 0\r\na=control:*\r\n'
                           'm=video 0 RTP/AVP 33\r\na=rtpmap:33 MP2T/90000\r\na=control:trackID=0\r\n')
                    self.reply(extra=f'Content-Base: {base}\r\nContent-Type: application/sdp\r\n',body=sdp)
                    continue
                transport = headers.get('transport','')
                if not transport.upper().startswith('RTP/AVP/TCP'):
                    self.reply('461 Unsupported Transport')
                    continue
                pair = re.search(r'interleaved=(\d+)-(\d+)',transport)
                n = int(pair[1]) if pair else 0
                if n>254 or (pair and int(pair[2])!=n+1):
                    self.reply('461 Unsupported Transport')
                    continue
                self.item = item
                self.session = secrets.token_hex(8)
                self.packets = Packets(n,self.send)
                self.reply(extra=f'Transport: RTP/AVP/TCP;unicast;interleaved={n}-{n+1};ssrc={self.packets.ssrc:08X}\r\n')
            elif method=='PLAY' and self.session and not self.worker:
                self.subscription = server.hub.subscribe(self.item)
                try:
                    self.pipe = self.subscription.__enter__()
                except server.busy:
                    self.reply('503 Service Unavailable')
                    return
                self.worker = threading.Thread(target=self.pump,daemon=True)
                self.reply(extra='Range: npt=now-\r\n')
                self.worker.start()
            elif method=='GET_PARAMETER':
                self.reply()
            elif method=='TEARDOWN':
                self.reply()
                return
            else:
                self.reply('455 Method Not Valid in This State')
