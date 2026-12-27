# Easy SDR Scanner

Start with the first prompt. The four short prompts at the end let you work in stages if you prefer. You can send them in this conversation.

## Pick a front panel

Follow the links to see the actual radios. These are design references. The features your SDR supports will depend on the hardware and software.

| Choice | Reference | What to borrow |
| --- | --- | --- |
| A · Touch | [Uniden HomePatrol-2](https://uniden.com/products/homepatrol-2) | Big touch targets and plain names. Adapt this to a grid of 16 presets. |
| B · Base | [Uniden SDS200](https://uniden.com/products/sds200) | A clear colour display, favourite lists and dedicated buttons to hold or resume. |
| C · Classic | [Uniden BCD536HP](https://uniden.com/products/bcd536hp) | A traditional desktop radio with a dial, display and physical-style number keys. |
| D · Scope | [Icom IC-R8600](https://www.icomjapan.com/lineup/products/IC-R8600/) | A wideband receiver with a waterfall you can tap to tune. Snap taps to saved channels in simple mode. |

My suggested combination is A for choosing channels, B for the display and D for the optional waterfall.

## One prompt for the whole project

Copy the block below. Change the first line if you prefer another design. If you know the model printed on your receiver, add it at the end along with your operating system and country.

```text
Build Easy SDR Scanner in this workspace. Use the recommended combination of HomePatrol-2 touch controls, an SDS200-style colour display and an optional IC-R8600-style waterfall. Create an original, receive-only design. I want to use this like a simple desktop scanner even if I know nothing about radio settings.

Make the first screen usable immediately. Show the current group and a big channel name, the frequency in smaller text, signal strength, volume, mute and a clear status. Give me one large Scan button and a grid of named presets. Tapping a preset stays on that channel. Scan resumes automatically after a conversation ends, with a short delay to catch replies. Hold stays put until I resume. Skip moves on immediately. Let me star favourites and scan just those. Remember my choices after a restart.

Use the 16 analogue PMR446 channels in my screenshot as the example group. Store exact frequencies in integer Hz, starting at 446006250 and increasing by 12500 through 446193750. Use narrow FM. Scan the saved list, including non-adjacent favourites. Never require start, stop or step values. Let me rename channels, add my own groups, and back them up or restore them in the app. Don't assume my country or add unverified local channels.

Set the noise threshold automatically. Hide tuning details behind Advanced. Keep Waterfall off initially. One tap reveals a live waterfall below the controls with preset labels, a marker on the selected channel and tap-to-listen. Hiding or showing it must not interrupt audio or scanning. Show only the band actually being received. If supported, capture the whole PMR446 group together for fast activity detection. Keep the interface honest about any retuning gaps.

Target Windows first, with a browser interface and Docker Compose packaging for Windows, macOS and Linux. Find out which SDR I have before choosing a driver. If you cannot identify it, ask me for the model in plain English and keep working on a clearly labelled demo. Never substitute simulated data for live reception. Play audio in the browser. Explain missing, busy or disconnected hardware in plain language and offer Retry.

Make setup as close to double-click as possible. Provide a launcher that checks Docker, starts the app and opens it locally. Provide docker compose up -d as a fallback. Use persistent storage. Prefer direct USB access on native Linux where supported. Where Docker cannot access the dongle easily, package a small compatible receiver helper for the host or support an existing network receiver. Explain any unavoidable driver steps. Keep access local by default. Do not require me to edit config files, open firewall ports, or install a development environment for normal use.

Implement the app, test it and give me a short illustrated quick-start guide. Verify all 16 presets, favourites, scan, hold, skip, automatic resume, audio, waterfall alignment, reconnect and persistence. Report separately what you tested with simulation, recorded signals and real hardware. Be clear about operating systems and hardware still untested.
```

## Or work in four stages

Send these one at a time. Replace the design in the first prompt if you prefer another choice.

### 1. Try the controls

> Build a working browser demo of Easy SDR Scanner. Use the HomePatrol-2 touch layout with an SDS200-inspired display. Give me 16 large analogue PMR446 presets, favourites, Scan, Hold, Skip, volume and a Waterfall toggle. Simulate a conversation and a pause so I can try the controls. Label the demo clearly. Hide all technical settings. Stop after the demo so I can choose the layout.

### 2. Connect the receiver

> Keep the layout I chose. Identify my SDR model and operating system, asking only for anything you cannot determine. Add live receive-only audio in the browser, automatic noise suppression between transmissions and scanning of exact saved presets. Use the 16 analogue PMR446 frequencies from 446.006250 to 446.193750 MHz at 12.5 kHz spacing in narrow FM. Include Hold, Skip, automatic resume after a short pause and reconnect. Clearly separate Demo from Live. Test with the actual receiver when available.

### 3. Add the live waterfall and personal presets

> Add a collapsible live waterfall that shares the receiver with the scanner. Label the channels, highlight the selected one and let me tap a signal to hold on its preset. Keep audio and scanning running when the view changes. Let me rename, group, favourite, import and export channels in the browser. Save settings across updates and restarts. Keep the main screen simple.

### 4. Make installation easy

> Package and test Easy SDR Scanner with Docker Compose. Prioritise Windows and include macOS and Linux instructions. Make a double-click launcher that checks prerequisites, starts the app and opens the browser. Include a local receiver helper only where the hardware needs it. Provide a no-hardware demo, a connection test and plain-English recovery steps. Verify a fresh install, restart and update without losing presets. Give me a one-page guide and an honest list of what has been tested.

## Reference notes

- [Ofcom's PMR446 channel plan](https://www.ofcom.org.uk/siteassets/resources/documents/manage-your-licence/business-radio/business-radio-guidance/ir_2009_analogue_and_digita1.pdf#page=4) describes the 16 analogue channels at 12.5 kHz spacing. The screenshot supplies the first and last frequencies.
- [Docker Engine device access](https://docs.docker.com/engine/containers/run/#runtime-privilege-and-linux-capabilities) and [Docker Desktop USB/IP](https://docs.docker.com/desktop/features/usbip/) explain why connecting a USB receiver can require different steps on different computers.
