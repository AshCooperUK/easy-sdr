"""Build the receive-only LeanDVB adapter. Sources and GPLv3 supplied in the archive."""
from pathlib import Path
import os
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
WIN = sys.platform == 'win32'


def cut(path, begin, end, replacement=''):
    s = path.read_text(encoding='utf8')
    i = s.index(begin)
    path.write_text(s[:i]+replacement+s[s.index(end,i+len(begin)):],encoding='utf8')


def build(work):
    with tarfile.open(ROOT/'leansdr-84c59e1.tar.gz') as archive:
        archive.extractall(work,filter='data')
    src = work/'src'
    main = src/'apps/leandvb.cc'
    # Only binary stdin/stdout and built-in FEC. Exclude optional network
    # output and Linux-specific process/pipe controls on every platform.
    cut(main,'#include "leansdr/network.h"','\n')
    cut(main,'    if ( cfg.udp_dst )','      new file_writer<tspacket>')
    cut(main,'    if ( cfg.input_pipe )','    p_rawiq =')
    cut(src/'leansdr/dvbs2.h','      int tx[2], rx[2];','    // Receive a finished job.',
        '      fatal("External LDPC helpers disabled");\n    }\n')
    cut(src/'leansdr/generic.h','    int flags = fcntl(fdin','    filler = new T')
    cut(src/'leansdr/bch.h','TGF C[NN]={1,}', '\n',
        'TGF C[NN], B[NN]; for(int j=0;j<NN;++j) C[j]=B[j]=(j==0);')
    flags = ['-std=gnu++14','-DLEANSDR_EXTENSIONS','-O3','-w','-I'+str(src),'-DVERSION="LeanSDR-84c59e1"']
    if WIN:
        s = main.read_text(encoding='utf8')
        s = s.replace('int main(int argc, const char *argv[]) {',
            'int main(int argc, const char *argv[]) {\n  _setmode(0,_O_BINARY); _setmode(1,_O_BINARY);')
        main.write_text('#include <io.h>\n#include <stdlib.h>\n'
            'static double drand48(){return rand()/(RAND_MAX+1.0);}\n'+s,encoding='utf8')
        flags += ['-static','-s','-Wl,--stack,16777216']
    if WIN or sys.platform=='darwin':
        header = src/'leansdr/sdr.h'
        header.write_text(header.read_text(encoding='utf8').replace('exp10f(', 'powf(10.0f,'),encoding='utf8')
    exe = ROOT/('datv-worker.exe' if WIN else 'datv-worker')
    subprocess.run([os.getenv('CXX','clang++' if WIN else 'c++'),*flags,str(main),'-o',str(exe)],check=True)
    subprocess.run([str(exe),'--version'],check=True)


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        build(Path(folder))
