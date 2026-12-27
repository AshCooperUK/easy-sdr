#!/bin/sh
# Native Linux x64 package. Run as the desktop user who owns the scanner folder.
set -eu
cd "$(dirname "$0")"
if [ "$(uname -sm)" != 'Linux x86_64' ] || [ ! -x .runtime/bin/python3 ]; then
    echo 'Extract Easy-SDR-Linux-x64.tar.gz on a Linux x86-64 PC, or use the Docker package.' >&2
    exit 1
fi
if [ -z "${SCANNER_IPTV_IP:-}" ] && command -v ip >/dev/null; then
    SCANNER_IPTV_IP=$(ip -4 route get 192.0.2.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1);exit}}')
    export SCANNER_IPTV_IP
fi
unset PYTHONHOME PYTHONPATH
export LD_LIBRARY_PATH="$PWD/.runtime/radio-libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$PWD/.runtime/bin:$PATH"
echo 'Easy SDR opens at http://127.0.0.1:8080/ on this PC. Press Ctrl+C here to stop.'
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    set -- --open
else
    set --
fi
exec .runtime/bin/python3 -sB scanner.py "$@"
