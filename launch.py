"""Double-click Windows launcher. Uses only the bundled runtime and the selected backend."""
import argparse
import http.client
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parent
DATA = ROOT / '.scanner-data'
DOCKER = 'Easy SDR 4 docker'
LOCAL = 'Easy SDR 4 windows'
HELPER = 'Easy SDR 4 helper'
HOST = '127.0.0.1'


def status(port):
    # Windows can spend two seconds retrying a connection to a closed port.
    with socket.socket() as probe:
        try:
            probe.bind((HOST,port))
            return None
        except OSError:
            pass
    conn = http.client.HTTPConnection(HOST,port,timeout=1)
    try:
        conn.request('GET','/ready')
        return conn.getresponse().read(100).decode('ascii','replace')
    except (ConnectionRefusedError, ConnectionResetError):
        return None
    except (OSError,http.client.HTTPException):
        return 'unavailable'
    finally:
        conn.close()


def wait(port,expected,seconds=10):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        if status(port)==expected:
            return True
        time.sleep(.25)
    return False


def start_service(port,version,flag):
    current = status(port)
    if current==version:
        return
    if current is not None:
        raise RuntimeError(f'Port {port} is in use. Close the previous scanner or the other app and retry.')
    with (DATA/'startup.log').open('ab') as log:
        sp.Popen([ROOT/'.runtime'/'pythonw.exe',ROOT/'scanner.py',flag],
                 stdin=sp.DEVNULL,stdout=log,stderr=log,creationflags=sp.CREATE_NO_WINDOW)
    if not wait(port,version):
        raise RuntimeError('Could not start '+flag+'. Extract the entire Windows ZIP into a writable folder and retry.')


def docker_ready():
    if not shutil.which('docker'):
        return False
    try:
        for args in (['compose','version'], ['info','--format','{{.OSType}}']):
            out=sp.check_output(['docker',*args],timeout=8,stderr=sp.DEVNULL,text=True)
        return out.strip()=='linux'
    except (OSError,sp.SubprocessError):
        return False


def compose(*args):
    if sp.call(['docker','compose',*args]):
        raise RuntimeError('Docker could not start or stop the scanner. Check Docker Desktop, internet access and port 8080.')


def stop_local():
    (DATA/'stop.local').touch()
    for port,version in [(8080,LOCAL),(8787,HELPER)]:
        if status(port)==version and not wait(port,None):
            raise RuntimeError('Close other scanner copies, then try Stop Scanner again.')


def tunnel(profile):
    if status(18085)==DOCKER:
        return
    if status(18085) is not None:
        raise RuntimeError('Port 18085 is busy. Close the old tunnel and retry.')
    program=shutil.which('stnlc')
    if not program or not Path(profile).is_file():
        raise RuntimeError('This shortcut needs Bitvise and the Argon profile on this PC.')
    process=sp.Popen([program,'-profile='+profile,'-unat=y','-c2s=127.0.0.1,18085,127.0.0.1,18085'],
                     creationflags=sp.CREATE_NO_WINDOW,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    if not wait(18085,DOCKER,15):
        if process.poll() is None:
            process.terminate()
        raise RuntimeError('Cannot reach the scanner on Argon. Check Bitvise and the Argon container.')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--argon')
    parser.add_argument('--no-open',action='store_true')
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--helper',action='store_true')
    parser.add_argument('--docker',action='store_true')
    parser.add_argument('--stop',action='store_true')
    args=parser.parse_args()
    os.chdir(ROOT)
    DATA.mkdir(exist_ok=True)
    if args.stop:
        if status(8080)==DOCKER and docker_ready():
            compose('stop')
        stop_local()
        print('Local scanner stopped. Your presets are safe.')
        return
    port = 18085 if args.argon else 8080
    if args.argon:
        print('Connecting privately to Argon with Bitvise...')
        tunnel(args.argon)
    elif not args.helper:
        current=status(8080)
        if current not in (None,LOCAL,DOCKER):
            raise RuntimeError('Port 8080 is already in use. Close the previous scanner or other app and try again.')
        if args.docker or (current is None and docker_ready()):
            if args.docker and not docker_ready():
                raise RuntimeError('Start Docker Desktop in Linux container mode, or use Start Scanner for the Windows version.')
            if current==LOCAL:
                stop_local()
            print('Starting Docker Compose. The first download can take a few minutes...',flush=True)
            compose('up','-d','--build','--wait')
            if not wait(8080,DOCKER):
                raise RuntimeError('Docker did not return the scanner page. Check port 8080.')
        elif current!=DOCKER:
            print('Starting the bundled Windows scanner. Docker is optional.')
            start_service(8080,LOCAL,'--desktop')
    start_service(8787,HELPER,'--helper')
    if args.helper:
        print('Receiver helper is ready.')
        return
    url=f'http://{HOST}:{port}/'+('check' if args.check else '')
    print(status(port),url)
    if not args.no_open:
        webbrowser.open(url)


if __name__=='__main__':
    try:
        main()
    except (OSError,RuntimeError,sp.SubprocessError) as error:
        print('Easy SDR could not finish setup.\n'+str(error))
        sys.exit(1)
