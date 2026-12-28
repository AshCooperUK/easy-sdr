"""Catalogue of completed Easy SDR MP3s on the receiver host."""
import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
import re
import stat
import threading
from pathlib import Path

if os.name == 'nt':
    import ctypes
    import msvcrt
    from ctypes import wintypes
    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _open = _kernel.CreateFileW
    _open.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _open.restype = wintypes.HANDLE
    _dispose = _kernel.SetFileInformationByHandle
    _dispose.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _dispose.restype = wintypes.BOOL

    def windows_fd(path, exclusive):
        # OPEN_EXISTING, OPEN_REPARSE_POINT. Sharing only with readers keeps
        # unfinished encoder output private. Delete using the checked handle.
        handle = _open(str(path), 0x80000000 | (0x10000 if exclusive else 0),
                       0 if exclusive else 1, None, 3, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            code = ctypes.get_last_error()
            if code in (32,33):
                raise BlockingIOError
            raise ctypes.WinError(code)
        try:
            return msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_RDONLY)
        except Exception:
            _kernel.CloseHandle(wintypes.HANDLE(handle))
            raise
else:
    import fcntl

from mutagen import MutagenError
from mutagen.mp3 import MP3

ROOT = '/account/recordings'
FREQ = re.compile(r'[0-9]{2,4}(?:\.[0-9]{1,6})? MHz')
CLIP = re.compile(r'([0-9]{2}(?:-[0-9]{2}){4}-[0-9]{4})(?: \([0-9]{1,5}\))?\.mp3')
MEDIA = re.compile(ROOT+r'/([0-9a-f]{32})/(play|download)')


def identity(folder, name, st):
    if (not stat.S_ISREG(st.st_mode) or not st.st_size or st.st_nlink!=1 or
            (os.name=='nt' and st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        return None
    # Windows stat and fstat may disagree about ctime on Python 3.12.
    stamp = getattr(st,'st_birthtime_ns',0) if os.name=='nt' else st.st_ctime_ns
    fields = folder,name,st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,stamp
    return hashlib.sha256(repr(fields).encode('ascii')).hexdigest()[:32]


@contextlib.contextmanager
def directory(path, parent=None):
    if os.name=='nt':
        folder = parent/path if parent is not None else Path(path)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise NotADirectoryError
        yield folder
        return
    fd = os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def opened(parent, folder, name, key, exclusive=False):
    fd = (windows_fd(parent/name,exclusive) if os.name=='nt' else
          os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent))
    with os.fdopen(fd,'rb') as f:
        if identity(folder,name,os.fstat(fd))!=key:
            raise FileNotFoundError
        if os.name!='nt':
            fcntl.flock(fd,(fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)|fcntl.LOCK_NB)
        yield f


def byte_range(value, size):
    if not value:
        return 0,size-1
    m = re.fullmatch(r'bytes=([0-9]{0,18})-([0-9]{0,18})',value)
    if not m:
        raise ValueError
    first,last = m.groups()
    if first:
        start = int(first)
        end = min(int(last),size-1) if last else size-1
    else:
        start,end = max(0,size-int(last)),size-1
    if start>end:
        raise ValueError
    return start,end


class Activity:
    def __init__(self, data):
        self.root = data/'recordings'
        self.catalogue = {}
        self.lock = threading.RLock()

    def index(self):
        with self.lock:
            fresh = {}
            if self.root.exists():
                with directory(self.root) as root:
                    for folder in os.listdir(root):
                        if not FREQ.fullmatch(folder):
                            continue
                        try:
                            with directory(folder,root) as parent:
                                for name in os.listdir(parent):
                                    prefix = folder+' - '
                                    if not name.startswith(prefix):
                                        continue
                                    match = CLIP.fullmatch(name[len(prefix):])
                                    if not match:
                                        continue
                                    try:
                                        stamp = dt.datetime.strptime(match[1],'%H-%M-%S-%d-%m-%Y')
                                        st = ((parent/name).lstat() if os.name=='nt' else
                                              os.stat(name,dir_fd=parent,follow_symlinks=False))
                                        key = identity(folder,name,st)
                                        if not key:
                                            continue
                                        if key in self.catalogue:
                                            fresh[key] = self.catalogue[key]
                                            continue
                                        with opened(parent,folder,name,key) as f:
                                            track = MP3(f)
                                            title = str((track.tags or {}).get('TIT2',''))[:90]
                                            fresh[key] = dict(id=key,frequency=folder,name=name,
                                                start=stamp.isoformat(),title=title,
                                                seconds=round(track.info.length,3),size=st.st_size)
                                    except (OSError,ValueError,MutagenError):
                                        continue  # still writing, corrupt, or removed
                        except (NotADirectoryError,FileNotFoundError):
                            continue
            self.catalogue = fresh
            return sorted(fresh.values(),key=lambda c:c['start'],reverse=True)

    @contextlib.contextmanager
    def file(self,key,exclusive=False):
        with self.lock:
            clip = self.catalogue.get(key)
        if not clip:
            raise FileNotFoundError
        folder,name = clip['frequency'],clip['name']
        with directory(self.root) as root, directory(folder,root) as parent:
            with opened(parent,folder,name,key,exclusive) as f:
                yield clip,f,parent

    def delete(self, handler, key):
        return handler.reply(*self.remove(key))

    def remove(self, key):
        if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):
            return 400,'Invalid recording.'
        try:
            with self.lock,self.file(key,True) as (clip,f,parent):
                if os.name=='nt':
                    flag = ctypes.c_ubyte(1)
                    if not _dispose(msvcrt.get_osfhandle(f.fileno()),4,ctypes.byref(flag),ctypes.sizeof(flag)):
                        raise ctypes.WinError(ctypes.get_last_error())
                else:
                    os.unlink(clip['name'],dir_fd=parent)
                self.catalogue.pop(key,None)
        except FileNotFoundError:
            return 404,'Recording no longer available.'
        except BlockingIOError:
            return 409,'Recording is in use. Try again shortly.'
        except OSError as exc:
            if exc.errno in (errno.ELOOP,errno.ENOTDIR):
                return 404,'Recording no longer available.'
            return 500,'Unable to delete recording.'
        return 200,'Deleted'

    def get(self,h):
        account = h.server.account
        origins = [o for o in account.origins if o.split('://',1)[1]==h.headers.get('Host')]
        if not origins or ('Origin' in h.headers and h.headers['Origin'] not in origins):
            return h.reply(403,'Invalid origin.')
        if not account.valid(account.cookie(h.headers)):
            return h.reply(401,'Sign in again.')
        if h.path==ROOT:
            try:
                body = json.dumps(self.index(),separators=(',',':')).encode()
            except OSError:
                return h.reply(503,'Recording folder unavailable.')
            h.send_response(200)
            h.send_header('Content-Type','application/json')
            h.send_header('Cache-Control','private, no-store')
            h.send_header('Content-Length',str(len(body)))
            h.end_headers()
            if h.command!='HEAD':
                h.wfile.write(body)
            return
        match = MEDIA.fullmatch(h.path)
        if not match:
            return h.reply(404)
        try:
            with self.file(match[1]) as (clip,f,_):
                size = clip['size']
                value = h.headers.get('Range')
                try:
                    start,end = byte_range(value,size)
                except ValueError:
                    h.send_response(416)
                    h.send_header('Content-Range',f'bytes */{size}')
                    h.send_header('Content-Length','0')
                    h.end_headers()
                    return
                f.seek(start)
                h.send_response(206 if value else 200)
                h.send_header('Content-Type','audio/mpeg')
                h.send_header('Cache-Control','private, no-store')
                h.send_header('Accept-Ranges','bytes')
                if value:
                    h.send_header('Content-Range',f'bytes {start}-{end}/{size}')
                if match[2]=='download':
                    h.send_header('Content-Disposition','attachment; filename="'+clip['name']+'"')
                left = end-start+1
                h.send_header('Content-Length',str(left))
                h.end_headers()
                if h.command!='HEAD':
                    while left:
                        chunk = f.read(min(65536,left))
                        if not chunk:
                            break
                        h.wfile.write(chunk)
                        left -= len(chunk)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except OSError:
            h.reply(404,'Recording unavailable.')

    def session(self, socket):
        """One request on the local receiver connection, including Docker helpers."""
        from websockets.exceptions import ConnectionClosed
        try:
            command = socket.recv(timeout=10)
            if not isinstance(command,str) or len(command)>64:
                return
            action,_,key = command.partition(':')
            if command=='list':
                socket.send(json.dumps(dict(clips=self.index()),separators=(',',':')))
            elif action=='delete':
                status,message = self.remove(key)
                socket.send(json.dumps(dict(ok=status==200,message=message)))
            elif action=='read' and re.fullmatch('[0-9a-f]{32}',key):
                with self.file(key) as (clip,source,_):
                    left = clip['size']
                    while left:
                        chunk = source.read(min(left,65536))
                        if not chunk:
                            raise OSError
                        socket.send(chunk)
                        left -= len(chunk)
                socket.send(json.dumps(dict(size=clip['size'])))
        except (ConnectionClosed,TimeoutError):
            return
        except OSError:
            socket.send(json.dumps(dict(ok=False,message='Recording unavailable. Try refreshing.')))
