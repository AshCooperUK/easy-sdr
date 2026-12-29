#!/bin/sh
# Shared setup for the native Mac launcher and the Docker USB helper.
set -eu
cd "$(dirname "$0")"
fail() { printf '\n%s\n' "$1" >&2; exit 1; }
[ "$(uname -s)" = Darwin ] || fail "Use the Windows or Linux package on this computer."
mkdir -p .scanner-data
[ -w .scanner-data ] || fail "Move the extracted folder to a writable location."
case "$(uname -m)" in
  arm64) cpu=aarch64; hash=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1 ;;
  x86_64) cpu=x86_64; hash=07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45 ;;
  *) fail "This Mac processor hasn't been packaged." ;;
esac
tool=".mac-helper/uv-0.14.0-$cpu"
native="$PWD/mac-radio/$cpu"
if [ -x "$native/AIS-catcher" ]; then
  export PATH="$native:$PATH"
  export DYLD_LIBRARY_PATH="$native${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
fi
mkdir -p .mac-helper
if [ ! -x "$tool" ]; then
  release="uv-$cpu-apple-darwin"
  curl -fLsS "https://github.com/astral-sh/uv/releases/download/0.14.0/$release.tar.gz" -o .mac-helper/uv.tar.gz || fail "Could not download the Mac helper tools."
  printf '%s  %s\n' "$hash" .mac-helper/uv.tar.gz | shasum -a 256 -c - || fail "The Mac tool download was damaged."
  tar -xzf .mac-helper/uv.tar.gz -C .mac-helper "$release/uv"
  mv ".mac-helper/$release/uv" "$tool"
fi
if [ ! -x .mac-helper/env/bin/python ]; then
  "$tool" venv --python 3.12 .mac-helper/env || fail "Unable to prepare Python for the Mac helper."
fi
"$tool" pip install --python .mac-helper/env/bin/python --only-binary :all: -r requirements.txt || fail "Could not install the receiver software. Check your internet connection."
# FFmpeg also handles MP3 recordings and the radio picture in IPTV.
# A missing Freeview USB wheel must not disable either feature.
"$tool" pip install --python .mac-helper/env/bin/python --only-binary :all: imageio-ffmpeg==0.8.2 || printf '%s\n' 'Install FFmpeg to enable recording and streaming.'
"$tool" pip install --python .mac-helper/env/bin/python --only-binary :all: sdrnative==0.1.0 || printf '%s\n' 'Freeview needs a supported Mac and TV dependencies. Radio will still start.'
if xcode-select -p >/dev/null 2>&1; then
  if [ ! -x ./dab-worker ] || [ build_dab.py -nt ./dab-worker ] || [ dab_worker.cpp -nt ./dab-worker ] || [ welle-2.7.tar.gz -nt ./dab-worker ]; then
    .mac-helper/env/bin/python build_dab.py || printf '%s\n' 'DAB build unavailable. Other modes will still start.'
  fi
  if [ ! -x ./datv-worker ] || [ build_datv.py -nt ./datv-worker ] || [ leansdr-84c59e1.tar.gz -nt ./datv-worker ]; then
    .mac-helper/env/bin/python build_datv.py || printf '%s\n' 'Amateur TV build unavailable. Other modes will still start.'
  fi
elif [ ! -x ./dab-worker ] || [ ! -x ./datv-worker ]; then
  printf '%s\n' 'For DAB and amateur TV, install the Xcode Command Line Tools and restart the helper.'
fi
SCANNER_IPTV_IP=${SCANNER_IPTV_IP:-$(ipconfig getifaddr "$(route -n get default | awk '/interface:/{print $2}')" 2>/dev/null || true)}
export SCANNER_IPTV_IP
if [ "${1:-}" = --helper ]; then
  nohup .mac-helper/env/bin/python scanner.py --helper >.mac-helper/receiver.log 2>&1 </dev/null &
  echo $! >.mac-helper/receiver.pid
  exit 0
fi
printf '%s\n' 'Easy SDR opens at http://127.0.0.1:8080/. Keep Terminal open and press Control-C to stop.'
if [ "${1:-}" = --no-open ]; then set --; else set -- --open; fi
exec .mac-helper/env/bin/python scanner.py "$@"
