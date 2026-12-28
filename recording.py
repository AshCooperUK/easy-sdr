"""MP3 encoding for one selected radio conversation on the local app socket."""
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import threading

from websockets.exceptions import ConnectionClosed
import freeview


def filename(hz, start):
    freq = f'{hz/1e6:.6f}'.rstrip('0').rstrip('.') + ' MHz'
    return freq, f'{freq} - {start:%H-%M-%S-%d-%m-%Y}.mp3'


def metadata(message):
    if not isinstance(message, str) or len(message) > 200:
        raise ValueError
    fields = json.loads(message)
    if not isinstance(fields, dict):
        raise ValueError
    hz, remote = fields.get('hz'), fields.get('remote')
    if type(hz) is not int or not 25_000_000 <= hz <= 1_750_000_000 or type(remote) is not bool:
        raise ValueError
    # Use the listener's wall clock even if the Docker host runs in UTC.
    when = fields.get('started')
    if not isinstance(when, str):
        raise ValueError
    start = dt.datetime.strptime(when, '%Y-%m-%dT%H:%M:%S')
    return remote, *filename(hz, start)


def create_file(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    # Preserve both calls if they share the same start time.
    for number in range(1, 10001):
        path = directory / (name if number == 1 else f'{name[:-4]} ({number}).mp3')
        try:
            file = path.open('xb')
            if os.name=='posix':
                # FFmpeg inherits the open file description and keeps the lock
                # until its final MP3 frame is written, even after we close it.
                import fcntl
                try:
                    fcntl.flock(file,fcntl.LOCK_EX | fcntl.LOCK_NB)
                except Exception:
                    file.close()
                    raise
            return file
        except FileExistsError:
            continue
    raise OSError('No free recording name')


def encoder(output, title=''):
    command = [freeview.ffmpeg(), '-nostdin', '-loglevel', 'error',
               '-f', 's16le', '-ar', '25000', '-ac', '1', '-i', 'pipe:0',
               '-ar', '24000', '-c:a', 'libmp3lame', '-b:a', '80k',
               '-f', 'mp3', 'pipe:1']
    if title:
        command[-3:-3] = ['-metadata', 'title='+title]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=output or subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def encode(socket, output):
    # In local mode the encoder pipes data straight back to the initiating
    # browser. No recording or temporary audio file is created on the host.
    with encoder(output) as proc:
        def relay():
            try:
                while chunk := proc.stdout.read1(32768):
                    socket.send(chunk)
            except (ConnectionClosed, OSError):
                proc.kill()

        reader = None
        if output is None:
            reader = threading.Thread(target=relay, daemon=True)
            reader.start()
        try:
            while True:
                try:
                    frame = socket.recv(timeout=12)
                except (ConnectionClosed, TimeoutError):
                    # Finalise a remote file even if the tab disappeared.
                    break
                if frame == 'stop':
                    break
                if not isinstance(frame, bytes) or not 0 < len(frame) <= 1600*100 or len(frame)%1600:
                    raise ValueError
                proc.stdin.write(frame)
            proc.stdin.close()
            if proc.wait(timeout=10):
                raise OSError('MP3 encoding failed')
        finally:
            if proc.poll() is None:
                proc.kill()
            if reader:
                reader.join()


def session(socket, data):
    try:
        remote, freq, name = metadata(socket.recv(timeout=8))
        target = create_file(data/'recordings'/freq, name) if remote else None
        with target or contextlib.nullcontext():
            socket.send(json.dumps(dict(folder=freq, name=Path(target.name).name if remote else name)))
            encode(socket, target)
        socket.send('done')
    except ConnectionClosed:
        pass
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        with contextlib.suppress(ConnectionClosed):
            socket.send('error')
