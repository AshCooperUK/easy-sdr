# Easy SDR screenshot tour

[Back to Easy SDR](../../README.md) · [Download the latest release](https://github.com/AshCooperUK/easy-sdr/releases/latest)

Select an image to open it at full size. These screenshots use simulated receivers and sample data. The final section previews features running on Argon.

[Radio and waterfall](#radio-and-waterfall) · [Channels and recordings](#channels-and-recordings) · [Television](#television) · [Aircraft and vessels](#aircraft-and-vessels) · [Signal analyser](#signal-analyser) · [Setup and receivers](#setup-and-receivers) · [Streaming](#streaming) · [Viewer access preview](#viewer-access-preview)

## Radio and waterfall

Choose a group on the display, then select a channel or turn the channel wheel. Open the waterfall to see where signals sit relative to the tuned frequency. The yellow labels are saved channels.

| Radio controls and channel wheel | Live waterfall with preset markers |
| --- | --- |
| [![Radio controls and channel wheel](radio.jpg)](radio.jpg) | [![Live waterfall with preset markers](waterfall.jpg)](waterfall.jpg) |

| Scan all and stop on activity | Enter a frequency and mode |
| --- | --- |
| [![Scan all and stop on activity](scan.jpg)](scan.jpg) | [![Enter a frequency and mode](tune.jpg)](tune.jpg) |

| FM broadcast tuning | DAB station selection |
| --- | --- |
| [![FM broadcast tuning](fm.jpg)](fm.jpg) | [![DAB station selection](dab.jpg)](dab.jpg) |

| Find local stations by band | Choose a subset of channels to scan |
| --- | --- |
| [![Find local stations by band](find-local.jpg)](find-local.jpg) | [![Choose a subset of channels to scan](favourites.jpg)](favourites.jpg) |

| Assign a station to F1–F4 | Driving display with large controls |
| --- | --- |
| [![Assign a station to F1–F4](shortcuts.jpg)](shortcuts.jpg) | [![Driving display with large controls](driving.jpg)](driving.jpg) |

**Phone layout with waterfall**

[<img src="mobile.jpg" alt="Phone layout with waterfall" width="275">](mobile.jpg)

## Channels and recordings

Open **Advanced settings → Manage channels and groups** to edit presets. For server recordings, choose **Remote**, turn on **Record**, then open **Activity** to listen, download or delete by date or frequency.

| Browse groups and add a preset | Edit a saved channel |
| --- | --- |
| [![Browse groups and add a preset](groups.jpg)](groups.jpg) | [![Edit a saved channel](edit.jpg)](edit.jpg) |

| Import or export a channel list | Recording library and most active channels |
| --- | --- |
| [![Import or export a channel list](backup.jpg)](backup.jpg) | [![Recording library and most active channels](recordings.jpg)](recordings.jpg) |

## Television

Open the TV icon and scan for services. The test pattern stands in for broadcast video. Amateur digital TV is experimental and has its own scan.

| Freeview playback and channel wheel | Now and next TV guide |
| --- | --- |
| [![Freeview playback and channel wheel](freeview.jpg)](freeview.jpg) | [![Now and next TV guide](guide.jpg)](guide.jpg) |

| Freeview scan progress | Amateur TV scan controls |
| --- | --- |
| [![Freeview scan progress](scan-tv.jpg)](scan-tv.jpg) | [![Amateur TV scan controls](amateur-tv.jpg)](amateur-tv.jpg) |

## Aircraft and vessels

On a tablet or desktop, open the plane or boat icon. Select a target on the map or in the list to inspect its details. The listening controls sit below the list. Local reception depends on your antenna and available receivers.

| Plane mode with airband controls | Spoken callsign and flight details |
| --- | --- |
| [![Plane mode with airband controls](plane.jpg)](plane.jpg) | [![Spoken callsign and flight details](flight.jpg)](flight.jpg) |

**Boat mode with marine radio**

[<img src="boat.jpg" alt="Boat mode with marine radio" width="660">](boat.jpg)

## Signal analyser

Use the marker to inspect a signal or track the strongest peak. Check the receiver list before taking over a busy SDR. **VNA files** displays measurements imported from a network analyser. The receive-only SDR cannot measure antenna reflections by itself.

| Spectrum, peak levels and waterfall | Select a receiver and see its current use |
| --- | --- |
| [![Spectrum, peak levels and waterfall](spectrum.jpg)](spectrum.jpg) | [![Select a receiver and see its current use](receivers.jpg)](receivers.jpg) |

**Review an imported Touchstone file**

[<img src="vna.jpg" alt="Review an imported Touchstone file" width="660">](vna.jpg)

## Setup and receivers

Use the connection test to check the scanner and receiver. On a managed Docker server, the sign-in page explains how to get the first admin token. Give each SDR a recognisable name and assign services under **Advanced settings**.

| Connection test and demo access | Managed server sign-in |
| --- | --- |
| [![Connection test and demo access](test.jpg)](test.jpg) | [![Managed server sign-in](admin.jpg)](admin.jpg) |

| Advanced settings and receiver dashboard | Receiver name, note and assignment |
| --- | --- |
| [![Advanced settings and receiver dashboard](settings.jpg)](settings.jpg) | [![Receiver name, note and assignment](assignment.jpg)](assignment.jpg) |

## Streaming

Open **Advanced settings → Home TV streaming** for playlist and guide links. On a managed HTTPS server, you can also copy a browser or VLC link for one channel. Keep these links private. Refreshing the remote tokens revokes shared browser and VLC links.

| Playlists, guide, RTSP and Xtream Codes | HTTPS sharing and token controls |
| --- | --- |
| [![Playlists, guide, RTSP and Xtream Codes](streaming.jpg)](streaming.jpg) | [![HTTPS sharing and token controls](sharing.jpg)](sharing.jpg) |

## Viewer access preview

**Argon preview.** These screens show the development server. This documentation update does not add viewer accounts or device limits to the downloadable packages.

Under **Advanced settings → Users**, create a viewer, choose allowed groups and set **Simultaneous devices**. Leave it blank for unlimited access. Each browser session with an active stream counts once, including tabs that share that login. Idle sign-ins use no slots. At the limit, the next player retries automatically.

Viewers can switch between allowed channels and save a clip on their own device when the browser supports it. Under **Activity → Connections**, an administrator can end one session and leave the account enabled.

| Allowed groups and simultaneous devices | Viewer sign-in |
| --- | --- |
| [![Allowed groups and simultaneous devices](users.jpg)](users.jpg) | [![Viewer sign-in](login.jpg)](login.jpg) |

| Restricted player with channel selection | Recording a clip in this browser |
| --- | --- |
| [![Restricted player with channel selection](player.jpg)](player.jpg) | [![Recording a clip in this browser](clip.jpg)](clip.jpg) |

| Waiting for a free device slot | Signed-in viewers and most active IP addresses |
| --- | --- |
| [![Waiting for a free device slot](limit.jpg)](limit.jpg) | [![Signed-in viewers and most active IP addresses](connections.jpg)](connections.jpg) |

**Confirm a single session disconnect**

[<img src="disconnect.jpg" alt="Confirm a single session disconnect" width="660">](disconnect.jpg)
