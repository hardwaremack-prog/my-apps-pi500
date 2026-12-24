# RPi500+ Task Manager

> The full illustrated guide is in **User Manual.pdf** in this folder.

A Windows-style Task Manager for the Raspberry Pi 500+ (16 GB, NVMe SSD, RGB keyboard), running Raspberry Pi OS Bookworm or newer, with extras for taking the Pi on the road.

![Overview tab](../screenshots/rpi500-overview.png)

![Tools tab](../screenshots/rpi500-tools.png)

<details>
<summary>More screenshots</summary>

**Graphics test**

![Graphics test](../screenshots/rpi500-graphics-test.png)

**Who's connected**

![Who's connected](../screenshots/rpi500-whos-connected.png)

**Network**

![Network tab](../screenshots/rpi500-network.png)

**Processes**

![Processes tab](../screenshots/rpi500-processes.png)

**AI**

![AI tab](../screenshots/rpi500-ai.png)

</details>

## Install

**One line (easiest).** Open a Terminal on the Pi, paste this and press Enter:

```
d=$( (curl -sI -m 6 http://deb.debian.org; curl -skI -m 6 https://github.com) | tr -d '\r' | sed -n 's/^[Dd]ate: //p' | head -1); [ -n "$d" ] && sudo date -s "$d" >/dev/null; curl -fsSL https://raw.githubusercontent.com/hardwaremack-prog/Pi-Task-Manager-HotSpot/main/rpi500-taskmgr/get.sh | sudo bash
sudo reboot
```

The first part sets the Pi's date from the internet (a wrong date makes every download fail), then it downloads the newest version from this repo and runs the installer. Install options work the same way, e.g. `... | sudo SKIP_AI=1 bash`. The same line also updates an existing install. Inside the app, **Tools → 🔗 Install link** shows this line with a Copy button, for setting up another Pi.

**Already installed?** Under the version on the Tools tab there are clickable links: **⬇ Install newest now** (downloads and installs the newest version, even if it's the same one, so it also repairs a broken install), **🕒 Fix date & time**, and **GitHub**.

**Or by hand.** Copy this folder to the Pi, open a terminal in it, and run:

```
sudo bash install.sh
sudo reboot
```

That's it. The installer:

- installs the app (Menu → System Tools → RPi500+ Task Manager, or **Ctrl+Shift+Esc**)
- makes it open automatically when the desktop starts
- creates the **RPI500-OPEN** hotspot (password `fifty-seven57`, Pi at `192.168.1.250`)
- turns on **auto-hotspot at boot**: if the Pi hasn't joined any Wi-Fi or Ethernet ~60 s after powering on, it starts the hotspot by itself
- makes the **power light flash while the hotspot is on**, so you can tell at a glance that the Pi is broadcasting RPI500-OPEN
- turns on **VNC on port 5900** and sets the Pi to boot straight to the desktop so VNC works with no monitor (skip that with `sudo SKIP_AUTOLOGIN=1 bash install.sh`)
- adds a global **Ctrl+Alt+B** shortcut that opens Bluetooth pairing, keyboard-only, for when the mouse is gone

To remove everything: `sudo bash uninstall.sh`

## What's in it

| Tab | What you get |
|---|---|
| **F1 Overview** | Gauges for CPU, CPU clock, **GPU clock** (live graphics speed, with the set maximum underneath), temperature, memory, swap, disk · 60-second CPU graph · per-core bars · power panel with core voltage and under-voltage / throttling lights (now and since boot) · uptime, load, disk read/write · VNC / SSH / hotspot / Tailscale lights |
| **F2 Processes** | Sortable list (click headers), filter box, End task (**Del**), Force kill (**Shift+Del**) |
| **F3 Network** | A card per interface with blinking **LINK / RX / TX lights**, speeds, totals, Wi-Fi signal · traffic graph · list of devices connected to your hotspot |
| **F5 AI** | An on/off **AI** switch and a chat with a small AI that runs entirely on the Pi. It works offline once a model is downloaded |
| **F4 Tools** | Clean memory · Bluetooth rescue + pair a new device · hotspot on/off with a **join-by-QR-code**, your own name & password, and a switch so phones keep their mobile data · CPU mode (Battery saver / Balanced / Full speed, with **Keep Full speed after restarts**) · CPU overclock **Stage 1 / 2 / 3** · **Extra voltage (optional, Pi 5 / 500 / 500+).** Under the CPU stages are two boxes, **Stage 2** and **Stage 3**. Tick one if that stage freezes or fails the Stability test: the Pi then gets a little more voltage whenever it's set to that stage (Stage 2: +65 mV instead of +50, Stage 3: +75 mV instead of +60). It runs warmer, so use a fan or good cooling and the proper power supply. It can't help every board, because the firmware won't go above 1.0 V. Applies after a reboot. From a terminal: `sudo rpi500-helper oc-extra 3 on` (or `2`, `off`). The boxes don't show on a Pi 4 or 400, which already use as much as they should.
| **F6 Web servers** | Every program on the Pi that serves a web page: its name, port, who can open it, the program and its memory · **Open** · **Turn off (Del)**, with **Keep it off after a restart** · services and containers stay listed so you can **Turn on** again. Parts of the system are shown but locked. Also a tab on the web page (after logging in). From a terminal: `sudo rpi500-helper sites list`, `sites stop PORT` |
| **F7 Time** | Big live clock · **time zone** (type to search, quick links) · **internet time** on/off and **set the date and time by hand** · your own **time servers** (for work networks that block the normal ones) · Pi 5: **real-time clock** (save the time to it, charge a rechargeable clock battery) · **taskbar clock layout**: 12- or 24-hour, seconds, weekday, date, your own layout and the hover text, with a live preview. The Task Manager finds the setting names the taskbar's clock really uses on your Pi and changes only those. |
| **F8 Apps** | One-click **Install / Update** for your apps (PiSnip, Tessera Office, Pi Backup Manager, Launch Fixer, Claude Pulse, Pi-Performance / Security, PiStartup, PodDeck, PiPortal, The Shelf, PON Lab, Ethernet Share, Pi Server Suite): each one is downloaded into `~/Apps/<name>` and its own installer runs in a terminal window; pressing it again updates it · everyday apps from Raspberry Pi OS (VLC, GIMP, LibreOffice, Firefox, Raspberry Pi Imager, Arduino IDE) · eight built-in games (arrow keys or W A S D): **Snake**, **Road Hopper**, **Para Defense**, **Block Drop**, **Bricks**, **Checkers** and **Chess** against the computer, and **Lucky Bandit** (a slot machine with a lever you pull with the mouse and a progressive jackpot, pretend coins) |
| **F9 Pi settings** | **Screen**: resolution and refresh rate (Hz), rotation and scale, with a 15-second *Keep these settings?* that goes back by itself, and *Keep after restart* · **Dark mode** (Raspberry Pi's PiXnoir / PiXflat) · **screen blanking** · **SSH** · buttons for Screen Configuration, Appearance Settings, Control Centre and Raspberry Pi Configuration |
| **F10 Power & lock** | **When nobody's using the Pi**: slow down (Battery saver), turn the screen off and lock the screen after a time you pick — the CPU goes back to your usual mode when you're back (a Pi has no real sleep mode, so this is the closest) · **🔒 Lock now** (unlock with your Pi password) · **shut down or restart in N minutes** · **every day** shut down or restart at a set time · Pi 5 / 500: **start again by itself** at a set time, or shut down now and start again in N minutes (its real-time clock wakes it up) |

**Graphics boost** (Off / Stage 1 / 2 / 3) · **NVMe SSD full speed** (PCIe Gen 3, tested safely first) and an SSD speed test · stability test · **Update everything** · VNC · **Web page** for phones & PCs · **Tailscale** (reach the Pi from anywhere) · start-at-login · reboot / shut down |

The top bar always shows your IP addresses, a **👥 people counter** for the hotspot, and link lights for `eth0`, the hotspot's Wi-Fi adapter and Bluetooth, whatever tab you're on.

### 👥 Who's Connected window (Ctrl+P)

Click the 👥 counter in the top bar, press **Ctrl+P**, or use the button on the Network or Tools tab.

- **Connected right now:** every phone or laptop on RPI500-OPEN, with its name, IP, MAC, signal strength, when it joined, how long it's been on, and how much data it's used. Select one and press **Del** to disconnect it. They can rejoin if they still have the password.
- **Visitor log:** every join and leave, newest first. Joins are green, leaves are amber, and hotspot on/off shows in blue.
- **Auto-save switch (Ctrl+A), next to Save.** It's on by default and remembered between restarts.
  - **On:** every join and leave goes straight into `RPI500-OPEN visitor log.csv` on the Desktop. That file opens in LibreOffice Calc like a spreadsheet and keeps growing across days and reboots. `RPI500-OPEN visitors - latest.txt` is also rewritten whenever someone comes or goes (and every minute while people are on), so it always shows the current picture.
  - **Off:** nothing is written to the Desktop. Events still show in the window, and the footer counts how many are waiting. Press Save, or flip the switch back on, and the waiting events are written to the log. Nothing is lost.
- **💾 Save report to Desktop (Ctrl+S):** writes a readable `Hotspot visitors YYYY-MM-DD HHMM.txt` snapshot. It lists who's on right now, the recent activity, and totals.

Logging happens while the Task Manager is running. It starts itself with the desktop, so that's normally all the time. Device names come from what each phone reports about itself. Some phones don't share a name, or use a random MAC for privacy, so the same phone can show up as "(no name)" or as a new device on another day.

## Keyboard (everything works from the Pi 500+ keyboard alone)

| Keys | Does |
|---|---|
| Ctrl+Shift+Esc | Open Task Manager (anywhere) |
| Ctrl+Alt+B | Bluetooth pairing window (anywhere, app doesn't need to be open). Inside it: ↑ ↓ choose, Enter pair, S scan again, R reconnect paired devices, Esc close |
| F1–F5 or Alt+1–5 | Switch tabs |
| Ctrl+P | Who's Connected window (Del = disconnect, Ctrl+S = save report, Ctrl+A = auto-save on/off, Esc = close) |
| Ctrl+M | Clean memory |
| Ctrl+B | Bluetooth rescue |
| Ctrl+H | Hotspot on/off |
| Ctrl+F | Filter processes |
| Del / Shift+Del | End / force kill selected process |
| Tab, arrows, Space, Enter | Move around and press buttons |
| Ctrl+Q | Quit |

## Good to know

**Running from a battery bank.** The Pi 500+ can measure its real **input voltage** and estimate its total **power draw**. Both appear as gauges on the Overview tab, so you can watch a battery bank sag long before trouble starts. Healthy is about 5.0–5.2 V. Amber below 4.95 V means the bank or cable is struggling, and red below 4.8 V means the Pi is about to throttle.

The **Power supply** line shows what your charger or bank offered. **5 A** gives full USB power. **3 A**, which most battery banks give, still runs the Pi fine, but USB ports are limited to 600 mA in total. That's plenty for a keyboard, mouse or stick, but not for a USB hard drive. The under-voltage lights still work as a second warning, and Battery saver mode on the Tools tab stretches runtime.

**Clean memory.** Linux uses spare RAM as a file cache on purpose, and it refills over time. Cleaning is most useful right before launching something big, or to pull things back out of swap.

**Overclock.** The Pi 500+ runs at 2.4 GHz. **Stage 1** (2.6 GHz) is a mild boost and **Stage 2** (2.8 GHz) works on most boards. **Stage 3** (3.0 GHz) is the edge of what these chips do: many boards manage it, some don't. From a terminal: `sudo rpi500-helper oc 1` (or `2`, `3`, `stock`).

**Graphics boost** has four steps: **Off** (910 MHz), **Stage 1** (1000 MHz), **Stage 2** (1100 MHz with a small voltage step, so the Pi runs a little warmer; most boards handle it) and **Stage 3** (1150 MHz, experimental). Stage 3 is as far as these chips go: the firmware won't give the chip more than 1.0 V, so extra voltage stops helping and it comes down to your board. The Pi always gets whichever voltage is higher, what the CPU stage needs or what the graphics stage needs. If the screen glitches or the Pi freezes, go down a stage. From a terminal: `sudo rpi500-helper gpu-boost 1` (or `2`, `3`, `off`).

**🎮 Graphics test.** Next to the Stability test. It runs **glmark2**, a free graphics benchmark (it offers to install it the first time), in a window of moving 3D scenes. **Score** (about 6 minutes) gives a number to compare: run it once at each Graphics boost setting and the **Your results** list shows which is fastest (★ best). **Stress 5 / 10 min** keeps it drawing to check a setting is stable. While it runs you see the graphics chip's real speed, the temperature and the throttle lights. It also checks the boost really took effect: if the Pi is still at the old speed it tells you to reboot first. It ends with PASSED, STABLE BUT HELD BACK, POWER PROBLEM or FAILED. If the Pi freezes mid-test, the app tells you which setting caused it the next time it starts. After any change and reboot, press **🧪 Stability test**. It runs all four cores flat out for 1, 3 or 10 minutes, checks every calculation is right, watches heat and throttling, then says PASSED, STABLE BUT HOT, POWER PROBLEM or FAILED. If the Pi freezes mid-test, the app tells you which speed caused it the next time it starts. The Pi 500+ has no fan, so at 3.0 GHz long heavy jobs may slow themselves to stay cool. Changes apply after a reboot and a backup of `config.txt` is kept. If the Pi won't boot, put the SSD or SD card in another computer, open `config.txt` on the boot drive, and delete the lines between the `rpi500-taskmgr overclock` markers.

**NVMe SSD speed** (Pi 5-class boards: Pi 500+, Pi 5 with an M.2 HAT, CM5). The SSD's PCIe link normally runs at **Gen 2** (about 450 MB/s). The **Full speed (Gen 3)** switch roughly doubles that. Raspberry Pi doesn't certify Gen 3, and on a Pi 500+ the SSD is the drive the Pi starts from, so the switch tests it safely first:
- The Pi restarts **once** at full speed, using the bootloader's one-time test boot (`tryboot.txt`). `config.txt` isn't touched yet.
- About 30 seconds after the desktop is back, it reads 2 GB from the SSD and checks for any link or SSD errors. Only if it's at Gen 3 with no errors is full speed written into `config.txt` (`dtparam=pciex1_gen=3`, between `rpi500-taskmgr nvme full speed` markers, with a backup kept). A message says how it went.
- If the Pi freezes or doesn't start, unplug it and plug it back in. It starts at normal speed with nothing changed, and the app tells you the test didn't work.

The light next to the heading shows the live link (**Gen 2** or **Gen 3**, green at full speed) and the last speed test result. **⏱ Speed test** reads 2 GB straight off the SSD and writes nothing, so run it before and after to see the difference. From a terminal: `sudo rpi500-helper nvme status` (or `on`, `off`, `test`).

**Flashing power light.** Whenever RPI500-OPEN is running, whether it started by itself at boot or you pressed Ctrl+H, the power light blinks about once a second. It goes back to normal the moment the hotspot stops. This is handled by NetworkManager, so it works even with the Task Manager closed or no screen attached.
- On the Pi 500+ the **keyboard lights up too**: all the keys breathe blue while the hotspot is on, and your own lighting comes back the moment it stops. This uses Raspberry Pi's `rpi-keyboard-config` tool, which the installer adds.
- The power light's red and green parts both flash, so the blink may look amber.
- While it flashes, the green light stops showing SD-card activity. That comes back when the hotspot stops.
- Turn it on or off with the **Flash power light while on** switch in the Tools tab, and press **Test** to watch it flash for 6 seconds. From a terminal, use `sudo rpi500-helper led on` or `led off`.

**Local AI (F5).** This is a small AI chat that runs on the Pi itself using Ollama, a free engine for running AI models locally. Nothing you type leaves the Pi, and after the one-time model download it needs no internet, so it works at the hotspot too.
- **The AI switch** starts and stops the engine. Off means it uses no memory or CPU, which is good on battery. The model also unloads itself after 5 idle minutes.
- **Models** that suit a Pi 500+ with 16 GB:

  | Model | Size | Notes |
  |---|---|---|
  | `qwen2.5:1.5b` | about 1 GB | Fastest answers |
  | `llama3.2:3b` | about 2 GB | The default. A good balance of speed and smarts |
  | `gemma3:4b` | about 3.3 GB | Smarter, a bit slower |
  | `qwen2.5:7b` | about 4.7 GB | The smartest, but slow: a few words a second |

  With 16 GB you can keep several downloaded and switch between them. To add one, pick it in the Model list and press **⬇ Download** while the Pi has internet.
- **Chatting:** type below and press **Enter**. **Esc** stops an answer partway, and **New chat** clears the conversation. Each answer shows its speed in tokens per second.
- **Limits:** these tiny models are handy for quick questions, explanations and drafting. They're much less knowledgeable than big online AIs and can be confidently wrong, so double-check anything important. While answering, the AI uses the CPU heavily, so the Pi warms up and drains a battery faster.
- **Needs** the 64-bit Raspberry Pi OS. The installer sets everything up if the Pi is online (skip with `SKIP_AI=1`, or choose a model with `AI_MODEL=gemma3:4b`). Otherwise, flip the AI switch later to install it.

**Which Wi-Fi adapter.** Plugged in a USB Wi-Fi adapter with a better antenna? Pick it in the **Adapter** drop-down in the Tools tab's hotspot box (also on the web page's Hotspot tab), and the hotspot runs on it. If the hotspot is on, it moves over in a few seconds. The built-in Wi-Fi is then free to join your own network at the same time. The choice is remembered for the automatic hotspot at boot. If the adapter is unplugged or won't start, the built-in Wi-Fi takes over, so you're never locked out. From a terminal, `sudo rpi500-helper ap-adapter` lists the adapters, and `sudo rpi500-helper ap-adapter ADDRESS` picks one.

**2.4 GHz or 5 GHz.** The **Wi-Fi band** switch in the Tools tab's hotspot box picks the band. It's also available from a terminal with `sudo rpi500-helper ap-band 2.4` or `5`.

| | 2.4 GHz (default) | 5 GHz |
|---|---|---|
| Range | Longest, and goes through walls better | Shorter, best in the same room |
| Speed | Slower, and busy where there's lots of Wi-Fi | Noticeably faster |
| Devices | Every phone, laptop and gadget | Most modern devices. Some older or cheap ones can't see it |

If the hotspot is running, switching restarts it and connected devices rejoin after a few seconds. Your choice is remembered, including for the automatic hotspot at boot. If 5 GHz ever won't start, because of local Wi-Fi rules or the chip refusing, the Pi falls back to 2.4 GHz by itself, so you're never locked out. The line under the switch shows the band and channel actually in use.

**How many people?** Roughly 8–10 devices at once on the built-in Wi-Fi. That limit comes from the chip's own software, so test yours by watching the 👥 counter as people join. Everyone also shares the Wi-Fi speed, so a handful browsing The Shelf is comfortable, while many big downloads at once will be slow.

**Phones keep their mobile data.** The hotspot has no internet of its own, and normally a phone on Wi-Fi sends everything over it, so apps like Teams go quiet while you're listening to The Shelf. The **Phones keep their mobile data** switch in the Tools tab (on from the start) makes the hotspot hand out an address but no route to the internet and no DNS server. Phones then use Wi-Fi only for the Pi and The Shelf, and their own mobile data for everything else. Turn it off only when the Pi itself is online (for example by Ethernet) and you want to share that. Changing it restarts the hotspot. If a phone still acts offline, forget the network and join again. On Android, answer **Yes** to *Stay connected?* and tick *Don't ask again*. From a terminal: `sudo rpi500-helper ap-data keep` or `share`.

**Your own name and password.** Press **✏ Change** next to the network name in the Tools tab, type a new name (1–32 characters) and password (8–63), and press Enter. The QR code updates, and the automatic hotspot at boot uses the new name. If the hotspot is on it restarts, and everyone joins again with the new password. **Back to default** returns to RPI500-OPEN / fifty-seven57, as does `sudo rpi500-helper ap-set --default`.

**The hotspot address.** `192.168.1.250` is on the same range many home routers use. That's fine while the hotspot is the Pi's only network. If the Pi is also on a home network that uses `192.168.1.x`, devices may have trouble reaching it, and the app shows a warning. People join RPI500-OPEN and open `http://192.168.1.250:8080/` to reach The Shelf (its usual port). If you set The Shelf up on port 80 instead, the Tools tab notices and shows `http://192.168.1.250/`.

**Coming home.** Once the hotspot is on, the Pi won't hop back onto your home Wi-Fi by itself. Press Ctrl+H (Stop hotspot) and it reconnects.

**Security.** The hotspot password is shared with everyone you hand it to, and anyone on the hotspot can reach VNC. VNC still asks for your Pi username and password, so keep that password a strong one. Only devices signed in to your own Tailscale account can reach the Pi over Tailscale.

**Update everything (Ctrl+U).** One button in the Tools tab brings the whole Pi up to date: Raspberry Pi OS and every installed program (Tailscale included), the firmware, the local AI engine, **The Shelf** (newest version from GitHub; your pictures, music, notes and other files are kept, and it restarts) and this Task Manager itself (only if GitHub has a newer version). It also puts the newest Task Manager downloads in The Shelf's Programs section and deletes older copies there. It also removes old kernels and leftover packages, and any other edition of the Task Manager on the same Pi, so there's only one. A window shows each step live; closing it doesn't stop the update. It needs internet and takes 5–30 minutes, then asks you to restart if needed. From a terminal: `sudo rpi500-helper update start` (progress in `/var/log/rpi500-update.log`). Before anything else it checks the Pi's date and time and fixes it if it's wrong (a wrong date makes every download fail with *"Not live until …"* or *"is not signed"*). It tries the normal time servers first, then a web server's clock, which still works on networks that block time servers.

**Bluetooth stutters?** Wi-Fi and Bluetooth share one radio on a Pi. The **Built-in Wi-Fi** switch in the Bluetooth box turns off just the built-in Wi-Fi (a USB Wi-Fi adapter keeps working), and **keep off after restart** keeps it that way. From a terminal: `sudo rpi500-helper wifi-builtin off keep` / `on`.

**Devices can't join the hotspot?** If phones or other devices keep trying and never join, press **↻ Restart hotspot** under Stop hotspot on the Tools tab: the hotspot stops and starts again in a few seconds, without rebooting the Pi or stopping your other programs. The hotspot also keeps Wi-Fi power saving switched off, a common cause of this. If it keeps happening, run `sudo rpi500-helper ap-check` while devices can't join (before restarting anything) and look at, or send, what it prints: power saving, how many devices are joined, DHCP leases, and the Wi-Fi chip's recent messages.

**Date and time stay right by themselves.** A Pi has no clock battery, and a wrong date makes apt, GitHub and every download fail ("Not live until …", "is not signed", certificate errors). The Task Manager checks the clock at start-up and every 15 minutes (`rpi500-clock.timer`): it tries the normal time servers, then reads the time from a web server, which also works on networks that block time servers. Installing, updating and **Check for app update** fix the clock first too. By hand: `sudo rpi500-helper clock-fix`; to turn the automatic check off: `sudo rpi500-helper clock-auto off`.

**Check for app update.** Under Update everything, the Tools tab shows the installed version. **🔄 Check for app update** asks GitHub for the newest version and, if there's a newer one, installs just the Task Manager (about a minute, settings kept, nothing else on the Pi is touched). From a terminal: `sudo rpi500-helper update start app`.

**Full speed that stays on.** Tick **Keep Full speed after restarts** under the CPU modes. The Pi switches to Full speed now and again at every start-up. Picking Battery saver or Balanced unticks it. From a terminal: `sudo rpi500-helper gov-keep on` / `off`.

**Your username** is shown in the top bar (👤), next to the Pi's address.

**Use it from a phone or PC (web page).** Flip **Web page** on in the Tools tab. The first time, it asks you to choose a password (6+ characters) for the web page's controls. The line under the switch then shows the address, e.g. `http://192.168.1.20:8090` (on the hotspot: `http://192.168.1.250:8090`). Open it in any browser on the same network: anyone can see the gauges, processes and network lights, and after **Log in** you get the hotspot, who's connected, the visitor log, ending programs, Bluetooth, CPU mode, overclock, stability test, Tailscale and reboot. It keeps running when the Task Manager window is closed, and after reboots, until you switch it off. **🔑 Password** changes the password. The AI chat, Wi-Fi band switch and graphics boost stay on the Pi. Install options: `sudo WEB_PASSWORD=... bash install.sh` turns it on straight away, `WEB_PORT=` picks another port. From a terminal: `sudo rpi500-helper web on` / `off`. Pick a password that's different from the hotspot password, since everyone on the hotspot knows that one.

**Reach the Pi from anywhere (Tailscale).** VNC only works on the same network as the Pi. Tailscale is a free private network (a "VPN") that links your own devices together wherever they are, with nothing to set up on your router.
1. Flip the **Tailscale** switch in the Tools tab. The first time, it asks to download Tailscale (about 30 MB, needs internet).
2. A sign-in window shows a QR code. Scan it with your phone, or press **Open on this Pi**, and sign in with a Google, Microsoft, Apple or GitHub account. The free plan covers up to 100 devices.
3. Install the Tailscale app on your phone or PC and sign in with the **same** account.
4. The Tools tab now shows the Pi's Tailscale address (starts with `100.`). Point your VNC viewer at that address, port 5900, from anywhere. SSH and The Shelf work at that address too.

Switching it off disconnects the Pi from Tailscale; switching it on again reconnects without signing in again. To set it up during install with no sign-in window, create an auth key in the Tailscale admin page and run `sudo TAILSCALE_AUTHKEY=tskey-... bash install.sh`. From a terminal: `sudo rpi500-helper vpn up`, `vpn down`, or `vpn logout`. While the Pi is running its own hotspot it has no internet, so Tailscale can't connect until it's back on a normal network.

**Global shortcuts.** The installer sets up Ctrl+Shift+Esc and Ctrl+Alt+B for whichever desktop your Pi uses: labwc (current Raspberry Pi OS), Wayfire, or the older X11/Openbox desktop. The installer also replaces the older Ctrl+Alt+B (Bluetooth rescue) from earlier versions. If they ever stop working, for example after switching desktops in raspi-config, run this in the rpi500-taskmgr folder, then log out and back in:

```
sudo bash setup-shortcuts.sh
```

## Files

| File | Goes to | Role |
|---|---|---|
| `rpi500_taskmgr.py` | `/opt/rpi500-taskmgr/` | The app (Python + Tk) |
| `rpi500-helper` | `/usr/local/bin/` | Small root-only script for the privileged buttons |
| `rpi500_web.py` + `web/index.html` | `/opt/rpi500-taskmgr/` | The web page for phones and PCs (`rpi500-web.service`, off until switched on) |
| `rpi500-fallback-ap` + `.service` | `/usr/local/sbin/`, systemd | Starts the hotspot at boot when offline |
| `/etc/rpi500-taskmgr.conf` | (created) | Hotspot name/password (`AP_SSID`, `AP_PASS`), band (`AP_BAND`), chosen adapter (`AP_ADAPTER`), mobile-data setting (`AP_SHARE`) and power-light setting (`LED_BLINK`) |
| `setup-shortcuts.sh` | (run from the folder) | Adds the global shortcuts for labwc, Wayfire or Openbox |
| `90-rpi500-led` | `/etc/NetworkManager/dispatcher.d/` | Flashes the power light while the hotspot is up |
