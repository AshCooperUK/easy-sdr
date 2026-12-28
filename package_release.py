"""Build clean end-user ZIPs from an explicit list, never the active installation."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'dist'
GUIDE=ROOT/'output/pdf/Easy SDR Quick Start.pdf'
BASE=[
    'activity.py','activity.html','activity.js','test_activity.py',
    'gain_memory.py','test_gain_memory.py','test_parallel_pmr.py','test_parallel_banks.py',
    'test_parallel_windows.js','test_parallel_pmr.js',
    'iptv.py','rtsp.py','test_iptv.py','tuners.py','receiver-busy.mp4',
    'web_account.py','login.html','account.js','test_web_account.py',
    'channel_icons.py','channel-icons.zip','DejaVuSans-Bold.ttf','DejaVu-LICENSE.txt',
    'programme.py','freeview_art.py','test_programme.py',
    'radio_guide.py','test_radio_guide.py',
    'recording.py','recording.js','test_recording.py','test_recording.js',
    'remote_recording.py','test_remote_recording.py',
    'reception.py','test_reception.py',
    'datv.py','build_datv.py','leansdr-84c59e1.tar.gz','test_datv.py',
    'freeview.py','freeview.html','freeview.js','test_freeview.py',
    'dab.py','dab_worker.cpp','build_dab.py','welle-2.7.tar.gz','test_dab.py',
    'national.py','search.js','rds.py','Frequencies.md','test_national.py',
    'Dockerfile','.dockerignore','compose.yaml','compose.usb.yaml','requirements.txt',
    'scanner.py','receiver.py','preset_store.py','presets.html','presets.js','live.js',
    'check.html','check.js','player.js','Easy SDR Scanner.html','README.md',
    'Start Scanner.command','start-mac.sh','verify_install.py','test_player.js','test_receiver.py','test_preset_store.py'
]
BASE += ['Emby tags/groups.txt']+[f'Emby tags/{i:02}.png' for i in range(1,18)]
WINDOWS=['dab-worker.exe','datv-worker.exe','Start Scanner.cmd','Start Receiver.cmd','Stop Scanner.cmd','Connection Test.cmd',
         'Start Docker.cmd','launch.py']


def build(name,windows=False):
    file=OUT/('Easy-SDR-'+name+'.zip')
    mac=name=='macOS'
    with ZipFile(file,'w',compression=ZIP_DEFLATED,compresslevel=6) as package:
        package.write(GUIDE,GUIDE.name)
        for filename in BASE+(WINDOWS if windows else []):
            if mac and filename in ('Start Scanner.command','Dockerfile','.dockerignore','compose.yaml','compose.usb.yaml','verify_install.py'):
                continue
            path=ROOT/filename
            if filename.endswith(('.command','.sh')):
                target='Start Mac.command' if mac and filename=='start-mac.sh' else filename
                info=ZipInfo.from_file(path,target)
                info.create_system=3
                info.external_attr=0o100755 << 16
                package.writestr(info,path.read_bytes().replace(b'\r\n',b'\n'),compress_type=ZIP_DEFLATED)
            elif filename.endswith('.cmd'):
                package.writestr(filename,path.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n'))
            else:
                package.write(path,filename)
        if windows:
            runtime=ROOT/'.runtime'
            assert (runtime/'pythonw.exe').is_file()
            for path in sorted(runtime.rglob('*')):
                rel=path.relative_to(runtime)
                if not path.is_file() or '__pycache__' in rel.parts or rel.parts[0]=='bin':
                    continue
                if path.suffix.lower() in ('.pyc','.pyo','.log','.bscp'):
                    continue
                package.write(path,path.relative_to(ROOT))
    with ZipFile(file) as package:
        assert package.testzip() is None
        assert all(not n.startswith(('.scanner-data','.env','.git')) and 'argon' not in n.lower()
                   and not n.endswith('.bscp') for n in package.namelist())
        print(file.name, file.stat().st_size, 'bytes verified')


if __name__=='__main__':
    OUT.mkdir(exist_ok=True)
    build('Docker')
    build('macOS')
    build('Windows-x64',windows=True)
