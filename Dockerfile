FROM python:3.12-slim AS dab-build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends g++ libmpg123-dev libfaad-dev libusb-1.0-0-dev pkg-config cmake ninja-build
COPY build_dab.py dab_worker.cpp welle-2.7.tar.gz ./
RUN python build_dab.py
COPY build_datv.py leansdr-84c59e1.tar.gz ./
RUN python build_datv.py
# Build against the target architecture's libusb, including Linux ARM64.
RUN pip wheel --no-cache-dir --no-binary=sdrnative --wheel-dir=/wheels sdrnative==0.1.0

FROM python:3.12-slim AS scanner-runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCANNER_CONTAINER=1
RUN apt-get update && apt-get install -y --no-install-recommends libmpg123-0 libfaad2 libusb-1.0-0 librtlsdr0 ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dab-build /build/dab-worker ./
COPY --from=dab-build /build/datv-worker ./
COPY datv.py radio_display.py iptv.py rtsp.py channel_icons.py channel-icons.zip programme.py freeview_art.py radio_guide.py reception.py ./
COPY DejaVuSans-Bold.ttf DejaVu-LICENSE.txt ./
COPY tuners.py receiver-busy.mp4 ./
COPY web_account.py login.html account.js remote_player.html ./
COPY recording.py recording.js remote_recording.py ./
COPY ["Emby tags/", "./Emby tags/"]
COPY --from=dab-build /wheels/ /wheels/
COPY requirements.txt ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt /wheels/sdrnative-*.whl \
    && pip uninstall -y pyrtlsdrlib \
    && python -c "from rtlsdr.librtlsdr import librtlsdr; import numpy, websockets, sdrnative"
COPY scanner.py freeview.py freeview.js freeview.html preset_store.py national.py receiver.py gain_memory.py dab.py rds.py presets.html presets.js player.js live.js search.js check.html check.js ./
COPY ["Easy SDR Scanner.html", "./"]
COPY activity.py activity.html activity.js ./
EXPOSE 8080 8790 8554
CMD ["python", "scanner.py"]
COPY drive.html drive.js worker.js app.webmanifest icon-*.png ./

FROM python:3.12-slim AS adsb-build
WORKDIR /adsb
RUN apt-get update && apt-get install -y --no-install-recommends build-essential librtlsdr-dev libusb-1.0-0-dev pkg-config libzstd-dev zlib1g-dev libncurses-dev
COPY readsb-adc080d.tar.xz .
RUN echo '5f9723dc5b4d38b9998e5619291cb35af163c33f521f2ec863d4f9a89a333379  readsb-adc080d.tar.xz' | sha256sum -c - && tar xf readsb-adc080d.tar.xz --strip-components=1 && make -j3 RTLSDR=yes DISABLE_INTERACTIVE=yes readsb && strip readsb

FROM python:3.12-slim AS ais-build
WORKDIR /ais
COPY aiscatcher-0.71.tar.gz .
RUN echo '24d8a39a9393d12a74ff11537f311b24e60a5a7c5e8fede70775c63fb9af235c  aiscatcher-0.71.tar.gz' | sha256sum -c - && tar xf aiscatcher-0.71.tar.gz --strip-components=1
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake librtlsdr-dev pkg-config && cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DWEBVIEWER=OFF -DAPI=OFF -DDELIVERY=OFF -DNMEA2000=OFF -DRTLSDR=ON -DZLIB=OFF -DOPENSSL=OFF && cmake --build build -j3 && cp "$(find build -type f -name AIS-catcher | head -1)" /ais/decoder && strip /ais/decoder

FROM scanner-runtime
COPY --from=adsb-build /adsb/readsb /usr/local/bin/readsb
COPY plane.py plane.html plane.js plane.json.gz leaflet.js leaflet.css Leaflet-LICENSE.txt ./

COPY airvoice.py flights.py airports.json.gz airframes.gz ./
COPY speech/ ./speech/

COPY airband.json.gz ./

COPY registry.zip Flight-Sources.txt ./

COPY --from=ais-build /ais/decoder /usr/local/bin/AIS-catcher
COPY boat.py boat.js boat.html ./

COPY spectrum.py spectrum.js spectrum.html ./
COPY freeview-regions.json ./
