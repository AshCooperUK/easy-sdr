FROM python:3.12-slim AS dab-build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends g++ libmpg123-dev libfaad-dev libusb-1.0-0-dev pkg-config cmake ninja-build
COPY build_dab.py dab_worker.cpp welle-2.7.tar.gz ./
RUN python build_dab.py
COPY build_datv.py leansdr-84c59e1.tar.gz ./
RUN python build_datv.py
# Build against the target architecture's libusb, including Linux ARM64.
RUN pip wheel --no-cache-dir --no-binary=sdrnative --wheel-dir=/wheels sdrnative==0.1.0

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCANNER_CONTAINER=1
RUN apt-get update && apt-get install -y --no-install-recommends libmpg123-0 libfaad2 libusb-1.0-0 librtlsdr0 ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dab-build /build/dab-worker ./
COPY --from=dab-build /build/datv-worker ./
COPY datv.py iptv.py rtsp.py channel_icons.py channel-icons.zip programme.py freeview_art.py radio_guide.py reception.py ./
COPY DejaVuSans-Bold.ttf DejaVu-LICENSE.txt ./
COPY tuners.py receiver-busy.mp4 ./
COPY web_account.py login.html account.js ./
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
