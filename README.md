# Easy SDR Scanner · Touch

[Explore Easy SDR in 38 screenshots](docs/screenshots/README.md) · [Radio and waterfall](docs/screenshots/README.md#radio-and-waterfall) · [TV](docs/screenshots/README.md#television) · [Maps](docs/screenshots/README.md#aircraft-and-vessels) · [Signal analyser](docs/screenshots/README.md#signal-analyser)

## [Download Easy SDR](https://github.com/AshCooperUK/easy-sdr/releases/latest)

Extract one release package to a writable folder. Choose the named download under **Assets**. GitHub's automatic source archives omit the bundled runtimes.

| Package | How to start |
| --- | --- |
| **Easy-SDR-Windows-x64.zip** | Double-click **Start Scanner.cmd**. Python and the receiver helper are included. For Docker on Windows use **Start Docker.cmd** in this same package. |
| **Easy-SDR-Linux-x64.tar.gz** | On a recent x86-64 Linux desktop with glibc, extract the archive, open a terminal inside **Easy-SDR** and run `./start-linux.sh`. The runtime and decoders are included. Keep the terminal open and press Ctrl+C to stop. |
| **Easy-SDR-macOS.zip** | On Apple silicon or Intel, extract the ZIP and double-click **Start Mac.command**, or run `sh "Start Mac.command"` in Terminal. The first launch needs internet access to set up Python and dependencies. Docker is optional. Keep Terminal open and press Control-C to stop. |
| **Easy-SDR-Docker.zip** | With Docker, Compose and curl installed on Linux or macOS, run `sh "Start Scanner.command"` in the extracted folder. The first build needs internet access. Linux supports direct USB. macOS uses a host helper. |

Open [Easy SDR](http://127.0.0.1:8080/) on that computer. [Connection test](http://127.0.0.1:8080/check) includes a demo if no dongle is connected. Fresh installs include 18 radio groups and 500 presets. Updates keep your saved library and quick favourites. The ATC group and some FM and DAB stations are regional examples from East Anglia. Use **Find local** to add stations in your area. To copy your own, use Export JSON and Import file.

[![Easy SDR radio with signal strength, channel wheel and waterfall](docs/screenshots/waterfall.jpg)](docs/screenshots/README.md)

[Open the screenshot tour](docs/screenshots/README.md) for the radio, recordings, Freeview, maps, diagnostics, streaming and a preview of viewer accounts. Screenshots use sample data.

## Latest changes on main

* Open **Signal analyser** to inspect a live spectrum and waterfall, measure a peak or review VNA files. Choosing a busy receiver can interrupt its stream.
* In **Advanced settings**, name your receivers, assign services and see which clients are connected before stopping a session.
* Freeview scans use the saved UK receiver postcode to help select regional services. Reception still depends on the tuner and aerial.
* On a managed server configured for HTTPS, **Home TV streaming** provides separate channel links for browsers and VLC. Each link grants playback without a login. Keep it private. **Refresh remote tokens** invalidates the shared links.
* On Linux, macOS and Docker, the radio video shows the selected station, live signal level in dBFS and an RF waterfall. Neighbouring presets stay private. Windows retains the static station image.

## What's new in 1.4

Use the icons across the radio header to switch modes. On a phone the two map icons stay hidden. The TV icon opens Freeview and the pulse opens your recording library.

* **Driving display** has large controls, group and channel selectors, favourites and recording. Set it up while parked. Background playback and lock-screen controls depend on your browser and device. Install from your browser on localhost or HTTPS where supported.
* **Plane mode** shows aircraft on a map. Use Local SDR for 1090 MHz ADS-B, Online for network positions or Both for a combined view. Select an aircraft for its available details, photo and spoken callsign. Pick a frequency and press **Listen to ATC** to start airband audio. Callsign highlighting is experimental and processes audio locally.
* **Boat mode** shows vessels from both AIS channels, Open Waters or both sources. Select a vessel for its available details, photo and trail. The marine radio panel starts on channel 16. With a single receiver, listening can switch the map online. Stop listening to return to local tracking. The maps and community frequency lists are for reference only.
* **Receiver dashboard** shows what each dongle is doing. Reserve receivers by service under Advanced settings. Newly connected devices appear when the operating system and USB permissions allow them. Docker installations that map individual USB addresses may need to run their launcher again.

Online modes send the map area to the selected data provider. Aircraft and vessel details can send the selected identifiers to external services. Choose **Offline only** under **Flight details & vessel photos** to turn those lookups off. Optional receiver postcode lookup uses Postcodes.io. For credits and sources see [Flight-Sources.txt](Flight-Sources.txt). Availability and freshness depend on the source and reception.

## Signing in on a managed Docker server

If your dashboard opens **Sign in to Easy SDR**, use your password or the server's admin token. For first sign-in or password recovery, run this on the Docker host.

```sh
docker exec easy-sdr cat /data/admin-token
```

Paste the token in the sign-in field. Within ten minutes, open **Advanced settings → Password**, enter your new password twice and choose **Save password**. Use at least 12 characters. This signs out other dashboard sessions. The admin token still works for recovery, so keep it private. The streaming login is separate.

For a managed Docker installation, use a direct receiver and mount a persistent private directory at `/data`. Set either or both of these environment variables to enable sign-in. Use the exact addresses the browser visits, without a scheme or path.

* `SCANNER_LAN_HOST=192.168.1.10:18085` allows HTTP and WS on a trusted home network. List multiple local addresses with commas, for example `SCANNER_LAN_HOST=192.168.1.10:18085,radio.lan:18085`. Allow each of them in the proxy too. HTTP carries credentials and session cookies in plaintext. Use the HTTPS address for sign-in on shared networks.
* `SCANNER_PUBLIC_HOST=sdr.example.com` allows HTTPS and WSS with secure cookies. Cloudflare Tunnel can use an HTTP service on the Docker host while Cloudflare handles the public certificate. Redirect public HTTP to HTTPS and restrict the public hostname at the origin to the tunnel connector.

The reverse proxy must preserve Host and Origin, send `/account/` to internal port 8081, and send other requests including WebSocket upgrades to 8080. Keep both backend ports private. Regular local-only installations keep their existing launch behaviour.

To support local aliases, let the proxy forward home-network GET requests for `/`, `/check` and `/demo` on the dashboard port with their original Host. Single names like `radio` and names ending in `.local`, `.lan`, `.home`, `.home.arpa`, `.unifi`, `.internal`, `.localdomain` or `.localhost` redirect to the first configured HTTP address on that port. List a name explicitly to keep it in the address bar. The name must resolve on the visiting device. Desktop and local-only Docker installations stay on loopback and accept `http://localhost:8080/` as a shortcut.

## National channels

Click or tap the large radio channel name to see every saved preset in the current group. Choose one to stop scanning and tune directly to it. The list keeps your preset numbers, skips empty slots and shows the current FM or DAB programme when available. The thumbwheel and the separate frequency entry still work.

The live scanner starts new libraries with 18 UK and international groups. Press **Scan groups** beside **Scan all**, tick the groups you want, then press **Save & scan**. The scanner visits each populated preset in number order, finishes the group and moves to the next selected group. It repeats after the last one. A voice call detected ahead of the current preset can interrupt the sweep. The scanner resumes where it left off after the reply delay. **Skip** continues the sweep, and **Hold** pauses the scan on the current channel and stays highlighted. Press **Hold** again to resume, or **Stop scan** to end the scan.

Open **Advanced settings → Channels & streaming → Find local** to search for nearby signals. Review the results, add them and press **Save & use**. If another tab tunes the same dongle, select the desired channel again in the tab you want to use.

**UK DAB Radio** lists stations alphabetically. Turn the thumbwheel or swipe to choose a station. Allow a few seconds for audio to start. Press **Scan DAB** to search all 32 blocks from 5A to 12D and save the results in this same group. You can also start it from **Find local → DAB / DAB+ → Scan DAB**. The scan keeps existing stations and favourites, including ones temporarily out of range. **Finish now** saves the stations found so far. **Back** cancels an unfinished search.

The browser plays mono audio. RF is a silent signal-strength view. [Channel sources, local search and limitations](Frequencies.md) includes details for every group.

**UK FM Radio** keeps all your stations in one group. A fresh installation includes 34 FM presets. Use **Find local → UK FM Radio → Search** to sweep the whole band. Wait for the RDS names, then choose the results you want and press **Add to UK FM Radio** followed by **Save & use**. A station without a readable name keeps its frequency label. Further scans fill free slots in the same group, preserving existing names and stars.

## Recording radio

Press **Record** below the signal meter. Red means the radio is listening for conversations. The dot turns into a square while recording. Three seconds of quiet finish the MP3 and leave the radio ready for the next call. Press **Record** again to finish immediately and switch recording off.

In **Advanced settings → Recording**, choose **Local** or **Remote**, then press **Save**. This preference is remembered by the browser.

Open **Activity** (the pulse icon beside Freeview TV) to play, download or delete completed **Remote** recordings. Filter by date or frequency, or select a bar to open a busy channel. Activity reads from the receiver that made the recordings, including when a separate helper handles USB. Local downloads stay in your browser's download folder.

**Scan all** monitors the 16 PMR446 channels together, or all 40 channels of a UK, US or CEPT CB group together. Wider groups are scanned in batches. Overlapping calls get separate MP3s when recording is armed. Automatic gain remembers stable settings for each receiver and tuning group, with overload protection still active.

* **Local** is the default. Each completed conversation downloads automatically as one MP3 using the browser’s normal download settings. Keep the tab open until the download starts. Allow multiple downloads if the browser prompts. The server keeps no copy.
* **Remote** saves MP3 files on the receiver computer. In direct USB Docker mode this is the persistent Docker data directory. With a separate USB helper, this is the helper's data directory. An example path is `.scanner-data/recordings/446.00625 MHz/446.00625 MHz - 01-23-45-27-12-2026.mp3`. Duplicate names get a number.

Both modes use the recording start time on a 24-hour clock in `HH-MM-SS-DD-MM-YYYY` order. For example, a recording started at 01:41:12 on 27 December 2026 is named `95.1 MHz - 01-41-12-27-12-2026.mp3`.

For unattended scanning, choose **Remote**, save, start **Scan all**, **Scan favourites** or **Scan groups**, then press **Record**. Once the button is red you can close the browser, even mid-call. The receiver keeps the selected frequencies, gain, squelch and scan mode. With scanning off it stays on the selected channel. **Hold** pauses scanning on the current channel. Open Easy SDR again to follow the same scan and press **Record** to stop saving or **Power off** to release the tuner. There is one shared remote recording job per receiver. Live TV and Emby take priority and the job resumes automatically when the tuner is available. Leave the receiver computer awake and the service running. Restarting the receiver service resets recording to off. For Local recording, keep the tab open until the save completes.

Recording follows the selected radio channel, including when a scan locks on. Changing station finishes the current file. Set squelch above background noise to avoid recording hiss. Speaker volume and mute have no effect on recordings. An uninterrupted broadcast can keep recording until you press Record again. Powering off stops recording and releases the receiver.

## Freeview TV

Open **Freeview TV** at the top of the live scanner. The four icons below the TV dial control mute, fullscreen, TV mode and scanning. The calendar opens the TV guide. On first use connect a UHF TV aerial and press **Scan TV**. Allow about one to two minutes to search UK UHF channels 21–48. Swipe the thumbwheel, roll the mouse wheel, use the arrow keys or tap a neighbouring station. Tap the channel name above the picture to jump straight to any station. Click the picture to pause and **Play** to resume. The bottom row has volume, mute and fullscreen controls. The bars show signal strength at tuning. Even a strong signal can contain errors. When you select a TV station the receiver checks digital gain control and, on supported R820T tuners, tries a lower input gain to avoid overload. It checks for a stable lock, clean packets and signal quality before keeping that setting. Otherwise it returns to automatic tuner gain. This can add a second or two to tuning. The radio gain setting stays independent. During playback Easy SDR monitors damaged or misaligned transport packets before decoding. On supported RTL2832/R820T tuners, three consecutive two-second windows with errors trigger a trial of the other gain setting. The USB feed pauses briefly to change gain. The stream stays connected. The scanner ignores windows affected by USB buffer drops and reverts if errors do not fall by at least 25%. After a trial it waits two minutes before considering a new one. Verified choices are stored by frequency in `.scanner-data/freeview-gain.json`. Channels on the same multiplex share one setting. Reception can still vary with the aerial and signal conditions. Live video takes priority over guide parsing. Background artwork lookups pause during viewing. If blocks appear in the picture, try repositioning the aerial or connecting a rooftop TV aerial. Press **Back to radio** to return to your station.

The current programme appears below the channel name with its start and finish times. The dropdown and thumbwheel also show what’s on now. Both refresh automatically. On narrow screens the programme fits under the station name. Press **TV guide** to see **Now** and **Next** for every saved channel. Tap a row to switch stations or **Close** to keep watching. The guide uses UK time, including daylight saving. The receiver reads broadcast listings from the same signal as the picture and caches them in `.scanner-data/freeview-guide.json`. Broadcast listings work offline. Allow a few seconds for listings to arrive. Some transmitters may omit a programme or shorten its title.

**TV quick favourites** work like the radio buttons. Tap an empty **F1–F4** button to assign a channel. Tap a saved button to watch, or hold it for 0.6 seconds to change or clear it. Your TV shortcuts are saved separately in `.scanner-data/freeview-favourites.json` on the receiver and are shared across browsers. A rescan keeps them by service ID. If a station disappears, its button says **Unavailable** until the service returns or you reassign it.

When you tune in, the scanner aligns audio and video and buffers about a second of broadcast before playing. If the receiver disconnects, leave the TV panel open. Freeview retries automatically on the same channel, waiting up to eight seconds between attempts. **Back to radio** cancels retries.

One dongle receives either TV or radio at a time. Opening TV pauses radio reception for all tabs on that receiver. Close the TV window to release it. A successful scan replaces only the TV list in `.scanner-data/freeview.json` on the receiver computer. Cancelling or finding no channels keeps the previous list. If you move area or change aerial, scan again. Video is streamed locally without recording.

Freeview needs a compatible RTL2832U with an R820T-family tuner, a usable TV signal, and a browser with Media Source Extensions for H.264 and AAC such as Edge or Chrome. The dongle receives clear DVB-T television. DVB-T2 services including Freeview HD require different hardware. Some listed stations broadcast only at certain times.

The Windows package uses the existing WinUSB radio driver. The Mac launcher installs TV support when compatible packages are available. Native Linux Docker builds the USB library for the target CPU and uses the container's FFmpeg. The host must allow the scanner exclusive access to the dongle. Docker alone cannot provide USB access on every device. The scanner does not change system drivers. If running from source outside Docker, install `sdrnative==0.1.0` and `imageio-ffmpeg==0.8.2` in the receiver's Python environment. On Linux a system FFmpeg with libx264 and AAC can replace imageio-ffmpeg.

## Amateur digital TV (experimental)

Open **Freeview TV**, select **Amateur TV** and press **Scan ATV**. The scan temporarily uses the same dongle in SDR mode. Press **Stop scan** to cancel, **Freeview** to return to your previous station or **Back to radio** to resume radio. No driver change is needed.

The scan checks 34 UK frequency centres including 71, 146.5, [437 MHz](https://wiki.batc.org.uk/70cm_DATV) and [23 cm](https://wiki.batc.org.uk/23cms_ATV) at 1248, 1248.5, 1249, 1255, 1275 and whole MHz steps from 1300 to 1325. It looks for plausible bandwidths at 62.5, 125, 250, 333, 500 and 1000 ksymbols/s, trying up to two matches per centre. It always tries 333 at 437 and 146.5 MHz. This is a targeted search for narrow DVB-S and experimental DVB-S2 transmissions. Weak or brief signals, other frequencies, higher symbol rates and other modes may be missed. Try an aerial for the band and scan during local activity.

Only named services with valid transport tables and a video stream are listed. Press **Play** or select a station on the thumbwheel. The receiver keeps discoveries in `.scanner-data/datv.json` separately from Freeview, even when off air. A station may stop transmitting or use an unsupported codec. The scan holds samples in memory and does not record them.

## Release the tuner

Press the power symbol in the top right of the radio or Freeview panel to stop listening in that tab. The tab stays off across a refresh. The receiver service, other users and shared presets stay available. While off, choose **Manage channels and groups**, make your edits and select **Save changes**. Editing uses the shared library and leaves the receiver free. Press power again to reconnect. Each tab has its own power state. If two devices already share a channel, turning one off leaves the other playing.

## Home TV streaming

Open **Advanced settings → Home TV streaming** on the receiver PC. Enable sharing on a trusted home network. Keep the receiver running and the PC awake. The browser can be closed. The first setup generates a local login. New installations start with streaming off.

* **IPTV Smarters Pro** — Add a separate Xtream Codes profile named Easy SDR. Enter the server URL, username and password shown in settings. Choose **Live TV** and MPEG-TS if asked for a format. The server supplies the Freeview guide when available and the audio-capable radio preset groups. Refresh the channel list after editing presets. The most recent remote request appears in the Xtream settings on the receiver PC. If the app reports an authorization error before any request appears, check whether that edition of the app accepts local servers. Some smart TV editions require provider registration. This local account only controls watching Easy SDR streams.
* **Emby** — Enable RTSP. Under **Emby server access**, enter the IPv4 address of the Emby server, then save. Only that address and the receiver PC can fetch the playlist and guide. Clear the address to restrict them to this PC. In Emby Live TV, edit the M3U TV source and paste the **Network playlist URL**. Turn on **Import guide data directly from the M3U, when available** and refresh the guide. If you manage the guide separately, **Copy guide URL** supplies the XMLTV source.
* **Freeview and radio in Emby** — When the configured Emby server fetches `/tv.m3u`, Freeview channels and radio stations with a badge use HTTP MPEG-TS on port 8790 with progressive H.264 video and stereo AAC. Only that server can open these signed links while RTSP sharing is on. Freeview sends a keyframe every second and limits video bitrate peaks. Compatible clients can play the stream directly or through HLS without another video conversion. If upgrading from an older playlist, run **Refresh Guide Data** in Emby once to pick up the new channel links. Keep the same playlist and guide addresses. Downloads, other clients and individual RTSP links continue to use RTSP.
* **Guide and numbering** — The single playlist at `/tv.m3u` advertises `/tv.xml` on the same server. Both paths stay unchanged when you scan, restart or edit the streaming login. Freeview uses broadcast channel numbers. Radio starts at 1001 so that different groups can each have their own preset 1. Unnamed radio presets show the group, preset and exact frequency. Every saved change takes effect on the next request to either URL. The XMLTV channel list includes all playable radio presets. Easy SDR saves listings during viewing and checks the saved TV frequencies every 30 minutes when idle, starting shortly after launch. A listener or viewer gets priority. This works with the front panel off as long as the receiver service is running. The schedule can span up to seven days, depending on what the broadcaster supplies and the receiver can decode.
* **FM and DAB guide** — Easy SDR uses saved station names, including FM RDS names, to look up schedules for recognised stations. A frequency alone is ambiguous between regions. Sources include BBC Sounds, Rayo, Global, LBC, talkSPORT, Virgin Radio, Times Radio, UCB, Nation, Fix Radio and UKRadioLive. With home streaming enabled, the receiver checks for newly saved stations about every five minutes while idle. It refreshes successful schedules after six hours and retries failed lookups after an hour. Available programme details and pictures are cached locally in `.scanner-data/radio-guide.json` and `.scanner-data/radio-art`. The XMLTV radio guide covers the current hour and the next 24 hours. Gaps use the saved station name in hourly blocks, shortened at programme boundaries. Missing pictures use the station icon. These placeholders do not indicate that someone is transmitting. Xtream shows current and next listings. Emby picks up changes at its next guide refresh. The same `SCANNER_ONLINE_GUIDE=0` switch disables both radio and TV lookups.
* **Programme details and artwork** — The XMLTV feed includes broadcast descriptions, categories, series and episode numbers, film years and DVB age guidance when available. Episode numbers and film years are extracted from explicit patterns in the broadcast text. For matching titles, a background worker looks up series posters and genres on [TVmaze](https://www.tvmaze.com/api) and film thumbnails on [English Wikipedia](https://en.wikipedia.org/). TVmaze summaries fill gaps when the broadcaster supplies no description. Matching favours exact titles and skips ambiguous results. First-time artwork collection can take several minutes. The receiver sends programme titles and film years for lookups. Radio lookups use public station identifiers. The receiver keeps your preset file and viewing history local. Set `SCANNER_ONLINE_GUIDE=0` on the receiver before starting to disable online lookups. Already cached information remains available locally in `.scanner-data/programme-art`. The worker checks for guide changes every five minutes, prioritises current and next programmes on each channel, then works through the rest of the broadcast week in chronological order. It keeps successful poster matches for 30 days, with a grace period for older entries, and publishes each new match as soon as it is saved. The guide still depends on the player’s own import schedule. A player request reads local data only.
* **Missing Freeview pictures** — When a programme has no poster, Easy SDR checks the [Freeview-EPG UK listings](https://github.com/dp247/Freeview-EPG) automatically. No account or API key is needed. The receiver downloads the public schedule, keeps a local index for six hours and requests matching images from the listed artwork hosts. Matches require the channel, UTC start time and title to agree. A shortened title can match a unique longer title at that time. Event pictures stay tied to their broadcast. The original poster, programme description and schedule take priority. Only successfully decoded images are published. Some listings have no usable picture. This background work pauses while TV is playing and uses the same online guide switch as the primary providers.
* **Guide providers in Emby** — Keep the existing lineup if it works for you. Emby lets you [choose the guide provider per channel](https://emby.media/support/articles/Live-TV-Channel-Mapping.html). To use the extra Easy SDR fields for a particular channel, map that channel to the Easy SDR XMLTV guide and run **Refresh Guide Data**. Artwork is distinct from channel logos. An unmatched programme may have no poster.
* **Artwork credits** — Series information is adapted from [TVmaze](https://www.tvmaze.com/) under [CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/). TVmaze-derived information is shared under the same licence. The XMLTV programme URL links to the matched TVmaze or Wikipedia page. Images retain their respective rights and individual terms. Cached programme images and guide information are excluded from both installers.
* **Channel icons** — Select **M3U** as the preferred channel image source in Emby. Easy SDR keeps matching station logos and the 17 built-in group designs. Other stations get a local PNG showing their group, preset number, name when present and exact frequency. Custom group badges show the group name and number of streamable channels. The network playlist and XMLTV guide reflect saved changes on the next request. A changed badge gets a new image URL. M3U includes `tvg-logo`, `group-logo` and `tvg-group-logo`. Xtream supplies `stream_icon` and optional category images. Players decide which fields to display. The generator uses the bundled [DejaVu Sans Bold font](DejaVu-LICENSE.txt) and works offline. [Emby documents group import and channel logos](https://emby.media/support/articles/M3U-Tuners.html). Its support for separate group images is unconfirmed, so Live TV tags may still be blank. No Emby API key or artwork uploads are used. During radio playback, both RTSP and Xtream streams include a static 16:9 picture with the station logo or preset badge and AAC audio. These streams use H.264 video so a TV can show the picture while audio plays. Emby imports changes on its own schedule. Run **Refresh Guide Data** to fetch updates sooner. Downloaded playlist files are snapshots. Use the network URL for automatic updates. The bundled station artwork comes from [TV Logos](https://github.com/tv-logo/tv-logos/tree/main/countries/united-kingdom) and [Radio UK](https://www.radio-uk.co.uk/). See `sources.json` inside `channel-icons.zip` for individual sources. Station logos belong to their respective owners.
* **RTSP** — Enable RTSP and choose **Copy playlist URL**. Open that HTTP address as a network playlist in a player supporting M3U and RTSP over TCP. The playlist is rebuilt when requested. **Download M3U** creates a snapshot. To play just one channel, select its group and station and choose **Copy channel RTSP URL**. Players must support MPEG-TS carried over interleaved RTP/TCP. Use the TCP transport option if needed.
* **Privacy** — Private links allow playback without a password prompt. Do not post them. The access key checkbox affects downloaded files and individual links. The network playlist always includes stream keys and is restricted by source IP. Editing the login rotates the individual keys. Refresh the playlist in your player afterwards. Streams and login details travel in clear text. Use a unique password. Never forward these ports through the router. The local file `.scanner-data/home-tv.json` contains the login and private key. Keep it out of shared backups.
* **Multiple tuners** - Connect your compatible RTL2832U receivers before starting. Network players can share the same radio station or Freeview multiplex. Different frequencies, separate radio stations and different DAB services each need a free receiver. Easy SDR has no fixed tuner or viewer limit. USB power, bandwidth, CPU, reception and player limits still apply. A single receiver can pause the browser radio for TV or home streaming. An active server recording keeps its receiver.
* **Advanced settings / SDR assignments** - Choose **TV & radio** (default), **TV only** or **Radio only** for each receiver and press **Save**. This works even with the front panel powered off. Easy SDR uses a compatible live feed first, then a dedicated receiver, then a shared one. TV includes Freeview, TV scans, amateur TV and background Freeview guide collection. Radio includes DAB, radio scans and remote recording. Settings apply across the server. Existing network streams and recordings can finish. A radio panel on a newly TV-only receiver reconnects to find another radio. Leave at least one eligible receiver for each service you use. Unique USB serial numbers identify receivers across restarts. Identical or missing serial numbers use USB order, so check assignments after reconnecting hardware.
* **Waiting for a receiver** - Keep the channel open in Emby, Xtream or RTSP. After a brief wait, Easy SDR plays a busy screen. Radio listeners also hear a short AI-generated announcement. The bundled clip works offline. Every half second Easy SDR checks for a suitable free receiver or a compatible stream to join. The selected channel starts on the same connection when available. Stop playback to leave the wait. If Emby rejects the request at its own simultaneous stream limit, Easy SDR never receives it and cannot play the message.
* **Network** — Use the same IPv4 home subnet (a /24). Allow TCP 8790 for Xtream and the playlist, and TCP 8554 for RTSP. Limit inbound access to the receiver application and home subnet. The control interface stays on loopback. On Windows the receiver is `.runtime/pythonw.exe`. Reserve the PC’s LAN address in the router if possible. If the address changes, re-enable sharing and update the firewall rules and links. A guest Wi-Fi network with device isolation will block connections.
* **Docker** — On Windows and Mac the host helper serves these ports. Native Linux USB mode uses `compose.usb.yaml` and the launcher chooses the host LAN address. Set `SCANNER_IPTV_IP` to the host’s private IPv4 address before starting to override auto-detection. Direct Compose users must set it for LAN streaming. Leave other ports, including the browser UI, on localhost.

## Choose how to start

Extract the archive into a writable folder. **Easy SDR Scanner.html** runs a clearly labelled simulation even without Docker, a network or a radio. The live scanner and the demo use separate settings.

| Computer | Start here |
| --- | --- |
| Windows x64 | From the Windows package, double-click **Start Scanner.cmd**. It uses Docker when the Linux engine and Compose are ready. Otherwise it runs the bundled Windows version. No Python installation is needed. |
| macOS Intel or Apple silicon | Install [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) and start it. Double-click **Start Scanner.command** or run `sh "Start Scanner.command"` in Terminal in the extracted folder. The first run downloads a checksum-verified copy of uv and sets up Python 3.12 and receiver packages for you. |
| Linux x86-64 or arm64 | Install [Docker Engine](https://docs.docker.com/engine/install/), the [Compose plugin](https://docs.docker.com/compose/install/linux/) and curl. With Docker running under your account, run `sh "Start Scanner.command"`. It maps all detected USB devices with ID 0bda:2832 or 0bda:2838. Run it again after adding or reconnecting receivers. If none is found it opens the test page with a demo link. |

Windows and Mac use a small local program for USB. The browser gets radio data directly from this helper at 127.0.0.1 on port 8787. Docker serves the controls and stores the presets. Native Linux can run both in Docker using the USB override. The web port is published only on loopback. Always use **127.0.0.1** in the browser. No firewall changes are needed.

**Mac receiver features** — For DAB and amateur TV, install Apple's Command Line Tools for Xcode before starting the helper. The launcher builds the decoders locally using the included sources. The current Freeview USB package requires macOS 14 or newer on Intel or macOS 15 or newer on Apple silicon. The launcher installs FFmpeg separately so recording and radio streaming remain available when the Freeview driver is unavailable. Stop an older helper before testing a new installation.

**Docker on Windows** is optional. If you want it, follow the [Docker Desktop requirements](https://docs.docker.com/desktop/setup/install/windows-install/) including hardware virtualisation. Start Docker Desktop in Linux container mode. **Start Docker.cmd** explicitly selects Docker or explains what is missing. A first build requires internet access. If the standalone app is already listening, this launcher switches it over and uses the same preset folder.

**Manual Compose fallback** from the project folder is `docker compose up -d`. On Windows also run **Start Receiver.cmd**. On Mac use the launcher once to install and start the helper. On native Linux use the launcher for direct USB. For an unusual RTL-SDR, supply the exact device path from `lsusb`, for example `SDR_DEVICE=/dev/bus/usb/001/005 sh "Start Scanner.command"`. A new device number after reconnecting requires running the launcher again. The base Compose file alone provides the UI, demo and storage, and expects a browser-side helper.

### Check the connection

Open [Connection test](http://127.0.0.1:8080/check) or double-click **Connection Test.cmd**. It tests storage with a temporary file and waits for a real block of samples. It does not tune away from a conversation. **Test again** checks for recovery. [Try demo](http://127.0.0.1:8080/demo) needs no dongle. Demo speech depends on an English voice installed in the browser.

On a new Windows PC, a Nooelec receiver may need the WinUSB driver. Follow [Nooelec's driver instructions](https://support.nooelec.com/hc/en-us/articles/360005804754-Driver-Installation-FAQs) for the dongle's **Interface 0**. Leave a working driver alone. On Linux check your distribution's RTL-SDR device permissions and whether its TV driver owns the tuner. On Mac allow access to the USB accessory if prompted.

## Listen on this Windows PC

1. Plug in the NESDR SMArt v5 and attach the antenna. Close SDR++ or any other app using the receiver.
2. Double-click **Start Scanner.cmd**. The local receiver opens at [127.0.0.1:8080](http://127.0.0.1:8080/).
3. Wait for **LIVE**, then press **Scan all** to enable browser audio and start listening. You can also tap the highlighted channel to stay on it.

**Thumbwheel** shows the previous, current and next saved channels. Swipe or drag vertically, roll your mouse wheel or tap a row. The wheel skips empty positions. With the wheel focused, Home and End jump to the first and last presets, and Page Up and Page Down move ten at a time.

**Quick favourites** are four buttons shared across browsers on the same scanner. Press an empty button and choose its group and channel. Press and hold any F1–F4 button for 0.6 seconds to edit or clear it. You can also focus the button and hold Enter or Space. Pressing an assigned button stops scanning and tunes directly to that channel. These shortcuts are independent of scan favourites.

**RF gain** controls how strongly the receiver amplifies signals. Tap **Advanced settings** on the main panel. Leave **Automatic** selected for overload protection on AM, narrow FM (including PMR446) and broadcast FM. If a nearby transmitter drives the input too hard, Easy SDR reduces gain and increases it gradually during quiet periods. Even minimum gain may be too high very close to a transmitter. To set a fixed gain, choose **Manual** and drag the slider or use the mouse wheel. You can hear the change as you adjust it. Lower the gain if strong stations sound distorted. The slider uses the steps your dongle supports. **Save** remembers the setting for all channels in this browser. **Cancel** restores your previous setting.

**Reception mode** sits beside the group name on the radio display. Choose FM (wide), NFM (narrow), AM, DAB or RF (signal only) to listen on the same frequency. Selecting a mode stops scanning. Changing presets or starting a scan restores the saved modes. For a manually entered frequency, **Save preset** uses your chosen mode.

**Auto fine-tune** is optional and starts off. Press it next to the displayed frequency to correct small tuning errors on AM, NFM and broadcast FM. The button shows the correction in Hz and the waterfall marks the adjusted frequency. Presets and copied frequencies keep their original values. The setting is remembered in this browser. Weak or unsteady signals can show 0 Hz. Corrections are limited to ±2.5 kHz on AM and NFM and ±12.5 kHz on WFM.

**Direct tuning** opens when you click the displayed frequency. Type MHz and press Enter. Auto first looks for a saved channel, then uses WFM from 87.5 to below 108 MHz, AM from 118 to below 137 MHz, or NFM elsewhere. You can also choose the mode. Double-click the readout to copy the six-decimal MHz value without the unit.

**Save as preset** lets you store a frequency from the tuning dialog. You can also tune first and click **Save preset** beside a manually tuned frequency. Select an existing group or **+ New group**, choose a free preset number and optionally enter a channel name. Press **Save & tune** to store it across browsers and listen to it. A duplicate frequency or occupied number in the same group will prompt you to change the entry.

The radio is quiet between calls. **Receiving** means a signal has opened the squelch. **Waiting** allows 1.8 seconds for a reply before scanning resumes. **Hold** pauses and resumes scanning. **Skip** moves on and ignores that channel for four seconds during a multi-channel scan.

Hover over **Volume** or **Squelch** and roll the mouse wheel up to increase it or down to decrease it. Each step adjusts volume by one percentage point or squelch by 1 dB.

**Squelch** starts at 8 dB above the measured background noise. Move it right to ignore weaker signals, or left if you miss quieter calls. Fully left is **Open**. You will hear the actual background hiss even between calls. Start at low volume and move right until the hiss stops. Scan detection still ignores the background while audio is open.

A very close radio can overload the receiver and produce copies on other channels. The scanner filters likely copies, which can also mask a weaker simultaneous call. Moving the transmitting radio farther from the antenna can help. When several signals appear together, scanning chooses the strongest eligible one and holds it through the call.

**Favourites** opens a wider grid for any group. Use the arrows or Page Up and Page Down for longer lists. Your selections carry across pages. Press **Scan favourites** to start immediately or **Save** to keep the subset selected. **PMR446 · FAV** confirms that only your chosen channels are included. To return to all channels in the group, move the thumbwheel and then **Scan all**.

## Add your own channels

Click the current group name above the channel to switch groups. Each group remembers the last channel you used.

1. Open **Advanced settings → Manage channels and groups**.
2. Select **+ New group**, name it and press **Create group**. You can also select an existing group from the drop-down.
3. Enter a **Preset** number or leave it on the first free number. Enter a name and the frequency in MHz. Choose **NFM** for narrow FM voice, **AM** for amplitude modulation or **WFM** for FM broadcast. Press **Add channel**.
4. Press **Save & use**. Click the group name to switch back later. Each group remembers its own favourites.

For example, choose **19** for CB channel 19 even if it's the only channel in your group. Scanning skips empty slots. Use **Edit** to move a channel to a free number or copy it to another group. Moving or removing a channel leaves other numbers alone. **Copy group** duplicates a whole set. **Cancel** discards pending changes. A group must contain at least one channel before saving.

**Waterfall** shows the full receiver window with the newest samples at the top. The pointer marks the tuned frequency, which can be off-centre. The three-marker icon beside the Favourites star shows or hides yellow lines and names for the current group. Markers start off and this browser remembers your choice. The tuned pointer and tap-to-tune still work with markers hidden. Tap a yellow name or channel number to tune it. Zoom in to see more names when the lines are close together. Scroll over the waterfall or pinch with two fingers to zoom around a signal without retuning. When zoomed, tap the scale to return to the full view. Hover to preview a frequency. Click or tap a signal to stop scanning and tune it. Nearby presets use their exact frequency. Other signals open as manual frequencies in the current mode, with **Save preset** available. DAB stations share a single signal, so use the station list to change services. Tap the scale above the plot to zoom into the current channel or back out. Your browser remembers the zoom level. The trace clears when the frequency window changes. The radio monitors narrow voice channels within a 400 kHz span together. For groups covering wider ranges it retunes automatically while scanning. Dark gaps represent frequencies the dongle was not monitoring. Very short transmissions can be missed while tuned elsewhere. One USB receiver is shared between live tabs, so changing groups in another tab can pause this one.

## Share presets between browsers

Open [the live scanner](http://127.0.0.1:8080/) in each browser. Refresh tabs left open from the previous version. The shared library takes priority over browser caches. Old groups can be restored from an exported backup using **Import file**.

The scanner saves groups, slot numbers and favourites in `.scanner-data/presets.json` on this PC. Other browsers connected to the same scanner receive saved changes automatically. If another browser saves while you are editing, cancel and reopen the editor to see the changes before editing again. Volume, mute, squelch, waterfall visibility and listening position stay local to each browser.

## Back up or import a list

Open the group editor and expand **Import and export**. **Export JSON** backs up every group, preset and favourite. **Export CSV** creates a spreadsheet-friendly file. A CSV uses the header `Group,Preset,Name,MHz,Mode,Favourite`, one channel per row, with Yes or No for Favourite. Use decimal MHz and a unique frequency per group. The optional Preset column takes positive whole numbers. Leaving it out assigns the first free number to each row.

**Import file** adds groups and keeps existing ones, numbering duplicates. Review the new groups and press **Save & use** to keep them. Export a backup before moving to another PC.

Stop any remote recording and close live scanner tabs to release the USB receiver. After a computer restart, run the launcher again.

## Stop or update

1. Export JSON as a backup and close the scanner tabs. Stop the local Windows version with **Stop Scanner.cmd**. On Linux and Mac run `docker compose down`. On Mac quit the receiver helper before updating by signing out and back in.
2. Extract updated files into the same scanner folder. **Keep .scanner-data**. It contains your preset library outside the image. To move between installations, use Export JSON and Import file.
3. Run the launcher again. For an existing Windows Docker installation choose **Start Docker.cmd** to rebuild. For manual Docker updates use `docker compose up -d --build` with the same settings as before. Keep any existing `.env` and USB override.

## If something is quiet or offline

- **Demo mode** means you opened the preview. Use the launcher for real reception.
- **Offline** means the receiver is disconnected, busy or unavailable. Close other radio apps, check the USB connection and let it retry automatically. If the local page cannot load, run the launcher again.
- **Live but silent** can mean the band is quiet. Check the antenna and browser sound, turn off Mute and press Scan all. For DAB, allow several seconds for sound to start. Try another station, reposition the aerial or press **Scan DAB**. **DAB decoder unavailable** means the helper could not run the decoder. RF is a signal meter only.

- **Port busy** means another app has port 8080 or 8787. Close the old copy or restart the computer. If you use another scanner installation, stop that one before starting a fresh copy.
- **Cannot save** means the scanner needs write access to its folder. Keep it outside Program Files. On Linux use an account that can write to .scanner-data and run the launcher under that account. If the preset file was damaged, preserve it before restoring a JSON backup.
- **Docker cannot build** calls for a check of the internet connection and Docker engine status. Run `docker compose logs --tail 40` for the most recent service messages. On Windows the bundled version works offline.

The scanner stores presets and preferences. It does not record received audio.

## Implementation and testing

The Python helper serves the existing Touch markup and CSS with the preset editor and live receiver scripts. It listens on loopback only. `receiver.py` reads 1 MS/s for analogue reception and local searches. DAB playback uses 2.048 MS/s. Automatic gain measures the DAB signal at tuning time and then holds a steady gain. Manual gain takes precedence. For the original PMR446 group, the centre frequency is 446.225 MHz and each 32 ms block covers all 16 presets. The receiver estimates the noise floor, applies squelch independently and sends open channels as 25 kHz mono PCM to the browser.

Run `.runtime\python.exe -m unittest discover` to exercise the receiver and shared presets offline. For a source checkout without the local runtime, install the dependencies from `requirements.txt` into a Python 3.12 environment and run `python scanner.py --open`. The double-click launcher uses the local runtime supplied in this workspace.

## DAB decoder

The Windows x64 package includes the decoder. The native Linux USB Docker build compiles it automatically. On a Mac the radio runs on the host. To enable DAB there, install the Xcode command line tools, Homebrew packages `mpg123` and `faad2`, then run `.mac-helper/env/bin/python build_dab.py` once in the extracted scanner folder after starting the scanner. The other modes work independently.

The standalone decoder reads live IQ samples from the scanner over a local pipe. It uses the [welle.io 2.7](https://github.com/AlbrechtL/welle.io/tree/v2.7) receiver backend, KISS FFT, FEC, mpg123 and FAAD2. Code from FAAD2 is copyright (c) Nero AG, www.nero.com

mpg123 is copyright (c) 1995-2013 by Michael Hipp and others, free software under the terms of the LGPL v2.1.

The decoder adapter is distributed under GPL-2.0-or-later, without warranty. The corresponding sources and licences are in `dab_worker.cpp`, `build_dab.py` and `welle-2.7.tar.gz` (upstream commit `512558d1f8ac4c524d3c63e97510ea36c1bd7a70`, including COPYING and the component licence files). To rebuild on Windows, put LLVM-MinGW x64 on PATH and run `.runtime\python.exe build_dab.py`. The build script adapts the bundled mpg123 configuration for Windows and disables its network and module features.

## TV components

The receiver uses [SDRNative 0.1.0](https://github.com/rubendavidroy/SDRNative) (MPL-2.0) and libusb (LGPL-2.1). The Windows runtime includes their notices and licences in the SDRNative package metadata. [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) provides the Windows [FFmpeg](https://ffmpeg.org/download.html) executable with GPL components. Check the corresponding source and licence requirements before redistributing binaries.

The standalone amateur TV decoder uses [LeanSDR](https://github.com/pabr/leansdr/tree/84c59e1c7a1a79338d5722d63f28640cc9d350f3) by pabr, GPL-3.0-or-later, without warranty. The corresponding sources and licence are in `leansdr-84c59e1.tar.gz`. The modifications and build instructions are in `build_datv.py`. Run `python build_datv.py` with Python 3.12 and a GNU-compatible C++ compiler (LLVM-MinGW clang++ on Windows). The Windows x64 package includes the worker. Linux USB Docker builds it in the build stage. The Mac helper attempts the build with Xcode command line tools if installed.
