#!/bin/bash
# Release build, run once on each Mac architecture. No Homebrew needed on the target.
set -euo pipefail
case "$(uname -m)" in
  arm64) cpu=aarch64 ;;
  x86_64) cpu=x86_64 ;;
  *) exit 1 ;;
esac
dest="$PWD/dist/mac-radio/$cpu"
mkdir -p "$dest"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
echo "24d8a39a9393d12a74ff11537f311b24e60a5a7c5e8fede70775c63fb9af235c  aiscatcher-0.71.tar.gz" | shasum -a 256 -c -
tar -xzf aiscatcher-0.71.tar.gz -C "$work" --strip-components=1
rtl=$(brew --prefix librtlsdr)
usb=$(brew --prefix libusb)
export PKG_CONFIG_PATH="$rtl/lib/pkgconfig:$usb/lib/pkgconfig"
cmake -S "$work" -B "$work/build" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXE_LINKER_FLAGS="-Wl,-headerpad_max_install_names" \
  -DWEBVIEWER=OFF -DAPI=OFF -DDELIVERY=OFF -DNMEA2000=OFF -DRTLSDR=ON \
  -DZLIB=OFF -DOPENSSL=OFF -DSQLITE=OFF -DZMQ=OFF -DPSQL=OFF -DSOXR=OFF \
  -DAIRSPY=OFF -DAIRSPYHF=OFF -DHACKRF=OFF -DHYDRASDR=OFF -DSDRPLAY=OFF -DSAMPLERATE=OFF
cmake --build "$work/build" -j 3 --target AIS-catcher
cp "$(find "$work/build" -type f -name AIS-catcher -print -quit)" "$dest/"
cp -L "$rtl/lib/librtlsdr.dylib" "$dest/librtlsdr.dylib"
cp -L "$usb/lib/libusb-1.0.0.dylib" "$dest/libusb-1.0.0.dylib"
cd "$dest"
otool -L AIS-catcher | grep librtlsdr
for f in libusb-1.0.0.dylib librtlsdr.dylib AIS-catcher; do
  chmod 755 "$f"
  if [ "$f" != AIS-catcher ]; then install_name_tool -id "@loader_path/$f" "$f"; fi
  for dep in $(otool -L "$f" | awk 'NR>1 {print $1}'); do
    case "$dep" in
      @loader_path/*|/usr/lib/*|/System/*) continue ;;
      */librtlsdr*.dylib) target=librtlsdr.dylib ;;
      */libusb*.dylib) target=libusb-1.0.0.dylib ;;
      *) echo "Unexpected dependency $dep"; exit 1 ;;
    esac
    install_name_tool -change "$dep" "@loader_path/$target" "$f"
  done
  codesign -fs - "$f"
done
curl -fsSL --retry 3 https://raw.githubusercontent.com/osmocom/rtl-sdr/master/COPYING -o rtl-LICENSE
curl -fsSL --retry 3 https://raw.githubusercontent.com/libusb/libusb/master/COPYING -o usb-LICENSE
echo "cpu=$cpu" >> "$GITHUB_OUTPUT"
echo "$dest" >> "$GITHUB_PATH"
