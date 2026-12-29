#!/bin/sh
# Run on Linux x64 with Docker, uv, Python 3 and GNU tar. Input is the clean
# Docker release ZIP, never the working receiver directory.
set -eu
test "$(uname -sm)" = 'Linux x86_64'
cd "$(dirname "$0")"
mkdir -p dist
work=$(mktemp -d "$PWD/dist/build-linux.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
app="$work/Easy-SDR"
python3 -m zipfile -e dist/Easy-SDR-Docker.zip "$app"
install -m 755 start-linux.sh "$app/"
docker build --iidfile "$work/image" "$app"
docker run --network none --rm "$(cat "$work/image")" sh -ec '
    mkdir radio-libs
    cp -L /lib/x86_64-linux-gnu/libmpg123.so.0 /lib/x86_64-linux-gnu/libfaad.so.2 /lib/x86_64-linux-gnu/libusb-1.0.so.0 radio-libs/
    for file in /usr/share/doc/libmpg123-*/copyright /usr/share/doc/libfaad2/copyright /usr/share/doc/libusb-1.0-0/copyright; do
        cp "$file" "radio-libs/$(basename "$(dirname "$file")").copyright"
    done
    cp /usr/share/common-licenses/GPL-2 /usr/share/common-licenses/LGPL-2.1 radio-libs/
    cp -L /lib/x86_64-linux-gnu/librtlsdr.so.0 /lib/x86_64-linux-gnu/libzstd.so.1 radio-libs/
    cp /usr/share/doc/librtlsdr0/copyright radio-libs/rtl.copyright
    cp /usr/share/doc/libzstd1/copyright radio-libs/zstd.copyright
    tar cf - dab-worker datv-worker radio-libs -C /usr/local/bin readsb AIS-catcher -C /wheels .
' > "$work/native.tar"
tar -xf "$work/native.tar" -C "$work"
mv "$work/dab-worker" "$work/datv-worker" "$app/"
export UV_PYTHON_INSTALL_DIR="$work/python"
uv python install 3.12.16 --no-bin
runtime="$app/.runtime"
mv "$work/python/cpython-3.12.16-linux-x86_64-gnu" "$runtime"
mv "$work/readsb" "$work/AIS-catcher" "$runtime/bin/"
mv "$work/radio-libs" "$runtime/"
site="$runtime/lib/python3.12/site-packages"
uv pip install --python "$runtime/bin/python3" --only-binary :all: --link-mode copy --target "$work/deps" \
    -r "$app/requirements.txt" imageio-ffmpeg==0.8.2 "$work"/sdrnative-*.whl
# Strip the local build path from wheel provenance and skip unused CLI wrappers.
rm -f "$work"/deps/sdrnative-*.dist-info/direct_url.json
for item in "$work"/deps/*; do
    if [ "$(basename "$item")" != bin ]; then cp -a "$item" "$site/"; fi
done
ln -s ../lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v9.0.2 "$runtime/bin/ffmpeg"
test -x "$runtime/bin/ffmpeg"
tar --owner=0 --group=0 -C "$work" -czf dist/Easy-SDR-Linux-x64.tar.gz Easy-SDR
