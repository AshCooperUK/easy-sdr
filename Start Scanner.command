#!/bin/sh
# macOS and native Linux. All radio traffic stays on the same computer.
set -eu
cd "$(dirname "$0")"
fail() {
  printf '\n%s\n' "$1" >&2
  if [ -t 0 ]; then printf 'Press Return to close.'; read -r answer || :; fi
  exit 1
}
os=$(uname -s)
command -v docker >/dev/null 2>&1 || fail "Install Docker Desktop on Mac or Docker Engine with Compose on Linux."
docker compose version >/dev/null 2>&1 || fail "The Docker Compose plugin is missing. See README.md."
docker info >/dev/null 2>&1 || fail "Start Docker and wait until it is ready, then try again."
command -v curl >/dev/null || fail "Install curl and try again."
mkdir -p .scanner-data
[ -w .scanner-data ] || fail "Your account needs write access to .scanner-data in this folder."
export SCANNER_USER="$(id -u):$(id -g)"
set -- -f compose.yaml
route=/
case "$os" in
  Linux)
    # Expose only the detected RTL2832U nodes, never the entire host USB bus.
    extra_devices=
    if [ -z "${SDR_DEVICE:-}" ]; then
      for device in /sys/bus/usb/devices/*; do
        [ -r "$device/idVendor" ] && [ -r "$device/idProduct" ] || continue
        case "$(cat "$device/idVendor"):$(cat "$device/idProduct")" in
          0bda:2832|0bda:2838)
            node=$(printf '/dev/bus/usb/%03d/%03d' "$(cat "$device/busnum")" "$(cat "$device/devnum")")
            [ -c "$node" ] || continue
            if [ -z "${SDR_DEVICE:-}" ]; then
              SDR_DEVICE=$node
            else
              extra_devices="$extra_devices $node"
            fi ;;
        esac
      done
    fi
    if [ -n "${SDR_DEVICE:-}" ]; then
      case "$SDR_DEVICE" in /dev/bus/usb/[0-9][0-9][0-9]/[0-9][0-9][0-9]) ;; *) fail "Select a USB device under /dev/bus/usb." ;; esac
      [ -c "$SDR_DEVICE" ] || fail "Reconnect the RTL-SDR and start again."
      export SDR_DEVICE
      if [ -z "${SCANNER_IPTV_IP:-}" ] && command -v ip >/dev/null 2>&1; then
        SCANNER_IPTV_IP=$(ip -4 route get 192.0.2.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1);exit}}')
        case "$SCANNER_IPTV_IP" in
          10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*) export SCANNER_IPTV_IP ;;
          *) unset SCANNER_IPTV_IP ;;
        esac
      fi
      SDR_GROUP=$(stat -c %g "$SDR_DEVICE")
      export SDR_GROUP
      set -- "$@" -f compose.usb.yaml
      if [ -n "$extra_devices" ]; then
        # Numeric USB paths from sysfs only. Compose merges devices by target.
        override=$(mktemp .scanner-data/receivers.XXXXXXXX)
        trap 'rm -f -- "$override"' EXIT
        groups="$SDR_GROUP"
        {
          printf 'services:\n  scanner:\n    devices:\n'
          for node in $extra_devices; do
            printf '      - "%s:%s:rw"\n' "$node" "$node"
            gid=$(stat -c %g "$node")
            case " $groups " in *" $gid "*) ;; *) groups="$groups $gid" ;; esac
          done
          if [ "$groups" != "$SDR_GROUP" ]; then
            printf '    group_add:\n'
            for gid in $groups; do
              if [ "$gid" != "$SDR_GROUP" ]; then printf '      - "%s"\n' "$gid"; fi
            done
          fi
        } >"$override"
        set -- "$@" -f "$override"
      fi
    else
      printf '%s\n' 'No RTL-SDR found. Opening the connection test with a demo option.'
      route=/check
    fi ;;
  Darwin)
    # Keep the helper environment inside the scanner folder.
    if ! curl -fsS --max-time 2 http://127.0.0.1:8787/ready 2>/dev/null | grep -qx 'Easy SDR 4 helper'; then
      case "$(uname -m)" in
        arm64) cpu=aarch64; hash=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1 ;;
        x86_64) cpu=x86_64; hash=07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45 ;;
        *) fail "This Mac processor hasn't been packaged." ;;
      esac
      tool=".mac-helper/uv-0.14.0-$cpu"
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
      nohup .mac-helper/env/bin/python scanner.py --helper >.mac-helper/receiver.log 2>&1 </dev/null &
      echo $! >.mac-helper/receiver.pid
    fi ;;
  *) fail "Use Start Scanner.cmd on Windows." ;;
esac
docker compose "$@" up -d --build --wait || fail "Check Docker, internet access, preset folder permissions and port 8080."
address=$(docker compose "$@" port scanner 8080)
url="http://$address"
curl -fsS --max-time 5 "$url/ready" | grep -qx 'Easy SDR 4 docker' || fail "The scanner did not start. See README.md."
printf 'Easy SDR is ready at %s%s\n' "$url" "$route"
if [ "$os" = Darwin ]; then open "$url$route"
elif [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && command -v xdg-open >/dev/null; then xdg-open "$url$route"
fi
