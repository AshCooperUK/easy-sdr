"""Build the standalone DAB decoder from the included welle.io source archive."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
WIN = sys.platform == 'win32'


def build(work, bundled_codecs=False):
    work.mkdir(exist_ok=True)
    with tarfile.open(ROOT/'welle-2.7.tar.gz') as archive:
        archive.extractall(work, filter='data')
    src = work/'src'
    includes = ['.', 'backend', 'input', 'various', 'libs/fec', 'libs/kiss_fft']
    flags = ['-O2', '-w', '-DKISSFFT', '-DDABLIN_AAC_FAAD2']
    libs = []
    sources = list((src/'backend').glob('*.cpp'))
    sources += [src/'various'/f for f in ('fft.cpp', 'Xtan2.cpp', 'profiling.cpp')]
    sources += [src/'libs'/'fec'/f for f in ('decode_rs_char.c','encode_rs_char.c','init_rs_char.c')]
    sources += [src/'libs'/'kiss_fft'/'kiss_fft.c']
    if WIN or sys.platform=='darwin' or bundled_codecs:
        # Both desktop helpers can use the codec sources in welle.io. Do
        # not require system-wide Homebrew libraries or a particular prefix.
        config = src/'libs/mpg123/config.h'
        text = config.read_text().replace('#define USE_MODULES 1','').replace('#define NETWORK 1','')
        if WIN:
            text = text.replace('SIZEOF_LONG 8','SIZEOF_LONG 4').replace('SIZEOF_OFF_T 8','SIZEOF_OFF_T 4')
            text = re.sub(r'^#define HAVE_(SYS_SELECT_H|DLFCN_H|DLOPEN|DLSYM|DLCLOSE|MMAP|LANGINFO_H|NL_LANGINFO|RANDOM) 1$', '', text, flags=re.M)
        else:
            text = re.sub(r'^#define HAVE_(SCHED_SETSCHEDULER|SYS_SOUNDCARD_H|SNDIO_H) 1$', '', text, flags=re.M)
        config.write_text(text)
        flags += ['-DOPT_GENERIC', '-DHAVE_CONFIG_H', '-D_USE_MATH_DEFINES']
        includes += ['libs/mpg123','libs/faad2','libs/faad2/include','libs/faad2/libfaad','libs/faad2/libfaad/codebook']
        files = re.findall(r'^\s*(src/libs/(?:mpg123|faad2)/[^\s]+\.c)\s*$', (work/'CMakeLists.txt').read_text(), re.M)
        sources += [work/f for f in files]
        libs = ['-static','-s'] if WIN else ['-pthread']
    else:
        libs = ['-lmpg123', '-lfaad', '-pthread']
    flags.extend('-I'+str(src/p) for p in includes)
    cc = os.getenv('CC', 'clang' if WIN else 'cc')
    cxx = os.getenv('CXX', 'clang++' if WIN else 'c++')

    def compile_source(path):
        obj = work/(path.name+'.o')
        if not obj.exists() or obj.stat().st_mtime < path.stat().st_mtime:
            # The bundled codec headers use pre-C23 function declarations.
            cmd = [cc,'-std=gnu11'] if path.suffix == '.c' else [cxx, '-std=c++17','-include','iterator','-include','algorithm','-include','cstdint']
            subprocess.run([*cmd, *flags, '-c', path, '-o', obj], check=True)
        return obj

    sources.append(ROOT/'dab_worker.cpp')
    with ThreadPoolExecutor(max_workers=min(os.cpu_count() or 2,6)) as pool:
        objects = list(pool.map(compile_source, sources))
    output = ROOT/('dab-worker.exe' if WIN else 'dab-worker')
    subprocess.run([cxx, *objects, *libs, '-o', output], check=True)
    print('Built', output)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        build(Path(tmp),bundled_codecs='--bundled-codecs' in sys.argv)
