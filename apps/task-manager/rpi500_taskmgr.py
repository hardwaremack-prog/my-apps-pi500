#!/usr/bin/env python3
"""
RPi500+ Task Manager
A Windows-Task-Manager-style dashboard for Raspberry Pi OS (Bookworm / Trixie).
Built for the Raspberry Pi 500+ (16 GB), works on any Pi 4 / Pi 5 / Pi 400 / Pi 500.

Tabs
  F1 Overview   - gauges, per-core CPU, power / voltage / throttling lights
  F2 Processes  - sortable list, filter, end task / force kill
  F3 Network    - link / RX / TX lights per interface, speeds, hotspot clients
  F4 Tools      - clean memory, Bluetooth rescue & pairing, hotspot + QR,
                  CPU mode (battery saver), overclock presets, NVMe SSD full speed, VNC, startup
  F5 AI         - a small AI that runs on the Pi
  F6 Web servers - every program serving a web page, turn on / off
  F7 Time       - clock, time zone, internet time, time servers, real-time clock, taskbar clock layout
  F8 Apps       - one-click install / update of your apps and everyday apps, plus three little games
  F9 Pi settings - screen resolution / refresh rate / rotation / scale, dark mode, screen blanking, SSH
  F10 Power & lock - screen off / battery saver / lock when idle, lock now, shut-down timers, daily schedule, wake-up

Anything that needs root goes through /usr/local/bin/rpi500-helper,
which install.sh sets up (with a sudo rule so no password prompts).
"""
import os
import re
import csv
import json
import queue
import shlex
import signal
import select
import fcntl
import urllib.request
import webbrowser
import sys
import glob
import time
import shutil
import socket
import threading
import subprocess
from collections import deque

import tkinter as tk
from tkinter import ttk, messagebox

try:
    import psutil
except ImportError:
    sys.stderr.write("psutil is missing. Install it with:  sudo apt install python3-psutil\n")
    sys.exit(1)

try:
    import qrcode  # optional: draws the "join my Wi-Fi" QR code
except Exception:
    qrcode = None

# ---------------------------------------------------------------- settings
APP_NAME = "RPi500+ Task Manager"
VERSION = "1.0"
GITHUB_REPO = "hardwaremack-prog/Pi-Task-Manager-HotSpot"
GITHUB_PAGE = f"https://github.com/{GITHUB_REPO}/tree/main/rpi500-taskmgr"
REMOTE_VERSION_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/rpi500-taskmgr/VERSION"
# The first part sets the clock from a web server's Date header (plain http works while the date is wrong;
# the https one only reads the time and skips the certificate check, for networks that block plain http),
# so the install works even on a Pi whose date is off. The download itself is still checked normally.
CLOCK_CMD = (r"""d=$( (curl -sI -m 6 http://deb.debian.org; curl -skI -m 6 https://github.com) | tr -d '\r' """
             r"""| sed -n 's/^[Dd]ate: //p' | head -1); """
             r"""[ -n "$d" ] && sudo date -s "$d" >/dev/null""")
INSTALL_CMD = (f"{CLOCK_CMD}; curl -fsSL https://raw.githubusercontent.com/{GITHUB_REPO}/main/rpi500-taskmgr/get.sh"
               " | sudo bash")
HELPER = "/usr/local/bin/rpi500-helper"
LAUNCHER = "/usr/local/bin/rpi500-taskmgr"
AP_CON = "RPI500-OPEN"            # NetworkManager's name for the hotspot profile (never changes)
AP_SSID_DEFAULT = "RPI500-OPEN"   # Wi-Fi name and password; can be changed in the Tools tab
AP_PASS_DEFAULT = "fifty-seven57"
AP_SSID, AP_PASS = AP_SSID_DEFAULT, AP_PASS_DEFAULT
AP_IP = "192.168.1.250"
SHELF_URL = f"http://{AP_IP}:8080/"   # The Shelf's usual address on the hotspot (see shelf_url)
VISITOR_LOG = "RPI500-OPEN visitor log.csv"   # kept on the Desktop
LIVE_REPORT = "RPI500-OPEN visitors - latest.txt"   # auto-saved report, kept current
LED_CONF = "/etc/rpi500-taskmgr.conf"
UPDATE_LOG = "/var/log/rpi500-update.log"      # written by "rpi500-helper update", readable by everyone
UPDATE_STATE = "/run/rpi500-update.state"      # running|done|failed  start  end  reboot-needed
WEB_UNIT = "/etc/systemd/system/rpi500-web.service"
WEB_SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpi500_web.py")
WEB_PASSWORD_FILE = os.path.expanduser("~/.config/rpi500-taskmgr/web-password.json")
OLLAMA = "http://127.0.0.1:11434"
RAM_GB = psutil.virtual_memory().total / 1024 ** 3
if RAM_GB >= 7:   # 8 or 16 GB, e.g. Pi 500+: room for much smarter models
    AI_SUGGESTED = [
        ("qwen2.5:1.5b", "Fastest, about 1 GB"),
        ("llama3.2:3b", "Balanced, about 2 GB"),
        ("gemma3:4b", "Smarter, about 3.3 GB"),
        ("qwen2.5:7b", "Smartest, about 4.7 GB, slow"),
    ]
    AI_DEFAULT = "llama3.2:3b"
else:             # 4 GB, e.g. Pi 400
    AI_SUGGESTED = [
        ("qwen2.5:0.5b", "Fastest, about 400 MB"),
        ("gemma3:1b", "Balanced, about 800 MB"),
        ("llama3.2:1b", "Smartest of the three, about 1.3 GB"),
    ]
    AI_DEFAULT = "qwen2.5:0.5b"
AI_SYSTEM = ("You are a friendly, helpful assistant running entirely offline on a Raspberry Pi. "
             "Keep answers short and clear unless asked for detail.")
SETTINGS_FILE = os.path.expanduser("~/.config/rpi500-taskmgr/settings.json")
AUTOSTART_FILE = os.path.expanduser("~/.config/autostart/rpi500-taskmgr.desktop")
CFG_PATH = "/boot/firmware/config.txt" if os.path.exists("/boot/firmware/config.txt") else "/boot/config.txt"
OC_BEGIN = "# >>> rpi500-taskmgr overclock >>>"
OC_END = "# <<< rpi500-taskmgr overclock <<<"

C = dict(
    bg="#14171c", panel="#1d2229", panel2="#262d36", fg="#e8ebf0", dim="#8b95a3",
    accent="#4fb3ff", green="#3ddc84", amber="#ffb020", red="#ff4d5a", off="#39414c",
    grid="#2c333d",
)
FAM = "DejaVu Sans"
FONT = (FAM, 10)
FONT_S = (FAM, 9)
FONT_B = (FAM, 10, "bold")
FONT_H = (FAM, 13, "bold")


# ---------------------------------------------------------------- helpers
def run(cmd, timeout=8):
    """Run a command, return (returncode, combined output)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]}: timed out"
    except Exception as e:  # noqa
        return 1, str(e)


def installed_version():
    """The version that's installed (the VERSION file the installer copies next to the app)."""
    for f in ("/opt/rpi500-taskmgr/VERSION", os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")):
        try:
            with open(f) as fh:
                v = fh.read().strip()
            if v:
                return v
        except OSError:
            pass
    return VERSION


def version_key(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


CLOCK_WRONG = "clock"   # remote_version()'s reason when the Pi's date is off


def clock_error(msg):
    """True when a download failed because the Pi's date is wrong (its certificate check fails)."""
    return any(t in msg for t in ("not yet valid", "certificate has expired", "CERTIFICATE_VERIFY_FAILED"))


def remote_version():
    """(version, None) from GitHub, or (None, a plain-English reason)."""
    try:
        req = urllib.request.Request(f"{REMOTE_VERSION_URL}?t={int(time.time())}", headers={"Cache-Control": "no-cache",
                                                                  "User-Agent": "rpi500-taskmgr"})
        with urllib.request.urlopen(req, timeout=12) as r:
            v = r.read(64).decode("ascii", "replace").strip()
        if not re.fullmatch(r"[\d.]+", v):
            return None, "GitHub sent back something that isn't a version number."
        return v, None
    except Exception as e:  # noqa
        msg = str(e)
        if clock_error(msg):
            return None, CLOCK_WRONG
        return None, f"Couldn't reach GitHub. Is the Pi online (not just on its own hotspot)?\n\n({msg})"


def run_helper(*args, timeout=120):
    """Run a privileged action through the root helper."""
    if not os.path.exists(HELPER):
        return 1, "The root helper isn't installed yet. Run:  sudo bash install.sh"
    rc, out = run(["sudo", "-n", HELPER, *args], timeout)
    if rc != 0 and ("password" in out or "terminal is required" in out):
        rc, out = run(["pkexec", HELPER, *args], timeout)
    return rc, out


HAS_VCGEN = shutil.which("vcgencmd") is not None


def vcgen(*args):
    if not HAS_VCGEN:
        return ""
    rc, out = run(["vcgencmd", *args], 3)
    return out if rc == 0 else ""


def read_file(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def fmt_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def fmt_pair(used, total):
    """Compact 'used / total' for gauge captions, e.g. '3.1 / 16 GB' or '480 / 512 MB'."""
    gb = 1024 ** 3
    if total >= gb:
        t = total / gb
        return f"{used / gb:.1f} / {t:.0f} GB" if t >= 10 else f"{used / gb:.1f} / {t:.1f} GB"
    return f"{used / 1024 ** 2:.0f} / {total / 1024 ** 2:.0f} MB"


def fmt_rate(bps):
    return fmt_bytes(bps) + "/s"


def fmt_uptime(sec):
    sec = int(sec)
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m, _ = divmod(sec, 60)
    return (f"{d}d " if d else "") + f"{h}h {m:02d}m"


# ---------------------------------------------------------------- hardware profile
MODEL_NAME = read_file("/proc/device-tree/model").replace("\x00", "")
IS_PI5 = "bcm2712" in read_file("/proc/device-tree/compatible").replace("\x00", " ")   # Pi 5 / 500 / 500+
IS_500 = "500" in MODEL_NAME
OC_PRESETS = ([("stock", "Stock\n2.4 GHz", "stock 2.4 GHz"), ("2600", "Stage 1\n2.6 GHz", "Stage 1 (2.6 GHz)"),
               ("2800", "Stage 2\n2.8 GHz", "Stage 2 (2.8 GHz)"), ("3000", "Stage 3\n3.0 GHz", "Stage 3 (3.0 GHz)")]
              if IS_PI5 else
              [("stock", "Stock\nnormal", "stock speed"), ("1900", "Stage 1\n1.9 GHz", "Stage 1 (1.9 GHz)"),
               ("2000", "Stage 2\n2.0 GHz", "Stage 2 (2.0 GHz)"), ("2147", "Stage 3\n2.15 GHz", "Stage 3 (2.15 GHz)")])
OC_STAGE = {p: i for i, (p, _, _) in enumerate(OC_PRESETS)}   # "2600" -> 1, ... (stock -> 0)


def read_be_u32(path):
    try:
        with open(path, "rb") as f:
            b = f.read(4)
        return int.from_bytes(b, "big") if len(b) == 4 else None
    except OSError:
        return None


def pmic_power():
    """Pi 5-class boards: (input volts, estimated watts) from the power chip, or (None, None).
    Watts = sum of the measured rails, scaled by the calibration from github.com/jfikar/RPi5-power
    to include what the chip doesn't measure (USB, SSD)."""
    out = vcgen("pmic_read_adc")
    cur, vol = {}, {}
    for line in out.splitlines():
        m = re.match(r"\s*(\S+)_([AV])\s+(?:current|volt)\(\d+\)=([\d.]+)", line)
        if m:
            (cur if m.group(2) == "A" else vol)[m.group(1)] = float(m.group(3))
    vin = vol.get("EXT5V")
    raw = sum(cur[n] * vol[n] for n in cur if n in vol)
    return vin, (raw * 1.1451 + 0.5879 if cur else None)


def cpu_temp():
    try:
        temps = getattr(psutil, "sensors_temperatures", lambda: {})()
        for key in ("cpu_thermal", "cpu-thermal", "coretemp"):
            if temps.get(key):
                return temps[key][0].current
    except Exception:
        pass
    raw = read_file("/sys/class/thermal/thermal_zone0/temp")
    return int(raw) / 1000 if raw.isdigit() else None


def ipv4_addrs():
    out = []
    for nic, addrs in psutil.net_if_addrs().items():
        if nic == "lo":
            continue
        for a in addrs:
            if a.family == socket.AF_INET:
                out.append((nic, a.address))
    return out


def read_oc():
    txt = read_file(CFG_PATH)
    m = re.search(re.escape(OC_BEGIN) + r"(.*?)" + re.escape(OC_END), txt, re.S)
    if m:
        f = re.search(r"arm_freq=(\d+)", m.group(1))
        if not f:
            return "Overclocked"
        st = OC_STAGE.get(f.group(1))
        return (f"Stage {st}, " if st else "") + f"{f.group(1)} MHz (overclocked)"
    if re.search(r"^\s*arm_freq\s*=", txt, re.M):
        return "Custom (set by hand in config.txt)"
    return "Stock"


def read_oc_prof():
    """The overclock preset config.txt is set to ("stock", "2600", ...), or None for a custom speed."""
    txt = read_file(CFG_PATH)
    m = re.search(re.escape(OC_BEGIN) + r"(.*?)" + re.escape(OC_END), txt, re.S)
    if m:
        f = re.search(r"arm_freq=(\d+)", m.group(1))
        return f.group(1) if f and f.group(1) in OC_STAGE else None
    return None if re.search(r"^\s*arm_freq\s*=", txt, re.M) else "stock"


GPU_BEGIN = OC_BEGIN.replace("overclock", "graphics boost")
GPU_END = OC_END.replace("overclock", "graphics boost")
STABILITY_MARK = os.path.expanduser("~/.config/rpi500-taskmgr/stability-running.json")
GFX_MARK = os.path.expanduser("~/.config/rpi500-taskmgr/graphics-test-running.json")
GFX_SCORES = os.path.expanduser("~/.config/rpi500-taskmgr/graphics-scores.json")


def read_gpu_boost():
    """Graphics boost stage: 0 = off, 1, 2 or 3."""
    m = re.search(re.escape(GPU_BEGIN) + r"(.*?)" + re.escape(GPU_END), read_file(CFG_PATH), re.S)
    if not m:
        return 0
    f = re.search(r"gpu_freq=(\d+)", m.group(1))
    mhz = int(f.group(1)) if f else 0
    return 3 if mhz >= GPU_BOOST_MHZ[3] else 2 if mhz >= GPU_BOOST_MHZ[2] else 1


GPU_BOOST_MHZ = (910, 1000, 1100, 1150) if IS_PI5 else (500, 600, 700, 750)   # graphics speed: off, stage 1, 2, 3
GPU_LEVEL_TEXT = {0: "", 1: " · graphics stage 1", 2: " · graphics stage 2", 3: " · graphics stage 3"}


def read_cpu_keep():
    """Mirrors the helper: Full speed is kept after restarts when CPU_KEEP=performance is set."""
    return bool(re.search(r"^CPU_KEEP=performance$", read_file(LED_CONF), re.M))


def read_oc_extra(stage):
    """Is the optional extra voltage ticked for this CPU stage (2 or 3)?"""
    return bool(re.search(rf"^OC_EXTRA_{stage}=1$", read_file(LED_CONF), re.M))


# ---------------------------------------------------------------- NVMe SSD at full speed (PCIe Gen 3)
# The helper's "nvme on" tests Gen 3 for one restart (tryboot) and keeps it only if the SSD works without errors.
SYSFS = "/sys"
TRYBOOT_FLAG = "/proc/device-tree/chosen/bootloader/tryboot"   # 1 while the Pi runs that one-time test boot
NVME_BEGIN = OC_BEGIN.replace("overclock", "nvme full speed")


def conf_get(key):
    """A setting the root helper keeps in /etc/rpi500-taskmgr.conf ('' when it isn't set)."""
    found = re.findall(rf"^{re.escape(key)}=(.*)$", read_file(LED_CONF), re.M)
    return found[-1].strip() if found else ""


def nvme_can_test():
    """Mirrors the helper's tryboot_ok: the bootloader can do a one-time test boot, and tryboot.txt is ours to use."""
    d = os.path.dirname(CFG_PATH)
    if not os.path.exists(TRYBOOT_FLAG) or re.search(r"^\s*tryboot_a_b=1", read_file(f"{d}/autoboot.txt"), re.M):
        return False
    return not os.path.exists(f"{d}/tryboot.txt") or NVME_BEGIN in read_file(f"{d}/tryboot.txt").splitlines()


def pcie_gen(path):
    """PCIe generation from a link-speed file ('8.0 GT/s PCIe' -> 3), 0 when unknown."""
    m = re.match(r"\s*([\d.]+)\s*GT/s", read_file(path))
    return {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5}.get(float(m.group(1)), 0) if m else 0


def nvme_status():
    """The NVMe SSD, its PCIe link and the full-speed setting. None on boards with no PCIe slot (Pi 4 / 400)."""
    if not IS_PI5:
        return None
    s = {"present": False, "gen": 0, "max_gen": 0, "model": "", "size": 0}
    for c in sorted(glob.glob(f"{SYSFS}/class/nvme/nvme*")):
        gen = pcie_gen(f"{c}/device/current_link_speed")
        if not gen:
            continue
        size = read_file(f"{SYSFS}/block/{os.path.basename(c)}n1/size", "0")
        s.update(present=True, gen=gen, max_gen=pcie_gen(f"{c}/device/max_link_speed"),
                 model=" ".join(read_file(f"{c}/model").split()), size=int(size) * 512 if size.isdigit() else 0)
        break
    found = re.findall(r"^[ \t]*dtparam[ \t]*=.*pciex1_gen=(\d)", read_file(CFG_PATH), re.M)
    s["cfg_gen"] = int(found[-1]) if found else 2      # what config.txt asks for (Gen 2 is the Pi's default)
    s["trial"] = conf_get("NVME_TRIAL")                 # "armed" = restarting into the test, "booted" = testing
    s["testing"] = read_be_u32(TRYBOOT_FLAG) == 1
    s["speeds"] = {g: conf_get(f"NVME_SPEED_G{g}") for g in (2, 3) if conf_get(f"NVME_SPEED_G{g}").isdigit()}
    r = conf_get("NVME_RESULT").split()                 # how the last test went: code, time, number
    s["result"] = (r[0], r[1], r[2] if len(r) > 2 else "0") if len(r) >= 2 else None
    return s


def nvme_view(s):
    """What the NVMe box shows: (light colour, short status, a sentence about it, switch on, switch usable).
    The status is short so the box fits under Bluetooth; the sentence goes to the log and the web page."""
    if not s or not s["present"]:
        return (None, "no SSD found", "No NVMe SSD found. Fit one in the M.2 slot (or on an M.2 HAT) to use this.",
                False, False)
    gen, cfg, top, sp = s["gen"], s["cfg_gen"], s["max_gen"], s["speeds"]
    speed = f" · {sp[gen]} MB/s" if gen in sp else ""   # from the last speed test at this speed
    if s["trial"] and s["testing"]:
        return (C["amber"], f"Gen {gen} · testing…", "The Pi is testing full speed. Keep it on for about a minute: "
                "you'll get a message when it's done.", True, False)
    if s["trial"]:
        return (C["amber"], "restarting to test…", "The Pi is restarting once at full speed to test it.", True, False)
    if top and top < 3:
        return (None, f"Gen {gen} · SSD's top speed", f"This SSD tops out at PCIe Gen {top}, so full speed can't "
                "make it any faster.", cfg >= 3, cfg >= 3)
    if cfg >= 3 and gen >= 3:
        return (C["green"], f"Gen {gen}" + (speed or " · full speed"),
                "Full speed: the SSD runs at PCIe Gen 3, about twice as fast as normal.", True, True)
    if cfg >= 3:
        return (C["amber"], f"Gen {gen} · restart to apply",
                "Full speed is set. Restart the Pi to switch the SSD to PCIe Gen 3.", True, True)
    if gen >= 3:
        return (C["amber"], f"Gen {gen} · off after restart",
                "Full speed is off. The SSD goes back to normal speed (PCIe Gen 2) after a restart.", False, True)
    return (None, f"Gen {gen}" + (speed or " · normal speed"), "Normal speed (PCIe Gen 2). Full speed is about twice "
            "as fast: switching it on restarts the Pi once to test it.", False, True)


def nvme_result_text(s):
    """(good news?, title, message) about the last full-speed test, or None."""
    r = s.get("result") if s else None
    if not r:
        return None
    code, val, before = r[0], r[2], s["speeds"].get(2)
    if code == "kept":
        speed = (f"\n\nRead speed: {before} MB/s before, {val} MB/s now." if before and val != "0" else
                 f"\n\nRead speed: {val} MB/s." if val != "0" else "")
        return (True, "NVMe full speed is on",
                "Full speed passed its test. The SSD now runs at PCIe Gen 3 (up to about twice as fast) and "
                "stays that way after restarts." + speed)
    if code == "failed":
        return (False, "Full speed didn't work",
                "The Pi didn't start properly at full speed, so it went back to normal speed. Nothing was changed."
                "\n\nSome boards and SSDs aren't reliable at PCIe Gen 3. Your SSD is fine at normal speed.")
    if code == "unfinished":
        return (False, "The full-speed test didn't finish",
                "The Pi restarted or froze during the test, so it's back at normal speed and nothing was changed."
                "\n\nYou can switch full speed on again to retry. If it freezes again, keep normal speed.")
    if code == "errors":
        return (False, "Full speed wasn't reliable",
                f"At full speed the SSD's connection reported {val} error{'' if val == '1' else 's'}, so it isn't "
                "reliable on this Pi. It's back at normal speed and nothing was changed.")
    if code == "lost":
        return (False, "Full speed didn't work",
                "At full speed the Pi couldn't find the SSD at all, so it went back to normal speed. "
                "Nothing was changed.")
    if code == "nogain":
        return (True, "Full speed made no difference",
                f"Your SSD stayed at PCIe Gen {val} even when the Pi asked for Gen 3, so there's nothing to gain. "
                "Nothing was changed.")
    return None


def listening_ports():
    try:
        return {c.laddr.port for c in psutil.net_connections("inet") if c.status == psutil.CONN_LISTEN}
    except Exception:
        return set()


_wifi_info = {}


def wifi_adapters():
    """Every Wi-Fi adapter in the Pi, built-in first: dev, mac, usb, ap (can run a hotspot), label.
    mac is the adapter's own hardware address, so a choice sticks even if wlan0 and wlan1 swap places."""
    out = []
    for path in sorted(glob.glob("/sys/class/net/*/phy80211")):
        base = os.path.dirname(path)
        dev = os.path.basename(base)
        mac = read_file(path + "/macaddress").strip().lower()
        if (dev, mac) not in _wifi_info:
            usb = re.search(r"/usb\d", os.path.realpath(base + "/device")) is not None
            _, info = run(["iw", "phy", read_file(path + "/name").strip(), "info"], 3)
            can_ap = "Supported interface modes" not in info or re.search(r"^\s*\* AP$", info, re.M) is not None
            maker = ""
            if usb:
                _, props = run(["udevadm", "info", "-q", "property", "-p", base], 3)
                m = re.search(r"^ID_VENDOR_FROM_DATABASE=(.+)$", props, re.M)
                maker = " ".join(m.group(1).split()[:2])[:18] if m else ""
            label = f"USB{' ' + maker if maker else ' adapter'} ({dev})" if usb else f"Built-in ({dev})"
            _wifi_info[dev, mac] = dict(dev=dev, mac=mac, usb=usb, ap=can_ap, label=label)
        out.append(_wifi_info[dev, mac])
    return sorted(out, key=lambda a: (a["usb"], a["dev"]))


def wifi_state(active):
    """What each adapter is doing. active: the output of nmcli -t -f NAME,DEVICE con show --active."""
    ads = wifi_adapters()
    want = (re.findall(r"^AP_ADAPTER=(.*)$", read_file(LED_CONF), re.M) or [""])[-1].strip()
    pick = next((a for a in ads if a["mac"] == want), None)
    live = next((ln.split(":", 1)[1] for ln in active.splitlines() if ln.startswith(AP_CON + ":")), "")
    joined = {}
    for a in ads:
        if a["dev"] == live:
            continue
        _, out = run(["iw", "dev", a["dev"], "link"], 3)
        m = re.search(r"SSID: (.+)", out)
        if m:
            s = re.search(r"signal: (-?\d+) dBm", out)
            joined[a["dev"]] = {"ssid": m.group(1).strip(), "signal": int(s.group(1)) if s else None}
    chosen = pick or (ads[0] if ads else None)
    dev = live or (chosen["dev"] if chosen else "wlan0")
    # The hotspot's own address range is also a very common home one; two networks on it at once get mixed up.
    clash = ""
    if live:
        net = AP_IP.rsplit(".", 1)[0] + "."
        clash = next((n for n, al in psutil.net_if_addrs().items() if n != live and not n.startswith(("lo", "docker"))
                      for x in al if x.family == socket.AF_INET and x.address.startswith(net)), "")
    return {"adapters": ads, "ap_adapter": chosen["mac"] if chosen else "", "ap_missing": bool(want and not pick),
            "ap_dev": dev, "ap_live": live, "ap_clash": clash, "joined": joined}


def hotspot_clients(dev="wlan0"):
    """Devices joined to the hotspot, as dicts: mac, ip, name, signal, rx, tx, secs.
    Uses the Wi-Fi chip's own station list (exact join/leave), plus DHCP leases for names."""
    leases = {}
    for path in glob.glob("/var/lib/NetworkManager/dnsmasq-*.leases"):
        for line in read_file(path).splitlines():
            parts = line.split()
            if len(parts) >= 4:
                leases[parts[1].lower()] = (parts[2], "" if parts[3] == "*" else parts[3])
    neigh = {}
    _, out = run(["ip", "neigh", "show", "dev", dev], 3)
    for line in out.splitlines():
        parts = line.split()
        if parts and ":" not in parts[0] and "lladdr" in parts and parts[-1] not in ("FAILED", "INCOMPLETE"):
            neigh[parts[parts.index("lladdr") + 1].lower()] = parts[0]

    clients = []
    rc, out = run(["iw", "dev", dev, "station", "dump"], 3)
    if rc == 0:
        for block in re.split(r"^Station ", out, flags=re.M)[1:]:
            mac = block.split()[0].lower()

            def num(key, block=block):
                m = re.search(rf"^\s*{key}:\s*(-?\d+)", block, re.M)
                return int(m.group(1)) if m else None

            ip, name = leases.get(mac, ("", ""))
            clients.append(dict(mac=mac, ip=neigh.get(mac) or ip, name=name, signal=num("signal"),
                                rx=num("rx bytes") or 0, tx=num("tx bytes") or 0, secs=num("connected time")))
    else:  # no iw: fall back to the neighbour table
        for mac, ip in neigh.items():
            clients.append(dict(mac=mac, ip=ip, name=leases.get(mac, ("", ""))[1],
                                signal=None, rx=0, tx=0, secs=None))
    return clients


# ---------------------------------------------------------------- time & taskbar clock
CLOCK_PRESETS = (   # (what the taskbar shows, strftime format)
    ("12:45 PM", "%-I:%M %p"),
    ("12:45:30 PM", "%-I:%M:%S %p"),
    ("12:45  (24-hour)", "%R"),
    ("12:45:30  (24-hour)", "%T"),
    ("Wed 12:45 PM", "%a %-I:%M %p"),
    ("Wed Dec 23  12:45 PM", "%a %b %-d  %-I:%M %p"),
    ("12/23/2026  12:45 PM", "%m/%d/%Y  %-I:%M %p"),
    ("Wednesday, December 23  12:45 PM", "%A, %B %-d  %-I:%M %p"),
)
HOVER_PRESETS = (("Wednesday 12/23/26", "%A %x"), ("Wednesday, December 23, 2026", "%A, %B %-d, %Y"),
                 ("12/23/2026  EST (UTC-0500)", "%m/%d/%Y  %Z (UTC%z)"))
# Setting names the clock widget may use. The Raspberry Pi taskbar keeps them in its own plug-in, so the
# Task Manager reads which of these that plug-in really uses (see taskbar_clock_keys) and only writes those.
CLOCK_KEY_NAMES = {
    "time": ("ClockFmt", "clock_format", "time_format", "TimeFmt", "clock_fmt", "time_fmt", "format"),
    "hover": ("TooltipFmt", "tooltip_format", "date_format", "DateFmt", "tooltip_fmt", "date_fmt"),
    "bold": ("BoldFont", "bold_font", "bold"),
}
LX_PANEL_FILES = ("~/.config/lxpanel-pi/panels/panel", "~/.config/lxpanel/LXDE-pi/panels/panel")


def wf_panel_ini():
    """The Raspberry Pi taskbar's settings file (wf-panel-pi; older versions used ~/.config/wf-panel-pi.ini)."""
    new = os.path.expanduser("~/.config/wf-panel-pi/wf-panel-pi.ini")
    old = os.path.expanduser("~/.config/wf-panel-pi.ini")
    return old if os.path.exists(old) and not os.path.exists(new) else new


def taskbar_kind():
    """'wf' (Raspberry Pi taskbar on Wayland: labwc / Wayfire), 'lx' (older X11 desktop), or None."""
    if shutil.which("wf-panel-pi") or run(["pgrep", "-x", "wf-panel-pi"], 2)[0] == 0:
        return "wf"
    if any(os.path.exists(os.path.expanduser(p)) for p in LX_PANEL_FILES) or shutil.which("lxpanel-pi"):
        return "lx"
    return None


def taskbar_clock_keys():
    """{'time': name, 'hover': name, 'bold': name} that the taskbar's clock plug-in really reads.
    The names are compiled into the plug-in, so they're read from the plug-in's file."""
    found = {}
    libs = (glob.glob("/usr/lib/*/wf-panel-pi/libclock.so") + glob.glob("/usr/lib/wf-panel-pi/libclock.so")
            + glob.glob("/usr/lib/*/wf-panel-pi/*clock*.so"))
    words = set()
    for lib in libs[:3]:
        try:
            with open(lib, "rb") as f:
                data = f.read(8 * 1024 * 1024)
            words |= {w.decode() for w in re.findall(rb"(?<![\x21-\x7e])([A-Za-z_][A-Za-z0-9_]{2,30})(?=\x00)", data)}
        except OSError:
            pass
    for role, names in CLOCK_KEY_NAMES.items():
        hit = next((n for n in names if n in words), None)
        if hit:
            found[role] = hit
    return found, libs[:1]


def ini_get(path, section, key):
    sec = None
    for line in read_file(path).splitlines():
        t = line.strip()
        if t.startswith("[") and t.endswith("]"):
            sec = t[1:-1]
        elif sec == section and "=" in t and not t.startswith(("#", ";")):
            k, v = t.split("=", 1)
            if k.strip() == key:
                return v.strip()
    return None


def ini_set(path, section, values):
    """Set keys in one [section] of an ini file, keeping everything else (comments included) as it was.
    A value of None removes the key."""
    lines = read_file(path).splitlines()
    out, sec, done, i_end = [], None, set(), None
    for line in lines:
        t = line.strip()
        if t.startswith("[") and t.endswith("]"):
            if sec == section:
                i_end = len(out)
            sec = t[1:-1]
            out.append(line)
            continue
        if sec == section and "=" in t and not t.startswith(("#", ";")):
            k = t.split("=", 1)[0].strip()
            if k in values:
                if values[k] is not None and k not in done:
                    out.append(f"{k}={values[k]}")
                done.add(k)
                continue
        out.append(line)
    if sec == section:
        i_end = len(out)
    add = [f"{k}={v}" for k, v in values.items() if k not in done and v is not None]
    if add:
        if i_end is None:
            out += ([""] if out and out[-1].strip() else []) + [f"[{section}]"] + add
        else:
            while i_end > 0 and not out[i_end - 1].strip():
                i_end -= 1
            out[i_end:i_end] = add
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, path)   # the taskbar notices the change and redraws by itself


def lx_panel_file():
    for p in LX_PANEL_FILES:
        p = os.path.expanduser(p)
        if os.path.exists(p):
            return p
    return None


def taskbar_clock_read():
    """(kind, current time format, current hover format, bold or None, keys found, note)."""
    kind = taskbar_kind()
    if kind == "wf":
        keys, libs = taskbar_clock_keys()
        ini = wf_panel_ini()
        get = lambda role: ini_get(ini, "clock", keys[role]) if role in keys else None  # noqa: E731
        note = ("Raspberry Pi taskbar · settings: " + ", ".join(f"{r} = {k}" for r, k in keys.items())) if keys else \
            ("Raspberry Pi taskbar, but its clock's setting names weren't found in "
             f"{libs[0] if libs else 'its plug-in'}. Right-click the taskbar clock → Configure to change it there.")
        bold = get("bold")
        return kind, get("time"), get("hover"), (bold in ("true", "1")) if bold is not None else None, keys, note
    if kind == "lx":
        p = lx_panel_file()
        txt = read_file(p) if p else ""
        m = re.search(r"type=dclock.*?Config\s*\{(.*?)\}", txt, re.S)
        blk = m.group(1) if m else ""
        g = lambda k: (re.search(rf"^\s*{k}=(.*)$", blk, re.M) or [None, None])[1]  # noqa: E731
        keys = {"time": "ClockFmt", "hover": "TooltipFmt", "bold": "BoldFont"}
        return kind, g("ClockFmt"), g("TooltipFmt"), g("BoldFont") == "1", keys, "Older X11 taskbar (lxpanel)"
    return None, None, None, None, {}, "No Raspberry Pi taskbar found on this desktop."


def taskbar_clock_write(time_fmt, hover_fmt, bold=None):
    """Change the taskbar clock. Returns (ok, message)."""
    kind = taskbar_kind()
    if kind == "wf":
        keys, _ = taskbar_clock_keys()
        if "time" not in keys:
            return False, ("Couldn't find which setting the taskbar clock uses on this Pi. Right-click the clock "
                           "on the taskbar → Configure to change it there.")
        vals = {keys["time"]: time_fmt}
        if "hover" in keys and hover_fmt is not None:
            vals[keys["hover"]] = hover_fmt
        if "bold" in keys and bold is not None:
            vals[keys["bold"]] = "true" if bold else "false"
        ini_set(wf_panel_ini(), "clock", vals)
        return True, "Taskbar clock changed."
    if kind == "lx":
        p = lx_panel_file()
        if not p:
            src = "/etc/xdg/lxpanel-pi/panels/panel"
            if not os.path.exists(src):
                return False, "Couldn't find the taskbar's settings file."
            p = os.path.expanduser(LX_PANEL_FILES[0])
            os.makedirs(os.path.dirname(p), exist_ok=True)
            shutil.copy(src, p)
        txt = read_file(p)
        m = re.search(r"(type=dclock.*?Config\s*\{)(.*?)(\})", txt, re.S)
        if not m:
            return False, "The taskbar has no clock to change."
        blk = m.group(2)
        for k, v in (("ClockFmt", time_fmt), ("TooltipFmt", hover_fmt), ("BoldFont", None if bold is None else int(bold))):
            if v is None:
                continue
            if re.search(rf"^\s*{k}=", blk, re.M):
                blk = re.sub(rf"^(\s*){k}=.*$", lambda mm: f"{mm.group(1)}{k}={v}", blk, flags=re.M)
            else:
                blk = blk.rstrip() + f"\n    {k}={v}\n  "
        with open(p, "w") as f:
            f.write(txt[:m.start(2)] + blk + txt[m.end(2):])
        for cmd in (["lxpanelctl-pi", "refresh"], ["lxpanelctl", "restart"]):
            if shutil.which(cmd[0]):
                run(cmd, 5)
                break
        return True, "Taskbar clock changed."
    return False, "No Raspberry Pi taskbar found on this desktop."


def strftime_safe(fmt, t=None):
    try:
        return time.strftime(fmt, time.localtime(t)) if fmt else ""
    except (ValueError, TypeError):
        return "(that format doesn't work)"


def time_status():
    """Everything the Time tab shows, gathered off the main thread."""
    d = {}
    rc, out = run(["timedatectl", "show"], 4)
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k] = v
    _, out = run(["timedatectl", "show-timesync", "-p", "ServerName", "-p", "ServerAddress", "--value"], 4)
    vals = [v for v in out.splitlines() if v.strip()]
    d["server"] = vals[0] if vals else ""
    d["auto_check"] = run(["systemctl", "is-enabled", "rpi500-clock.timer"], 3)[1].strip() == "enabled"
    d["manual"] = os.path.exists("/etc/systemd/system/rpi500-clock.timer.manual")
    custom = read_file("/etc/systemd/timesyncd.conf.d/rpi500-taskmgr.conf")
    m = re.search(r"^NTP=(.*)$", custom, re.M)
    d["ntp_custom"] = m.group(1).strip() if m else ""
    rtc = "/sys/class/rtc/rtc0"
    if os.path.exists(rtc):
        d["rtc"] = f"{read_file(rtc + '/date').strip()} {read_file(rtc + '/time').strip()} UTC"
    d["rtc_charge"] = "rpi500-taskmgr clock battery" in read_file(CFG_PATH)
    if "zones" not in time_status.__dict__:
        _, out = run(["timedatectl", "list-timezones"], 6)
        time_status.zones = [z for z in out.splitlines() if z.strip()]
    d["zones"] = time_status.zones
    return d


def builtin_wifi_state():
    """(found, off, kept_off): the Pi's built-in Wi-Fi (not USB adapters), read from /sys and config.txt."""
    kept = "rpi500-taskmgr built-in wifi off" in read_file(CFG_PATH)
    for rk in glob.glob("/sys/class/rfkill/rfkill*"):
        if read_file(rk + "/type").strip() != "wlan":
            continue
        if "/usb" in os.path.realpath(rk + "/device"):
            continue
        return True, read_file(rk + "/soft").strip() == "1", kept
    return kept, kept, kept   # with the overlay on, the built-in Wi-Fi isn't there at all


# ---------------------------------------------------------------- Apps tab: one-click installs
GH = "https://github.com/CharlesPhillips3"
# (id, icon, name, what it does, repo, install command run inside the downloaded folder, open: url or command)
MY_APPS = (
    ("pisnip", "✂", "PiSnip", "Snipping Tool for the Pi: snip, draw on and save the screen.", "pisnip",
     "bash install.sh", "pisnip"),
    ("tessera", "▦", "Tessera Office", "Office suite: documents, sheets, slides, mail, notes and a web builder.",
     "tessera-office", "bash install.sh", "https://charlesphillips3.github.io/tessera-office/"),
    ("backup", "💾", "Pi Backup Manager", "Whole-Pi backups to the disk you choose, on a schedule.", "pi-backup-manager",
     "sudo bash install.sh", None),
    ("launchfix", "🚀", "Launch Fixer", "Stops the “Execute File” question on desktop shortcuts.",
     "raspberry-pi-launch-fixer", "bash install.sh", None),
    ("pulse", "📈", "Claude Pulse", "Dashboard for Claude: status, model speed and usage resets.", "claude-pulse",
     "bash install.sh", "http://localhost:8787/"),
    ("perfsec", "🔒", "Pi-Performance / Security", "Auto-lock, log in once, and Pi clock settings.",
     "pi-performance-security", "bash install.sh", None),
    ("startup", "⏻", "PiStartup", "See everything that starts with the Pi and switch it off or on.", "Pi-Startup",
     "bash install.sh", None),
    ("poddeck", "⬢", "PodDeck", "Web dashboard for Podman containers.", "Pi-PodDeck-GUI", "bash install.sh", None),
    ("piportal", "🖥", "PiPortal", "See and hear the Pi from any web browser.", "Remote-PI-HTML5", "./install.sh",
     "http://localhost:6090/"),
    ("shelf", "📚", "The Shelf", "Your own private SharePoint: files and pages on every device.", "the-shelf",
     "bash install.sh", "http://localhost:8080/"),
    ("ponlab", "⚡", "PON Lab", "AMI meter outage simulator.", "ponlab", "sudo ./install.sh", None),
    ("ethshare", "🔌", "Ethernet Share", "Share the Pi's internet out of its Ethernet port.", "eth-share",
     "mkdir -p ~/.local/share/applications && printf '[Desktop Entry]\\nType=Application\\nName=Ethernet Share\\n"
     "Exec=python3 %s/eth_share.py\\nIcon=network-wired\\nCategories=Network;\\n' \"$PWD\" "
     "> ~/.local/share/applications/eth-share.desktop && echo 'Added Ethernet Share to the menu (Internet).'",
     "python3 ~/Apps/eth-share/eth_share.py"),
    ("suite", "🗄", "Pi Server Suite", "Server Room hub plus the server apps you pick.", "pi-server-suite",
     "bash 'Install Pi Server Suite.sh'", None),
)
# (id, icon, name, what it does, apt package, program it adds)
APT_APPS = (
    ("vlc", "🎬", "VLC", "Plays almost any video or music file.", "vlc", "vlc"),
    ("gimp", "🎨", "GIMP", "Photo and picture editor.", "gimp", "gimp"),
    ("libreoffice", "📝", "LibreOffice", "Word processor, spreadsheets and presentations.", "libreoffice", "libreoffice"),
    ("firefox", "🦊", "Firefox", "Web browser.", "firefox", "firefox"),
    ("imager", "💿", "Raspberry Pi Imager", "Put Raspberry Pi OS (and more) on SD cards and SSDs.", "rpi-imager", "rpi-imager"),
    ("arduino", "♾", "Arduino IDE", "Write and upload programs to Arduino and ESP32 boards.", "arduino", "arduino"),
)
APPS_DIR = os.path.expanduser("~/Apps")


def app_installed(app_id, repo=None, prog=None):
    if prog and shutil.which(prog):
        return True
    return bool(repo) and os.path.isdir(os.path.join(APPS_DIR, repo))


def open_terminal(title, script_text):
    """Run a shell script in a terminal window, so installers can ask questions and show their progress."""
    d = os.path.expanduser("~/.cache/rpi500-taskmgr")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, re.sub(r"[^A-Za-z0-9_-]", "_", title) + ".sh")
    with open(path, "w") as f:
        f.write(script_text)
    for term, args in (("lxterminal", ["-t", title, "-e", f"bash {shlex.quote(path)}"]),
                       ("x-terminal-emulator", ["-e", "bash", path]), ("foot", ["-T", title, "bash", path]),
                       ("xterm", ["-T", title, "-e", "bash", path])):
        if shutil.which(term):
            subprocess.Popen([term] + args, start_new_session=True)
            return True
    return False


def repo_install_script(name, repo, cmd):
    url = f"{GH}/{repo}"
    return f"""#!/bin/bash
# {name}: download (or update) from GitHub into ~/Apps/{repo}, then run its own installer
trap 'echo; read -rp "Press Enter to close this window " _' EXIT
echo "== {name}"
sudo -n {HELPER} clock-fix quiet 2>/dev/null   # a wrong date makes the download fail
set -e
mkdir -p "$HOME/Apps"; cd "$HOME/Apps"
if command -v git >/dev/null; then
    if [ -d {shlex.quote(repo)}/.git ] && git -C {shlex.quote(repo)} pull --ff-only; then
        echo "== Updated to the newest version"
    else
        rm -rf {shlex.quote(repo)}; git clone --depth 1 {url}.git {shlex.quote(repo)}
    fi
else
    rm -rf {shlex.quote(repo)}; mkdir {shlex.quote(repo)}
    curl -fsSL {url}/archive/HEAD.tar.gz | tar -xz -C {shlex.quote(repo)} --strip-components=1
fi
cd {shlex.quote(repo)}
echo "== Running its installer: {cmd.replace('"', "'")}"
{cmd}
echo; echo "== {name} is installed."
"""


def apt_install_script(name, pkg, remove=False):
    verb = "remove" if remove else "install"
    return f"""#!/bin/bash
trap 'echo; read -rp "Press Enter to close this window " _' EXIT
echo "== {'Removing' if remove else 'Installing'} {name}"
sudo -n {HELPER} clock-fix quiet 2>/dev/null
set -e
{'' if remove else 'sudo apt-get update'}
sudo apt-get {verb} -y {shlex.quote(pkg)}
echo; echo "== Done."
"""


# ---------------------------------------------------------------- Pi settings tab: screen and appearance
# Screen settings that should stick get their own entry in ~/.config/autostart (the desktop runs those at login).
# Never ~/.config/labwc/autostart: labwc runs only the first autostart file it finds, so creating one there
# would stop Raspberry Pi's own (taskbar, desktop icons) from starting.
AUTOSTART_DIR = os.path.expanduser("~/.config/autostart")


def screens():
    """Screens from wlr-randr: [{name, desc, enabled, modes: [(w, h, hz, preferred, current)], transform, scale}]."""
    rc, out = run(["wlr-randr"], 5)
    if rc != 0:
        return []
    found, cur = [], None
    for line in out.splitlines():
        if line and not line.startswith(" "):
            m = re.match(r'(\S+)\s*"?(.*?)"?$', line)
            cur = dict(name=m.group(1), desc=m.group(2), enabled=True, modes=[], transform="normal", scale=1.0)
            found.append(cur)
            continue
        if cur is None:
            continue
        t = line.strip()
        m = re.match(r"(\d+)x(\d+) px, ([\d.]+) Hz(?: \((.*)\))?", t)
        if m:
            flags = m.group(4) or ""
            cur["modes"].append((int(m.group(1)), int(m.group(2)), float(m.group(3)),
                                 "preferred" in flags, "current" in flags))
        elif t.startswith("Enabled:"):
            cur["enabled"] = t.split(":", 1)[1].strip() == "yes"
        elif t.startswith("Transform:"):
            cur["transform"] = t.split(":", 1)[1].strip()
        elif t.startswith("Scale:"):
            try:
                cur["scale"] = float(t.split(":", 1)[1])
            except ValueError:
                pass
    return found


def mode_label(w, h, hz):
    return f"{w} × {h}   {hz:.0f} Hz" if abs(hz - round(hz)) < 0.05 else f"{w} × {h}   {hz:.2f} Hz"


def screen_args(name, mode=None, transform=None, scale=None):
    a = ["wlr-randr", "--output", name]
    if mode:
        a += ["--mode", f"{mode[0]}x{mode[1]}@{mode[2]:.6f}Hz"]
    if transform:
        a += ["--transform", transform]
    if scale:
        a += ["--scale", f"{scale:g}"]
    return a


def _screen_entry(name):
    return os.path.join(AUTOSTART_DIR, "rpi500-screen-" + re.sub(r"[^A-Za-z0-9_-]", "_", name) + ".desktop")


def screen_keep(name, mode, transform, scale, keep=True):
    """Make the screen setting stick: a small start-up entry that sets it again each time the desktop starts."""
    path = _screen_entry(name)
    if not keep:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    cmd = " ".join(shlex.quote(x) for x in screen_args(name, mode, transform, scale))
    os.makedirs(AUTOSTART_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Screen settings for " + name + " (RPi500+ Task Manager)\n"
                f"Exec=sh -c \"sleep 3; {cmd}\"\nNoDisplay=true\nX-GNOME-Autostart-enabled=true\n")


def screen_kept(name):
    return os.path.exists(_screen_entry(name))


THEMES_DARK, THEMES_LIGHT = ("PiXnoir", "PiXonyx"), ("PiXflat", "PiXtrix")


def pi_themes():
    have = {os.path.basename(p) for p in glob.glob("/usr/share/themes/*") + glob.glob(os.path.expanduser("~/.themes/*"))}
    dark = next((t for t in THEMES_DARK if t in have), None)
    light = next((t for t in THEMES_LIGHT if t in have), None)
    return dark, light


def dark_mode_on():
    rc, out = run(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"], 3)
    name = out.strip().strip("'")
    if rc == 0 and name:
        return name in THEMES_DARK or name.lower().endswith("dark")
    m = re.search(r"^gtk-theme-name\s*=\s*(\S+)", read_file(os.path.expanduser("~/.config/gtk-3.0/settings.ini")), re.M)
    return bool(m) and (m.group(1) in THEMES_DARK)


def set_dark_mode(on):
    """Switch the desktop's apps between Raspberry Pi's dark (PiXnoir) and light (PiXflat) theme."""
    dark, light = pi_themes()
    theme = dark if on else light
    if not theme:
        return False, ("This Pi doesn't have Raspberry Pi's " + ("dark" if on else "light") + " theme installed. "
                       "Use Appearance Settings instead.")
    run(["gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", theme], 4)
    run(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark" if on else "default"], 4)
    p = os.path.expanduser("~/.config/gtk-3.0/settings.ini")
    ini_set(p, "Settings", {"gtk-theme-name": theme, "gtk-application-prefer-dark-theme": "1" if on else "0"})
    return True, f"{'Dark' if on else 'Light'} mode on ({theme}). Apps already open may need reopening."


# ---------------------------------------------------------------- Power & lock tab
IDLE_CONF = os.path.expanduser("~/.config/rpi500-taskmgr/idle.json")
IDLE_ENTRY = os.path.expanduser("~/.config/autostart/rpi500-idle.desktop")
IDLE_TAG = "rpi500-idle"   # the name the idle watcher runs under, so it can be found and restarted
IDLE_CHOICES = (("Never", 0), ("1 minute", 60), ("2 minutes", 120), ("5 minutes", 300), ("10 minutes", 600),
                ("15 minutes", 900), ("30 minutes", 1800), ("1 hour", 3600), ("2 hours", 7200))
LOCK_COLOR = "1b1f2a"


def idle_load():
    try:
        with open(IDLE_CONF) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {k: int(d.get(k, 0) or 0) for k in ("screen", "lock", "saver")}


def idle_tools():
    """Which of the programs the idle watcher needs are installed (Wayland desktop)."""
    return {t: bool(shutil.which(t)) for t in ("swayidle", "wlopm", "swaylock")}


def idle_command(cfg):
    """The swayidle command line for these settings (or None when everything is 'Never')."""
    parts = []
    if cfg["saver"]:
        parts += ["timeout", str(cfg["saver"]), f"sudo -n {HELPER} gov-idle on", "resume", f"sudo -n {HELPER} gov-idle off"]
    if cfg["screen"]:
        parts += ["timeout", str(cfg["screen"]), "wlopm --off '*'", "resume", "wlopm --on '*'"]
    if cfg["lock"]:
        parts += ["timeout", str(cfg["lock"]), f"swaylock -f -c {LOCK_COLOR}"]
    if not parts:
        return None
    return ["swayidle", "-w"] + parts


def idle_apply(cfg):
    """Save the settings, (re)start the idle watcher now, and start it with the desktop from now on."""
    os.makedirs(os.path.dirname(IDLE_CONF), exist_ok=True)
    with open(IDLE_CONF, "w") as f:
        json.dump(cfg, f)
    run(["pkill", "-f", f"^{IDLE_TAG} "], 3)
    cmd = idle_command(cfg)
    if not cmd:
        try:
            os.remove(IDLE_ENTRY)
        except OSError:
            pass
        return True, "Nothing happens when the Pi is left alone."
    script = os.path.join(os.path.dirname(IDLE_CONF), "idle.sh")
    with open(script, "w") as f:   # the start-up entry runs this, so no quoting has to survive the desktop file
        f.write("#!/bin/bash\n# Written by the RPi500+ Task Manager (Power & lock tab)\n"
                f"exec -a {IDLE_TAG} " + " ".join(shlex.quote(x) for x in cmd) + "\n")
    os.chmod(script, 0o755)
    os.makedirs(os.path.dirname(IDLE_ENTRY), exist_ok=True)
    with open(IDLE_ENTRY, "w") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Screen off & lock when idle (RPi500+ Task Manager)\n"
                f"Exec=/bin/bash {script}\nNoDisplay=true\nX-GNOME-Autostart-enabled=true\n")
    try:
        subprocess.Popen(["/bin/bash", script], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return False, f"Couldn't start it: {e}"
    return True, "Saved. It works now and after every restart."


def idle_running():
    return run(["pgrep", "-f", f"^{IDLE_TAG} "], 2)[0] == 0


def fmt_dur(sec):
    sec = int(max(0, sec))
    h, sec = divmod(sec, 3600)
    m, s = divmod(sec, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def ollama_get(path, timeout=1.5):
    try:
        with urllib.request.urlopen(OLLAMA + path, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def vpn_status():
    """Tailscale, for the Remote access controls: installed, state, address, name, sign-in link, devices online."""
    if not shutil.which("tailscale"):
        return {"installed": False, "state": "", "ip": "", "name": "", "auth_url": "", "peers": 0, "tailnet": ""}
    rc, out = run(["tailscale", "status", "--json"], 4)
    try:
        d = json.loads(out[out.index("{"):]) if "{" in out else {}
    except ValueError:
        d = {}
    me = d.get("Self") or {}
    ips = [ip for ip in (me.get("TailscaleIPs") or []) if "." in ip]
    peers = d.get("Peer") or {}
    return {"installed": True, "state": d.get("BackendState") or "Stopped",
            "ip": ips[0] if ips else "", "name": (me.get("DNSName") or "").rstrip("."),
            "auth_url": d.get("AuthURL") or "", "peers": sum(1 for p in peers.values() if p.get("Online")),
            "tailnet": (d.get("CurrentTailnet") or {}).get("Name", "")}


def led_blink_enabled():
    """Mirrors the helper: on unless LED_BLINK=0 is set."""
    return not re.search(r"^LED_BLINK=0", read_file(LED_CONF), re.M)


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_setting(key, value):
    s = load_settings()
    s[key] = value
    try:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w") as f:
            json.dump(s, f, indent=2)
    except OSError:
        pass


_DESKTOP = None


def desktop_dir():
    global _DESKTOP
    if _DESKTOP is None:
        rc, out = run(["xdg-user-dir", "DESKTOP"], 2)
        d = out.strip() if rc == 0 and out.strip() and out.strip() != os.path.expanduser("~") else ""
        _DESKTOP = d or os.path.expanduser("~/Desktop")
    os.makedirs(_DESKTOP, exist_ok=True)
    return _DESKTOP


# ---------------------------------------------------------------- hotspot visitor log
class VisitorLog:
    """Tracks who joins and leaves the hotspot and appends every event to a CSV on the Desktop
    (opens in LibreOffice Calc or any spreadsheet)."""
    GRACE = 12  # seconds a device may vanish before we call it "left" (phones nap)
    FIELDS = ["Date", "Time", "Event", "Device name", "IP address", "MAC address", "Stayed", "Data used"]

    def __init__(self):
        self.active = {}
        self.history = []
        self.ap_on = None
        self.error = ""
        self.unsaved = []           # events waiting to be written while auto-save is off
        self.autosave = bool(load_settings().get("autosave", True))
        self.last_saved = None
        self._live_at = 0.0
        self._load_previous()

    @property
    def path(self):
        return os.path.join(desktop_dir(), VISITOR_LOG)

    def _load_previous(self):
        try:
            with open(self.path, newline="") as f:
                rows = list(csv.DictReader(f))
            self.history = [r for r in rows if r.get("Event")][-300:]
        except (OSError, csv.Error):
            pass

    def update(self, clients, ap_on, now):
        pending = []
        if ap_on != self.ap_on:
            if self.ap_on is None:
                if ap_on:
                    pending.append((now, "Logging started", {}))
            else:
                pending.append((now, "Hotspot started" if ap_on else "Hotspot stopped", {}))
            self.ap_on = ap_on
        seen = set()
        for c in clients:
            mac = c["mac"]
            seen.add(mac)
            a = self.active.get(mac)
            if a is None:
                first = now - c["secs"] if c.get("secs") is not None else now
                a = self.active[mac] = dict(c, first=first, last=now)
                pending.append((first, "Joined", a))
            else:
                for k in ("ip", "name", "signal", "rx", "tx", "secs"):
                    if c.get(k) not in (None, ""):
                        a[k] = c[k]
                a["last"] = now
        for mac, a in list(self.active.items()):
            if mac not in seen and now - a["last"] > self.GRACE:
                del self.active[mac]
                pending.append((a["last"], "Left", a))
        for when, event, a in sorted(pending, key=lambda p: p[0]):
            self._record(event, a, when)
        if self.autosave and (pending or (self.active and now - self._live_at >= 60)):
            self._write_live(now)

    def set_autosave(self, on):
        self.autosave = bool(on)
        save_setting("autosave", self.autosave)
        if self.autosave:
            self._flush()
            self._write_live(time.time())

    def _flush(self):
        """Write any events that happened while auto-save was off."""
        if not self.unsaved:
            return
        try:
            new = not os.path.exists(self.path)
            with open(self.path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=self.FIELDS)
                if new:
                    w.writeheader()
                w.writerows(self.unsaved)
            self.unsaved.clear()
            self.last_saved = time.time()
            self.error = ""
        except OSError as e:
            self.error = f"Couldn't write the Desktop log: {e}"

    def _write_live(self, now):
        self._live_at = now
        try:
            self.save_report(os.path.join(desktop_dir(), LIVE_REPORT))
        except OSError as e:
            self.error = f"Couldn't auto-save the report: {e}"

    def _record(self, event, a, when):
        t = time.localtime(when)
        row = {"Date": time.strftime("%Y-%m-%d", t), "Time": time.strftime("%H:%M:%S", t), "Event": event,
               "Device name": a.get("name") or ("" if not a else "(no name)"),
               "IP address": a.get("ip", ""), "MAC address": a.get("mac", ""),
               "Stayed": fmt_dur(a["last"] - a["first"]) if event == "Left" else "",
               "Data used": fmt_bytes(a.get("rx", 0) + a.get("tx", 0)) if event == "Left" else ""}
        self.history.append(row)
        del self.history[:-300]
        self.unsaved.append(row)
        if self.autosave:
            self._flush()

    def save_report(self, path=None):
        now = time.time()
        if path is None:  # manual save: timestamped copy, and catch the spreadsheet log up too
            path = os.path.join(desktop_dir(), time.strftime("Hotspot visitors %Y-%m-%d %H%M.txt"))
            self._flush()
        lines = [f"{AP_SSID} hotspot — visitor report", time.strftime("Saved %A %B %d, %Y at %I:%M %p"), ""]
        lines.append(f"CONNECTED RIGHT NOW ({len(self.active)})")
        if not self.active:
            lines.append("  nobody")
        for a in sorted(self.active.values(), key=lambda x: x["first"]):
            lines.append(f"  {a.get('name') or '(no name)':<24} {a.get('ip') or '—':<16} {a['mac']}   "
                         f"since {time.strftime('%I:%M %p', time.localtime(a['first']))} "
                         f"({fmt_dur(now - a['first'])}, {fmt_bytes(a.get('rx', 0) + a.get('tx', 0))})")
        lines += ["", "ACTIVITY (most recent last)"]
        for r in self.history:
            extra = f"  stayed {r['Stayed']}, used {r['Data used']}" if r.get("Stayed") else ""
            who = f"{r.get('Device name') or ''} {r.get('IP address') or ''} {r.get('MAC address') or ''}".strip()
            lines.append(f"  {r['Date']} {r['Time']}  {r['Event']:<8} {who}{extra}")
        joins = [r for r in self.history if r["Event"] == "Joined"]
        lines += ["", f"Total joins in this log: {len(joins)} · different devices: "
                      f"{len({r['MAC address'] for r in joins})}",
                  f"Full running log (spreadsheet): {self.path}"]
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.last_saved = now
        return path


def signal_words(dbm):
    if dbm is None:
        return ""
    return "excellent" if dbm >= -55 else "good" if dbm >= -67 else "fair" if dbm >= -75 else "weak"


def strip_ansi(s):
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]|[\x01\x02]", "", s)


def bt_pair(mac, notify=lambda kind, text: None):
    """Pair, trust and connect a device with bluetoothctl, answering its prompts as they come.
    notify(kind, text) reports progress: kind is "passkey" (type this on the new keyboard),
    "confirm" (auto-confirmed code), or "info"."""
    try:
        p = subprocess.Popen(["bluetoothctl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
    except FileNotFoundError:
        return 1, "bluetoothctl not found"
    fd = p.stdout.fileno()
    st = {"paired": False, "connected": False, "failed": "", "pending": ""}
    seen = []

    def send(cmd):
        try:
            p.stdin.write((cmd + "\n").encode())
            p.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def handle(line):
        seen.append(line.strip())
        if re.search(r"Confirm passkey (\d+)", line):
            notify("confirm", re.search(r"Confirm passkey (\d+)", line).group(1))
            send("yes")
        elif re.search(r"Request confirmation|Authorize service|Request authorization|\(yes/no\)", line):
            send("yes")
        elif re.search(r"Passkey:\s*(\d{4,6})", line):
            notify("passkey", re.search(r"Passkey:\s*(\d{4,6})", line).group(1))
        elif "Enter PIN code" in line:
            notify("info", "The device asked for a PIN, so 0000 was sent.")
            send("0000")
        if "Pairing successful" in line or "AlreadyExists" in line:
            st["paired"] = True
        if "Connection successful" in line:
            st["connected"] = True
        m = re.search(r"Failed to (pair|connect)[^:]*:?\s*(.*)", line)
        if m:
            st["failed"] = f"Failed to {m.group(1)}: {m.group(2).strip() or 'no details'}"

    def run_until(done, secs):
        end = time.time() + secs
        while time.time() < end and not done():
            if p.poll() is not None:
                break
            r, _, _ = select.select([fd], [], [], 0.25)
            if not r:
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            st["pending"] += strip_ansi(chunk.decode(errors="replace")).replace("\r", "\n")
            lines = st["pending"].split("\n")
            st["pending"] = lines.pop()
            for ln in lines:
                handle(ln)
            if re.search(r"(\(yes/no\)|PIN code|passkey[^:]*)\s*:\s*$", st["pending"], re.I):
                handle(st["pending"])
                st["pending"] = ""

    try:
        for cmd in ("agent KeyboardDisplay", "default-agent", "power on", "pairable on"):
            send(cmd)
        run_until(lambda: False, 1.5)
        send(f"pair {mac}")
        run_until(lambda: st["paired"] or st["failed"], 45)
        if st["paired"]:
            st["failed"] = ""
            send(f"trust {mac}")
            run_until(lambda: False, 1.5)
            send(f"connect {mac}")
            run_until(lambda: st["connected"] or st["failed"], 20)
        send("quit")
        run_until(lambda: False, 1)
    finally:
        try:
            p.kill()
        except Exception:
            pass
    if st["paired"] and st["connected"]:
        return 0, "Paired and connected."
    if st["paired"]:
        return 0, "Paired. It should connect as soon as you use it (press a key or click)."
    return 1, st["failed"] or "The device didn't respond. Make sure it's still in pairing mode and try again."


# ---------------------------------------------------------------- background poller
class SlowPoller(threading.Thread):
    """Gathers the slower facts (vcgencmd, nmcli, bluetoothctl...) off the UI thread."""

    def __init__(self):
        super().__init__(daemon=True)
        self._data = {}
        self._lock = threading.Lock()
        self._n = 0
        self.vpn_now = True      # set to refresh Tailscale on the next poll

    def get(self):
        with self._lock:
            return dict(self._data)

    def run(self):
        while True:
            try:
                d = self.collect()
            except Exception as e:  # noqa
                d = {"error": str(e)}
            with self._lock:
                self._data.update(d)
            self._n += 1
            time.sleep(2)

    def collect(self):
        d = {}
        m = re.search(r"([\d.]+)V", vcgen("measure_volts", "core"))
        d["vcore"] = float(m.group(1)) if m else None
        m = re.search(r"0x([0-9a-fA-F]+)", vcgen("get_throttled"))
        d["throttled"] = int(m.group(1), 16) if m else None
        m = re.search(r"=(\d+)", vcgen("measure_clock", "arm"))
        d["arm_hz"] = int(m.group(1)) if m else None
        m = re.search(r"=(\d+)", vcgen("measure_clock", "v3d"))
        d["v3d_hz"] = int(m.group(1)) if m else None
        if not hasattr(self, "_gpu_set"):
            self._gpu_set = gpu_freq_applied()   # what the firmware started with; changes only after a reboot
        d["gpu_set"] = self._gpu_set
        d["governor"] = read_file("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
        d["oc"] = read_oc()
        if IS_PI5:
            d["nvme"] = nvme_status()
            d["vin"], d["watts"] = pmic_power()
            if not hasattr(self, "_psu_ma"):
                self._psu_ma = read_be_u32("/proc/device-tree/chosen/power/max_current")
            d["psu_ma"] = self._psu_ma
        try:
            nv = getattr(psutil, "sensors_temperatures", lambda: {})().get("nvme")
            d["ssd_temp"] = nv[0].current if nv else None
        except Exception:
            d["ssd_temp"] = None
        fans = glob.glob("/sys/class/hwmon/hwmon*/fan1_input")
        d["fan_rpm"] = int(read_file(fans[0], "0") or 0) if fans else None

        rc, out = run(["nmcli", "-t", "-f", "NAME,DEVICE", "con", "show", "--active"], 4)
        d["nm"] = rc == 0
        d["ap_on"] = any(line.split(":")[0] == AP_CON for line in out.splitlines()) if rc == 0 else False
        d.update(wifi_state(out if rc == 0 else ""))
        d["clients"] = hotspot_clients(d["ap_dev"]) if d["ap_on"] else []
        d["ap_band"] = "a" if re.search(r"^AP_BAND=a", read_file(LED_CONF), re.M) else "bg"
        d["ap_freq"] = None
        if d["ap_on"]:
            _, out = run(["iw", "dev", d["ap_dev"], "info"], 3)
            m = re.search(r"channel (\d+) \((\d+) MHz", out)
            d["ap_freq"] = (int(m.group(1)), int(m.group(2))) if m else None

        ports = listening_ports()
        d["vnc"] = 5900 in ports
        d["shelf_url"] = shelf_url(ports)
        d["web_port"] = web_port()
        d["web"] = d["web_port"] in ports
        if self._n % 3 == 0 or self.vpn_now:   # (kept between polls: _data is merged)
            rc, out = run(["systemctl", "is-enabled", "rpi500-web.service"], 3)
            d["web_enabled"] = out.strip() == "enabled"
        d["ssh"] = 22 in ports

        rc, out = run(["bluetoothctl", "show"], 3)
        d["bt_powered"] = "Powered: yes" in out
        d["bt_present"] = rc == 0 and "Controller" in out
        rc, out = run(["bluetoothctl", "devices", "Connected"], 3)
        d["bt_connected"] = [l.split(" ", 2)[2] for l in out.splitlines()
                             if l.startswith("Device ") and len(l.split(" ", 2)) == 3]

        d["ai_installed"] = shutil.which("ollama") is not None
        tags = ollama_get("/api/tags") if d["ai_installed"] else None
        d["ai_active"] = tags is not None
        d["ai_models"] = sorted(m.get("name", "") for m in (tags or {}).get("models", []))
        ps = ollama_get("/api/ps") if tags is not None else None
        d["ai_loaded"] = [(m.get("name", ""), m.get("size", 0)) for m in (ps or {}).get("models", [])]

        if self._n % 3 == 0 or self.vpn_now:
            self.vpn_now = False
            d["vpn"] = vpn_status()

        if self._n % 5 == 0:
            _, out = run(["systemctl", "is-enabled", "rpi500-fallback-ap"], 3)
            d["fallback"] = out.strip() == "enabled"
        return d


# ---------------------------------------------------------------- widgets
class Gauge(tk.Canvas):
    def __init__(self, parent, label, unit="%", vmax=100, warn=70, crit=90, colored=True, size=140,
                 vmin=0.0, low=None):
        super().__init__(parent, width=size, height=size, bg=C["panel"], highlightthickness=0)
        self.unit, self.vmax, self.warn, self.crit, self.colored = unit, vmax, warn, crit, colored
        self.vmin, self.low = vmin, low   # low=(warn, crit) means LOW values are the bad ones
        p = 14
        box = (p, p, size - p, size - p)
        self.create_arc(*box, start=-30, extent=240, style="arc", width=11, outline=C["off"])
        self.arc = self.create_arc(*box, start=210, extent=-0.5, style="arc", width=11, outline=C["green"])
        cx = size / 2
        self.txt = self.create_text(cx, cx - 4, text="--", fill=C["fg"], font=(FAM, 17, "bold"))
        self.sub = self.create_text(cx, cx + 19, text="", fill=C["dim"], font=(FAM, 8 if size >= 136 else 7))
        self.create_text(cx, size - 12, text=label, fill=C["fg"], font=(FAM, 9, "bold"))

    def set(self, value, text=None, sub=""):
        if value is None:
            self.itemconfig(self.arc, extent=-0.5, outline=C["off"])
            self.itemconfig(self.txt, text="--")
            self.itemconfig(self.sub, text=sub)
            return
        frac = max(0.0, min(1.0, (value - self.vmin) / (self.vmax - self.vmin)))
        if self.low:
            color = C["red"] if value <= self.low[1] else C["amber"] if value <= self.low[0] else C["green"]
        elif self.colored:
            color = C["red"] if value >= self.crit else C["amber"] if value >= self.warn else C["green"]
        else:
            color = C["accent"]
        self.itemconfig(self.arc, extent=-max(frac * 240, 0.5), outline=color)
        self.itemconfig(self.txt, text=text if text is not None else f"{value:.0f}{self.unit}")
        self.itemconfig(self.sub, text=sub)


class Light(tk.Frame):
    def __init__(self, parent, text, bg=None, size=12):
        bg = bg or C["panel"]
        super().__init__(parent, bg=bg)
        self.c = tk.Canvas(self, width=size + 4, height=size + 4, bg=bg, highlightthickness=0)
        self.dot = self.c.create_oval(2, 2, size + 2, size + 2, fill=C["off"], outline="#0b0d10")
        self.c.pack(side="left")
        self.lbl = tk.Label(self, text=text, bg=bg, fg=C["dim"], font=FONT_S)
        self.lbl.pack(side="left", padx=(2, 6))
        self._color = None

    def set(self, color, text=None):
        color = color or C["off"]
        if color != self._color:
            self.c.itemconfig(self.dot, fill=color)
            self._color = color
        if text is not None and text != self.lbl.cget("text"):
            self.lbl.config(text=text)


class NicLights(tk.Frame):
    def __init__(self, parent, name, bg, show_name=True):
        super().__init__(parent, bg=bg)
        if show_name:
            self.name_lbl = tk.Label(self, text=name, bg=bg, fg=C["fg"], font=FONT_B)
            self.name_lbl.pack(side="left", padx=(0, 5))
        self.link = Light(self, "LINK", bg)
        self.rx = Light(self, "RX", bg)
        self.tx = Light(self, "TX", bg)
        for w in (self.link, self.rx, self.tx):
            w.pack(side="left")

    def set_state(self, up, rx, tx):
        self.link.set(C["green"] if up else C["red"])
        self.rx.set(C["green"] if rx else None)
        self.tx.set(C["amber"] if tx else None)


class Graph(tk.Canvas):
    def __init__(self, parent, series, height=120, maxlen=60, fixed_max=None, fmt=lambda v: f"{v:.0f}%"):
        super().__init__(parent, height=height, bg=C["panel2"], highlightthickness=0)
        self.series, self.maxlen, self.fixed_max, self.fmt = series, maxlen, fixed_max, fmt
        self.data = [deque([0.0] * maxlen, maxlen=maxlen) for _ in series]
        self.bind("<Configure>", lambda e: self.redraw())

    def push(self, *vals):
        for d, v in zip(self.data, vals):
            d.append(float(v))
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        top = self.fixed_max or max(1.0, max(max(d) for d in self.data) * 1.2)
        for i in range(1, 4):
            y = h * i / 4
            self.create_line(0, y, w, y, fill=C["grid"])
        for (name, color), d in zip(self.series, self.data):
            pts = []
            for i, v in enumerate(d):
                pts += [i * w / (self.maxlen - 1), h - 3 - (v / top) * (h - 8)]
            self.create_line(*pts, fill=color, width=2, smooth=True)
        self.create_text(6, 5, anchor="nw", text=self.fmt(top), fill=C["dim"], font=FONT_S)
        x = w - 6
        for name, color in reversed(self.series):
            t = self.create_text(x, 5, anchor="ne", text=f"● {name}", fill=color, font=FONT_S)
            x = self.bbox(t)[0] - 10


class CoreBars(tk.Canvas):
    def __init__(self, parent, n):
        super().__init__(parent, height=n * 20 + 6, bg=C["panel"], highlightthickness=0)
        self.vals = [0.0] * n
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, vals):
        self.vals = vals
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = self.winfo_width()
        if w < 50:
            return
        for i, v in enumerate(self.vals):
            y = 4 + i * 20
            self.create_text(4, y + 8, anchor="w", text=f"Core {i}", fill=C["dim"], font=FONT_S)
            x0, x1 = 58, w - 48
            self.create_rectangle(x0, y + 3, x1, y + 14, fill=C["panel2"], outline="")
            col = C["red"] if v >= 90 else C["amber"] if v >= 70 else C["accent"]
            self.create_rectangle(x0, y + 3, x0 + (x1 - x0) * v / 100, y + 14, fill=col, outline="")
            self.create_text(w - 6, y + 8, anchor="e", text=f"{v:.0f}%", fill=C["fg"], font=FONT_S)


class ToggleSwitch(tk.Frame):
    """A slide switch with a label. Click it, or Tab to it and press Space/Enter."""
    W, H = 46, 24

    def __init__(self, parent, text, value=False, command=None, bg=None):
        bg = bg or C["panel"]
        super().__init__(parent, bg=bg)
        self.value, self.command = bool(value), command
        self.c = tk.Canvas(self, width=self.W + 4, height=self.H + 4, bg=bg, highlightthickness=2,
                           highlightbackground=bg, highlightcolor=C["accent"], takefocus=1, cursor="hand2")
        self.c.pack(side="left")
        self.lbl = tk.Label(self, text=text, bg=bg, fg=C["fg"], font=FONT_B, cursor="hand2")
        self.lbl.pack(side="left", padx=(4, 0))
        for w in (self.c, self.lbl):
            w.bind("<Button-1>", lambda e: self.toggle())
        for key in ("<space>", "<Return>"):
            self.c.bind(key, lambda e: self.toggle())
        self.draw()

    def _pill(self, x0, y0, x1, y1, color):
        r = (y1 - y0) / 2
        self.c.create_oval(x0, y0, x0 + 2 * r, y1, fill=color, outline=color)
        self.c.create_oval(x1 - 2 * r, y0, x1, y1, fill=color, outline=color)
        self.c.create_rectangle(x0 + r, y0, x1 - r, y1, fill=color, outline=color)

    def draw(self):
        self.c.delete("all")
        x0, y0, x1, y1 = 2, 2, self.W + 2, self.H + 2
        self._pill(x0, y0, x1, y1, C["green"] if self.value else C["off"])
        k = self.H - 6
        kx = x1 - k - 3 if self.value else x0 + 3
        self.c.create_oval(kx, y0 + 3, kx + k, y0 + 3 + k, fill="white", outline="")

    def set(self, value):
        self.value = bool(value)
        self.draw()

    def toggle(self):
        self.set(not self.value)
        if self.command:
            self.command(self.value)


def panel(parent, **kw):
    return tk.Frame(parent, bg=C["panel"], highlightbackground=C["grid"], highlightthickness=1, **kw)


def heading(parent, text):
    return tk.Label(parent, text=text, bg=C["panel"], fg=C["accent"], font=FONT_B, anchor="w")


def shelf_url(ports=None):
    """The Shelf listens on 8080 unless it was set up on port 80."""
    if ports is None:
        ports = listening_ports()
    return f"http://{AP_IP}/" if 80 in ports and 8080 not in ports else f"http://{AP_IP}:8080/"


def current_user():
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, ImportError):
        return os.environ.get("USER") or "?"


def update_state():
    """('idle'|'running'|'done'|'failed', start, end, reboot_needed, log_text)"""
    parts = read_file(UPDATE_STATE).split()
    st = parts[0] if parts else "idle"
    nums = [int(x) if x.isdigit() else 0 for x in (parts[1:4] + ["0", "0", "0"])[:3]]
    if st == "running" and nums[0] and time.time() - nums[0] > 3 * 3600:
        st = "failed"   # the Pi was restarted or the update was stopped part-way
    return st, nums[0], nums[1], nums[2] == 1, read_file(UPDATE_LOG)


def web_port():
    m = re.search(r"^Environment=RZ_PORT=(\d+)", read_file(WEB_UNIT), re.M)
    return int(m.group(1)) if m else 8090


def local_ips():
    """This Pi's IPv4 addresses on its networks (hotspot included), without the Tailscale one."""
    ips = []
    for name, addrs in psutil.net_if_addrs().items():
        if name == "lo" or name.startswith("tailscale"):
            continue
        ips += [a.address for a in addrs if a.family == socket.AF_INET and not a.address.startswith("127.")]
    return ips


def set_web_password(pw):
    """Saves the web page's control password (scrambled) using the web server's own code."""
    try:
        p = subprocess.run(["python3", WEB_SERVER, "--set-password"], input=pw + "\n", capture_output=True,
                           text=True, timeout=20)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as e:  # noqa
        return 1, str(e)


def load_ap_settings():
    """Pick up a changed hotspot name/password (the helper keeps them in /etc/rpi500-taskmgr.conf)."""
    global AP_SSID, AP_PASS
    conf = read_file(LED_CONF)
    vals = {k: (re.findall(rf"^{k}=(.*)$", conf, re.M) or [""])[-1] for k in ("AP_SSID", "AP_PASS")}
    AP_SSID = vals["AP_SSID"] or AP_SSID_DEFAULT
    AP_PASS = vals["AP_PASS"] or AP_PASS_DEFAULT


def ap_keeps_mobile_data():
    return not re.search(r"^AP_SHARE=1", read_file(LED_CONF), re.M)


def wifi_qr_text(ssid, password):
    esc = lambda v: re.sub(r'([\\;,:"])', r"\\\1", v)
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"


def ap_text_problem(ssid, password):
    """Same rules as the helper. Returns a message, or '' when both are fine."""
    if not (1 <= len(ssid) <= 32) or ssid != ssid.strip() or not re.fullmatch(r"[ -~]+", ssid):
        return "The network name must be 1 to 32 letters, numbers or symbols, with no spaces at the start or end."
    if not (8 <= len(password) <= 63) or not re.fullmatch(r"[ -~]+", password):
        return "The password must be 8 to 63 letters, numbers or symbols."
    return ""


def kv_row(parent, row, key):
    tk.Label(parent, text=key, bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").grid(
        row=row, column=0, sticky="w", padx=(10, 6), pady=1)
    v = tk.Label(parent, text="—", bg=C["panel"], fg=C["fg"], font=FONT, anchor="w")
    v.grid(row=row, column=1, sticky="w", pady=1)
    return v


def draw_qr(canvas, text, size):
    canvas.delete("all")
    if not qrcode:
        canvas.create_text(size / 2, size / 2, text="Install python3-qrcode\nfor a join QR code",
                           fill=C["dim"], font=FONT_S, justify="center")
        return
    q = qrcode.QRCode(border=2)
    q.add_data(text)
    q.make(fit=True)
    m = q.get_matrix()
    cell = size / len(m)
    canvas.create_rectangle(0, 0, size, size, fill="white", outline="")
    for y, row in enumerate(m):
        for x, v in enumerate(row):
            if v:
                canvas.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell,
                                        fill="black", outline="")


# ---------------------------------------------------------------- Bluetooth pairing window
class BtPairDialog(tk.Toplevel):
    """Keyboard-only Bluetooth window. Opened from the Tools tab, or on its own with
    Ctrl+Alt+B (rpi500-taskmgr --pair), so it works even when the mouse is gone."""

    def __init__(self, parent, app=None):
        super().__init__(parent)
        self.app = app
        self.q = queue.Queue()
        self.busy = False
        self.devices = []
        self.title("Bluetooth — pair a device")
        self.configure(bg=C["panel"])
        self.geometry("660x520")
        self.minsize(600, 460)
        if app is not None:
            self.transient(app)

        top = tk.Frame(self, bg=C["panel"])
        top.pack(fill="x", padx=14, pady=(14, 4))
        tk.Label(top, text="Bluetooth", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(side="left")
        self.light = Light(top, "Turning Bluetooth on…")
        self.light.pack(side="left", padx=14)
        tk.Label(self, text="1. Put the mouse or keyboard into pairing mode.\n"
                            "2. Use ↑ ↓ to choose it, then press Enter.",
                 bg=C["panel"], fg=C["fg"], font=(FAM, 11), justify="left").pack(anchor="w", padx=14, pady=(2, 6))

        self.lb = tk.Listbox(self, bg=C["panel2"], fg=C["fg"], selectbackground=C["accent"],
                             selectforeground="#000", font=(FAM, 12), activestyle="none", height=8,
                             highlightthickness=2, highlightcolor=C["accent"], relief="flat")
        self.lb.pack(fill="both", expand=True, padx=14)

        self.code = tk.Label(self, text="", bg=C["panel"], fg=C["amber"], font=(FAM, 26, "bold"))
        self.code.pack(pady=(6, 0))
        self.status = tk.Label(self, text="", bg=C["panel"], fg=C["dim"], font=(FAM, 10), anchor="w",
                               justify="left", wraplength=560)
        self.status.pack(fill="x", padx=14, pady=(4, 6))

        keys = tk.Frame(self, bg=C["panel"])
        keys.pack(fill="x", padx=14, pady=(0, 14))
        for text, cmd, style in (("Enter  Pair", self.pair, "Accent.TButton"), ("S  Scan again", self.scan, None),
                                 ("R  Reconnect my devices", self.rescue, None), ("Esc  Close", self.close, None)):
            b = ttk.Button(keys, text=text, command=cmd, **({"style": style} if style else {}))
            b.pack(side="left", padx=(0, 6))

        for key in ("<Return>", "<KP_Enter>"):
            self.bind(key, lambda e: self.pair())
        self.bind("<Escape>", lambda e: self.close())
        for key in ("s", "S"):
            self.bind(f"<Key-{key}>", lambda e: self.scan())
        for key in ("r", "R"):
            self.bind(f"<Key-{key}>", lambda e: self.rescue())
        self.bind("<Up>", lambda e: self._move(-1))
        self.bind("<Down>", lambda e: self._move(1))
        self.protocol("WM_DELETE_WINDOW", self.close)

        # grab the keyboard focus: there may be no mouse to click the window with
        self.lift()
        self.attributes("-topmost", True)
        self.after(1500, lambda: self.winfo_exists() and self.attributes("-topmost", False))
        self.after(150, self._focus)
        self.after(100, self._drain)
        self.after(300, self.scan)

    # -- helpers
    def _focus(self):
        try:
            self.focus_force()
            self.lb.focus_set()
        except tk.TclError:
            pass

    def _move(self, step):
        if self.focus_get() is self.lb or not self.devices:
            return
        cur = self.lb.curselection()
        i = max(0, min(len(self.devices) - 1, (cur[0] if cur else -1) + step))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(i)
        self.lb.activate(i)
        self.lb.see(i)
        return "break"

    def _say(self, text, color=None):
        self.status.config(text=text, fg=color or C["dim"])

    def _log(self, text, ok=None):
        if self.app is not None:
            self.app.log(text, ok=ok)

    def _work(self, fn):
        if self.busy:
            return
        self.busy = True
        threading.Thread(target=lambda: (fn(), self.q.put(("done", None))), daemon=True).start()

    def _drain(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "devices":
                    self._fill(*val)
                elif kind == "say":
                    self._say(*val)
                elif kind == "light":
                    self.light.set(*val)
                elif kind == "passkey":
                    self.code.config(text=val)
                    self._say("Type this code on the NEW keyboard, then press Enter on it.", C["amber"])
                elif kind == "confirm":
                    self.code.config(text=val)
                    self._say("Code confirmed automatically. If the device shows the same number, you're set.")
                elif kind == "info":
                    self._say(val)
                elif kind == "done":
                    self.busy = False
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._drain_id = self.after(100, self._drain)

    # -- actions
    def scan(self):
        def work():
            self.q.put(("say", ("Turning Bluetooth on…",)))
            rc, _ = run_helper("bt-on", timeout=30)
            if rc != 0:
                run(["bluetoothctl", "power", "on"], 5)
            _, show = run(["bluetoothctl", "show"], 5)
            if "Powered: yes" not in show:
                self.q.put(("light", (C["red"], "Bluetooth is off")))
                self.q.put(("say", ("Couldn't turn Bluetooth on. Press R to restart it.", C["red"])))
                return
            self.q.put(("light", (C["green"], "Bluetooth is on")))
            self.q.put(("say", ("Scanning for 10 seconds… keep the device in pairing mode.",)))
            run(["bluetoothctl", "--timeout", "10", "scan", "on"], 20)
            _, out = run(["bluetoothctl", "devices"], 5)
            _, pout = run(["bluetoothctl", "devices", "Paired"], 5)
            if "Device" not in pout:
                _, pout = run(["bluetoothctl", "paired-devices"], 5)
            paired = {ln.split()[1].upper() for ln in pout.splitlines() if ln.startswith("Device ")}
            devs = []
            for ln in out.splitlines():
                parts = ln.split(" ", 2)
                if len(parts) == 3 and parts[0] == "Device":
                    mac, name = parts[1].upper(), parts[2]
                    named = name.replace("-", ":").upper() != mac
                    devs.append((mac in paired, not named, name.lower(), mac, name))
            devs.sort()
            self.q.put(("devices", ([(m, n, m in paired) for _, _, _, m, n in devs],)))
        self.code.config(text="")
        self._work(work)

    def _fill(self, devs):
        sel = self.lb.curselection()
        self.devices = devs
        self.lb.delete(0, "end")
        for mac, name, paired in devs:
            self.lb.insert("end", f"{name}   ({mac}){'   · paired' if paired else ''}")
        if devs:
            i = sel[0] if sel and sel[0] < len(devs) else 0
            self.lb.selection_set(i)
            self.lb.activate(i)
            self._say(f"Found {len(devs)} device{'s' if len(devs) != 1 else ''}. "
                      "Choose one with ↑ ↓ and press Enter. S scans again.")
        else:
            self._say("Nothing found yet. Check the device is in pairing mode, then press S to scan again.", C["amber"])
        self._focus()

    def pair(self):
        sel = self.lb.curselection()
        if not sel or self.busy:
            return
        mac, name, _ = self.devices[sel[0]]
        self.code.config(text="")
        self._say(f"Pairing with {name}… this can take up to a minute.", C["fg"])

        def work():
            rc, msg = bt_pair(mac, notify=lambda kind, text: self.q.put((kind, text)))
            self.q.put(("say", (f"{name}: {msg}", C["green"] if rc == 0 else C["red"])))
            self._log(("✔ Paired " if rc == 0 else "✖ Couldn't pair ") + f"{name}\n{msg}", ok=rc == 0)
        self._work(work)

    def rescue(self):
        if self.busy:
            return
        self._say("Restarting Bluetooth and reconnecting your paired devices… (about 15 seconds)", C["fg"])

        def work():
            rc, out = run_helper("bt-rescue", timeout=90)
            self.q.put(("say", (out or "Done.", C["green"] if rc == 0 else C["red"])))
            self._log(("✔ " if rc == 0 else "✖ ") + "Bluetooth rescue" + (f"\n{out}" if out else ""), ok=rc == 0)
        self._work(work)

    def close(self):
        root = self.master if self.app is None else None
        try:
            self.after_cancel(self._drain_id)
        except (AttributeError, tk.TclError):
            pass
        self.destroy()
        if root is not None:
            root.destroy()


# ---------------------------------------------------------------- Tailscale sign-in
class UpdateWindow(tk.Toplevel):
    """Shows an update's progress live. Closing it doesn't stop the update."""

    def __init__(self, app, app_only=False):
        super().__init__(app)
        self.app, self.app_only = app, app_only
        heading_text = "🔄  Update RPi500+ Task Manager" if app_only else "⬆  Update everything"
        self.title(heading_text.split("  ", 1)[1])
        self.configure(bg=C["panel"])
        self.geometry("720x520")
        self.transient(app)
        self.head = tk.Label(self, text=heading_text, bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold"))
        self.head.pack(
            anchor="w", padx=16, pady=(16, 2))
        self.status = tk.Label(self, text="Starting…", bg=C["panel"], fg=C["amber"], font=FONT_B, anchor="w",
                               justify="left", wraplength=680)
        self.status.pack(fill="x", padx=16)
        self.text = tk.Text(self, bg=C["bg"], fg=C["fg"], font=("DejaVu Sans Mono", 9), relief="flat", wrap="word",
                            highlightthickness=0, padx=8, pady=6)
        self.text.pack(fill="both", expand=True, padx=16, pady=8)
        self.text.tag_configure("step", foreground=C["accent"], font=("DejaVu Sans Mono", 9, "bold"))
        row = tk.Frame(self, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.reboot_btn = ttk.Button(row, text="🔄  Restart the Pi now", style="Accent.TButton",
                                     command=lambda: app.act_power("reboot"))
        tk.Label(row, text="Closing this window doesn't stop the update.", bg=C["panel"], fg=C["dim"],
                 font=FONT_S).pack(side="left")
        ttk.Button(row, text="Esc  Close", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self._last = None
        self.after(150, lambda: self.winfo_exists() and self.focus_force())
        self.after(300, self._poll)

    def _poll(self):
        if not self.winfo_exists():
            return
        st, t0, t1, rb, log = update_state()
        if not self.app_only and log.lstrip().startswith("== Checking for a newer"):
            self.app_only = True   # opened for an update that only installs the Task Manager
            self.head.config(text="🔄  Update RPi500+ Task Manager")
            self.title("Update RPi500+ Task Manager")
        if log != self._last:
            self._last = log
            at_end = self.text.yview()[1] > 0.98
            self.text.config(state="normal")
            self.text.delete("1.0", "end")
            for line in log.splitlines()[-400:]:
                self.text.insert("end", line + "\n", "step" if line.startswith("== ") else ())
            self.text.config(state="disabled")
            if at_end or st != "running":
                self.text.see("end")
        steps = [l for l in log.splitlines() if l.startswith("== ") and "/6 " in l]
        if st == "running":
            now = steps[-1][3:] if steps else "Starting…"
            self.status.config(text=f"{now}   ·   {fmt_dur(time.time() - t0)} so far", fg=C["amber"])
        elif st == "done":
            last = [l for l in log.splitlines() if l.startswith("== ")]
            msg = last[-1][3:] if (self.app_only and last) else "Everything is up to date."
            if self.app_only and rb:
                msg += " Close and reopen the Task Manager to use it."
            elif rb:
                msg += " Restart the Pi to finish."
            self.status.config(text="✔ " + msg, fg=C["green"])
            if rb and not self.app_only and not self.reboot_btn.winfo_ismapped():
                self.reboot_btn.pack(side="right", padx=(0, 8))
        elif st == "failed":
            last = [l for l in log.splitlines() if l.startswith("== ")]
            self.status.config(text="✖ " + (last[-1][3:] if last else "The update didn't finish."), fg=C["red"])
        self.after(1500, self._poll)


class WebPasswordDialog(tk.Toplevel):
    """Sets the web page's control password. Anyone on the network can look; changing things needs this."""

    def __init__(self, app, then_turn_on=False):
        super().__init__(app)
        self.app, self.then_turn_on = app, then_turn_on
        self.title("Web page password")
        self.configure(bg=C["panel"])
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text="🔑  Web page password", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=16, pady=(16, 4))
        tk.Label(self, text="Anyone on your network can open the web page and look. Starting the hotspot, ending "
                            "programs and the other controls need this password. Use at least 6 characters, and not "
                            "the hotspot password, since everyone on the hotspot knows that one.",
                 bg=C["panel"], fg=C["fg"], font=FONT_S, wraplength=440, justify="left").pack(anchor="w", padx=16)
        form = tk.Frame(self, bg=C["panel"])
        form.pack(fill="x", padx=16, pady=(8, 0))
        self.pw1, self.pw2 = tk.StringVar(), tk.StringVar()
        self.entries = []
        for r, (label, var) in enumerate((("Password", self.pw1), ("Type it again", self.pw2))):
            tk.Label(form, text=label, bg=C["panel"], fg=C["fg"], font=FONT_B, anchor="w").grid(
                row=r, column=0, sticky="w", pady=4)
            e = ttk.Entry(form, textvariable=var, width=28, font=FONT, show="•")
            e.grid(row=r, column=1, sticky="we", padx=(10, 0), pady=4)
            self.entries.append(e)
        self.show = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="Show", variable=self.show,
                        command=lambda: [e.config(show="" if self.show.get() else "•") for e in self.entries]).grid(
            row=0, column=2, padx=(8, 0))
        self.msg = tk.Label(self, text="", bg=C["panel"], fg=C["red"], font=FONT_S, wraplength=440, justify="left",
                            anchor="w")
        self.msg.pack(fill="x", padx=16, pady=(6, 0))
        row = tk.Frame(self, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=(8, 16))
        ttk.Button(row, text="Enter  Save" + (" & turn on" if then_turn_on else ""), style="Accent.TButton",
                   command=self.save).pack(side="left")
        ttk.Button(row, text="Esc  Cancel", command=self.destroy).pack(side="right")
        self.bind("<Return>", lambda e: self.save())
        self.bind("<KP_Enter>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(150, lambda: self.winfo_exists() and (self.focus_force(), self.entries[0].focus_set()))

    def save(self):
        a, b = self.pw1.get(), self.pw2.get()
        if len(a) < 6:
            self.msg.config(text="Please use at least 6 characters.")
            return
        if a != b:
            self.msg.config(text="Those two don't match. Type them again.")
            return
        if a == AP_PASS:
            self.msg.config(text="Please pick something different from the hotspot password.")
            return
        rc, out = set_web_password(a)
        if rc != 0:
            self.msg.config(text="Couldn't save it: " + (out.splitlines()[-1] if out else "unknown error"))
            return
        self.app.log("Web page password saved.", ok=True)
        turn_on = self.then_turn_on
        self.destroy()
        if turn_on:
            self.app.web_switch.set(True)
            self.app.act_web(True)


class ApSettingsDialog(tk.Toplevel):
    """Change the hotspot's Wi-Fi name and password. Works from the keyboard alone."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Hotspot name & password")
        self.configure(bg=C["panel"])
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text="📶  Hotspot name & password", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=16, pady=(16, 6))
        form = tk.Frame(self, bg=C["panel"])
        form.pack(fill="x", padx=16)
        self.ssid = tk.StringVar(value=AP_SSID)
        self.pw = tk.StringVar(value=AP_PASS)
        for r, (label, var, hint) in enumerate((("Network name", self.ssid, "1 to 32 characters"),
                                                ("Password", self.pw, "8 to 63 characters"))):
            tk.Label(form, text=label, bg=C["panel"], fg=C["fg"], font=FONT_B, anchor="w").grid(
                row=r * 2, column=0, sticky="w", pady=(6, 0))
            e = ttk.Entry(form, textvariable=var, width=34, font=FONT)
            e.grid(row=r * 2, column=1, sticky="we", padx=(10, 0), pady=(6, 0))
            tk.Label(form, text=hint, bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").grid(
                row=r * 2 + 1, column=1, sticky="w", padx=(10, 0))
            if r == 0:
                self.first = e
        self.msg = tk.Label(self, text="Everyone joining needs the new name and password. If the hotspot is on, "
                                       "it restarts and connected devices drop off until they join again.",
                            bg=C["panel"], fg=C["dim"], font=FONT_S, wraplength=440, justify="left", anchor="w")
        self.msg.pack(fill="x", padx=16, pady=(10, 4))
        row = tk.Frame(self, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=(6, 16))
        ttk.Button(row, text="Enter  Save", style="Accent.TButton", command=self.save).pack(side="left")
        ttk.Button(row, text="Back to default", command=self.defaults).pack(side="left", padx=6)
        ttk.Button(row, text="Esc  Cancel", command=self.destroy).pack(side="right")
        self.bind("<Return>", lambda e: self.save())
        self.bind("<KP_Enter>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        for v in (self.ssid, self.pw):
            v.trace_add("write", lambda *a: self.msg.cget("fg") == C["red"] and self.msg.config(fg=C["dim"], text=""))
        self.after(150, self._focus)

    def _focus(self):
        if self.winfo_exists():
            self.focus_force()
            self.first.focus_set()
            self.first.select_range(0, "end")

    def defaults(self):
        self.ssid.set(AP_SSID_DEFAULT)
        self.pw.set(AP_PASS_DEFAULT)
        self.msg.config(text=f"Press Save to go back to {AP_SSID_DEFAULT} / {AP_PASS_DEFAULT}.", fg=C["dim"])

    def save(self):
        ssid, pw = self.ssid.get(), self.pw.get()
        problem = ap_text_problem(ssid, pw)
        if problem:
            self.msg.config(text=problem, fg=C["red"])
            return
        if ssid == AP_SSID and pw == AP_PASS:
            self.destroy()
            return
        self.destroy()
        self.app.apply_ap_settings(ssid, pw)


class VpnLoginDialog(tk.Toplevel):
    """One-time Tailscale sign-in: shows the link as a QR code for a phone and waits until the Pi is connected."""

    def __init__(self, app, url):
        super().__init__(app)
        self.app, self.url = app, url
        self.title("Sign in to Tailscale")
        self.configure(bg=C["panel"])
        self.geometry("520x600")
        self.transient(app)
        tk.Label(self, text="🌍  Sign in to Tailscale", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=16, pady=(16, 4))
        tk.Label(self, text="One time only. Point your phone's camera at this code (or open the link on any device), "
                            "sign in, and press Connect. This Pi then joins your own private Tailscale network.",
                 bg=C["panel"], fg=C["fg"], font=FONT, wraplength=480, justify="left").pack(anchor="w", padx=16)
        self.qr = tk.Canvas(self, width=230, height=230, bg=C["panel"], highlightthickness=0)
        self.qr.pack(pady=12)
        draw_qr(self.qr, url, 230)
        link = ttk.Entry(self, font=FONT_S)
        link.insert(0, url)
        link.configure(state="readonly")
        link.pack(fill="x", padx=16)
        row = tk.Frame(self, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=10)
        ttk.Button(row, text="Copy link", command=self.copy).pack(side="left")
        ttk.Button(row, text="Open on this Pi", command=lambda: webbrowser.open(url)).pack(side="left", padx=6)
        ttk.Button(row, text="Esc  Close", command=self.destroy).pack(side="right")
        self.status = tk.Label(self, text="Waiting for you to sign in…", bg=C["panel"], fg=C["amber"],
                               font=(FAM, 11, "bold"), wraplength=480, justify="left", anchor="w")
        self.status.pack(fill="x", padx=16)
        tk.Label(self, text="Tip: install the Tailscale app on your phone and PC and sign in with the same account. "
                            "They can then reach this Pi from anywhere.",
                 bg=C["panel"], fg=C["dim"], font=FONT_S, wraplength=480, justify="left").pack(anchor="w", padx=16, pady=(8, 12))
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(150, lambda: self.winfo_exists() and self.focus_force())
        self.after(2000, self._poll)

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.url)
        self.status.config(text="Link copied.")

    def _poll(self):
        if not self.winfo_exists():
            return

        def work():
            v = vpn_status()
            self.after(0, lambda: self._show(v))
        threading.Thread(target=work, daemon=True).start()

    def _show(self, v):
        if not self.winfo_exists():
            return
        if v.get("state") == "Running":
            self.status.config(text=f"✔ Connected! This Pi is {v['ip']} on your Tailscale network.", fg=C["green"])
            self.app.log(f"✔ Tailscale on. This Pi is {v['ip']}", ok=True)
            self.app.slow.vpn_now = True
            self.after(4000, lambda: self.winfo_exists() and self.destroy())
        else:
            self.after(2000, self._poll)


# ---------------------------------------------------------------- stability test
STRESS_WORKER = r"""
import hashlib, sys, time
end = time.time() + float(sys.argv[1])
data = bytes(range(256)) * 4096
ref = hashlib.sha256(data).hexdigest()
ref_x = None
rounds = 0
while time.time() < end:
    for _ in range(8):
        if hashlib.sha256(data).hexdigest() != ref:
            print("MISMATCH", flush=True); sys.exit(3)
    x = 1
    for i in range(30000):
        x = (x * 1103515245 + 12345 + i) & 0x7FFFFFFF
    if ref_x is None:
        ref_x = x
    elif x != ref_x:
        print("MISMATCH", flush=True); sys.exit(3)
    rounds += 1
print(rounds, flush=True)
"""


class StabilityTest(tk.Toplevel):
    """Loads every core for a few minutes while checking the answers are right and watching heat,
    clock speed and the firmware's throttle flags. Ends with a plain verdict."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.procs = []
        self.running = False
        self.title("Stability test")
        self.configure(bg=C["panel"])
        self.geometry("620x560")
        self.minsize(560, 520)
        self.transient(app)

        tk.Label(self, text="🧪  Stability test", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=14, pady=(14, 2))
        self.setting = tk.Label(self, text="", bg=C["panel"], fg=C["dim"], font=FONT, anchor="w", justify="left")
        self.setting.pack(fill="x", padx=14)
        tk.Label(self, text="Runs all 4 cores flat out, checks every answer is correct, and watches temperature "
                            "and throttling. Save your work first: if the speed is too high, the Pi may freeze.",
                 bg=C["panel"], fg=C["dim"], font=FONT_S, wraplength=580, justify="left").pack(fill="x", padx=14, pady=(4, 6))

        dur = tk.Frame(self, bg=C["panel"])
        dur.pack(fill="x", padx=14)
        tk.Label(dur, text="Length:", bg=C["panel"], fg=C["fg"], font=FONT).pack(side="left")
        self.minutes = tk.IntVar(value=3)
        for m in (1, 3, 10):
            ttk.Radiobutton(dur, text=f"{m} min", value=m, variable=self.minutes).pack(side="left", padx=6)

        self.graph = Graph(self, [("Temperature", C["amber"])], height=130, maxlen=120, fixed_max=90,
                           fmt=lambda v: f"{v:.0f}°C")
        self.graph.pack(fill="x", padx=14, pady=(8, 6))
        stats = tk.Frame(self, bg=C["panel"])
        stats.pack(fill="x", padx=14)
        self.v = {}
        for i, key in enumerate(("Temperature", "Hottest", "CPU clock", "Time left")):
            tk.Label(stats, text=key, bg=C["panel"], fg=C["dim"], font=FONT_S).grid(row=0, column=i, sticky="w", padx=(0, 26))
            self.v[key] = tk.Label(stats, text="—", bg=C["panel"], fg=C["fg"], font=(FAM, 14, "bold"))
            self.v[key].grid(row=1, column=i, sticky="w", padx=(0, 26))
        lights = tk.Frame(self, bg=C["panel"])
        lights.pack(fill="x", padx=12, pady=(8, 0))
        self.l_power, self.l_throttle, self.l_hot, self.l_errors = (Light(lights, n) for n in
                                                                    ("Power", "Throttled", "Hot", "Wrong answers"))
        for w in (self.l_power, self.l_throttle, self.l_hot, self.l_errors):
            w.pack(side="left")
        self.bar = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.bar.pack(fill="x", padx=14, pady=(10, 4))
        self.verdict = tk.Label(self, text="Press Enter to start.", bg=C["panel"], fg=C["fg"], font=(FAM, 11, "bold"),
                                wraplength=580, justify="left", anchor="w")
        self.verdict.pack(fill="x", padx=14, pady=(4, 6))
        btns = tk.Frame(self, bg=C["panel"])
        btns.pack(fill="x", padx=14, pady=(0, 14))
        ttk.Button(btns, text="Enter  Start", style="Accent.TButton", command=self.start).pack(side="left")
        ttk.Button(btns, text="Esc  Stop / Close", command=self.stop_or_close).pack(side="left", padx=6)
        self.bind("<Return>", lambda e: self.start())
        self.bind("<Escape>", lambda e: self.stop_or_close())
        self.protocol("WM_DELETE_WINDOW", self.stop_or_close)
        self._show_setting()
        self.after(150, lambda: self.winfo_exists() and self.focus_force())

    def _show_setting(self):
        oc = read_oc()
        self.speed_text = oc.replace(" (overclocked)", "")
        self.setting.config(text=f"Testing the current setting: {oc}"
                                 + GPU_LEVEL_TEXT[read_gpu_boost()])

    def start(self):
        if self.running:
            return
        self.secs = self.minutes.get() * 60
        self.t0 = time.time()
        self.max_t = 0.0
        self.seen = 0
        self.errors = False
        self.running = True
        for w in (self.l_power, self.l_throttle, self.l_hot, self.l_errors):
            w.set(C["green"])
        try:
            os.makedirs(os.path.dirname(STABILITY_MARK), exist_ok=True)
            with open(STABILITY_MARK, "w") as f:   # if the Pi freezes, the app finds this after the restart
                json.dump({"speed": self.speed_text, "started": self.t0, "pid": os.getpid(),
                           "boot": psutil.boot_time()}, f)
        except OSError:
            pass
        n = psutil.cpu_count() or 4
        self.procs = [subprocess.Popen([sys.executable, "-c", STRESS_WORKER, str(self.secs)],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for _ in range(n)]
        self.verdict.config(text=f"Running on {n} cores… keep an eye on the temperature.", fg=C["fg"])
        self.app.log(f"▶ Stability test started ({self.minutes.get()} min at {self.speed_text})")
        self._tick()

    def _tick(self):
        if not self.running or not self.winfo_exists():
            return
        el = time.time() - self.t0
        t = cpu_temp() or 0.0
        self.max_t = max(self.max_t, t)
        self.graph.push(t)
        fr = psutil.cpu_freq()
        th = self.app.slow.get().get("throttled") or 0
        self.seen |= th & 0xF
        self.v["Temperature"].config(text=f"{t:.0f}°C", fg=C["red"] if t >= 80 else C["amber"] if t >= 70 else C["fg"])
        self.v["Hottest"].config(text=f"{self.max_t:.0f}°C")
        self.v["CPU clock"].config(text=f"{fr.current:.0f} MHz" if fr else "—")
        self.v["Time left"].config(text=fmt_dur(max(0, self.secs - el)))
        self.bar.config(value=min(100, el * 100 / self.secs))
        self.l_power.set(C["red"] if self.seen & 0x1 else C["green"])
        self.l_throttle.set(C["amber"] if self.seen & 0x6 else C["green"])
        self.l_hot.set(C["amber"] if self.seen & 0x8 else C["green"])
        done = [p for p in self.procs if p.poll() is not None]
        for p in done:
            if p.returncode != 0:
                self.errors = True
                self.l_errors.set(C["red"])
        if self.errors or len(done) == len(self.procs):
            self._finish(stopped=False)
        else:
            self.after(1000, self._tick)

    def _kill(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
        self.procs = []

    def _finish(self, stopped):
        self.running = False
        self._kill()
        try:
            os.remove(STABILITY_MARK)
        except OSError:
            pass
        self.bar.config(value=0 if stopped else 100)
        hot = f"Hottest {self.max_t:.0f}°C."
        if stopped:
            text, color, ok = "Stopped. No verdict.", C["dim"], None
        elif self.errors:
            text, color, ok = (f"✖ FAILED: the CPU got wrong answers at {self.speed_text}. This speed isn't stable on "
                               "your board. Choose a lower speed and reboot."), C["red"], False
        elif self.seen & 0x1:
            text, color, ok = (f"⚠ POWER PROBLEM: the supply dipped under load. {hot} Use the 27 W supply or a stronger "
                               "battery bank before trusting this speed."), C["amber"], False
        elif self.seen & 0xE:
            text, color, ok = (f"⚠ STABLE, BUT HOT: no errors, but it got hot enough to slow itself down. {hot} Short "
                               "bursts get the full speed, long heavy jobs won't."), C["amber"], True
        else:
            text, color, ok = f"✔ PASSED at {self.speed_text}. No errors, no throttling. {hot}", C["green"], True
        self.verdict.config(text=text, fg=color)
        if ok is not None:
            self.app.log(("✔ " if ok else "✖ ") + "Stability test: " + text.lstrip("✔✖⚠ "), ok=ok)

    def stop_or_close(self):
        if self.running:
            self._finish(stopped=True)
        else:
            self._kill()
            self.destroy()


# ---------------------------------------------------------------- graphics test
GFX_LEVEL_NAME = {0: "Off", 1: "Stage 1", 2: "Stage 2", 3: "Stage 3"}


def glmark2_cmd():
    """The glmark2 build that suits this desktop (Wayland or X11), or None if it isn't installed."""
    wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
    order = (["glmark2-es2-wayland", "glmark2-wayland", "glmark2-es2", "glmark2"] if wayland
             else ["glmark2-es2", "glmark2", "glmark2-es2-wayland", "glmark2-wayland"])
    for name in order:
        if shutil.which(name):
            return name
    return None


def gpu_clock_mhz():
    """The graphics chip's speed right now (it drops when idle)."""
    m = re.search(r"=(\d+)", vcgen("measure_clock", "v3d"))
    return int(m.group(1)) / 1e6 if m else None


def gpu_freq_applied():
    """The graphics speed the firmware actually started with (changes in config.txt need a reboot)."""
    m = re.search(r"=(\d+)", vcgen("get_config", "gpu_freq"))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def load_gfx_scores():
    try:
        with open(GFX_SCORES) as f:
            return json.load(f)[-30:]
    except (OSError, ValueError):
        return []


class GraphicsTest(tk.Toplevel):
    """Runs the glmark2 graphics benchmark: checks the graphics boost really took effect, gives a score to
    compare Off / Stage 1 / 2 / 3, and watches heat, throttling and crashes. Ends with a plain verdict."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.proc = None
        self.running = False
        self.lines = queue.Queue()
        self.title("Graphics test")
        self.configure(bg=C["panel"])
        self.geometry("660x660")
        self.minsize(600, 600)
        self.transient(app)

        tk.Label(self, text="🎮  Graphics test", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=14, pady=(14, 2))
        self.setting = tk.Label(self, text="", bg=C["panel"], fg=C["dim"], font=FONT, anchor="w", justify="left",
                                wraplength=620)
        self.setting.pack(fill="x", padx=14)
        tk.Label(self, text="Opens a window of moving 3D scenes and measures how fast the graphics chip draws them "
                            "(the glmark2 score: higher is faster). Run it at Off and each stage to see which "
                            "is fastest on your Pi. Save your work first: if a setting is too high, the Pi may freeze. "
                            "Don't move or cover the test window while it runs.",
                 bg=C["panel"], fg=C["dim"], font=FONT_S, wraplength=620, justify="left").pack(fill="x", padx=14, pady=(4, 6))

        mode = tk.Frame(self, bg=C["panel"])
        mode.pack(fill="x", padx=14)
        tk.Label(mode, text="Test:", bg=C["panel"], fg=C["fg"], font=FONT).pack(side="left")
        self.mode = tk.StringVar(value="score")
        for val, text in (("score", "Score (about 6 min)"), ("5", "Stress 5 min"), ("10", "Stress 10 min")):
            ttk.Radiobutton(mode, text=text, value=val, variable=self.mode).pack(side="left", padx=6)

        self.graph = Graph(self, [("Graphics clock", C["accent"]), ("Temperature ×10", C["amber"])], height=120,
                           maxlen=120, fixed_max=1200, fmt=lambda v: f"{v:.0f} MHz")
        self.graph.pack(fill="x", padx=14, pady=(8, 6))
        stats = tk.Frame(self, bg=C["panel"])
        stats.pack(fill="x", padx=14)
        self.v = {}
        for i, key in enumerate(("Graphics clock", "Temperature", "Scene", "FPS", "Time")):
            tk.Label(stats, text=key, bg=C["panel"], fg=C["dim"], font=FONT_S).grid(row=0, column=i, sticky="w", padx=(0, 20))
            self.v[key] = tk.Label(stats, text="—", bg=C["panel"], fg=C["fg"], font=(FAM, 13, "bold"))
            self.v[key].grid(row=1, column=i, sticky="w", padx=(0, 20))
        lights = tk.Frame(self, bg=C["panel"])
        lights.pack(fill="x", padx=12, pady=(8, 0))
        self.l_speed, self.l_power, self.l_throttle, self.l_crash = (Light(lights, n) for n in
                                                                     ("At set speed", "Power", "Throttled", "Crashed"))
        for w in (self.l_speed, self.l_power, self.l_throttle, self.l_crash):
            w.pack(side="left")
        self.bar = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.bar.pack(fill="x", padx=14, pady=(10, 4))
        self.verdict = tk.Label(self, text="Press Enter to start.", bg=C["panel"], fg=C["fg"], font=(FAM, 11, "bold"),
                                wraplength=620, justify="left", anchor="w")
        self.verdict.pack(fill="x", padx=14, pady=(4, 6))

        tk.Label(self, text="Your results (newest first)", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(anchor="w", padx=14)
        self.results = tk.Text(self, height=6, bg=C["bg"], fg=C["fg"], font=("DejaVu Sans Mono", 9), relief="flat",
                               highlightthickness=0, padx=8, pady=4)
        self.results.pack(fill="x", padx=14, pady=(2, 8))

        btns = tk.Frame(self, bg=C["panel"])
        btns.pack(fill="x", padx=14, pady=(0, 14))
        self.start_btn = ttk.Button(btns, text="Enter  Start", style="Accent.TButton", command=self.start)
        self.start_btn.pack(side="left")
        ttk.Button(btns, text="Esc  Stop / Close", command=self.stop_or_close).pack(side="left", padx=6)
        self.bind("<Return>", lambda e: self.start())
        self.bind("<Escape>", lambda e: self.stop_or_close())
        self.protocol("WM_DELETE_WINDOW", self.stop_or_close)
        self._show_setting()
        self._show_results()
        self.after(150, lambda: self.winfo_exists() and self.focus_force())

    def _show_setting(self):
        self.level = read_gpu_boost()
        self.expect = GPU_BOOST_MHZ[min(self.level, len(GPU_BOOST_MHZ) - 1)]
        self.applied = gpu_freq_applied()
        text = f"Graphics boost: {GFX_LEVEL_NAME[self.level]} ({self.expect} MHz)  ·  CPU: {read_oc()}"
        self.pending = bool(self.applied and self.applied != self.expect)
        if self.pending:
            text += (f"\n⚠ The Pi is still running graphics at {self.applied} MHz. The new setting applies after a "
                     "reboot, so restart the Pi before testing it.")
        self.setting.config(text=text, fg=C["amber"] if self.pending else C["dim"])

    def _show_results(self):
        rows = load_gfx_scores()
        best = max((r.get("score", 0) for r in rows), default=0)
        self.results.config(state="normal")
        self.results.delete("1.0", "end")
        if not rows:
            self.results.insert("end", "No results yet. Run a Score test at each graphics setting to compare them.")
        for r in reversed(rows):
            mark = "  ★ best" if r.get("score") == best and best else ""
            self.results.insert("end", f"{r.get('when', '?'):<17} {r.get('setting', '?'):<26} score {r.get('score', 0):>6}"
                                       f"   hottest {r.get('hottest', 0):.0f}°C{mark}\n")
        self.results.config(state="disabled")

    def start(self):
        if self.running:
            return
        cmd = glmark2_cmd()
        if not cmd:
            if not messagebox.askyesno(APP_NAME, "The Graphics test uses glmark2, a free graphics benchmark that isn't "
                                                 "installed yet (about 10 MB).\n\nInstall it now? It needs internet.",
                                       parent=self):
                return
            self.verdict.config(text="Installing glmark2…", fg=C["amber"])

            def done(rc):
                if self.winfo_exists():
                    if rc == 0 and glmark2_cmd():
                        self.verdict.config(text="glmark2 installed. Press Enter to start.", fg=C["fg"])
                    else:
                        self.verdict.config(text="✖ Couldn't install glmark2 (see the log).", fg=C["red"])
            self.app.run_action("Install graphics benchmark", lambda: run_helper("gfx-install", timeout=600), on_done=done)
            return
        self._show_setting()
        if self.pending and not messagebox.askyesno(APP_NAME, "The new graphics setting hasn't been applied yet (it "
                                                              "needs a reboot). Test the current speed anyway?", parent=self):
            return
        m = self.mode.get()
        self.secs = 0 if m == "score" else int(m) * 60
        self.t0 = time.time()
        self.max_t, self.max_clk, self.seen = 0.0, 0.0, 0
        self.score, self.stopped, self.errors = None, False, []
        self.running = True
        for w in (self.l_speed, self.l_power, self.l_throttle, self.l_crash):
            w.set(C["green"])
        self.l_speed.set(None)
        self.setting_text = f"{GFX_LEVEL_NAME[self.level]} ({self.applied or self.expect} MHz)"
        try:
            os.makedirs(os.path.dirname(GFX_MARK), exist_ok=True)
            with open(GFX_MARK, "w") as f:   # if the Pi freezes, the app finds this after the restart
                json.dump({"setting": self.setting_text, "started": self.t0, "pid": os.getpid(),
                           "boot": psutil.boot_time()}, f)
        except OSError:
            pass
        args = [cmd, "-s", "800x600"] + ([] if m == "score" else ["--run-forever"])
        if shutil.which("stdbuf"):
            args = ["stdbuf", "-oL"] + args
        try:
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         bufsize=1, start_new_session=True)
        except OSError as e:
            self.running = False
            self.verdict.config(text=f"✖ Couldn't start glmark2: {e}", fg=C["red"])
            return
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        self.verdict.config(text="Running… the test window shows the moving scenes.", fg=C["fg"])
        self.app.log(f"▶ Graphics test started ({'score' if m == 'score' else m + ' min stress'} at {self.setting_text})")
        self._tick()

    def _read(self, proc):
        for line in proc.stdout:
            self.lines.put(line.rstrip())

    def _tick(self):
        if not self.running or not self.winfo_exists():
            return
        el = time.time() - self.t0
        while not self.lines.empty():
            line = self.lines.get()
            m = re.match(r"\[(\w[\w-]*)\].*FPS:\s*(\d+)", line)
            if m:
                self.v["Scene"].config(text=m.group(1))
                self.v["FPS"].config(text=m.group(2))
            m = re.search(r"glmark2 Score:\s*(\d+)", line)
            if m:
                self.score = int(m.group(1))
            if re.search(r"\b(Error|error|failed|Failed)\b", line) and "FPS" not in line:
                self.errors.append(line.strip())
        t = cpu_temp() or 0.0
        clk = gpu_clock_mhz() or 0.0
        self.max_t, self.max_clk = max(self.max_t, t), max(self.max_clk, clk)
        self.graph.push(clk, t * 10)
        th = self.app.slow.get().get("throttled") or 0
        self.seen |= th & 0xF
        self.v["Graphics clock"].config(text=f"{clk:.0f} MHz" if clk else "—")
        self.v["Temperature"].config(text=f"{t:.0f}°C", fg=C["red"] if t >= 80 else C["amber"] if t >= 70 else C["fg"])
        self.v["Time"].config(text=fmt_dur(max(0, self.secs - el)) + " left" if self.secs else fmt_dur(el))
        self.bar.config(value=min(100, el * 100 / self.secs) if self.secs else min(95, el * 100 / 360))
        if el > 8 and self.max_clk:
            self.l_speed.set(C["green"] if self.max_clk >= (self.applied or self.expect) - 25 else C["amber"])
        self.l_power.set(C["red"] if self.seen & 0x1 else C["green"])
        self.l_throttle.set(C["amber"] if self.seen & 0xE else C["green"])
        ended = self.proc.poll() is not None
        if ended or (self.secs and el >= self.secs):
            self._finish(crashed=ended and (self.proc.returncode != 0 or (not self.secs and self.score is None)))
        else:
            self.after(1000, self._tick)

    def _kill(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                p.terminate()
        self.proc = None

    def _finish(self, crashed=False, stopped=False):
        self.running = False
        self._kill()
        while not self.lines.empty():   # pick up the score line if it arrived at the very end
            m = re.search(r"glmark2 Score:\s*(\d+)", self.lines.get())
            if m:
                self.score = int(m.group(1))
        try:
            os.remove(GFX_MARK)
        except OSError:
            pass
        self.bar.config(value=0 if stopped else 100)
        hot = f"Hottest {self.max_t:.0f}°C."
        target = self.applied or self.expect
        slow = (f" The graphics chip only reached {self.max_clk:.0f} of {target} MHz, so it was held back "
                "(heat or power)." if self.max_clk and self.max_clk < target - 25 else "")
        score = f" Score: {self.score}." if self.score else ""
        if stopped:
            text, color, ok = "Stopped. No verdict.", C["dim"], None
        elif crashed:
            why = f" ({self.errors[-1][:120]})" if self.errors else ""
            text, color, ok = (f"✖ FAILED: the graphics test stopped by itself at {self.setting_text}{why}. If the screen "
                               "glitched, this graphics speed isn't stable on your board: pick a lower one and reboot."), \
                C["red"], False
            self.l_crash.set(C["red"])
        elif self.seen & 0x1:
            text, color, ok = (f"⚠ POWER PROBLEM: the supply dipped while drawing.{score} {hot} Use the official "
                               "power supply before trusting this speed."), C["amber"], False
        elif self.seen & 0xE or slow:
            text, color, ok = (f"⚠ STABLE, BUT HELD BACK: no crashes, but it slowed itself down.{score} {hot}{slow} "
                               "A higher setting won't help much until it runs cooler."), C["amber"], True
        else:
            text, color, ok = (f"✔ PASSED at {self.setting_text}.{score} No crashes, no throttling, "
                               f"ran at {self.max_clk:.0f} MHz. {hot}"), C["green"], True
        self.verdict.config(text=text, fg=color)
        if self.score and not stopped and not crashed:
            rows = load_gfx_scores()
            rows.append({"when": time.strftime("%b %d %I:%M %p"), "setting": self.setting_text + f", CPU {read_oc().split(' (')[0]}",
                         "score": self.score, "hottest": round(self.max_t)})
            try:
                os.makedirs(os.path.dirname(GFX_SCORES), exist_ok=True)
                with open(GFX_SCORES, "w") as f:
                    json.dump(rows[-30:], f)
            except OSError:
                pass
            self._show_results()
        if ok is not None:
            self.app.log(("✔ " if ok else "✖ ") + "Graphics test: " + text.lstrip("✔✖⚠ "), ok=ok)

    def stop_or_close(self):
        if self.running:
            self._finish(stopped=True)
        else:
            self._kill()
            self.destroy()


# ---------------------------------------------------------------- Who's Connected window
class PeopleWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title(f"Who's connected — {AP_SSID}")
        self.configure(bg=C["bg"])
        self.geometry("1020x660")
        self.minsize(760, 480)

        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill="x", padx=12, pady=(12, 6))
        tk.Label(top, text=f"👥  Who's connected to {AP_SSID}", bg=C["bg"], fg=C["fg"], font=FONT_H).pack(side="left")
        self.state = Light(top, "", C["bg"])
        self.state.pack(side="left", padx=14)

        now = panel(self)
        now.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        hdr = tk.Frame(now, bg=C["panel"])
        hdr.pack(fill="x", padx=10, pady=(8, 4))
        self.now_title = heading(hdr, "Connected right now")
        self.now_title.pack(side="left")
        ttk.Button(hdr, text="Disconnect selected (Del)", style="Danger.TButton",
                   command=self.kick).pack(side="right")
        cols = [("name", "Device name", 190, "w"), ("ip", "IP address", 120, "w"), ("mac", "MAC address", 150, "w"),
                ("signal", "Signal", 150, "w"), ("since", "Joined at", 90, "w"), ("dur", "Connected for", 120, "e"),
                ("data", "Data used", 100, "e")]
        self.now_tree = self._tree(now, cols, 7)

        hist = panel(self)
        hist.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        hdr2 = tk.Frame(hist, bg=C["panel"])
        hdr2.pack(fill="x", padx=10, pady=(8, 4))
        heading(hdr2, "Visitor log").pack(side="left")
        ttk.Button(hdr2, text="📂 Open log", command=self.open_log).pack(side="right")
        ttk.Button(hdr2, text="💾 Save report to Desktop (Ctrl+S)", style="Accent.TButton",
                   command=self.save).pack(side="right", padx=6)
        self.auto = ToggleSwitch(hdr2, "Auto-save", app.visitors.autosave, command=self.set_auto)
        self.auto.pack(side="right", padx=(0, 10))
        cols2 = [("when", "When", 160, "w"), ("event", "Event", 150, "w"), ("name", "Device name", 150, "w"),
                 ("ip", "IP address", 115, "w"), ("mac", "MAC address", 145, "w"), ("stayed", "Stayed", 75, "e"),
                 ("data", "Data", 85, "e")]
        self.hist_tree = self._tree(hist, cols2, 8)
        self.hist_tree.tag_configure("Joined", foreground=C["green"])
        self.hist_tree.tag_configure("Left", foreground=C["amber"])
        self.hist_tree.tag_configure("sys", foreground=C["accent"])

        self.foot = tk.Label(self, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w", padx=10, pady=4)
        self.foot.pack(fill="x", side="bottom")

        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Delete>", lambda e: self.kick())
        self.bind("<Control-s>", lambda e: self.save())
        self.bind("<Control-a>", lambda e: self.auto.toggle())
        self._hist_len = -1
        self.now_tree.focus_set()
        self.refresh()

    def _tree(self, parent, cols, height):
        wrap = tk.Frame(parent, bg=C["panel"])
        wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        t = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", height=height, selectmode="browse")
        for key, title, width, anchor in cols:
            t.heading(key, text=title)
            stretch = key in ("name", "event")
            t.column(key, width=width, minwidth=60 if stretch else width, anchor=anchor, stretch=stretch)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return t

    def refresh(self):
        if not self.winfo_exists():
            return
        v = self.app.visitors
        now = time.time()
        sd = self.app.slow.get()
        if sd.get("ap_on"):
            self.state.set(C["green"], f"Hotspot ON  ·  password {AP_PASS}  ·  Pi at {AP_IP}")
        else:
            self.state.set(C["off"], "Hotspot is off — press Ctrl+H in the Task Manager to start it")
        self.now_title.config(text=f"Connected right now  ({len(v.active)})")

        rows = sorted(v.active.values(), key=lambda a: a["first"])
        want = [a["mac"] for a in rows]
        if list(self.now_tree.get_children()) != want:
            sel = self.now_tree.selection()
            self.now_tree.delete(*self.now_tree.get_children())
            for mac in want:
                self.now_tree.insert("", "end", iid=mac)
            if sel and self.now_tree.exists(sel[0]):
                self.now_tree.selection_set(sel[0])
        for a in rows:
            sig = a.get("signal")
            self.now_tree.item(a["mac"], values=(
                a.get("name") or "(no name)", a.get("ip") or "…", a["mac"],
                f"{sig} dBm  {signal_words(sig)}" if sig is not None else "—",
                time.strftime("%I:%M %p", time.localtime(a["first"])).lstrip("0"),
                fmt_dur(now - a["first"]), fmt_bytes(a.get("rx", 0) + a.get("tx", 0))))

        if len(v.history) != self._hist_len or (v.history and self.hist_tree.get_children() == ()):
            self._hist_len = len(v.history)
            self.hist_tree.delete(*self.hist_tree.get_children())
            for r in reversed(v.history):
                ev = r.get("Event", "")
                self.hist_tree.insert("", "end", values=(
                    f"{r.get('Date', '')} {r.get('Time', '')}", ev, r.get("Device name", ""), r.get("IP address", ""),
                    r.get("MAC address", ""), r.get("Stayed", ""), r.get("Data used", "")),
                    tags=(ev if ev in ("Joined", "Left") else "sys",))
        short = lambda p: p.replace(os.path.expanduser("~"), "~", 1)
        if v.error:
            text, color = v.error, C["red"]
        elif v.autosave:
            text, color = (f"Auto-save ON — saving to your Desktop as people come and go  "
                           f"({VISITOR_LOG}  +  {LIVE_REPORT})"), C["green"]
        else:
            n = len(v.unsaved)
            text = (f"Auto-save OFF — {n} event{'s' if n != 1 else ''} not saved yet. Press Save (Ctrl+S) "
                    "or turn Auto-save on to write them to the Desktop.") if n else \
                   "Auto-save OFF — nothing is written to the Desktop until you press Save (Ctrl+S)."
            color = C["amber"] if n else C["dim"]
        self.foot.config(text=text, fg=color)
        if self.auto.value != v.autosave:
            self.auto.set(v.autosave)
        self.after(1000, self.refresh)

    def set_auto(self, on):
        self.app.visitors.set_autosave(on)
        self.app.log("Visitor auto-save turned " + ("ON — saving to the Desktop as things happen" if on
                                                    else "OFF — save by hand with Ctrl+S"), ok=True)

    def kick(self):
        sel = self.now_tree.selection()
        if not sel:
            return
        mac = sel[0]
        a = self.app.visitors.active.get(mac, {})
        who = a.get("name") or a.get("ip") or mac
        if messagebox.askyesno(APP_NAME, f"Disconnect {who}?\n\nThey can rejoin if they still have the password.",
                               parent=self):
            self.app.run_action(f"Disconnect {who}", lambda: run_helper("kick", mac))

    def save(self):
        try:
            path = self.app.visitors.save_report()
            self.app.log(f"Saved visitor report to {path}", ok=True)
            messagebox.showinfo(APP_NAME, f"Saved to your Desktop:\n\n{os.path.basename(path)}", parent=self)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Couldn't save the report:\n{e}", parent=self)

    def open_log(self):
        path = self.app.visitors.path
        if not os.path.exists(path):
            messagebox.showinfo(APP_NAME, "Nothing saved yet. The log file appears on the Desktop once someone joins "
                                "(with Auto-save on) or when you press Save.", parent=self)
            return
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def apply_style(root):
    """Dark theme for ttk widgets (shared by the main window and the Bluetooth window)."""
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=C["bg"], foreground=C["fg"], fieldbackground=C["panel2"], font=FONT,
                bordercolor=C["grid"], lightcolor=C["panel2"], darkcolor=C["panel2"])
    s.configure("TFrame", background=C["bg"])
    s.configure("TNotebook", background=C["bg"], borderwidth=0, tabmargins=(0, 4, 0, 0))
    s.configure("TNotebook.Tab", background=C["panel"], foreground=C["dim"], padding=(14, 6), font=FONT_B)
    s.map("TNotebook.Tab", background=[("selected", C["panel2"])], foreground=[("selected", C["fg"])])
    s.configure("Treeview", background=C["panel"], fieldbackground=C["panel"], foreground=C["fg"],
                rowheight=22, borderwidth=0)
    s.configure("Treeview.Heading", background=C["panel2"], foreground=C["fg"], relief="flat", font=FONT_B)
    s.map("Treeview.Heading", background=[("active", "#34404d")])
    s.map("Treeview", background=[("selected", C["accent"])], foreground=[("selected", "#000")])
    s.configure("TButton", background=C["panel2"], foreground=C["fg"], padding=(10, 6))
    s.map("TButton", background=[("active", "#34404d"), ("focus", "#2f3a46")])
    s.configure("Accent.TButton", background="#1d5a88")
    s.map("Accent.TButton", background=[("active", "#2a78b3"), ("focus", "#236ca0")])
    s.configure("OC.TButton", padding=(2, 6))          # overclock presets: room for the ○ / ◉ dot
    s.configure("OCOn.TButton", padding=(2, 6), background="#1d5a88")
    s.map("OCOn.TButton", background=[("active", "#2a78b3"), ("focus", "#236ca0")])
    s.configure("Danger.TButton", background="#7a2630")
    s.map("Danger.TButton", background=[("active", "#9a3140"), ("focus", "#8a2c38")])
    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=C["panel"], foreground=C["fg"])
        s.configure(w, indicatorbackground=C["panel2"], indicatorforeground=C["accent"])   # dot / tick colour
        s.map(w, background=[("active", C["panel"])], indicatorbackground=[("active", C["panel2"])],
              indicatorforeground=[("selected", C["accent"])])
    s.configure("TEntry", fieldbackground=C["panel2"], foreground=C["fg"], insertcolor=C["fg"])
    s.configure("TCombobox", fieldbackground=C["panel2"], foreground=C["fg"], background=C["panel2"],
                arrowcolor=C["fg"])
    s.map("TCombobox", fieldbackground=[("readonly", C["panel2"])], foreground=[("readonly", C["fg"])],
          selectbackground=[("readonly", C["panel2"])], selectforeground=[("readonly", C["fg"])])
    root.option_add("*TCombobox*Listbox.background", C["panel2"])
    root.option_add("*TCombobox*Listbox.foreground", C["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
    s.configure("Vertical.TScrollbar", background=C["panel2"], troughcolor=C["panel"], arrowcolor=C["dim"])


# ---------------------------------------------------------------- main window

class ConfirmCountdown(tk.Toplevel):
    """'Keep these settings?' with a countdown: no answer in time means the old setting comes back."""

    def __init__(self, app, question, secs, on_keep, on_revert):
        super().__init__(app)
        self.title(APP_NAME)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.left, self.on_keep, self.on_revert, self.done = secs, on_keep, on_revert, False
        tk.Label(self, text=question, bg=C["panel"], fg=C["fg"], font=(FAM, 13, "bold")).pack(padx=20, pady=(16, 4))
        self.lbl = tk.Label(self, text="", bg=C["panel"], fg=C["dim"], font=FONT)
        self.lbl.pack(padx=20)
        row = tk.Frame(self, bg=C["panel"])
        row.pack(pady=(10, 16))
        ttk.Button(row, text="Enter  Keep", style="Accent.TButton", command=self.keep).pack(side="left", padx=6)
        ttk.Button(row, text="Esc  Go back", command=self.revert).pack(side="left", padx=6)
        self.bind("<Return>", lambda e: self.keep())
        self.bind("<Escape>", lambda e: self.revert())
        self.protocol("WM_DELETE_WINDOW", self.revert)
        self._tick()
        self.after(100, lambda: self.winfo_exists() and self.focus_force())

    def _tick(self):
        if self.done or not self.winfo_exists():
            return
        self.lbl.config(text=f"Going back to the old setting in {self.left} s")
        if self.left <= 0:
            self.revert()
            return
        self.left -= 1
        self.after(1000, self._tick)

    def keep(self):
        if not self.done:
            self.done = True
            self.destroy()
            self.on_keep()

    def revert(self):
        if not self.done:
            self.done = True
            self.destroy()
            self.on_revert()


# ---------------------------------------------------------------- built-in games (simple, keyboard only)
class GameWindow(tk.Toplevel):
    """Base for the little games: a canvas, a score line, P to pause, Enter to restart, Esc to close."""
    W, H, TICK, TITLE, HELP = 600, 440, 100, "Game", ""

    def __init__(self, app):
        super().__init__(app)
        self.title(self.TITLE)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.info = tk.Label(self, text="", bg=C["panel"], fg=C["fg"], font=FONT_B, anchor="w")
        self.info.pack(fill="x", padx=10, pady=(8, 2))
        self.cv = tk.Canvas(self, width=self.W, height=self.H, bg="#0b1020", highlightthickness=0)
        self.cv.pack(padx=10)
        tk.Label(self, text=self.HELP + "   ·   P pause · Enter new game · Esc close", bg=C["panel"], fg=C["dim"],
                 font=FONT_S).pack(fill="x", padx=10, pady=(2, 8))
        self.keys = set()
        self.bind("<KeyPress>", self._down)
        self.bind("<KeyRelease>", lambda e: self.keys.discard(WASD.get(e.keysym, e.keysym)))
        self.bind("<Escape>", lambda e: self.destroy())
        self.best = 0
        self._job = None
        self.new_game()
        self.after(100, lambda: self.winfo_exists() and self.focus_force())

    def _down(self, e):
        k = WASD.get(e.keysym, e.keysym)   # W A S D work like the arrow keys
        if k in ("p", "P"):
            self.paused = not self.paused
            return
        if k == "Return":
            self.new_game()
            return
        self.keys.add(k)
        self.key(k)

    def key(self, k):
        pass

    def new_game(self):
        self.score, self.over, self.paused = 0, False, False
        self.reset()
        if self._job:
            self.after_cancel(self._job)
        self._loop()

    def _loop(self):
        if not self.winfo_exists():
            return
        if not self.over and not self.paused:
            self.step()
        self.cv.delete("all")
        self.draw()
        if self.over:
            self.best = max(self.best, self.score)
            self.cv.create_text(self.W / 2, self.H / 2, text="GAME OVER", fill="#ff6b6b", font=(FAM, 28, "bold"))
            self.cv.create_text(self.W / 2, self.H / 2 + 36, text="Enter to play again", fill="#ffffff", font=FONT_B)
        elif self.paused:
            self.cv.create_text(self.W / 2, self.H / 2, text="PAUSED", fill="#ffffff", font=(FAM, 24, "bold"))
        self.info.config(text=f"{self.TITLE}    Score {self.score}    Best {max(self.best, self.score)}" + self.extra())
        self._job = self.after(self.speed(), self._loop)

    def speed(self):
        return self.TICK

    def extra(self):
        return ""


class SnakeGame(GameWindow):
    """Snake: eat the apples, grow longer, don't hit the walls or yourself."""
    TITLE, HELP, CELL = "Snake", "Arrow keys or W A S D steer", 20
    W, H = 600, 440

    def reset(self):
        self.cols, self.rows = self.W // self.CELL, self.H // self.CELL
        cx, cy = self.cols // 2, self.rows // 2
        self.body = [(cx - i, cy) for i in range(4)]
        self.dir = self.next_dir = (1, 0)
        self.grow, self.level = 0, 1
        self.food = self._free()

    def _free(self):
        import random
        while True:
            p = (random.randrange(1, self.cols - 1), random.randrange(1, self.rows - 1))
            if p not in self.body:
                return p

    def key(self, k):
        d = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}.get(k)
        if d and (d[0] != -self.dir[0] or d[1] != -self.dir[1]):
            self.next_dir = d

    def speed(self):
        return max(45, 130 - self.level * 10)

    def extra(self):
        return f"    Level {self.level}    Length {len(self.body)}"

    def step(self):
        self.dir = self.next_dir
        hx, hy = self.body[0][0] + self.dir[0], self.body[0][1] + self.dir[1]
        if not (0 < hx < self.cols - 1 and 0 < hy < self.rows - 1) or (hx, hy) in self.body[:-1]:
            self.over = True
            return
        self.body.insert(0, (hx, hy))
        if (hx, hy) == self.food:
            self.score += 10 * self.level
            self.grow += 3
            self.food = self._free()
            if self.score >= self.level * 100:
                self.level += 1
        if self.grow:
            self.grow -= 1
        else:
            self.body.pop()

    def draw(self):
        c, cv = self.CELL, self.cv
        cv.create_rectangle(0, 0, self.W, c, fill="#3b4a7a", width=0)
        cv.create_rectangle(0, self.H - c, self.W, self.H, fill="#3b4a7a", width=0)
        cv.create_rectangle(0, 0, c, self.H, fill="#3b4a7a", width=0)
        cv.create_rectangle(self.W - c, 0, self.W, self.H, fill="#3b4a7a", width=0)
        fx, fy = self.food
        cv.create_oval(fx * c + 3, fy * c + 3, fx * c + c - 3, fy * c + c - 3, fill="#ff5d5d", width=0)
        for i, (x, y) in enumerate(self.body):
            cv.create_rectangle(x * c + 1, y * c + 1, x * c + c - 1, y * c + c - 1,
                                fill="#ffd34d" if i == 0 else "#7ad36b", width=0)


class HopperGame(GameWindow):
    """Road Hopper: get the frog across the road and the river to a free spot at the top."""
    TITLE, HELP, TICK = "Road Hopper", "Arrow keys or W A S D hop", 50
    W, H, S = 600, 480, 40   # 12 rows of 40 px

    def reset(self):
        self.lives, self.homes, self.level = 3, [False] * 5, 1
        self._lanes()
        self._frog_home()

    def _lanes(self):
        import random
        sp = 1 + (self.level - 1) * 0.35
        # row: (kind, speed px/tick, length px, gap px)
        self.lane_def = {10: ("car", 2.0 * sp, 60, 170), 9: ("car", -2.6 * sp, 50, 200), 8: ("car", 3.2 * sp, 80, 230),
                         7: ("car", -2.2 * sp, 50, 150), 5: ("log", 1.4 * sp, 140, 120), 4: ("log", -1.8 * sp, 100, 140),
                         3: ("log", 1.1 * sp, 180, 130), 2: ("log", -1.5 * sp, 120, 120)}
        self.objs = {}
        for row, (kind, v, ln, gap) in self.lane_def.items():
            x, lst = random.randrange(0, gap), []
            while x < self.W + ln:
                lst.append(x)
                x += ln + gap
            self.objs[row] = lst

    def _frog_home(self):
        self.fx, self.fy = self.W / 2 - self.S / 2, 11

    def key(self, k):
        if self.over or self.paused:
            return
        if k == "Up":
            self.fy -= 1
            self.score += 5
        elif k == "Down" and self.fy < 11:
            self.fy += 1
        elif k == "Left":
            self.fx = max(0, self.fx - self.S)
        elif k == "Right":
            self.fx = min(self.W - self.S, self.fx + self.S)
        if self.fy <= 1:
            self._at_top()

    def _at_top(self):
        slot = int((self.fx + self.S / 2) // (self.W / 5))
        if 0 <= slot < 5 and not self.homes[slot] and self.fy == 1:
            self.homes[slot] = True
            self.score += 50
            if all(self.homes):
                self.score += 200
                self.level += 1
                self.homes = [False] * 5
                self._lanes()
            self._frog_home()
        else:
            self._die()

    def _die(self):
        self.lives -= 1
        if self.lives <= 0:
            self.over = True
        else:
            self._frog_home()

    def extra(self):
        return f"    Lives {self.lives}    Level {self.level}"

    def step(self):
        for row, (kind, v, ln, gap) in self.lane_def.items():
            span = len(self.objs[row]) * (ln + gap)
            self.objs[row] = [((x + v + ln) % span) - ln for x in self.objs[row]]
        row = self.fy
        if row in self.lane_def:
            kind, v, ln, _ = self.lane_def[row]
            hit = any(x < self.fx + self.S - 8 and self.fx + 8 < x + ln for x in self.objs[row])
            if kind == "car" and hit:
                self._die()
            elif kind == "log":
                if not hit:
                    self._die()
                else:
                    self.fx += v
                    if self.fx < -10 or self.fx > self.W - self.S + 10:
                        self._die()

    def draw(self):
        cv, S, W = self.cv, self.S, self.W
        cv.create_rectangle(0, 0, W, 2 * S, fill="#1f5130", width=0)            # top bank with 5 spots
        for i in range(5):
            x0 = i * W / 5 + W / 10 - S / 2
            cv.create_rectangle(x0, S + 2, x0 + S, 2 * S - 2, fill="#0e2f6b" if not self.homes[i] else "#3a8f3a", width=0)
            if self.homes[i]:
                cv.create_oval(x0 + 6, S + 8, x0 + S - 6, 2 * S - 8, fill="#7ad36b", width=0)
        cv.create_rectangle(0, 2 * S, W, 6 * S, fill="#123a8c", width=0)         # river rows 2-5
        cv.create_rectangle(0, 6 * S, W, 7 * S, fill="#4a3f6b", width=0)         # safe strip
        cv.create_rectangle(0, 7 * S, W, 11 * S, fill="#2b2b2b", width=0)        # road rows 7-10
        for r in (8, 9, 10):
            for x in range(0, W, 60):
                cv.create_line(x, r * S, x + 30, r * S, fill="#777777", dash=(4, 4))
        cv.create_rectangle(0, 11 * S, W, 12 * S, fill="#4a3f6b", width=0)       # start strip
        colors = ("#e74c3c", "#f1c40f", "#3498db", "#e67e22")
        for row, (kind, v, ln, _) in self.lane_def.items():
            for x in self.objs[row]:
                y = row * S
                if kind == "car":
                    cv.create_rectangle(x, y + 7, x + ln, y + S - 7, fill=colors[row % 4], width=0)
                    cv.create_rectangle(x + (ln - 14 if v > 0 else 4), y + 10, x + (ln - 4 if v > 0 else 14),
                                        y + S - 10, fill="#cfe8ff", width=0)
                else:
                    cv.create_rectangle(x, y + 6, x + ln, y + S - 6, fill="#8b5a2b", outline="#5e3b1a")
        x, y = self.fx, self.fy * S
        cv.create_oval(x + 6, y + 6, x + S - 6, y + S - 6, fill="#46d160", outline="#1e7a2f", width=2)
        cv.create_oval(x + 11, y + 9, x + 17, y + 15, fill="white", width=0)
        cv.create_oval(x + S - 17, y + 9, x + S - 11, y + 15, fill="white", width=0)


class ParaGame(GameWindow):
    """Para Defense: turn the gun and shoot helicopters and paratroopers before four of them land."""
    TITLE, HELP, TICK = "Para Defense", "← → / A D turn the gun · Space or W fires", 33
    W, H = 640, 440

    def reset(self):
        self.angle, self.bullets, self.helis, self.troops, self.landed, self.t = 90.0, [], [], [], [], 0
        self.cool = 0

    def extra(self):
        return f"    Landed {len(self.landed)} of 4"

    def step(self):
        import math
        import random
        self.t += 1
        if "Left" in self.keys:
            self.angle = min(170, self.angle + 3)
        if "Right" in self.keys:
            self.angle = max(10, self.angle - 3)
        self.cool = max(0, self.cool - 1)
        if ("space" in self.keys or "Up" in self.keys) and not self.cool:
            a = math.radians(self.angle)
            self.bullets.append([self.W / 2 + math.cos(a) * 34, self.H - 40 - math.sin(a) * 34,
                                 math.cos(a) * 9, -math.sin(a) * 9])
            self.cool = 6
            self.score = max(0, self.score - 1)
        if random.random() < 0.018 + min(self.t, 3000) / 150000:
            left = random.random() < 0.5
            self.helis.append([-60 if left else self.W + 60, random.randrange(30, 120), 2.2 if left else -2.2])
        for h in self.helis:
            h[0] += h[2]
            if 60 < h[0] < self.W - 60 and abs(h[0] - self.W / 2) > 50 and random.random() < 0.012:
                self.troops.append([h[0], h[1] + 20, False])
        self.helis = [h for h in self.helis if -80 < h[0] < self.W + 80]
        for tr in self.troops:
            tr[1] += 1.0 if tr[2] is False else 2.5
        ground = self.H - 20
        for tr in list(self.troops):
            if tr[1] >= ground:
                self.troops.remove(tr)
                self.landed.append(tr[0])
        for b in self.bullets:
            b[0] += b[2]
            b[1] += b[3]
        self.bullets = [b for b in self.bullets if 0 < b[0] < self.W and b[1] > 0]
        for b in list(self.bullets):
            for h in list(self.helis):
                if abs(b[0] - h[0]) < 30 and abs(b[1] - h[1]) < 14:
                    self.helis.remove(h)
                    self.score += 10
                    b[1] = -99
            for tr in list(self.troops):
                if abs(b[0] - tr[0]) < 14 and tr[1] - 26 < b[1] < tr[1] + 6:
                    if b[1] < tr[1] - 10 and tr[2] is False:   # hit the parachute: they fall fast
                        tr[2] = True
                        self.score += 3
                    else:
                        self.troops.remove(tr)
                        self.score += 5
                    b[1] = -99
        self.bullets = [b for b in self.bullets if b[1] > 0]
        if len(self.landed) >= 4:
            self.over = True

    def draw(self):
        import math
        cv, W, H = self.cv, self.W, self.H
        cv.create_rectangle(0, H - 20, W, H, fill="#2e6b2e", width=0)
        cv.create_rectangle(W / 2 - 30, H - 40, W / 2 + 30, H - 20, fill="#7f8c8d", width=0)
        a = math.radians(self.angle)
        cv.create_line(W / 2, H - 40, W / 2 + math.cos(a) * 34, H - 40 - math.sin(a) * 34, fill="#ecf0f1", width=7)
        cv.create_oval(W / 2 - 12, H - 52, W / 2 + 12, H - 28, fill="#bdc3c7", width=0)
        for h in self.helis:
            x, y, v = h
            cv.create_oval(x - 24, y - 9, x + 18, y + 9, fill="#e67e22", width=0)
            cv.create_line(x + (18 if v < 0 else -24), y, x + (34 if v < 0 else -40), y - 4, fill="#e67e22", width=4)
            blade = 30 if (self.t // 2) % 2 else 18
            cv.create_line(x - blade, y - 13, x + blade, y - 13, fill="#ecf0f1", width=2)
        for x, y, falling in self.troops:
            if not falling:
                cv.create_arc(x - 13, y - 30, x + 13, y - 6, start=0, extent=180, fill="#ecf0f1", outline="")
                cv.create_line(x - 12, y - 18, x, y - 4, fill="#bdc3c7")
                cv.create_line(x + 12, y - 18, x, y - 4, fill="#bdc3c7")
            cv.create_rectangle(x - 3, y - 6, x + 3, y + 4, fill="#3498db", width=0)
        for x in self.landed:
            cv.create_rectangle(x - 3, H - 30, x + 3, H - 20, fill="#3498db", width=0)
        for b in self.bullets:
            cv.create_oval(b[0] - 2, b[1] - 2, b[0] + 2, b[1] + 2, fill="#f1c40f", width=0)


WASD = {"w": "Up", "a": "Left", "s": "Down", "d": "Right", "W": "Up", "A": "Left", "S": "Down", "D": "Right"}


class BlockDrop(GameWindow):
    """Block Drop: falling blocks. Fill a whole row to clear it."""
    TITLE, HELP, TICK, CELL = "Block Drop", "← → / A D move · ↑ / W turn · ↓ / S drop faster · Space drop", 40, 22
    COLS, ROWS = 10, 20
    W, H = 10 * 22 + 150, 20 * 22
    SHAPES = (((0, 1), (1, 1), (2, 1), (3, 1)), ((0, 0), (1, 0), (0, 1), (1, 1)), ((1, 0), (0, 1), (1, 1), (2, 1)),
              ((0, 0), (0, 1), (1, 1), (2, 1)), ((2, 0), (0, 1), (1, 1), (2, 1)), ((1, 0), (2, 0), (0, 1), (1, 1)),
              ((0, 0), (1, 0), (1, 1), (2, 1)))
    COLORS = ("#4dd0e1", "#ffd54f", "#ba68c8", "#64b5f6", "#ffb74d", "#81c784", "#e57373")

    def reset(self):
        import random
        self.rnd = random
        self.grid = [[None] * self.COLS for _ in range(self.ROWS)]
        self.lines, self.level, self.t = 0, 1, 0
        self.next = random.randrange(7)
        self._spawn()

    def _spawn(self):
        self.kind, self.next = self.next, self.rnd.randrange(7)
        self.cells = [list(c) for c in self.SHAPES[self.kind]]
        self.px, self.py = 3, 0
        if not self._fits(self.cells, self.px, self.py):
            self.over = True

    def _fits(self, cells, px, py):
        for x, y in cells:
            gx, gy = px + x, py + y
            if gx < 0 or gx >= self.COLS or gy >= self.ROWS or (gy >= 0 and self.grid[gy][gx]):
                return False
        return True

    def _turn(self):
        if self.kind == 1:
            return
        new = [[2 - y, x] for x, y in self.cells] if self.kind != 0 else [[3 - y, x] for x, y in self.cells]
        for dx in (0, -1, 1, -2, 2):
            if self._fits(new, self.px + dx, self.py):
                self.cells, self.px = new, self.px + dx
                return

    def _land(self):
        for x, y in self.cells:
            if self.py + y >= 0:
                self.grid[self.py + y][self.px + x] = self.COLORS[self.kind]
        full = [r for r in range(self.ROWS) if all(self.grid[r])]
        for r in full:
            del self.grid[r]
            self.grid.insert(0, [None] * self.COLS)
        if full:
            self.score += (0, 100, 300, 500, 800)[len(full)] * self.level
            self.lines += len(full)
            self.level = 1 + self.lines // 10
        self._spawn()

    def key(self, k):
        if self.over or self.paused:
            return
        if k == "Left" and self._fits(self.cells, self.px - 1, self.py):
            self.px -= 1
        elif k == "Right" and self._fits(self.cells, self.px + 1, self.py):
            self.px += 1
        elif k == "Up":
            self._turn()
        elif k == "Down" and self._fits(self.cells, self.px, self.py + 1):
            self.py += 1
            self.score += 1
        elif k == "space":
            while self._fits(self.cells, self.px, self.py + 1):
                self.py += 1
                self.score += 2
            self._land()

    def extra(self):
        return f"    Lines {self.lines}    Level {self.level}"

    def step(self):
        self.t += 1
        if self.t % max(2, 16 - self.level) == 0:
            if self._fits(self.cells, self.px, self.py + 1):
                self.py += 1
            else:
                self._land()

    def draw(self):
        cv, c = self.cv, self.CELL
        cv.create_rectangle(0, 0, self.COLS * c, self.ROWS * c, fill="#111827", width=0)
        for y, row in enumerate(self.grid):
            for x, col in enumerate(row):
                if col:
                    cv.create_rectangle(x * c + 1, y * c + 1, x * c + c - 1, y * c + c - 1, fill=col, width=0)
        gy = self.py
        while self._fits(self.cells, self.px, gy + 1):
            gy += 1
        for x, y in self.cells:   # where it will land
            cv.create_rectangle((self.px + x) * c + 2, (gy + y) * c + 2, (self.px + x) * c + c - 2, (gy + y) * c + c - 2,
                                outline="#555", width=1)
        for x, y in self.cells:
            cv.create_rectangle((self.px + x) * c + 1, (self.py + y) * c + 1, (self.px + x) * c + c - 1,
                                (self.py + y) * c + c - 1, fill=self.COLORS[self.kind], width=0)
        ox = self.COLS * c + 20
        cv.create_text(ox, 20, text="Next", fill="#ffffff", anchor="w", font=FONT_B)
        for x, y in self.SHAPES[self.next]:
            cv.create_rectangle(ox + x * 18, 40 + y * 18, ox + x * 18 + 16, 40 + y * 18 + 16, fill=self.COLORS[self.next], width=0)


class BricksGame(GameWindow):
    """Bricks: keep the ball bouncing with the paddle and break every brick."""
    TITLE, HELP, TICK = "Bricks", "Mouse or ← → / A D move the paddle · click or Space launches the ball", 16
    W, H = 600, 460

    def reset(self):
        self.lives, self.level = 3, 1
        self._wall()
        self._serve()

    def _wall(self):
        cols = ("#e74c3c", "#e67e22", "#f1c40f", "#2ecc71", "#3498db", "#9b59b6")
        self.bricks = [[20 + c * 56, 50 + r * 22, cols[r]] for r in range(6) for c in range(10)]

    def __init__(self, app):
        self.mx = None
        super().__init__(app)
        self.cv.bind("<Motion>", lambda e: setattr(self, "mx", e.x))   # the paddle follows the mouse
        self.cv.bind("<Button-1>", lambda e: self.key("space"))      # click launches the ball
        self.cv.config(cursor="none")

    def _serve(self):
        self.pw, self.px = 90, self.W / 2 - 45
        self.bx, self.by, self.vx, self.vy, self.stuck = self.W / 2, self.H - 46, 0.0, 0.0, True

    def key(self, k):
        if k == "space" and self.stuck and not self.over:
            sp = 4.2 + self.level * 0.4
            self.vx, self.vy, self.stuck = sp * 0.6, -sp, False

    def extra(self):
        return f"    Lives {self.lives}    Level {self.level}"

    def step(self):
        move = 8
        if "Left" in self.keys or "Right" in self.keys:
            self.mx = None   # the keys take over until the mouse moves again
        if "Left" in self.keys:
            self.px = max(0, self.px - move)
        if "Right" in self.keys:
            self.px = min(self.W - self.pw, self.px + move)
        if self.mx is not None:
            self.px = min(self.W - self.pw, max(0, self.mx - self.pw / 2))
        if self.stuck:
            self.bx, self.by = self.px + self.pw / 2, self.H - 46
            return
        self.bx += self.vx
        self.by += self.vy
        if self.bx < 6 or self.bx > self.W - 6:
            self.vx = -self.vx
            self.bx = min(max(self.bx, 6), self.W - 6)
        if self.by < 6:
            self.vy = abs(self.vy)
        py = self.H - 36
        if self.vy > 0 and py - 6 <= self.by <= py + 4 and self.px - 6 <= self.bx <= self.px + self.pw + 6:
            hit = (self.bx - (self.px + self.pw / 2)) / (self.pw / 2)   # where it hit the paddle steers it
            sp = (self.vx ** 2 + self.vy ** 2) ** 0.5
            self.vx = sp * max(-0.85, min(0.85, hit))
            self.vy = -(sp ** 2 - self.vx ** 2) ** 0.5
        for b in self.bricks:
            if b[0] - 6 <= self.bx <= b[0] + 54 + 6 and b[1] - 6 <= self.by <= b[1] + 18 + 6:
                self.bricks.remove(b)
                self.score += 10 * self.level
                if b[0] < self.bx < b[0] + 54:
                    self.vy = -self.vy
                else:
                    self.vx = -self.vx
                break
        if not self.bricks:
            self.level += 1
            self._wall()
            self._serve()
        if self.by > self.H + 10:
            self.lives -= 1
            if self.lives <= 0:
                self.over = True
            else:
                self._serve()

    def draw(self):
        cv = self.cv
        for x, y, col in self.bricks:
            cv.create_rectangle(x, y, x + 54, y + 18, fill=col, width=0)
        cv.create_rectangle(self.px, self.H - 36, self.px + self.pw, self.H - 26, fill="#ecf0f1", width=0)
        cv.create_oval(self.bx - 6, self.by - 6, self.bx + 6, self.by + 6, fill="#ffffff", width=0)
        if self.stuck and not self.over:
            cv.create_text(self.W / 2, self.H / 2, text="Space to launch", fill="#bbbbbb", font=FONT_B)


class BanditGame(GameWindow):
    """Lucky Bandit: a one-armed bandit slot machine played with pretend coins (no real money).
    Pull the lever down with the mouse (or press Space) to spin."""
    TITLE, HELP, TICK = "Lucky Bandit", "Pull the lever with the mouse, or Space · ↑ ↓ / W S or − + change the bet · 777 = jackpot", 30
    W, H = 600, 420
    # (symbol, pays bet × this for three in a row, how often it comes up)
    # Like a real one: only cherries pay without three in a row. Works out to about 96% paid back, a win 1 spin in 3.
    SYMS = (("cherry", 30, 10), ("lemon", 10, 26), ("bell", 15, 22), ("bar", 20, 18), ("star", 40, 12),
            ("diamond", 80, 8), ("seven", 200, 4))
    BOX = (40, 70, 470, 290)          # the reel window
    JACKPOT_FILE = os.path.expanduser("~/.config/rpi500-taskmgr/lucky-bandit.json")
    JACKPOT_SEED, JACKPOT_SHARE, MAX_BET = 2000, 0.05, 10   # starts at 2,000 and grows by 5% of every bet
    LEVER_X, LEVER_TOP, LEVER_BOT = 530, 80, 260

    def __init__(self, app):
        super().__init__(app)
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", self._release)

    def reset(self):
        import random
        self.rnd = random
        pool = [i for i, (_, _, w) in enumerate(self.SYMS) for _ in range(w)]
        self.strips = []
        for _ in range(3):   # each reel is a long strip of symbols in its own shuffled order
            s = pool[:]
            random.shuffle(s)
            self.strips.append(s)
        self.pos = [random.randrange(len(s)) for s in self.strips]   # which strip position is on the line
        self.anim = None
        self.coins, self.bet, self.msg, self.win = 100, 1, "Pull the lever!", 0
        self.flash, self.added, self.added_t = 0, 0.0, 0
        try:   # the progressive jackpot carries on between games
            with open(self.JACKPOT_FILE) as f:
                self.jackpot = max(self.JACKPOT_SEED, float(json.load(f).get("jackpot", self.JACKPOT_SEED)))
        except (OSError, ValueError, AttributeError):
            self.jackpot = float(self.JACKPOT_SEED)
        self.knob, self.grab, self.spring = self.LEVER_TOP, False, False
        self.score = self.coins

    # --- the lever
    def _press(self, e):
        if self.over:
            return
        if abs(e.x - self.LEVER_X) < 26 and abs(e.y - self.knob) < 26:
            self.grab = True              # got hold of the knob
        elif 340 <= e.y <= 372 and 60 <= e.x <= 100:
            self.key("Down")              # − button
        elif 340 <= e.y <= 372 and 140 <= e.x <= 180:
            self.key("Up")                # + button

    def _drag(self, e):
        if self.grab:
            self.knob = min(self.LEVER_BOT, max(self.LEVER_TOP, e.y))

    def _release(self, e):
        if not self.grab:
            return
        self.grab = False
        if self.knob >= self.LEVER_TOP + 0.7 * (self.LEVER_BOT - self.LEVER_TOP):
            self._spin()
        self.spring = True

    # --- playing
    def key(self, k):
        if self.over:
            return
        if self.anim:
            return
        if k == "Up":
            self.bet = min(10, self.bet + 1, max(1, self.coins))
        elif k == "Down":
            self.bet = max(1, self.bet - 1)
        elif k == "space":
            self.knob = self.LEVER_BOT   # the arm goes down by itself
            self.spring = True
            self._spin()

    def _spin(self):
        if self.anim or self.coins <= 0:
            return
        self.bet = min(self.bet, self.coins)
        self.coins -= self.bet
        self.added = self.bet * self.JACKPOT_SHARE      # part of every bet goes into the progressive jackpot
        self.jackpot += self.added
        self.added_t = 45                                # show "+0.05" next to the meter for a moment
        self.win, self.msg = 0, ""
        final = [self.rnd.choices(range(len(self.SYMS)), weights=[w for _, _, w in self.SYMS])[0] for _ in range(3)]
        self.anim = []
        for i in range(3):
            n = len(self.strips[i])
            # land the strip so the chosen symbol is on the line, after a few full turns; later reels spin longer
            spots = [j for j, s in enumerate(self.strips[i]) if s == final[i]]
            stop = self.rnd.choice(spots)
            ahead = (stop - int(self.pos[i])) % n
            dist = n * (2 + i) + ahead
            self.anim.append([self.pos[i], dist, 0, 40 + 18 * i])   # start, distance, frame, frames
        self.final = final

    def extra(self):
        return f"    Coins {self.coins}    Bet {self.bet}"

    def step(self):
        if self.flash:
            self.flash -= 1
        if self.added_t:
            self.added_t -= 1
        if self.spring and not self.grab:   # the arm springs back up
            self.knob = max(self.LEVER_TOP, self.knob - 18)
            if self.knob == self.LEVER_TOP:
                self.spring = False
        if not self.anim:
            return
        done = True
        for i, a in enumerate(self.anim):
            start, dist, f, frames = a
            if f < frames:
                a[2] = f + 1
                t = a[2] / frames
                self.pos[i] = (start + dist * (1 - (1 - t) ** 3)) % len(self.strips[i])   # fast, then slows down
                done = done and a[2] >= frames
        if done:
            self.pos = [round(p) % len(s) for p, s in zip(self.pos, self.strips)]
            self.anim = None
            self._pay()

    def _pay(self):
        a, b, c = self.final
        if a == b == c == 6:   # three sevens: the progressive jackpot (all of it at the top bet, a share below)
            self.win = max(self.bet * self.SYMS[6][1], int(self.jackpot * self.bet / self.MAX_BET))
            self.msg = f"PROGRESSIVE JACKPOT!  +{self.win:,}"
            self.jackpot = float(self.JACKPOT_SEED)
            self.flash = 60
        elif a == b == c:
            self.win = self.bet * self.SYMS[a][1]
            self.msg = f"Three {self.SYMS[a][0]}s!  +{self.win}"
        elif self.final.count(0) == 2:
            self.win, self.msg = self.bet * 4, f"Two cherries!  +{self.bet * 4}"
        elif 0 in self.final:
            self.win, self.msg = self.bet, f"A cherry gives your bet back  +{self.bet}"
        else:
            self.msg = "No luck — pull again"
        self.coins += self.win
        self.score = max(self.score, self.coins)
        try:
            os.makedirs(os.path.dirname(self.JACKPOT_FILE), exist_ok=True)
            with open(self.JACKPOT_FILE, "w") as f:
                json.dump({"jackpot": round(self.jackpot, 2)}, f)
        except OSError:
            pass
        if self.coins <= 0:
            self.over = True

    # --- drawing
    def sym(self, kind, x, y, s=34):
        """Draw one reel symbol centred on (x, y), built from layered shapes (shadow, body, shading, shine)."""
        import math
        cv = self.cv
        if kind == "cherry":
            cv.create_line(x - 9, y + 2, x - 1, y - 14, x + 4, y - 24, fill="#33691e", width=3, smooth=True)
            cv.create_line(x + 11, y + 4, x + 8, y - 12, x + 4, y - 24, fill="#33691e", width=3, smooth=True)
            cv.create_polygon(x + 4, y - 24, x + 14, y - 30, x + 26, y - 26, x + 16, y - 20, fill="#7cb342",
                              outline="#33691e", width=1, smooth=True)   # leaf
            for cx, cy, r in ((x - 11, y + 10, 12), (x + 11, y + 12, 12)):
                cv.create_oval(cx - r + 2, cy - r + 3, cx + r + 2, cy + r + 3, fill="#5d0f0f", width=0)   # shadow
                cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#c62828", outline="#7f0000", width=2)
                cv.create_oval(cx - r + 3, cy - r + 3, cx + r - 5, cy + r - 6, fill="#e53935", width=0)
                cv.create_oval(cx - 6, cy - 7, cx - 1, cy - 2, fill="#ffcdd2", width=0)              # shine
        elif kind == "lemon":
            pts = (x - 30, y, x - 22, y - 16, x, y - 21, x + 22, y - 16, x + 30, y, x + 22, y + 16, x, y + 21,
                   x - 22, y + 16)
            cv.create_polygon([v + (3 if i % 2 == 0 else 4) for i, v in enumerate(pts)], fill="#8d6e00", width=0,
                              smooth=True)
            cv.create_polygon(pts, fill="#fbc02d", outline="#f57f17", width=2, smooth=True)
            cv.create_polygon(x - 22, y - 2, x - 14, y - 13, x + 4, y - 16, x + 18, y - 10, x + 6, y - 4, x - 10, y + 2,
                              fill="#fff176", width=0, smooth=True)
            cv.create_oval(x - 14, y - 12, x - 6, y - 7, fill="#fffde7", width=0)
            for dx, dy in ((8, 6), (-4, 9), (16, 2), (2, 12)):
                cv.create_oval(x + dx - 1, y + dy - 1, x + dx + 1, y + dy + 1, fill="#f9a825", width=0)
            cv.create_polygon(x + 28, y - 3, x + 34, y, x + 28, y + 3, fill="#f57f17", width=0)   # tip
        elif kind == "bell":
            body = (x - 5, y - 22, x + 5, y - 22, x + 11, y - 15, x + 14, y - 2, x + 17, y + 10, x + 23, y + 14,
                    x - 23, y + 14, x - 17, y + 10, x - 14, y - 2, x - 11, y - 15)
            cv.create_polygon([v + 3 for v in body], fill="#6d4c00", width=0, smooth=True)
            cv.create_oval(x - 4, y - 29, x + 4, y - 21, outline="#e65100", width=3)                 # loop
            cv.create_polygon(body, fill="#ffa000", outline="#e65100", width=2, smooth=True)
            cv.create_polygon(x - 6, y - 18, x - 2, y - 18, x - 5, y + 8, x - 11, y + 8, fill="#ffe082", width=0,
                              smooth=True)                                                        # shine
            cv.create_rectangle(x - 24, y + 12, x + 24, y + 18, fill="#ff8f00", outline="#e65100", width=2)
            cv.create_oval(x - 6, y + 15, x + 6, y + 27, fill="#5d4037", outline="#3e2723", width=1)  # clapper
        elif kind == "bar":
            cv.create_rectangle(x - 31, y - 13, x + 35, y + 19, fill="#000000", width=0)            # shadow
            cv.create_rectangle(x - 34, y - 16, x + 32, y + 16, fill="#ffca28", outline="#8d6e00", width=2)
            cv.create_rectangle(x - 30, y - 12, x + 28, y + 12, fill="#212121", width=0)
            cv.create_rectangle(x - 30, y - 12, x + 28, y - 3, fill="#424242", width=0)              # top shading
            cv.create_text(x, y + 1, text="BAR", fill="#8d6e00", font=(FAM, 16, "bold"))
            cv.create_text(x - 1, y, text="BAR", fill="#ffffff", font=(FAM, 16, "bold"))
        elif kind == "star":
            def star(r_out, r_in, dx=0, dy=0):
                p = []
                for k in range(10):
                    r = r_out if k % 2 == 0 else r_in
                    a = -math.pi / 2 + k * math.pi / 5
                    p += [x + dx + r * math.cos(a), y + dy + r * math.sin(a)]
                return p
            cv.create_polygon(star(28, 12, 3, 3), fill="#8d6e00", width=0)
            cv.create_polygon(star(28, 12), fill="#fbc02d", outline="#e65100", width=2, joinstyle="round")
            cv.create_polygon(star(18, 8), fill="#ffeb3b", width=0)
            cv.create_polygon(star(9, 4, -3, -4), fill="#fffde7", width=0)
            cv.create_line(x + 14, y - 22, x + 14, y - 12, fill="#ffffff", width=2)                 # glint
            cv.create_line(x + 9, y - 17, x + 19, y - 17, fill="#ffffff", width=2)
        elif kind == "diamond":
            top, mid, bot, w, n = y - 22, y - 8, y + 26, 26, 14
            cv.create_polygon(x - w + 3, mid + 3, x - n + 3, top + 3, x + n + 3, top + 3, x + w + 3, mid + 3, x + 3,
                              bot + 3, fill="#004d56", width=0)                                    # shadow
            cv.create_polygon(x - w, mid, x - n, top, x + n, top, x + w, mid, x, bot, fill="#26c6da", outline="#006064",
                              width=2)
            cv.create_polygon(x - n, top, x, mid, x - w, mid, fill="#80deea", width=0)               # facets
            cv.create_polygon(x - n, top, x + n, top, x, mid, fill="#b2ebf2", width=0)
            cv.create_polygon(x + n, top, x + w, mid, x, mid, fill="#4dd0e1", width=0)
            cv.create_polygon(x - w, mid, x, mid, x, bot, fill="#00acc1", width=0)
            cv.create_polygon(x, mid, x + w, mid, x, bot, fill="#00838f", width=0)
            cv.create_line(x - w, mid, x - n, top, x + n, top, x + w, mid, x, bot, x - w, mid, fill="#006064", width=2)
            cv.create_line(x - 7, top + 4, x - 3, top + 4, fill="#ffffff", width=2)                 # sparkle
            cv.create_line(x - 5, top + 2, x - 5, top + 6, fill="#ffffff", width=2)
        else:   # seven
            f = (FAM, 42, "bold")
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-2, -2), (2, 2), (2, -2), (-2, 2)):
                cv.create_text(x + dx, y + dy, text="7", fill="#ffb300", font=f)                     # gold outline
            cv.create_text(x + 4, y + 4, text="7", fill="#3e0000", font=f)
            cv.create_text(x, y, text="7", fill="#d50000", font=f)
            cv.create_text(x - 1, y - 2, text="7", fill="#ff5252", font=(FAM, 40, "bold"))

    def draw(self):
        cv, (x0, y0, x1, y1) = self.cv, self.BOX
        cv.create_rectangle(x0, y0, x1, y1, fill="#fafafa", width=0)
        rw, row_h = (x1 - x0) / 3, (y1 - y0) / 3
        for i in range(3):
            n = len(self.strips[i])
            p = self.pos[i]
            base, frac = int(p), p - int(p)
            cx = x0 + rw * i + rw / 2
            for k in range(-2, 3):   # symbols above and below the line, moving down as the reel turns
                y = y0 + row_h * 1.5 + (k - frac) * row_h
                if y0 - row_h / 2 < y < y1 + row_h / 2:
                    self.sym(self.SYMS[self.strips[i][(base + k) % n]][0], cx, y)
        # the canvas can't clip, so cover whatever spilled out of the reel window, then draw the machine over it
        cv.create_rectangle(0, y0 - row_h, self.LEVER_X - 30, y0 - 46, fill="#0b1020", width=0)
        cv.create_rectangle(0, y1 + 24, self.LEVER_X - 30, y1 + row_h, fill="#0b1020", width=0)
        cv.create_rectangle(x0 - 16, y0 - 46, x1 + 16, y0, fill="#8e1b1b", width=0)
        cv.create_rectangle(x0 - 16, y1, x1 + 16, y1 + 24, fill="#8e1b1b", width=0)
        cv.create_rectangle(x0 - 16, y0, x0, y1, fill="#8e1b1b", width=0)
        cv.create_rectangle(x1, y0, x1 + 16, y1, fill="#8e1b1b", width=0)
        cv.create_rectangle(x0 - 16, y0 - 46, x1 + 16, y1 + 24, outline="#ffd54f", width=4)
        cv.create_rectangle(x0, y0, x1, y1, outline="#333333", width=2)
        for i in (1, 2):
            cv.create_line(x0 + rw * i, y0, x0 + rw * i, y1, fill="#9e9e9e", width=2)
        cv.create_text(x0 + 92, y0 - 24, text="★ LUCKY BANDIT ★", fill="#ffd54f", font=(FAM, 14, "bold"))
        # the progressive jackpot meter: blinks after a jackpot win
        on = not self.flash or (self.flash // 4) % 2 == 0
        cv.create_rectangle(x1 - 214, y0 - 40, x1 - 4, y0 - 8, fill="#000000", outline="#ffd54f" if on else "#ff5252", width=2)
        cv.create_text(x1 - 178, y0 - 24, text="JACKPOT", fill="#ff8a65" if on else "#000000", font=(FAM, 8, "bold"))
        cv.create_text(x1 - 72, y0 - 24, text=f"{self.jackpot:,.2f}", fill="#ff1744" if on else "#ffd54f",
                       font=("DejaVu Sans Mono", 16, "bold"))   # with cents, so it visibly grows on every spin
        if self.added_t and not self.flash:
            cv.create_text(x1 - 30, y0 - 50, text=f"+{self.added:.2f}", fill="#69f0ae", font=(FAM, 9, "bold"))
        cv.create_line(x0, y0 + row_h * 1.5, x1, y0 + row_h * 1.5, fill="#e53935", width=2, dash=(6, 4))   # the pay line
        # the lever
        lx = self.LEVER_X
        cv.create_rectangle(lx - 8, self.LEVER_TOP - 10, lx + 8, self.LEVER_BOT + 10, fill="#424242", outline="#212121")
        cv.create_rectangle(lx - 22, 160, lx - 6, 200, fill="#757575", width=0)
        cv.create_line(lx - 6, 180, lx, self.knob, fill="#bdbdbd", width=8)
        cv.create_oval(lx - 18, self.knob - 18, lx + 18, self.knob + 18, fill="#e53935", outline="#7f0000", width=3)
        if not self.anim and self.knob == self.LEVER_TOP and not self.over:
            cv.create_text(lx, self.LEVER_BOT + 34, text="pull ↓", fill="#bbbbbb", font=FONT_S)
        # message, bet buttons and the pay table
        cv.create_text(self.W / 2 - 30, 328, text=self.msg, fill="#ffd54f" if self.win else "#ffffff",
                       font=(FAM, 14, "bold"))
        for bx, label in ((80, "−"), (160, "+")):
            cv.create_rectangle(bx - 20, 340, bx + 20, 372, fill="#37474f", outline="#90a4ae")
            cv.create_text(bx, 356, text=label, fill="#ffffff", font=(FAM, 16, "bold"))
        cv.create_text(120, 356, text=str(self.bet), fill="#ffffff", font=(FAM, 14, "bold"))
        cv.create_text(120, 386, text="bet", fill="#bbbbbb", font=FONT_S)
        cv.create_text(385, 352, text="777 wins the JACKPOT (all of it at bet 10) · diamond 80 · star 40",
                       fill="#ffcc80", font=FONT_S)
        cv.create_text(385, 370, text="3 in a row pays bet ×  cherry 30 · BAR 20 · bell 15 · lemon 10", fill="#bbbbbb",
                       font=FONT_S)
        cv.create_text(385, 388, text="2 cherries ×4 · 1 cherry: bet back · pretend coins only", fill="#888888",
                       font=FONT_S)


class BoardGame(GameWindow):
    """Base for checkers and chess: 8×8 board, mouse or keyboard (arrows / WASD move, Space or Enter picks)."""
    SQ = 56
    W = H = 8 * 56
    TICK = 80

    def __init__(self, app):
        self.cur, self.sel, self.thinking, self.msg = [4, 5], None, False, ""
        super().__init__(app)
        self.cv.bind("<Button-1>", self._click)
        self.bind("<space>", lambda e: self._pick(*self.cur))
        self.bind("<KP_Enter>", lambda e: self._pick(*self.cur))

    def key(self, k):
        d = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}.get(k)
        if d:
            self.cur = [min(7, max(0, self.cur[0] + d[0])), min(7, max(0, self.cur[1] + d[1]))]

    def _click(self, e):
        c, r = int(e.x // self.SQ), int(e.y // self.SQ)
        if 0 <= c < 8 and 0 <= r < 8:
            self.cur = [c, r]
            self._pick(c, r)

    def step(self):
        pass

    def extra(self):
        return f"    {self.msg}"

    def computer_soon(self):
        self.thinking = True
        self.msg = "Computer is thinking…"
        self.after(250, self._computer)

    def _computer(self):
        if not self.winfo_exists():
            return
        self.computer_move()
        self.thinking = False

    def draw_board(self, light="#eed9b5", dark="#a97a50"):
        cv, S = self.cv, self.SQ
        for r in range(8):
            for c in range(8):
                cv.create_rectangle(c * S, r * S, c * S + S, r * S + S, fill=light if (r + c) % 2 == 0 else dark, width=0)

    def draw_marks(self, targets):
        cv, S = self.cv, self.SQ
        for c, r in targets:
            cv.create_oval(c * S + S / 2 - 8, r * S + S / 2 - 8, c * S + S / 2 + 8, r * S + S / 2 + 8, fill="#4caf50", width=0)
        if self.sel:
            c, r = self.sel
            cv.create_rectangle(c * S + 2, r * S + 2, c * S + S - 2, r * S + S - 2, outline="#ffeb3b", width=3)
        c, r = self.cur
        cv.create_rectangle(c * S + 1, r * S + 1, c * S + S - 1, r * S + S - 1, outline="#29b6f6", width=2, dash=(4, 2))


class CheckersGame(BoardGame):
    """Checkers against the computer. You're red and move first; jumps are compulsory."""
    TITLE, HELP = "Checkers", "Click a piece, then where it goes (or arrows / WASD and Space)"

    def reset(self):
        # board[r][c]: None, 'r', 'R' (red king, you), 'b', 'B' (black, computer)
        self.b = [[None] * 8 for _ in range(8)]
        for r in range(8):
            for c in range(8):
                if (r + c) % 2 == 1:
                    self.b[r][c] = "b" if r < 3 else ("r" if r > 4 else None)
        self.sel, self.chain, self.turn, self.msg = None, None, "r", "Your move (red)"

    @staticmethod
    def _dirs(p):
        if p in ("R", "B"):
            return ((-1, -1), (-1, 1), (1, -1), (1, 1))
        return ((-1, -1), (-1, 1)) if p == "r" else ((1, -1), (1, 1))

    def moves(self, b, side, only_from=None):
        """[(from(r,c), to(r,c), captured(r,c) or None)], jumps only if any jump exists."""
        jumps, steps = [], []
        for r in range(8):
            for c in range(8):
                p = b[r][c]
                if not p or p.lower() != side or (only_from and (r, c) != only_from):
                    continue
                for dr, dc in self._dirs(p):
                    r1, c1, r2, c2 = r + dr, c + dc, r + 2 * dr, c + 2 * dc
                    if 0 <= r1 < 8 and 0 <= c1 < 8 and b[r1][c1] is None:
                        steps.append(((r, c), (r1, c1), None))
                    if (0 <= r2 < 8 and 0 <= c2 < 8 and b[r1][c1] and b[r1][c1].lower() != side
                            and b[r2][c2] is None):
                        jumps.append(((r, c), (r2, c2), (r1, c1)))
        return jumps if jumps else ([] if only_from else steps)

    def apply(self, b, mv):
        b = [row[:] for row in b]
        (r, c), (r2, c2), cap = mv
        p = b[r][c]
        b[r][c], b[r2][c2] = None, p
        if cap:
            b[cap[0]][cap[1]] = None
        crowned = (p == "r" and r2 == 0) or (p == "b" and r2 == 7)
        if crowned:
            b[r2][c2] = p.upper()
        return b, crowned

    def _pick(self, c, r):
        if self.over or self.turn != "r" or self.thinking:
            return
        legal = self.moves(self.b, "r", self.chain)
        if self.sel:
            mv = next((m for m in legal if m[0] == (self.sel[1], self.sel[0]) and m[1] == (r, c)), None)
            if mv:
                self.b, crowned = self.apply(self.b, mv)
                if mv[2] and not crowned and self.moves(self.b, "r", (r, c)) and self.moves(self.b, "r", (r, c))[0][2]:
                    self.chain, self.sel, self.msg = (r, c), (c, r), "Keep jumping!"
                    return
                self.chain, self.sel = None, None
                self.score += 1
                self._after_move("b")
                return
        if any(m[0] == (r, c) for m in legal):
            self.sel = (c, r)

    def _after_move(self, nxt):
        if not self.moves(self.b, nxt):
            self.over = True
            self.msg = "You win! 🎉" if nxt == "b" else "The computer wins"
            if nxt == "b":
                self.score += 100
            return
        self.turn = nxt
        if nxt == "b":
            self.computer_soon()
        else:
            self.msg = "Your move (red)"

    def _value(self, b):
        v = 0
        for r in range(8):
            for c in range(8):
                p = b[r][c]
                if p:
                    w = 3 if p.isupper() else 1 + (r / 14 if p == "b" else (7 - r) / 14)
                    v += w if p.lower() == "b" else -w
        return v

    def _seqs(self, b, side):
        """Whole turns (with multi-jumps) as (resulting board, first move)."""
        out = []
        for mv in self.moves(b, side):
            nb, crowned = self.apply(b, mv)
            if mv[2] and not crowned:
                more = self.moves(nb, side, mv[1])
                if more and more[0][2]:
                    stack = [(nb, mv[1])]
                    while stack:
                        bb, pos = stack.pop()
                        nxt = self.moves(bb, side, pos)
                        if not nxt or not nxt[0][2]:
                            out.append((bb, mv))
                            continue
                        for m2 in nxt:
                            b2, cr2 = self.apply(bb, m2)
                            if cr2:
                                out.append((b2, mv))
                            else:
                                stack.append((b2, m2[1]))
                    continue
            out.append((nb, mv))
        return out

    def _search(self, b, depth, side, alpha, beta):
        """Best value for black (the computer) looking `depth` turns ahead, with alpha-beta pruning."""
        seqs = self._seqs(b, side)
        if not seqs:
            return -100 if side == "b" else 100   # no move = that side loses
        if depth == 0:
            return self._value(b)
        for nb, _ in seqs:
            v = self._search(nb, depth - 1, "r" if side == "b" else "b", alpha, beta)
            if side == "b":
                alpha = max(alpha, v)
            else:
                beta = min(beta, v)
            if alpha >= beta:
                break
        return alpha if side == "b" else beta

    def computer_move(self):
        import random
        seqs = self._seqs(self.b, "b")
        if not seqs:
            return self._after_move("b")
        random.shuffle(seqs)
        best_v, best = None, None
        for nb, mv in seqs:
            v = self._search(nb, 3, "r", -1e9, 1e9)
            if best_v is None or v > best_v:
                best_v, best = v, nb
        self.b = best
        self._after_move("r")

    def draw(self):
        self.draw_board("#f0d9b5", "#3e6b48")
        cv, S = self.cv, self.SQ
        for r in range(8):
            for c in range(8):
                p = self.b[r][c]
                if p:
                    col = "#d84343" if p.lower() == "r" else "#222222"
                    cv.create_oval(c * S + 6, r * S + 6, c * S + S - 6, r * S + S - 6, fill=col, outline="#eeeeee", width=2)
                    if p.isupper():
                        cv.create_text(c * S + S / 2, r * S + S / 2, text="♛", fill="#ffd54f", font=(FAM, 18, "bold"))
        targets = []
        if self.sel and self.turn == "r":
            targets = [(m[1][1], m[1][0]) for m in self.moves(self.b, "r", self.chain)
                       if m[0] == (self.sel[1], self.sel[0])]
        self.draw_marks(targets)


class ChessGame(BoardGame):
    """Chess against the computer. You're white. Pawns reaching the end become queens."""
    TITLE, HELP = "Chess", "Click a piece, then where it goes (or arrows / WASD and Space)"
    GLYPH = {"K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
             "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟"}
    VAL = {"P": 100, "N": 320, "B": 330, "R": 500, "Q": 900, "K": 0}

    def reset(self):
        rows = ["rnbqkbnr", "pppppppp", "........", "........", "........", "........", "PPPPPPPP", "RNBQKBNR"]
        self.b = [[None if ch == "." else ch for ch in row] for row in rows]
        self.castle, self.ep, self.turn = {"K": True, "Q": True, "k": True, "q": True}, None, "w"
        self.sel, self.msg, self.last = None, "Your move (white)", None

    # --- rules
    @staticmethod
    def side_of(p):
        return None if p is None else ("w" if p.isupper() else "b")

    def attacked(self, b, r, c, by):
        """Is square (r, c) attacked by side `by`?"""
        pd = 1 if by == "w" else -1   # white pawns attack upwards (from r+1)
        for dc in (-1, 1):
            rr, cc = r + pd, c + dc
            if 0 <= rr < 8 and 0 <= cc < 8 and b[rr][cc] == ("P" if by == "w" else "p"):
                return True
        for dr, dc in ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1)):
            rr, cc = r + dr, c + dc
            if 0 <= rr < 8 and 0 <= cc < 8 and b[rr][cc] == ("N" if by == "w" else "n"):
                return True
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = r + dr, c + dc
                if (dr or dc) and 0 <= rr < 8 and 0 <= cc < 8 and b[rr][cc] == ("K" if by == "w" else "k"):
                    return True
        for dirs, kinds in ((((1, 0), (-1, 0), (0, 1), (0, -1)), "RQ"), (((1, 1), (1, -1), (-1, 1), (-1, -1)), "BQ")):
            for dr, dc in dirs:
                rr, cc = r + dr, c + dc
                while 0 <= rr < 8 and 0 <= cc < 8:
                    p = b[rr][cc]
                    if p:
                        if self.side_of(p) == by and p.upper() in kinds:
                            return True
                        break
                    rr, cc = rr + dr, cc + dc
        return False

    def pseudo(self, b, side, castle, ep):
        out = []
        for r in range(8):
            for c in range(8):
                p = b[r][c]
                if not p or self.side_of(p) != side:
                    continue
                k = p.upper()
                if k == "P":
                    d, start, last = (-1, 6, 0) if side == "w" else (1, 1, 7)
                    if 0 <= r + d < 8 and b[r + d][c] is None:
                        out.append((r, c, r + d, c, "Q" if r + d == last else None))
                        if r == start and b[r + 2 * d][c] is None:
                            out.append((r, c, r + 2 * d, c, None))
                    for dc in (-1, 1):
                        cc = c + dc
                        if 0 <= cc < 8 and 0 <= r + d < 8:
                            t = b[r + d][cc]
                            if (t and self.side_of(t) != side) or ep == (r + d, cc):
                                out.append((r, c, r + d, cc, "Q" if r + d == last else None))
                elif k in "NK":
                    steps = ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1)) if k == "N" else \
                        ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
                    for dr, dc in steps:
                        rr, cc = r + dr, c + dc
                        if 0 <= rr < 8 and 0 <= cc < 8 and self.side_of(b[rr][cc]) != side:
                            out.append((r, c, rr, cc, None))
                    if k == "K":
                        home = 7 if side == "w" else 0
                        opp = "b" if side == "w" else "w"
                        ks, qs = ("K", "Q") if side == "w" else ("k", "q")
                        if (r, c) == (home, 4) and not self.attacked(b, home, 4, opp):
                            if castle[ks] and b[home][5] is None and b[home][6] is None and \
                                    not self.attacked(b, home, 5, opp) and b[home][7] == ("R" if side == "w" else "r"):
                                out.append((r, c, home, 6, "castle"))
                            if castle[qs] and b[home][3] is None and b[home][2] is None and b[home][1] is None and \
                                    not self.attacked(b, home, 3, opp) and b[home][0] == ("R" if side == "w" else "r"):
                                out.append((r, c, home, 2, "castle"))
                else:
                    dirs = {"R": ((1, 0), (-1, 0), (0, 1), (0, -1)), "B": ((1, 1), (1, -1), (-1, 1), (-1, -1)),
                            "Q": ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))}[k]
                    for dr, dc in dirs:
                        rr, cc = r + dr, c + dc
                        while 0 <= rr < 8 and 0 <= cc < 8:
                            t = b[rr][cc]
                            if t and self.side_of(t) == side:
                                break
                            out.append((r, c, rr, cc, None))
                            if t:
                                break
                            rr, cc = rr + dr, cc + dc
        return out

    def play(self, b, castle, ep, mv):
        """Board, castling rights and en-passant square after a move."""
        r, c, r2, c2, extra = mv
        b = [row[:] for row in b]
        castle = dict(castle)
        p = b[r][c]
        if p.upper() == "P" and (r2, c2) == ep and b[r2][c2] is None:
            b[r][c2] = None   # en passant
        b[r2][c2], b[r][c] = p, None
        if extra == "castle":
            if c2 == 6:
                b[r][5], b[r][7] = b[r][7], None
            else:
                b[r][3], b[r][0] = b[r][0], None
        elif extra == "Q":
            b[r2][c2] = "Q" if p.isupper() else "q"
        if p == "K":
            castle["K"] = castle["Q"] = False
        if p == "k":
            castle["k"] = castle["q"] = False
        for (rr, cc), key in (((7, 7), "K"), ((7, 0), "Q"), ((0, 7), "k"), ((0, 0), "q")):
            if (r, c) == (rr, cc) or (r2, c2) == (rr, cc):
                castle[key] = False
        ep = ((r + r2) // 2, c) if p.upper() == "P" and abs(r2 - r) == 2 else None
        return b, castle, ep

    def king_at(self, b, side):
        k = "K" if side == "w" else "k"
        for r in range(8):
            for c in range(8):
                if b[r][c] == k:
                    return r, c
        return None

    def legal(self, b, side, castle, ep):
        out = []
        opp = "b" if side == "w" else "w"
        for mv in self.pseudo(b, side, castle, ep):
            nb, _, _ = self.play(b, castle, ep, mv)
            kp = self.king_at(nb, side)
            if kp and not self.attacked(nb, kp[0], kp[1], opp):
                out.append(mv)
        return out

    # --- computer
    PST_P = (0, 0, 0, 0, 0, 0, 0, 0, 50, 50, 50, 50, 50, 50, 50, 50, 10, 10, 20, 30, 30, 20, 10, 10,
             5, 5, 10, 25, 25, 10, 5, 5, 0, 0, 0, 20, 20, 0, 0, 0, 5, -5, -10, 0, 0, -10, -5, 5,
             5, 10, 10, -20, -20, 10, 10, 5, 0, 0, 0, 0, 0, 0, 0, 0)
    PST_N = (-50, -40, -30, -30, -30, -30, -40, -50, -40, -20, 0, 0, 0, 0, -20, -40, -30, 0, 10, 15, 15, 10, 0, -30,
             -30, 5, 15, 20, 20, 15, 5, -30, -30, 0, 15, 20, 20, 15, 0, -30, -30, 5, 10, 15, 15, 10, 5, -30,
             -40, -20, 0, 5, 5, 0, -20, -40, -50, -40, -30, -30, -30, -30, -40, -50)

    def evaluate(self, b):
        """Positive is good for black (the computer)."""
        v = 0
        for r in range(8):
            for c in range(8):
                p = b[r][c]
                if not p:
                    continue
                k = p.upper()
                s = self.VAL[k]
                idx = r * 8 + c if p.isupper() else (7 - r) * 8 + c
                if k == "P":
                    s += self.PST_P[idx]
                elif k in "NB":
                    s += self.PST_N[idx] // (2 if k == "B" else 1)
                v += -s if p.isupper() else s
        return v

    def search(self, b, castle, ep, side, depth, alpha, beta):
        moves = self.legal(b, side, castle, ep)
        if not moves:
            kp = self.king_at(b, side)
            mated = kp and self.attacked(b, kp[0], kp[1], "b" if side == "w" else "w")
            return (-100000 if side == "b" else 100000) if mated else 0
        if depth == 0:
            return self.evaluate(b)
        moves.sort(key=lambda m: -(self.VAL.get((b[m[2]][m[3]] or "K").upper(), 0)))   # captures first
        nxt = "w" if side == "b" else "b"
        for mv in moves:
            nb, nc, ne = self.play(b, castle, ep, mv)
            v = self.search(nb, nc, ne, nxt, depth - 1, alpha, beta)
            if side == "b":
                alpha = max(alpha, v)
            else:
                beta = min(beta, v)
            if alpha >= beta:
                break
        return alpha if side == "b" else beta

    def computer_move(self):
        import random
        moves = self.legal(self.b, "b", self.castle, self.ep)
        if not moves:
            return self._finish_turn("b")
        random.shuffle(moves)
        best, best_v = None, None
        for mv in moves:
            nb, nc, ne = self.play(self.b, self.castle, self.ep, mv)
            v = self.search(nb, nc, ne, "w", 2, -1e9, 1e9)
            if best_v is None or v > best_v:
                best, best_v = mv, v
        self.b, self.castle, self.ep = self.play(self.b, self.castle, self.ep, best)
        self.last = best
        self._finish_turn("w")

    def _finish_turn(self, nxt):
        self.turn = nxt
        moves = self.legal(self.b, nxt, self.castle, self.ep)
        kp = self.king_at(self.b, nxt)
        check = kp and self.attacked(self.b, kp[0], kp[1], "b" if nxt == "w" else "w")
        if not moves:
            self.over = True
            if check:
                self.msg = "Checkmate — you win! 🎉" if nxt == "b" else "Checkmate — the computer wins"
                if nxt == "b":
                    self.score += 1000
            else:
                self.msg = "Stalemate — a draw"
            return
        if nxt == "b":
            self.computer_soon()
        else:
            self.msg = "Check! Your move" if check else "Your move (white)"

    def _pick(self, c, r):
        if self.over or self.turn != "w" or self.thinking:
            return
        moves = self.legal(self.b, "w", self.castle, self.ep)
        if self.sel:
            sc, sr = self.sel
            mv = next((m for m in moves if (m[0], m[1], m[2], m[3]) == (sr, sc, r, c)), None)
            if mv:
                taken = self.b[r][c]
                self.b, self.castle, self.ep = self.play(self.b, self.castle, self.ep, mv)
                self.score += self.VAL.get(taken.upper(), 0) // 10 if taken else 0
                self.sel, self.last = None, mv
                self._finish_turn("b")
                return
        if self.side_of(self.b[r][c]) == "w" and any(m[0] == r and m[1] == c for m in moves):
            self.sel = (c, r)
        else:
            self.sel = None

    def draw(self):
        self.draw_board()
        cv, S = self.cv, self.SQ
        if self.last:
            for rr, cc in ((self.last[0], self.last[1]), (self.last[2], self.last[3])):
                cv.create_rectangle(cc * S, rr * S, cc * S + S, rr * S + S, fill="#cdd26a", width=0, stipple="gray50")
        for r in range(8):
            for c in range(8):
                p = self.b[r][c]
                if p:   # solid glyphs; white ones get a dark shadow so they show on light squares
                    x, y, g = c * S + S / 2, r * S + S / 2 + 2, self.GLYPH[p.lower()]
                    if p.isupper():
                        cv.create_text(x + 1, y + 1, text=g, font=(FAM, 32), fill="#222222")
                    cv.create_text(x, y, text=g, font=(FAM, 32), fill="#fafafa" if p.isupper() else "#111111")
        targets = []
        if self.sel and self.turn == "w":
            sc, sr = self.sel
            targets = [(m[3], m[2]) for m in self.legal(self.b, "w", self.castle, self.ep) if m[0] == sr and m[1] == sc]
        self.draw_marks(targets)


GAMES = (("snake", "🐍", "Snake", "Eat the apples and grow. Don't hit the walls or your tail.", SnakeGame),
         ("hopper", "🐸", "Road Hopper", "Hop the frog across the busy road and the river to the top.", HopperGame),
         ("para", "🪂", "Para Defense", "Turn the gun and shoot helicopters and paratroopers before 4 land.", ParaGame),
         ("blocks", "🧱", "Block Drop", "Falling blocks: turn and fit them, fill a row to clear it.", BlockDrop),
         ("bricks", "🏓", "Bricks", "Bounce the ball off your paddle and break the whole wall.", BricksGame),
         ("checkers", "⛀", "Checkers", "Play the computer. Jumps are compulsory, reach the end to crown a king.", CheckersGame),
         ("chess", "♞", "Chess", "Play the computer: castling, en passant, checkmate — the full rules.", ChessGame),
         ("bandit", "🎰", "Lucky Bandit", "Pull the lever! A slot machine with pretend coins (no real money).", BanditGame))

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        load_ap_settings()
        self.title(APP_NAME)
        tall = 790 if IS_PI5 and self.winfo_screenheight() >= 880 else 760   # (room for the extra voltage boxes)
        self.geometry(f"{1200 if self.winfo_screenwidth() >= 1300 else 1100}x{tall}")
        self.minsize(920, 640)
        self.configure(bg=C["bg"])
        self._style()

        self.slow = SlowPoller()
        self.slow.start()
        self.ncpu = psutil.cpu_count() or 1
        psutil.cpu_percent()
        psutil.cpu_percent(percpu=True)
        self.prev_net = psutil.net_io_counters(pernic=True)
        self.prev_net_t = time.time()
        self.fast_prev = dict(self.prev_net)
        self.prev_disk = psutil.disk_io_counters()
        self.header_lights = {}
        self.card_lights = {}
        self.cards = {}
        self.sort_col, self.sort_rev = "cpu", True
        self._gov_touched = 0.0
        self.visitors = VisitorLog()
        self.people_win = None
        self.ai_q = queue.Queue()
        self.ai_messages = []
        self.ai_busy = None          # "chat", "pull" or "switch" while something is running
        self.ai_cancel = False
        self.ai_resp = None
        self._ai_models_seen = None

        self.status_var = tk.StringVar(
            value="F1–F10 tabs · Ctrl+P who's connected · Ctrl+M clean memory · Ctrl+B Bluetooth rescue · "
                  "Ctrl+H hotspot · Ctrl+U update · Ctrl+Q quit")

        self._build_header()
        bar = tk.Frame(self, bg=C["panel"])
        bar.pack(fill="x", side="bottom")   # reserve the status bar first
        bt_hint = tk.Label(bar, text="ᛒ  Ctrl+Alt+B  Bluetooth tool", bg=C["panel2"], fg=C["accent"],
                           font=FONT_B, padx=10, pady=4, cursor="hand2")
        bt_hint.pack(side="right")          # always visible, never replaced by status messages
        bt_hint.bind("<Button-1>", lambda e: self.act_bt_pair())
        tk.Label(bar, textvariable=self.status_var, bg=C["panel"], fg=C["dim"], font=FONT_S,
                 anchor="w", padx=10, pady=4).pack(side="left", fill="x", expand=True)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        tabs = [("  Overview  ", self._build_overview), ("  Processes  ", self._build_processes),
                ("  Network  ", self._build_network), ("  Tools  ", self._build_tools), ("  AI  ", self._build_ai), ("  Web servers  ", self._build_sites),
                ("  Time  ", self._build_time), ("  Apps  ", self._build_apps),
                ("  Pi settings  ", self._build_settings), ("  Power & lock  ", self._build_power)]
        scrolling = (self._build_tools, self._build_time, self._build_settings, self._build_power)
        for title, builder in tabs:
            f = ttk.Frame(self.nb)
            self.nb.add(f, text=title)
            # pages made of boxes scroll when they're taller than the window (the wheel handler moves them)
            builder(self._scroll_page(f) if builder in scrolling else f)
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._on_tab())
        self._bind_keys()
        self._bind_wheel()

        self.after(300, self.tick)
        self.after(2500, self._check_unfinished_test)
        self.after(200, self.fast_tick)
        self.after(800, self.proc_tick)

    # ---------- styling
    def _style(self):
        apply_style(self)


    # ---------- header with always-visible link lights
    def _build_header(self):
        h = tk.Frame(self, bg=C["bg"])
        h.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(h, text="▣ " + APP_NAME, bg=C["bg"], fg=C["fg"], font=FONT_H).pack(side="left")
        tk.Label(h, text="👤 " + current_user(), bg=C["panel2"], fg=C["fg"], font=FONT_B, padx=8, pady=2).pack(
            side="left", padx=(12, 0))
        right = tk.Frame(h, bg=C["bg"])
        right.pack(side="right")   # packed before the IP text so the lights always get their room
        self.hdr_ip = tk.Label(h, text="", bg=C["bg"], fg=C["dim"], font=FONT, anchor="w")
        self.hdr_ip.pack(side="left", padx=(12, 6), fill="x", expand=True)
        self.hdr_people = tk.Label(right, text="👥 0", bg=C["panel2"], fg=C["fg"], font=FONT_B,
                                   padx=8, pady=2, cursor="hand2")
        self.hdr_people.pack(side="left", padx=(0, 10))
        self.hdr_people.bind("<Button-1>", lambda e: self.open_people())
        stats = psutil.net_if_stats()
        for nic in ("eth0", "wlan0"):
            if nic in stats:
                w = NicLights(right, nic, C["bg"])
                w.pack(side="left", padx=(0, 4))
                self.header_lights[nic] = w
        self.hdr_bt = Light(right, "Bluetooth", C["bg"])
        self.hdr_bt.pack(side="left")

    # ---------- Overview
    def _build_overview(self, f):
        g = panel(f)
        g.pack(fill="x", padx=6, pady=(8, 6))
        gs = 112 if IS_PI5 else 128     # Pi 5-class boards get two extra gauges
        self.g_cpu = Gauge(g, "CPU", size=gs)
        self.g_clk = Gauge(g, "CPU clock", unit="", vmax=2200, colored=False, size=gs)
        self.g_gpu = Gauge(g, "GPU clock", unit="", vmax=GPU_BOOST_MHZ[-1], colored=False, size=gs)
        self.g_temp = Gauge(g, "Temperature", unit="°C", vmax=85, warn=65, crit=80, size=gs)
        self.g_ram = Gauge(g, "Memory", warn=75, crit=90, size=gs)
        self.g_swap = Gauge(g, "Swap", warn=50, crit=80, size=gs)
        self.g_disk = Gauge(g, "Disk  /", warn=80, crit=92, size=gs)
        gauges = [self.g_cpu, self.g_clk, self.g_gpu, self.g_temp, self.g_ram, self.g_swap, self.g_disk]
        if IS_PI5:
            self.g_vin = Gauge(g, "Input voltage", unit="V", vmin=4.5, vmax=5.3, low=(4.95, 4.8), size=gs)
            self.g_pwr = Gauge(g, "Power draw", unit="W", vmax=25, warn=15, crit=21, size=gs)
            gauges += [self.g_vin, self.g_pwr]
        for i, w in enumerate(gauges):
            w.grid(row=0, column=i, padx=2, pady=6)
            g.columnconfigure(i, weight=1)

        mid = tk.Frame(f, bg=C["bg"])
        mid.pack(fill="both", expand=True, padx=6)
        mid.columnconfigure(0, weight=1)

        left = panel(mid)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 6))
        heading(left, "CPU usage — last 60 seconds").pack(fill="x", padx=10, pady=(8, 4))
        self.cpu_graph = Graph(left, [("CPU", C["accent"])], fixed_max=100)
        self.cpu_graph.pack(fill="x", padx=10)
        self.core_bars = CoreBars(left, self.ncpu)
        self.core_bars.pack(fill="x", padx=10, pady=8)

        pw = panel(mid, width=340)
        pw.grid(row=0, column=1, sticky="nsew", pady=(0, 6))
        heading(pw, "Power").grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 4))
        r = 1
        if IS_PI5:
            self.v_psu = kv_row(pw, r, "Power supply"); r += 1
        self.v_vcore = kv_row(pw, r, "Core voltage"); r += 1
        self.v_arm = kv_row(pw, r, "ARM clock (firmware)"); r += 1
        self.v_gov = kv_row(pw, r, "CPU mode"); r += 1
        self.v_oc = kv_row(pw, r, "Overclock"); r += 1
        self.v_ssd = kv_row(pw, r, "SSD temperature"); r += 1
        self.v_fan = kv_row(pw, r, "Fan"); r += 1
        tk.Label(pw, text="Right now", bg=C["panel"], fg=C["dim"], font=FONT_S).grid(
            row=r, column=0, sticky="w", padx=10, pady=(8, 0))
        now = tk.Frame(pw, bg=C["panel"])
        now.grid(row=r + 1, column=0, columnspan=2, sticky="w", padx=8)
        tk.Label(pw, text="Since boot", bg=C["panel"], fg=C["dim"], font=FONT_S).grid(
            row=r + 2, column=0, sticky="w", padx=10, pady=(6, 0))
        past = tk.Frame(pw, bg=C["panel"])
        past.grid(row=r + 3, column=0, columnspan=2, sticky="w", padx=8)
        self._power_hint_row = r + 4
        names = ["Power", "Throttled", "Capped", "Hot"]
        self.l_now = [Light(now, n) for n in names]
        self.l_past = [Light(past, n) for n in names]
        for i, w in enumerate(self.l_now):
            w.grid(row=0, column=i, sticky="w")
        for i, w in enumerate(self.l_past):
            w.grid(row=0, column=i, sticky="w")
        self.power_hint = tk.Label(pw, text="", bg=C["panel"], fg=C["dim"], font=FONT_S,
                                   justify="left", wraplength=310, anchor="w")
        self.power_hint.grid(row=self._power_hint_row, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 10))

        sysp = panel(f)
        sysp.pack(fill="x", padx=6, pady=(0, 8))
        for c in range(4):
            sysp.columnconfigure(c * 2 + 1, weight=1)
        heading(sysp, "System").grid(row=0, column=0, columnspan=8, sticky="w", padx=10, pady=(8, 2))
        items = [("Host", 1, 0), ("Uptime", 1, 1), ("Load (1/5/15)", 1, 2), ("Processes", 1, 3),
                 ("Disk read", 2, 0), ("Disk write", 2, 1), ("Model", 2, 2), ("OS", 2, 3)]
        self.sys = {}
        for key, r, c in items:
            tk.Label(sysp, text=key, bg=C["panel"], fg=C["dim"], font=FONT_S).grid(
                row=r, column=c * 2, sticky="w", padx=(10, 6))
            v = tk.Label(sysp, text="—", bg=C["panel"], fg=C["fg"], font=FONT, anchor="w")
            v.grid(row=r, column=c * 2 + 1, sticky="w")
            self.sys[key] = v
        lr = tk.Frame(sysp, bg=C["panel"])
        lr.grid(row=3, column=0, columnspan=8, sticky="w", padx=8, pady=(6, 8))
        self.l_vnc = Light(lr, "VNC :5900")
        self.l_ssh = Light(lr, "SSH :22")
        self.l_ap = Light(lr, "Hotspot")
        self.l_fallback = Light(lr, "Auto-hotspot at boot")
        self.l_vpn = Light(lr, "Tailscale")
        self.l_web = Light(lr, "Web page")
        for w in (self.l_vnc, self.l_ssh, self.l_ap, self.l_fallback, self.l_vpn, self.l_web):
            w.pack(side="left", padx=(0, 10))
        model = read_file("/proc/device-tree/model").replace("\x00", "") or os.uname().machine
        self.sys["Model"].config(text=model.replace("Raspberry Pi", "Pi"))
        osname = "Linux"
        for line in read_file("/etc/os-release").splitlines():
            if line.startswith("PRETTY_NAME="):
                osname = line.split("=", 1)[1].strip('"')
        self.sys["OS"].config(text=osname[:40])
        self.sys["Host"].config(text=socket.gethostname())

    # ---------- Processes
    def _build_processes(self, f):
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill="x", padx=6, pady=8)
        tk.Label(top, text="Filter (Ctrl+F):", bg=C["bg"], fg=C["dim"], font=FONT_S).pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_entry = ttk.Entry(top, textvariable=self.filter_var, width=24)
        self.filter_entry.pack(side="left", padx=6)
        self.filter_var.trace_add("write", lambda *a: self._refresh_procs())
        self.proc_count = tk.Label(top, text="", bg=C["bg"], fg=C["dim"], font=FONT_S)
        self.proc_count.pack(side="left", padx=10)
        ttk.Button(top, text="Force kill (Shift+Del)", style="Danger.TButton",
                   command=lambda: self._kill(True)).pack(side="right")
        ttk.Button(top, text="End task (Del)", command=lambda: self._kill(False)).pack(side="right", padx=6)

        cols = [("pid", "PID", 70, "e"), ("name", "Name", 260, "w"), ("user", "User", 90, "w"),
                ("cpu", "CPU %", 85, "e"), ("mem", "Mem %", 85, "e"), ("rss", "Memory", 90, "e"),
                ("threads", "Threads", 70, "e"), ("status", "Status", 90, "w")]
        wrap = tk.Frame(f, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        self.tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", selectmode="browse")
        self.col_titles = {}
        for key, title, width, anchor in cols:
            self.col_titles[key] = title
            self.tree.heading(key, text=title, command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "name"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._show_sort_arrow()

    def _sort_by(self, col):
        if self.sort_col == col:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_col, self.sort_rev = col, col in ("cpu", "mem", "rss", "threads")
        self._show_sort_arrow()
        self._refresh_procs()

    def _show_sort_arrow(self):
        for k, t in self.col_titles.items():
            arrow = (" ▼" if self.sort_rev else " ▲") if k == self.sort_col else ""
            self.tree.heading(k, text=t + arrow)

    def _refresh_procs(self):
        flt = self.filter_var.get().strip().lower()
        rows = []
        attrs = ["pid", "name", "username", "cpu_percent", "memory_percent", "memory_info",
                 "num_threads", "status", "cmdline"]
        for p in psutil.process_iter(attrs):
            i = p.info
            name = i.get("name") or "?"
            cl = i.get("cmdline") or []
            if name.startswith(("python", "node", "bash", "sh", "perl")) and len(cl) > 1:
                arg = next((a for a in cl[1:] if not a.startswith("-")), None)
                if arg:
                    name = f"{name}  ({os.path.basename(arg)})"
            if flt and flt not in name.lower() and flt not in str(i["pid"]):
                continue
            rss = i["memory_info"].rss if i.get("memory_info") else 0
            rows.append((i["pid"], name, i.get("username") or "", (i.get("cpu_percent") or 0) / self.ncpu,
                         i.get("memory_percent") or 0, rss, i.get("num_threads") or 0, i.get("status") or ""))
        idx = {"pid": 0, "name": 1, "user": 2, "cpu": 3, "mem": 4, "rss": 5, "threads": 6, "status": 7}[self.sort_col]
        rows.sort(key=lambda r: r[idx].lower() if isinstance(r[idx], str) else r[idx], reverse=self.sort_rev)

        sel = self.tree.selection()
        y = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            self.tree.insert("", "end", iid=str(r[0]), values=(
                r[0], r[1], r[2], f"{r[3]:.1f}", f"{r[4]:.1f}", fmt_bytes(r[5]), r[6], r[7]))
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])
            self.tree.focus(sel[0])
        self.tree.yview_moveto(y)
        self.proc_count.config(text=f"{len(rows)} processes")

    def _kill(self, force):
        sel = self.tree.selection()
        if not sel:
            self.status("Pick a process first (arrow keys or click).")
            return
        pid = int(sel[0])
        name = self.tree.item(sel[0], "values")[1]
        if pid <= 1:
            return
        verb = "Force kill" if force else "End"
        if not messagebox.askyesno(APP_NAME, f"{verb} “{name}” (PID {pid})?", parent=self):
            return
        try:
            p = psutil.Process(pid)
            p.kill() if force else p.terminate()
            self.log(f"{verb}: {name} (PID {pid})", ok=True)
        except psutil.NoSuchProcess:
            self.log(f"{name} already exited.", ok=True)
        except psutil.AccessDenied:
            self.run_action(f"{verb} {name} (as root)",
                            lambda: run_helper("kill", str(pid), "KILL" if force else "TERM"))
        self.after(400, self._refresh_procs)

    # ---------- Network
    def _build_network(self, f):
        self.cards_frame = tk.Frame(f, bg=C["bg"])
        self.cards_frame.pack(fill="x", padx=6, pady=8)
        gp = panel(f)
        gp.pack(fill="x", padx=6)
        heading(gp, "All traffic — last 60 seconds").pack(fill="x", padx=10, pady=(8, 4))
        self.net_graph = Graph(gp, [("Download", C["green"]), ("Upload", C["amber"])], height=130, fmt=fmt_rate)
        self.net_graph.pack(fill="x", padx=10, pady=(0, 10))
        cp = panel(f)
        cp.pack(fill="both", expand=True, padx=6, pady=8)
        chdr = tk.Frame(cp, bg=C["panel"])
        chdr.pack(fill="x", padx=10, pady=(8, 4))
        heading(chdr, f"Devices connected to the {AP_SSID} hotspot").pack(side="left")
        ttk.Button(chdr, text="👥 Who's connected & visitor log (Ctrl+P)", style="Accent.TButton",
                   command=self.open_people).pack(side="right")
        self.client_tree = ttk.Treeview(cp, columns=("ip", "mac", "name"), show="headings", height=5)
        for k, t, w in (("ip", "IP address", 150), ("mac", "MAC", 180), ("name", "Device name", 260)):
            self.client_tree.heading(k, text=t)
            self.client_tree.column(k, width=w, anchor="w")
        self.client_tree.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _rebuild_cards(self, nics):
        for w in self.cards_frame.winfo_children():
            w.destroy()
        self.cards, self.card_lights = {}, {}
        for i, n in enumerate(nics):
            card = panel(self.cards_frame)
            card.grid(row=0, column=i, sticky="nsew", padx=(0, 6))
            self.cards_frame.columnconfigure(i, weight=1)
            kind = "Wi-Fi" if n.startswith("wl") else "Ethernet" if n.startswith(("eth", "en")) else "Network"
            tk.Label(card, text=f"{n}  ·  {kind}", bg=C["panel"], fg=C["accent"], font=FONT_B).pack(
                anchor="w", padx=10, pady=(8, 2))
            lights = NicLights(card, n, C["panel"], show_name=False)
            lights.pack(anchor="w", padx=8)
            self.card_lights[n] = lights
            labels = {}
            for key in ("ip", "rate", "total", "extra"):
                labels[key] = tk.Label(card, text="", bg=C["panel"], fg=C["fg"] if key != "extra" else C["dim"],
                                       font=FONT if key != "extra" else FONT_S, anchor="w", justify="left")
                labels[key].pack(anchor="w", padx=10)
            tk.Frame(card, bg=C["panel"], height=6).pack()
            self.cards[n] = labels

    # ---------- Tools
    def _build_tools(self, f):
        grid = tk.Frame(f, bg=C["bg"])
        grid.pack(fill="both", expand=True, padx=6, pady=8)
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="tools")

        def box(title, r, c, **kw):
            lf = panel(grid)
            lf.grid(row=r, column=c, sticky="nsew", padx=(0, 6) if c < 2 else 0, pady=(0, 6), **kw)
            heading(lf, title).pack(fill="x", padx=10, pady=(8, 4))
            return lf

        def note(parent, text):
            tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left",
                     wraplength=300, anchor="w").pack(fill="x", padx=10, pady=(4, 8))

        m = box("Memory & updates", 0, 0)
        ttk.Button(m, text="🧹  Clean & optimize memory   (Ctrl+M)", style="Accent.TButton",
                   command=self.act_clean_memory).pack(fill="x", padx=10)
        note(m, "Drops cached files, compacts RAM and pulls swap back into memory. "
                "Best right before opening something big.")
        ttk.Button(m, text="⬆  Update everything   (Ctrl+U)", command=self.act_update).pack(fill="x", padx=10)
        self.t_update = tk.Label(m, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w", justify="left",
                                 wraplength=300)
        self.t_update.pack(fill="x", padx=10, pady=(4, 8))
        vrow = tk.Frame(m, bg=C["panel"])
        vrow.pack(fill="x", padx=10)
        ttk.Button(vrow, text="🔄  Check for app update", command=self.act_app_update).pack(
            side="left", fill="x", expand=True)
        ttk.Button(vrow, text="🔗  Install link", command=self.act_install_link).pack(side="left", padx=(6, 0))
        self.t_version = tk.Label(m, text=f"This app: version {installed_version()}", bg=C["panel"], fg=C["dim"],
                                  font=FONT_S, anchor="w", justify="left", wraplength=300)
        self.t_version.pack(fill="x", padx=10, pady=(4, 0))
        links = tk.Frame(m, bg=C["panel"])
        links.pack(fill="x", padx=10, pady=(2, 8))
        self.link_label(links, "⬇ Install newest now", self.act_reinstall).pack(side="left")
        tk.Label(links, text=" · ", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="left")
        self.link_label(links, "🕒 Fix date & time", self.act_clock_fix).pack(side="left")
        tk.Label(links, text=" · ", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="left")
        self.link_label(links, "GitHub", lambda: webbrowser.open(GITHUB_PAGE)).pack(side="left")

        if IS_PI5:   # Pi 5-class boards: Bluetooth shares the middle column with the NVMe SSD box
            col = tk.Frame(grid, bg=C["bg"])
            col.grid(row=0, column=1, sticky="nsew", padx=(0, 6), pady=(0, 6))
            b = panel(col)
            b.pack(fill="x")
            heading(b, "Bluetooth").pack(fill="x", padx=10, pady=(8, 4))
        else:
            b = box("Bluetooth", 0, 1)
        ttk.Button(b, text="🛟  Rescue Bluetooth   (Ctrl+B)", style="Accent.TButton",
                   command=self.act_bt_rescue).pack(fill="x", padx=10)
        ttk.Button(b, text="➕  Scan & pair a device   (Ctrl+Alt+B)", command=self.act_bt_pair).pack(
            fill="x", padx=10, pady=(6, 0))
        note(b, "Rescue restarts Bluetooth and reconnects your paired mouse/keyboard. "
                "Lost your mouse? Ctrl+Alt+B opens pairing from anywhere, keyboard only.")
        wrow = tk.Frame(b, bg=C["panel"])
        wrow.pack(fill="x", padx=10, pady=(0, 2))
        self.wifi_bi_switch = ToggleSwitch(wrow, "Built-in Wi-Fi", True, command=self.act_wifi_builtin)
        self.wifi_bi_switch.pack(side="left")
        self.wifi_bi_keep = tk.BooleanVar(value=False)
        ttk.Checkbutton(wrow, text="keep off after restart", variable=self.wifi_bi_keep).pack(side="right")
        self._wifi_bi_busy = 0.0
        note(b, "Wi-Fi and Bluetooth share one radio. Switch the built-in Wi-Fi off if your Bluetooth mouse, "
                "keyboard or headphones stutter. A USB Wi-Fi adapter keeps working.")
        if IS_PI5:   # NVMe SSD at full speed (PCIe Gen 3); compact, so the row keeps its height
            n = panel(col)
            n.pack(fill="both", expand=True, pady=(6, 0))
            top = tk.Frame(n, bg=C["panel"])
            top.pack(fill="x", padx=(10, 4), pady=(8, 2))
            tk.Label(top, text="NVMe SSD speed", bg=C["panel"], fg=C["accent"], font=FONT_B).pack(side="left")
            self.t_nvme = Light(top, "")
            self.t_nvme.pack(side="right")
            nr = tk.Frame(n, bg=C["panel"])
            nr.pack(fill="x", padx=10, pady=(2, 8))
            self.nvme_switch = ToggleSwitch(nr, "Full speed (Gen 3)", False, command=self.act_nvme)
            self.nvme_switch.pack(side="left")
            self.nvme_test_btn = ttk.Button(nr, text="⏱ Speed test", command=self.act_nvme_test)
            self.nvme_test_btn.pack(side="right")
            self._nvme_busy = 0.0
            self._nvme_testing = False
            self._nvme_seen = load_settings().get("nvme_result_seen")

        h = box("Wi-Fi hotspot", 0, 2, rowspan=2)
        top = tk.Frame(h, bg=C["panel"])
        top.pack(fill="x", padx=8)
        self.t_ap = Light(top, "Hotspot off")
        self.t_ap.pack(side="left")
        self.ap_btn = ttk.Button(h, text="📶  Start hotspot   (Ctrl+H)", style="Accent.TButton",
                                 command=self.act_toggle_hotspot)
        self.ap_btn.pack(fill="x", padx=10, pady=(4, 4))
        self.ap_restart_btn = ttk.Button(h, text="↻  Restart hotspot (devices can't join?)",
                                         command=self.act_restart_hotspot, state="disabled")
        self.ap_restart_btn.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Button(h, text="👥  Who's connected   (Ctrl+P)", command=self.open_people).pack(
            fill="x", padx=10, pady=(0, 6))
        info = tk.Frame(h, bg=C["panel"])
        info.pack(fill="x")
        self.ap_vals = {}
        for r, (k, v) in enumerate((("Network", AP_SSID), ("Password", AP_PASS),
                                    ("Pi address", AP_IP), ("The Shelf", SHELF_URL))):
            self.ap_vals[k] = kv_row(info, r, k)
            self.ap_vals[k].config(text=v, wraplength=170 if r < 2 else 260, justify="left")
        ttk.Button(info, text="✏ Change", width=8, command=self.act_ap_settings).grid(
            row=0, column=2, rowspan=2, sticky="e", padx=(4, 10))
        info.columnconfigure(1, weight=1)
        tk.Label(info, text="Wi-Fi band", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").grid(
            row=4, column=0, sticky="w", padx=(10, 6), pady=(3, 1))
        tk.Label(info, text="Adapter", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").grid(
            row=5, column=0, sticky="w", padx=(10, 6), pady=(3, 1))
        self.adapter_var = tk.StringVar()
        self.adapter_combo = ttk.Combobox(info, textvariable=self.adapter_var, state="readonly", width=24)
        self.adapter_combo.grid(row=5, column=1, columnspan=2, sticky="we", padx=(0, 10), pady=(3, 1))
        self.adapter_combo.bind("<<ComboboxSelected>>", lambda e: self.act_adapter())
        self._adapters = []
        self._adapter_busy = 0.0
        bandrow = tk.Frame(info, bg=C["panel"])
        bandrow.grid(row=4, column=1, columnspan=2, sticky="w", pady=(3, 1))
        self.band_24 = tk.Label(bandrow, text="2.4 GHz", bg=C["panel"], font=FONT_B, cursor="hand2")
        self.band_24.pack(side="left", padx=(0, 4))
        self.band_switch = ToggleSwitch(bandrow, "5 GHz", False, command=self.act_band)
        self.band_switch.pack(side="left")
        self.band_24.bind("<Button-1>", lambda e: self.band_switch.value and self.band_switch.toggle())
        self.band_info = tk.Label(h, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w",
                                  justify="left", wraplength=320)
        self.band_info.pack(fill="x", padx=10)
        self._band_busy = 0.0
        dr = tk.Frame(h, bg=C["panel"])
        dr.pack(fill="x", padx=10, pady=(4, 0))
        self.data_switch = ToggleSwitch(dr, "Phones keep their mobile data", ap_keeps_mobile_data(),
                                        command=self.act_ap_data)
        self.data_switch.pack(side="left")
        self.data_info = tk.Label(h, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w",
                                  justify="left", wraplength=320)
        self.data_info.pack(fill="x", padx=10)
        self._show_data_info()
        self.qsize = qsize = 104
        qrow = tk.Frame(h, bg=C["panel"])
        qrow.pack(fill="x", padx=10, pady=(6, 0))
        self.qr = tk.Canvas(qrow, width=qsize, height=qsize, bg=C["panel"], highlightthickness=0)
        self.qr.pack(side="left")
        draw_qr(self.qr, wifi_qr_text(AP_SSID, AP_PASS), qsize)
        tk.Label(qrow, text="Scan with a phone camera to join the hotspot. No typing needed.", bg=C["panel"],
                 fg=C["dim"], font=FONT_S, wraplength=180, justify="left").pack(side="left", padx=(12, 0))
        fb = tk.Frame(h, bg=C["panel"])
        fb.pack(fill="x", padx=8, pady=(6, 6))
        self.t_fallback = Light(fb, "Starts by itself at boot when there's no network")
        self.t_fallback.pack(side="left")
        lr = tk.Frame(h, bg=C["panel"])
        lr.pack(fill="x", padx=10, pady=(0, 10))
        self.led_switch = ToggleSwitch(lr, "Flash light & keys when on" if IS_500 else "Flash power light while on",
                                       led_blink_enabled(),
                                       command=self.act_led)
        self.led_switch.pack(side="left")
        ttk.Button(lr, text="Test", width=5, command=self.act_led_test).pack(side="right")

        p = box("Performance", 1, 0)
        tk.Label(p, text="CPU mode", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(anchor="w", padx=10)
        self.gov_var = tk.StringVar()
        for val, text in (("powersave", "🔋 Battery saver"), ("ondemand", "⚖ Balanced (normal)"),
                          ("performance", "🚀 Full speed")):
            ttk.Radiobutton(p, text=text, value=val, variable=self.gov_var,
                            command=self.act_governor).pack(anchor="w", padx=14)
        self.keep_var = tk.BooleanVar(value=read_cpu_keep())
        self._keep_touched = 0.0
        ttk.Checkbutton(p, text="Keep Full speed after restarts", variable=self.keep_var,
                        command=self.act_cpu_keep).pack(anchor="w", padx=34)
        tk.Label(p, text="Overclock (applies after a reboot)", bg=C["panel"], fg=C["dim"],
                 font=FONT_S).pack(anchor="w", padx=10, pady=(8, 2))
        ocr = tk.Frame(p, bg=C["panel"])
        ocr.pack(fill="x", padx=10)
        self.oc_btns = {}   # the chosen preset shows a filled radio dot ◉ and is highlighted
        for i, (prof, text, full) in enumerate(OC_PRESETS):
            self.oc_btns[prof] = ttk.Button(ocr, text="○ " + text, style="OC.TButton",
                                            command=lambda pr=prof, t=full: self.act_overclock(pr, t))
            self.oc_btns[prof].grid(row=0, column=i, sticky="ew", padx=(0, 4 if i < len(OC_PRESETS) - 1 else 0))
            ocr.columnconfigure(i, weight=1, uniform="oc")
        self.extra_vars, self._extra_touched = {}, 0.0
        if IS_PI5:   # a Pi 4 / 400 already gets as much as it should
            xr = tk.Frame(p, bg=C["panel"])
            xr.pack(fill="x", padx=10, pady=(4, 0))
            tk.Label(xr, text="Extra voltage (optional):", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="left")
            for st in (2, 3):
                self.extra_vars[st] = tk.BooleanVar(value=read_oc_extra(st))
                ttk.Checkbutton(xr, text=f"Stage {st}", variable=self.extra_vars[st],
                                command=lambda s=st: self.act_oc_extra(s)).pack(side="left", padx=(8, 0))
        self.t_oc = tk.Label(p, text="", bg=C["panel"], fg=C["fg"], font=FONT_S, anchor="w")
        self.t_oc.pack(fill="x", padx=10, pady=(4, 2))
        prow = tk.Frame(p, bg=C["panel"])
        prow.pack(fill="x", padx=10, pady=(2, 8))
        if True:   # four steps on every board: off, stage 1, 2, 3
            tk.Label(p, text="Graphics boost stage (applies after a reboot)", bg=C["panel"], fg=C["dim"],
                     font=FONT_S).pack(anchor="w", padx=10, pady=(6, 0), before=prow)
            grow = tk.Frame(p, bg=C["panel"])
            grow.pack(fill="x", padx=14, before=prow)
            self.gpu_var = tk.IntVar(value=read_gpu_boost())
            for lvl, text in ((0, f"Off · {GPU_BOOST_MHZ[0]}"), (1, f"1 · {GPU_BOOST_MHZ[1]}"),
                              (2, f"2 · {GPU_BOOST_MHZ[2]}"), (3, f"3 · {GPU_BOOST_MHZ[3]} MHz")):
                ttk.Radiobutton(grow, text=text, value=lvl, variable=self.gpu_var,
                                command=self.act_gpu_level).pack(side="left", padx=(0, 8))
        else:
            self.gpu_switch = ToggleSwitch(prow, f"Graphics boost ({GPU_BOOST_MHZ[1]} MHz)", bool(read_gpu_boost()),
                                           command=self.act_gpu_boost)
            self.gpu_switch.pack(side="left")
        ttk.Button(prow, text="🧪 Stability test", command=self.act_stability).pack(side="right")
        ttk.Button(prow, text="🎮 Graphics test", command=self.act_gfx_test).pack(side="right", padx=(0, 6))

        r = box("Remote access & startup", 1, 1)
        lr = tk.Frame(r, bg=C["panel"])
        lr.pack(fill="x", padx=8)
        self.t_vnc = Light(lr, "VNC on port 5900")
        self.t_vnc.pack(side="left")
        ttk.Button(lr, text="Turn on VNC", command=self.act_vnc).pack(side="right")
        vr = tk.Frame(r, bg=C["panel"])
        vr.pack(fill="x", padx=10, pady=(8, 0))
        self.vpn_switch = ToggleSwitch(vr, "Tailscale", False, command=self.act_vpn)
        self.vpn_switch.pack(side="left")
        tk.Label(vr, text="reach this Pi from anywhere", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="left", padx=6)
        self.vpn_info = tk.Label(r, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", anchor="w",
                                 wraplength=320)
        self.vpn_info.pack(fill="x", padx=10, pady=(2, 6))
        self._vpn_busy = 0.0
        wr = tk.Frame(r, bg=C["panel"])
        wr.pack(fill="x", padx=10)
        ttk.Button(wr, text="🔑 Password", command=lambda: WebPasswordDialog(self)).pack(side="right")
        self.web_switch = ToggleSwitch(wr, "Web page", False, command=self.act_web)
        self.web_switch.pack(side="left")
        self.web_info = tk.Label(r, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", anchor="w",
                                 wraplength=320)
        self.web_info.pack(fill="x", padx=10, pady=(2, 6))
        self._web_busy = 0.0
        self.autostart_var = tk.BooleanVar(value=os.path.exists(AUTOSTART_FILE))
        ttk.Checkbutton(r, text="Open at desktop startup",
                        variable=self.autostart_var, command=self.act_autostart).pack(anchor="w", padx=10)
        pr = tk.Frame(r, bg=C["panel"])
        pr.pack(fill="x", padx=10, pady=(8, 10))
        ttk.Button(pr, text="Reboot", command=lambda: self.act_power("reboot")).pack(
            side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(pr, text="Shut down", style="Danger.TButton",
                   command=lambda: self.act_power("poweroff")).pack(side="left", expand=True, fill="x")

        lg = panel(grid)
        lg.grid(row=2, column=0, columnspan=3, sticky="nsew")
        grid.rowconfigure(2, weight=1)
        heading(lg, "Activity log").pack(fill="x", padx=10, pady=(8, 4))
        self.logbox = tk.Text(lg, height=6, bg=C["panel2"], fg=C["fg"], font=(FAM, 9), relief="flat",
                              wrap="word", state="disabled", padx=8, pady=6)
        self.logbox.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.logbox.tag_config("ok", foreground=C["green"])
        self.logbox.tag_config("bad", foreground=C["red"])
        self.logbox.tag_config("t", foreground=C["dim"])

    # ---------- AI
    def _build_ai(self, f):
        top = panel(f)
        top.pack(fill="x", padx=6, pady=(8, 6))
        row = tk.Frame(top, bg=C["panel"])
        row.pack(fill="x", padx=10, pady=(10, 4))
        self.ai_switch = ToggleSwitch(row, "AI", False, command=self.act_ai_toggle)
        self.ai_switch.lbl.config(font=(FAM, 13, "bold"))
        self.ai_switch.pack(side="left")
        self.ai_light = Light(row, "Checking…")
        self.ai_light.pack(side="left", padx=(16, 0))
        ttk.Button(row, text="New chat", command=self.ai_new_chat).pack(side="right")
        self.ai_dl_btn = ttk.Button(row, text="⬇ Download", command=self.ai_pull)
        self.ai_dl_btn.pack(side="right", padx=6)
        self.ai_model = tk.StringVar(value=load_settings().get("ai_model", AI_DEFAULT))
        self.ai_combo = ttk.Combobox(row, textvariable=self.ai_model, width=18, state="readonly",
                                     values=[m for m, _ in AI_SUGGESTED])
        self.ai_combo.pack(side="right")
        self.ai_combo.bind("<<ComboboxSelected>>", lambda e: self._ai_model_changed())
        tk.Label(row, text="Model", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="right", padx=(0, 6))
        self.ai_hint = tk.Label(top, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w", justify="left")
        self.ai_hint.pack(fill="x", padx=12, pady=(0, 10))

        chat = panel(f)
        chat.pack(fill="both", expand=True, padx=6)
        wrap = tk.Frame(chat, bg=C["panel"])
        wrap.pack(fill="both", expand=True, padx=10, pady=10)
        self.ai_text = tk.Text(wrap, height=8, bg=C["panel2"], fg=C["fg"], font=(FAM, 11), relief="flat", wrap="word",
                               padx=12, pady=10, state="disabled", spacing1=2, spacing3=2, insertbackground=C["fg"])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.ai_text.yview)
        self.ai_text.configure(yscrollcommand=sb.set)
        self.ai_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.ai_text.tag_config("you", foreground=C["accent"], font=(FAM, 11, "bold"))
        self.ai_text.tag_config("ai", foreground=C["green"], font=(FAM, 11, "bold"))
        self.ai_text.tag_config("meta", foreground=C["dim"], font=(FAM, 9))
        self.ai_text.tag_config("err", foreground=C["red"])
        self.ai_text.tag_config("pending", foreground=C["dim"], font=(FAM, 10, "italic"))

        inp = tk.Frame(f, bg=C["bg"])
        inp.pack(fill="x", padx=6, pady=8)
        self.ai_entry = ttk.Entry(inp, font=(FAM, 11))
        self.ai_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.ai_entry.bind("<Return>", lambda e: self.ai_send())
        self.ai_entry.bind("<Escape>", lambda e: self.ai_stop())
        self.ai_stop_btn = ttk.Button(inp, text="■ Stop (Esc)", command=self.ai_stop)
        self.ai_stop_btn.pack(side="right", padx=(6, 0))
        ttk.Button(inp, text="Send (Enter)", style="Accent.TButton", command=self.ai_send).pack(side="right", padx=(6, 0))
        self._ai_welcome()
        self.after(60, self._ai_drain)

    def _ai_write(self, text, tag=None):
        self.ai_text.config(state="normal")
        self.ai_text.insert("end", text, tag or ())
        self.ai_text.see("end")
        self.ai_text.config(state="disabled")

    def _ai_welcome(self):
        self._ai_write("Local AI\n", "ai")
        self._ai_write("Everything here runs on this Pi. Nothing you type leaves it, and once a model is "
                       "downloaded it works with no internet at all.\nTurn on the AI switch, type a question "
                       "below and press Enter. The first answer takes a little longer while the model loads.\n\n",
                       "meta")

    def ai_new_chat(self):
        self.ai_stop()
        self.ai_messages = []
        self.ai_text.config(state="normal")
        self.ai_text.delete("1.0", "end")
        self.ai_text.config(state="disabled")
        self._ai_welcome()
        self.ai_entry.focus_set()

    def _ai_model_changed(self):
        save_setting("ai_model", self.ai_model.get())

    def act_ai_toggle(self, on):
        sd = self.slow.get()
        if on and not sd.get("ai_installed"):
            if not messagebox.askyesno(APP_NAME,
                    "The AI engine (Ollama) isn't installed yet.\n\nInstall it now? The Pi needs internet for "
                    "this, it's a large download, and it can take several minutes. Afterwards the AI works "
                    "offline.", parent=self):
                self.ai_switch.set(False)
                return
            self.ai_busy = "switch"

            def done(rc):
                self.ai_busy = None
                if rc == 0 and not sd.get("ai_models"):
                    self.after(2000, self._ai_pull_when_ready)
            self.run_action("Install the AI engine", lambda: run_helper("ai", "install", timeout=3600), on_done=done)
            return
        self.ai_busy = "switch"
        self.run_action("AI " + ("on" if on else "off"), lambda: run_helper("ai", "on" if on else "off"),
                        on_done=lambda rc: self.after(2500, lambda: setattr(self, "ai_busy", None)))
        if not on:
            self.ai_stop()

    def _ai_pull_when_ready(self, tries=30):
        if self.slow.get().get("ai_active"):
            self.ai_pull()
        elif tries:
            self.after(2000, lambda: self._ai_pull_when_ready(tries - 1))

    def ai_pull(self):
        model = self.ai_model.get() or AI_DEFAULT
        sd = self.slow.get()
        if not sd.get("ai_active"):
            self._ai_write("Turn on the AI switch first, then press Download.\n\n", "err")
            return
        if self.ai_busy:
            return
        self.ai_busy = "pull"
        self.ai_cancel = False
        self._ai_write(f"Downloading {model}… (needs internet; you can keep using the Pi)\n", "meta")

        def work():
            body = json.dumps({"model": model, "stream": True}).encode()
            req = urllib.request.Request(OLLAMA + "/api/pull", data=body, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    self.ai_resp = r
                    for line in r:
                        if self.ai_cancel:
                            break
                        j = json.loads(line or b"{}")
                        if j.get("error"):
                            self.ai_q.put(("err", j["error"]))
                            break
                        tot, done = j.get("total"), j.get("completed")
                        pct = f" {done * 100 // tot}% of {fmt_bytes(tot)}" if tot and done else ""
                        self.ai_q.put(("pull", f"{j.get('status', '')}{pct}"))
                        if j.get("status") == "success":
                            self.ai_q.put(("meta", f"✔ {model} is ready. Ask it anything.\n\n"))
            except Exception as e:  # noqa
                if not self.ai_cancel:
                    self.ai_q.put(("err", f"Download stopped: {e}"))
            self.ai_q.put(("end", None))

        threading.Thread(target=work, daemon=True).start()

    def ai_send(self):
        text = self.ai_entry.get().strip()
        if not text or self.ai_busy in ("chat", "pull"):
            return
        sd = self.slow.get()
        model = self.ai_model.get()
        if not sd.get("ai_active"):
            self._ai_write("The AI is off. Flip the AI switch on first.\n\n", "err")
            return
        if model not in sd.get("ai_models", []):
            self._ai_write(f"{model} isn't downloaded yet. Press ⬇ Download while the Pi is online.\n\n", "err")
            return
        self.ai_entry.delete(0, "end")
        save_setting("ai_model", model)
        self._ai_write("You  ", "you")
        self._ai_write(text + "\n")
        self._ai_write("AI  ", "ai")
        self._ai_write("thinking…", "pending")
        self.ai_messages.append({"role": "user", "content": text})
        self.ai_busy = "chat"
        self.ai_cancel = False
        self._ai_reply = ""
        msgs = [{"role": "system", "content": AI_SYSTEM}] + self.ai_messages[-12:]

        def work():
            body = json.dumps({"model": model, "messages": msgs, "stream": True,
                               "options": {"num_ctx": 2048}}).encode()
            req = urllib.request.Request(OLLAMA + "/api/chat", data=body, headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    self.ai_resp = r
                    for line in r:
                        if self.ai_cancel:
                            break
                        j = json.loads(line or b"{}")
                        if j.get("error"):
                            self.ai_q.put(("err", j["error"]))
                            break
                        piece = j.get("message", {}).get("content", "")
                        if piece:
                            self.ai_q.put(("tok", piece))
                        if j.get("done"):
                            n, dur = j.get("eval_count", 0), j.get("eval_duration", 0)
                            if n and dur:
                                self.ai_q.put(("stats", f"{n} tokens · {n / (dur / 1e9):.1f} tokens/s"))
                            break
            except Exception as e:  # noqa
                if not self.ai_cancel:
                    self.ai_q.put(("err", f"The AI didn't answer: {e}"))
            self.ai_q.put(("end", None))

        threading.Thread(target=work, daemon=True).start()

    def ai_stop(self):
        if self.ai_busy in ("chat", "pull"):
            self.ai_cancel = True
            try:
                if self.ai_resp:
                    self.ai_resp.close()
            except Exception:
                pass

    def _ai_clear_pending(self):
        rng = self.ai_text.tag_ranges("pending")
        if rng:
            self.ai_text.config(state="normal")
            self.ai_text.delete(rng[0], rng[-1])
            self.ai_text.config(state="disabled")

    def _ai_drain(self):
        try:
            while True:
                kind, val = self.ai_q.get_nowait()
                if kind == "tok":
                    self._ai_clear_pending()
                    self._ai_reply += val
                    self._ai_write(val)
                elif kind == "stats":
                    self._ai_write(f"\n{val}", "meta")
                elif kind == "pull":
                    self.ai_hint.config(text=f"Downloading {self.ai_model.get()}: {val}", fg=C["amber"])
                elif kind == "meta":
                    self._ai_write(val, "meta")
                elif kind == "err":
                    self._ai_clear_pending()
                    self._ai_write(f"\n{val}\n", "err")
                elif kind == "end":
                    self._ai_clear_pending()
                    if self.ai_busy == "chat":
                        if self._ai_reply:
                            self.ai_messages.append({"role": "assistant", "content": self._ai_reply})
                        if self.ai_cancel:
                            self._ai_write("  (stopped)", "meta")
                        self._ai_write("\n\n")
                    elif self.ai_cancel:
                        self._ai_write("Download stopped.\n\n", "meta")
                    self.ai_busy = None
                    self.ai_resp = None
        except queue.Empty:
            pass
        self.after(60, self._ai_drain)

    def _update_ai(self, sd):
        installed, active = sd.get("ai_installed"), sd.get("ai_active")
        models, loaded = sd.get("ai_models", []), sd.get("ai_loaded", [])
        if self.ai_busy != "switch" and "ai_active" in sd:
            self.ai_switch.set(bool(active))
        if models != self._ai_models_seen:
            self._ai_models_seen = models
            extra = [m for m, _ in AI_SUGGESTED if m not in models]
            self.ai_combo.config(values=models + extra)
            if models and self.ai_model.get() not in models:
                self.ai_model.set(models[0])
        model = self.ai_model.get()
        have = model in models
        self.ai_dl_btn.config(text="✔ Downloaded" if have else "⬇ Download",
                              state="disabled" if have or not active else "normal")
        if self.ai_busy == "pull":
            return
        if not installed and "ai_installed" in sd:
            self.ai_light.set(C["off"], "AI engine not installed. Flip the switch to install it (needs internet).")
            hint = "Needs the 64-bit Raspberry Pi OS. After a one-time download it works with no internet."
        elif not active:
            self.ai_light.set(C["off"], "AI is off. It isn't using any memory or battery.")
            hint = "Flip the switch to start it. Starting takes a few seconds."
        elif not models:
            self.ai_light.set(C["amber"], "Running, but no model downloaded yet")
            hint = "Pick a model and press ⬇ Download while the Pi has internet."
        else:
            if loaded:
                name, size = loaded[0]
                self.ai_light.set(C["green"], f"Ready · {name} loaded ({fmt_bytes(size)} of memory)")
            else:
                self.ai_light.set(C["green"], f"Ready · {len(models)} model{'s' if len(models) != 1 else ''} on this Pi")
            hint = ("While answering, the AI keeps the CPU busy and warm. The model unloads itself after "
                    "5 idle minutes to free memory.")
        if not have:
            desc = dict(AI_SUGGESTED).get(model)
            if desc and active:
                hint = f"{model}: {desc}. Press ⬇ Download while the Pi has internet."
        self.ai_hint.config(text=hint, fg=C["dim"])

    # ---------- keys
    def _bind_keys(self):
        for i, key in enumerate(("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10")):
            self.bind_all(f"<{key}>", lambda e, i=i: self.nb.select(i))
            self.bind_all(f"<Alt-Key-{(i + 1) % 10}>", lambda e, i=i: self.nb.select(i))   # Alt+1 … Alt+9, Alt+0
        self.bind_all("<Control-m>", lambda e: self._not_typing(e) and self.act_clean_memory())
        self.bind_all("<Control-u>", lambda e: self._not_typing(e) and self.act_update())
        self.bind_all("<Control-b>", lambda e: self._not_typing(e) and self.act_bt_rescue())
        self.bind_all("<Control-Alt-b>", lambda e: self.act_bt_pair())
        self.bind_all("<Control-h>", lambda e: self._not_typing(e) and self.act_toggle_hotspot())
        self.bind_all("<Control-q>", lambda e: self.destroy())
        self.bind_all("<Control-p>", lambda e: self._not_typing(e) and self.open_people())
        self.bind_all("<Control-f>", lambda e: (self.nb.select(1), self.filter_entry.focus_set()))
        self.bind_all("<Delete>", lambda e: self._on_tab_idx() == 1 and self._not_typing(e) and self._kill(False))
        self.bind_all("<Delete>", lambda e: self._on_tab_idx() == 5 and self._not_typing(e) and self.act_site_off(), add="+")
        self.bind_all("<Shift-Delete>", lambda e: self._on_tab_idx() == 1 and self._not_typing(e) and self._kill(True))
        self.bind_all("<Escape>", lambda e: self.tree.focus_set() if e.widget is self.filter_entry else None)

    def _scroll_page(self, parent):
        """A frame that scrolls up and down inside parent when its contents are taller than the window."""
        cv = tk.Canvas(parent, bg=C["bg"], highlightthickness=0, yscrollincrement=24)
        sb = ttk.Scrollbar(parent, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=C["bg"])
        win = cv.create_window(0, 0, window=inner, anchor="nw")

        def fit(e=None):
            cv.configure(scrollregion=(0, 0, cv.winfo_width(), max(inner.winfo_reqheight(), cv.winfo_height())))
            tall = inner.winfo_reqheight() > cv.winfo_height() + 2
            if tall and not sb.winfo_ismapped():
                sb.pack(side="right", fill="y", before=cv)
            elif not tall and sb.winfo_ismapped():
                sb.pack_forget()
                cv.yview_moveto(0)

        def width(e):
            cv.itemconfig(win, width=e.width)
            cv.itemconfig(win, height=max(inner.winfo_reqheight(), e.height))   # boxes still fill a tall window
            fit()
        inner.bind("<Configure>", fit)
        cv.bind("<Configure>", width)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        return inner

    # ---------- mouse wheel: one handler for the whole app
    WHEEL_ROWS = 3   # rows (or lines) per click of the wheel

    def _bind_wheel(self):
        """Scroll whatever is under the pointer: lists, text, logs and scrolling pages like the Apps tab.
        Tk's own handling moves lists only a row at a time and ignores pages built from a canvas."""
        for cls in ("Treeview", "Text", "Listbox"):
            for ev in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
                self.bind_class(cls, ev, self._wheel)   # replaces Tk's slow one-row scrolling
        for ev in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            self.bind_all(ev, self._wheel, add="+")

    def _wheel(self, e):
        if getattr(e, "num", None) == 4:
            step = -1
        elif getattr(e, "num", None) == 5:
            step = 1
        else:
            d = getattr(e, "delta", 0) or 0
            if not d:
                return None
            step = -max(1, abs(d) // 120) if d > 0 else max(1, abs(d) // 120)
        try:
            w = self.winfo_containing(e.x_root, e.y_root) or e.widget
        except (KeyError, tk.TclError):
            w = e.widget
        for _ in range(40):   # walk up from the widget under the pointer to the thing that scrolls
            if w is None:
                break
            if isinstance(w, (ttk.Combobox, ttk.Scale, tk.Scale, ttk.Spinbox)):
                return None   # leave these to themselves
            if isinstance(w, (ttk.Treeview, tk.Text, tk.Listbox)):
                w.yview_scroll(step * self.WHEEL_ROWS, "units")
                return "break"
            if isinstance(w, tk.Canvas) and str(w.cget("yscrollcommand")):
                w.yview_scroll(step * 2, "units")
                return "break"
            try:
                w = w.master
            except AttributeError:
                break
        return None

    def _not_typing(self, e):
        """True when the key was pressed in the main window and not while typing in a text box."""
        try:
            w = self.focus_get() or e.widget   # the widget with the typing cursor
        except (KeyError, tk.TclError):
            w = e.widget
        try:
            in_main = w.winfo_toplevel() is self
        except (AttributeError, tk.TclError):
            return False
        return in_main and not isinstance(w, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox))

    def _on_tab_idx(self):
        try:
            return self.nb.index(self.nb.select())
        except tk.TclError:
            return 0

    def _on_tab(self):
        if self._on_tab_idx() == 1:
            self._refresh_procs()
            self.tree.focus_set()
            kids = self.tree.get_children()
            if kids and not self.tree.selection():
                self.tree.selection_set(kids[0])
                self.tree.focus(kids[0])

        elif self._on_tab_idx() == 5:
            self._load_sites()
            self.site_tree.focus_set()

    # ---------- Time
    def _build_time(self, f):
        grid = tk.Frame(f, bg=C["bg"])
        grid.pack(fill="both", expand=True, padx=6, pady=8)
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="time")
        self._time_data, self._time_busy, self._time_last = {}, False, 0.0

        def box(title, r, c, **kw):
            lf = panel(grid)
            lf.grid(row=r, column=c, sticky="nsew", padx=(0, 6) if c < 2 else 0, pady=(0, 6), **kw)
            heading(lf, title).pack(fill="x", padx=10, pady=(8, 4))
            return lf

        def note(parent, text, **kw):
            lab = tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left",
                           wraplength=330, anchor="w")
            lab.pack(fill="x", padx=10, pady=kw.get("pady", (2, 6)))
            return lab

        # --- now
        now = box("Now", 0, 0)
        self.tm_big = tk.Label(now, text="--:--", bg=C["panel"], fg=C["fg"], font=(FAM, 30, "bold"), anchor="w")
        self.tm_big.pack(fill="x", padx=10)
        self.tm_date = tk.Label(now, text="", bg=C["panel"], fg=C["fg"], font=(FAM, 12), anchor="w")
        self.tm_date.pack(fill="x", padx=10, pady=(0, 6))
        kv = tk.Frame(now, bg=C["panel"])
        kv.pack(fill="x")
        self.tm_v = {}
        for r, k in enumerate(("Time zone", "Internet time", "In sync", "Time server", "Automatic check",
                               "Real-time clock", "Up since")):
            self.tm_v[k] = kv_row(kv, r, k)
            self.tm_v[k].config(wraplength=230, justify="left")
        ttk.Button(now, text="🕒  Sync with the internet now", style="Accent.TButton",
                   command=self.act_clock_fix).pack(fill="x", padx=10, pady=(8, 4))
        note(now, "The Pi has no clock battery, so the Task Manager checks the time at start-up and every 15 "
                  "minutes, and before every update or install.")

        # --- time zone
        tz = box("Time zone", 1, 0)
        self.tz_var = tk.StringVar()
        self.tz_box = ttk.Combobox(tz, textvariable=self.tz_var, height=20)
        self.tz_box.pack(fill="x", padx=10)
        self.tz_box.bind("<KeyRelease>", self._tz_filter)
        self.tz_box.bind("<Return>", lambda e: self.act_tz_set())
        qrow = tk.Frame(tz, bg=C["panel"])
        qrow.pack(fill="x", padx=10, pady=(6, 0))
        for z, label in (("America/Detroit", "Detroit"), ("America/New_York", "New York"),
                         ("America/Chicago", "Chicago"), ("UTC", "UTC")):
            self.link_label(qrow, label, lambda z=z: (self.tz_var.set(z), self.act_tz_set())).pack(side="left", padx=(0, 10))
        ttk.Button(tz, text="Set time zone", command=self.act_tz_set).pack(fill="x", padx=10, pady=(8, 4))
        note(tz, "Type part of a name (like Detroit or Tokyo) to narrow the list.")

        # --- setting the time
        st = box("Set the time", 0, 1)
        self.tm_auto_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(st, text="Set the time automatically from the internet", variable=self.tm_auto_var,
                        command=self.act_time_auto).pack(anchor="w", padx=10)
        mrow = tk.Frame(st, bg=C["panel"])
        mrow.pack(fill="x", padx=10, pady=(8, 0))
        tk.Label(mrow, text="Date", bg=C["panel"], fg=C["dim"], font=FONT_S).grid(row=0, column=0, sticky="w")
        tk.Label(mrow, text="Time (24-hour)", bg=C["panel"], fg=C["dim"], font=FONT_S).grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.tm_date_e = ttk.Entry(mrow, width=12)
        self.tm_date_e.grid(row=1, column=0, sticky="w")
        self.tm_time_e = ttk.Entry(mrow, width=10)
        self.tm_time_e.grid(row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Button(mrow, text="Now", width=5, command=self._tm_fill_now).grid(row=1, column=2, padx=(8, 0))
        self.tm_set_btn = ttk.Button(st, text="Set this date and time", command=self.act_time_set)
        self.tm_set_btn.pack(fill="x", padx=10, pady=(8, 4))
        note(st, "Setting it by hand switches internet time off (or it would put the time straight back). "
                 "Tick the box above to go back to internet time.")
        self._tm_fill_now()

        srv = box("Time servers", 1, 1)
        self.ntp_var = tk.StringVar()
        ttk.Entry(srv, textvariable=self.ntp_var).pack(fill="x", padx=10)
        brow = tk.Frame(srv, bg=C["panel"])
        brow.pack(fill="x", padx=10, pady=(6, 4))
        ttk.Button(brow, text="Use these servers", command=self.act_ntp_set).pack(side="left", fill="x", expand=True)
        ttk.Button(brow, text="Normal servers", command=lambda: self.act_ntp_set(default=True)).pack(side="left", padx=(6, 0))
        note(srv, "Leave empty for the normal internet time servers. On a work network that blocks them, enter your "
                  "work's time server (ask IT), e.g. time.mycompany.com. Several: separate with spaces.")

        if IS_PI5 or os.path.exists("/sys/class/rtc/rtc0"):
            rtc = box("Real-time clock (Pi 5 / 500)", 2, 1)
            self.rtc_lbl = tk.Label(rtc, text="—", bg=C["panel"], fg=C["fg"], font=FONT, anchor="w")
            self.rtc_lbl.pack(fill="x", padx=10)
            ttk.Button(rtc, text="Save the Pi's time to the real-time clock", command=self.act_rtc_save).pack(
                fill="x", padx=10, pady=(6, 4))
            self.rtc_charge_var = tk.BooleanVar(value=False)
            ttk.Checkbutton(rtc, text="Charge the clock battery", variable=self.rtc_charge_var,
                            command=self.act_rtc_charge).pack(anchor="w", padx=10)
            note(rtc, "The real-time clock keeps time while the Pi is off only with a battery on the BAT connector. "
                      "Only tick charging for a RECHARGEABLE cell (ML-2020 / ML-2032), never a normal coin battery.")
        else:
            self.rtc_lbl = None

        # --- taskbar clock
        tb = box("Taskbar clock", 0, 2, rowspan=3)
        self.tb_prev = tk.Label(tb, text="", bg=C["bg"], fg=C["fg"], font=(FAM, 14, "bold"), anchor="center",
                                padx=8, pady=6)
        self.tb_prev.pack(fill="x", padx=10, pady=(0, 2))
        self.tb_hover_prev = tk.Label(tb, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="center")
        self.tb_hover_prev.pack(fill="x", padx=10, pady=(0, 6))
        self.tb_fmt = tk.StringVar(value="%-I:%M %p")
        for label, fmt in CLOCK_PRESETS:
            ttk.Radiobutton(tb, text=label, value=fmt, variable=self.tb_fmt, command=self._tb_preview).pack(
                anchor="w", padx=10)
        tk.Label(tb, text="Your own layout:", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(anchor="w", padx=10, pady=(6, 0))
        e = ttk.Entry(tb, textvariable=self.tb_fmt)
        e.pack(fill="x", padx=10)
        e.bind("<KeyRelease>", lambda ev: self._tb_preview())
        tk.Label(tb, text="When you hover over the clock:", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(
            anchor="w", padx=10, pady=(6, 0))
        self.tb_hover = tk.StringVar(value="%A %x")
        hb = ttk.Combobox(tb, textvariable=self.tb_hover, values=[f for _, f in HOVER_PRESETS])
        hb.pack(fill="x", padx=10)
        hb.bind("<KeyRelease>", lambda ev: self._tb_preview())
        hb.bind("<<ComboboxSelected>>", lambda ev: self._tb_preview())
        self.tb_bold = tk.BooleanVar(value=False)
        self.tb_bold_cb = ttk.Checkbutton(tb, text="Bold", variable=self.tb_bold)
        self.tb_bold_cb.pack(anchor="w", padx=10, pady=(4, 0))
        row = tk.Frame(tb, bg=C["panel"])
        row.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Button(row, text="Apply to the taskbar", style="Accent.TButton", command=self.act_tb_apply).pack(
            side="left", fill="x", expand=True)
        ttk.Button(row, text="Default", command=self.act_tb_default).pack(side="left", padx=(6, 0))
        self.tb_note = note(tb, "")
        note(tb, "Codes: %-I hour (12) · %H hour (24) · %M minute · %S second · %p AM/PM · %a / %A weekday · "
                 "%b / %B month · %-d day · %m month no. · %Y year · %Z time zone. Anything else is shown as typed.")
        self._tb_loaded = False

    def _tm_fill_now(self):
        self.tm_date_e.delete(0, "end")
        self.tm_date_e.insert(0, time.strftime("%Y-%m-%d"))
        self.tm_time_e.delete(0, "end")
        self.tm_time_e.insert(0, time.strftime("%H:%M:%S"))

    def _tz_filter(self, e=None):
        if e is not None and e.keysym in ("Return", "Up", "Down", "Escape"):
            return
        zones = self._time_data.get("zones") or []
        q = self.tz_var.get().strip().lower().replace(" ", "_")
        self.tz_box["values"] = [z for z in zones if q in z.lower()][:400] if q else zones

    def _tb_preview(self):
        self.tb_prev.config(text=strftime_safe(self.tb_fmt.get()) or " ")
        hv = self.tb_hover.get()
        self.tb_hover_prev.config(text=f"Hover: {strftime_safe(hv)}" if hv else "")

    def _tb_load(self):
        """Show what the taskbar clock is set to now."""
        kind, tf, hf, bold, keys, note_txt = taskbar_clock_read()
        if tf:
            self.tb_fmt.set(tf)
        if hf:
            self.tb_hover.set(hf)
        if bold is not None:
            self.tb_bold.set(bold)
        if "bold" not in keys:
            self.tb_bold_cb.pack_forget()
        self.tb_note.config(text=note_txt, fg=C["dim"] if keys else C["amber"])
        self._tb_preview()

    def _update_time(self, sd):
        if self._on_tab_idx() != 6:
            return
        if not self._tb_loaded:
            self._tb_loaded = True
            self._tb_load()
        t = time.time()
        self.tm_big.config(text=time.strftime("%-I:%M:%S %p"))
        self.tm_date.config(text=time.strftime("%A, %B %-d, %Y"))
        self.tb_prev.config(text=strftime_safe(self.tb_fmt.get()) or " ")
        if not self._time_busy and t - self._time_last > 5:
            self._time_busy = True

            def work():
                try:
                    d = time_status()
                except Exception as ex:  # noqa
                    d = {"error": str(ex)}
                self.after(0, lambda: self._time_shown(d))
            threading.Thread(target=work, daemon=True).start()

    def _time_shown(self, d):
        first = not self._time_data
        self._time_busy, self._time_last, self._time_data = False, time.time(), d
        zone = d.get("Timezone", "?")
        self.tm_v["Time zone"].config(text=f"{zone}  ({time.strftime('%Z, UTC%z')})")
        ntp = d.get("NTP") == "yes"
        self.tm_v["Internet time"].config(text="On" if ntp else "Off (set by hand)", fg=C["green"] if ntp else C["amber"])
        sync = d.get("NTPSynchronized") == "yes"
        self.tm_v["In sync"].config(text="Yes ✔" if sync else ("Not yet" if ntp else "—"),
                                    fg=C["green"] if sync else C["amber"] if ntp else C["dim"])
        self.tm_v["Time server"].config(text=d.get("server") or ("—" if not ntp else "none reached (web check used)"))
        self.tm_v["Automatic check"].config(text="Every 15 min ✔" if d.get("auto_check") else "Off",
                                            fg=C["green"] if d.get("auto_check") else C["dim"])
        self.tm_v["Real-time clock"].config(text=d.get("rtc") or "none on this Pi")
        self.tm_v["Up since"].config(text=time.strftime("%b %-d, %-I:%M %p", time.localtime(psutil.boot_time())))
        if self.rtc_lbl is not None:
            self.rtc_lbl.config(text=f"Real-time clock: {d.get('rtc') or '—'}")
            self.rtc_charge_var.set(bool(d.get("rtc_charge")))
        self.tm_auto_var.set(ntp)
        state = "disabled" if ntp else "normal"
        for w in (self.tm_date_e, self.tm_time_e, self.tm_set_btn):
            w.config(state=state)
        if first:
            if zone and zone != "?":
                self.tz_var.set(zone)
            self.tz_box["values"] = d.get("zones") or []
            self.ntp_var.set(d.get("ntp_custom", ""))

    def _time_refresh_soon(self):
        self._time_last = 0.0

    def act_tz_set(self):
        z = self.tz_var.get().strip()
        if z not in (self._time_data.get("zones") or [z]):
            messagebox.showwarning(APP_NAME, f"“{z}” isn't a time zone. Pick one from the list.", parent=self)
            return
        self.run_action(f"Time zone → {z}", lambda: run_helper("time-tz", z), on_done=lambda rc: self._time_refresh_soon())

    def act_time_auto(self):
        on = self.tm_auto_var.get()
        if not on and not messagebox.askyesno(APP_NAME, "Switch internet time off?\n\nThe clock keeps running, but it "
                                                        "won't be corrected any more. Downloads and updates fail if "
                                                        "it drifts far off.", parent=self):
            self.tm_auto_var.set(True)
            return
        self.run_action("Internet time " + ("on" if on else "off"),
                        lambda: run_helper("time-auto", "on" if on else "off", timeout=60),
                        on_done=lambda rc: self._time_refresh_soon())

    def act_time_set(self):
        when = f"{self.tm_date_e.get().strip()} {self.tm_time_e.get().strip()}"
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}(:\d{2})?", when):
            messagebox.showwarning(APP_NAME, "Enter the date as YYYY-MM-DD and the time as HH:MM or HH:MM:SS "
                                             "(24-hour, e.g. 15:30).", parent=self)
            return
        self.run_action(f"Set the clock to {when}", lambda: run_helper("time-set", when),
                        confirm=f"Set the Pi's clock to {when}?\n\nInternet time is switched off so it doesn't put "
                                "the time straight back.", on_done=lambda rc: self._time_refresh_soon())

    def act_ntp_set(self, default=False):
        servers = "default" if default else (self.ntp_var.get().strip() or "default")
        if default:
            self.ntp_var.set("")
        self.run_action("Time servers → " + ("normal" if servers == "default" else servers),
                        lambda: run_helper("time-ntp", servers), on_done=lambda rc: self._time_refresh_soon())

    def act_rtc_save(self):
        self.run_action("Save the time to the real-time clock", lambda: run_helper("rtc-save"),
                        on_done=lambda rc: self._time_refresh_soon())

    def act_rtc_charge(self):
        on = self.rtc_charge_var.get()
        if on and not messagebox.askyesno(APP_NAME, "Only for a RECHARGEABLE clock battery (ML-2020 or ML-2032).\n\n"
                                                    "Charging a normal (non-rechargeable) coin battery can make it "
                                                    "leak or swell. Is your battery rechargeable?", parent=self):
            self.rtc_charge_var.set(False)
            return
        self.run_action("Clock battery charging " + ("on" if on else "off"),
                        lambda: run_helper("rtc-charge", "on" if on else "off"), on_done=lambda rc: self._time_refresh_soon())

    def act_tb_apply(self):
        fmt, hv = self.tb_fmt.get().strip(), self.tb_hover.get().strip()
        if not fmt:
            messagebox.showwarning(APP_NAME, "Pick a layout or type one first.", parent=self)
            return
        bold = self.tb_bold.get() if self.tb_bold_cb.winfo_ismapped() else None
        try:
            ok, msg = taskbar_clock_write(fmt, hv or None, bold)
        except OSError as ex:
            ok, msg = False, f"Couldn't save the taskbar settings: {ex}"
        self.log(("🕒 " if ok else "✖ ") + msg + (f"  ({strftime_safe(fmt)})" if ok else ""), ok=ok)
        self.tb_note.config(text=msg + (" It updates within a few seconds." if ok else ""),
                            fg=C["green"] if ok else C["amber"])

    def act_tb_default(self):
        self.tb_fmt.set("%R")
        self.tb_hover.set("%A %x")
        self.tb_bold.set(False)
        self._tb_preview()
        self.act_tb_apply()

    # ---------- Apps
    def _build_apps(self, f):
        outer = tk.Frame(f, bg=C["bg"])
        outer.pack(fill="both", expand=True, padx=6, pady=6)
        cv = tk.Canvas(outer, bg=C["bg"], highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=C["bg"])
        win = cv.create_window(0, 0, window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Configure>", lambda e: cv.itemconfig(win, width=e.width))
        cv.configure(yscrollcommand=sb.set, yscrollincrement=24)   # the app's wheel handler scrolls it
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._apps_canvas = cv
        self.app_cards = {}

        def section(title, sub):
            tk.Label(inner, text=title, bg=C["bg"], fg=C["accent"], font=(FAM, 13, "bold"), anchor="w").pack(
                fill="x", padx=4, pady=(8, 0))
            tk.Label(inner, text=sub, bg=C["bg"], fg=C["dim"], font=FONT_S, anchor="w", justify="left").pack(
                fill="x", padx=4, pady=(0, 4))
            g = tk.Frame(inner, bg=C["bg"])
            g.pack(fill="x")
            for c in range(3):
                g.columnconfigure(c, weight=1, uniform="apps")
            return g

        def card(g, i, icon, name, desc):
            p = panel(g)
            p.grid(row=i // 3, column=i % 3, sticky="nsew", padx=(0, 6) if i % 3 < 2 else 0, pady=(0, 6))
            top = tk.Frame(p, bg=C["panel"])
            top.pack(fill="x", padx=10, pady=(8, 0))
            tk.Label(top, text=icon, bg=C["panel"], fg=C["fg"], font=(FAM, 20)).pack(side="left")
            tk.Label(top, text=name, bg=C["panel"], fg=C["fg"], font=(FAM, 11, "bold"), anchor="w").pack(
                side="left", padx=8)
            st = tk.Label(top, text="", bg=C["panel"], fg=C["dim"], font=FONT_S)
            st.pack(side="right")
            tk.Label(p, text=desc, bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=300,
                     anchor="w").pack(fill="x", padx=10, pady=(2, 4))
            row = tk.Frame(p, bg=C["panel"])
            row.pack(fill="x", padx=10, pady=(0, 8))
            return st, row

        g = section("Your apps", "From your GitHub. Install downloads the app into the Apps folder in your home "
                                 "folder and runs its own installer in a window; press it again to update.")
        for i, (aid, icon, name, desc, repo, cmd, opener) in enumerate(MY_APPS):
            st, row = card(g, i, icon, name, desc)
            btn = ttk.Button(row, text="⬇ Install", style="Accent.TButton",
                             command=lambda a=(name, repo, cmd): self.act_app_install(*a))
            btn.pack(side="left")
            if opener:
                ttk.Button(row, text="Open", command=lambda o=opener: self.act_app_open(o)).pack(side="left", padx=6)
            self.link_label(row, "GitHub", lambda r=repo: webbrowser.open(f"{GH}/{r}")).pack(side="right")
            self.app_cards[aid] = (st, btn, repo, opener if opener and not opener.startswith(("http", "python3")) else None)

        g = section("Everyday apps", "From Raspberry Pi OS. Installs with apt in a window (it may ask for your password).")
        for i, (aid, icon, name, desc, pkg, prog) in enumerate(APT_APPS):
            st, row = card(g, i, icon, name, desc)
            btn = ttk.Button(row, text="⬇ Install", style="Accent.TButton",
                             command=lambda a=(name, pkg, prog): self.act_apt_install(*a))
            btn.pack(side="left")
            ttk.Button(row, text="Open", command=lambda pr=prog: self.act_app_open(pr)).pack(side="left", padx=6)
            self.app_cards[aid] = (st, btn, None, prog)

        g = section("Games", "Built in, nothing to download. Keyboard only.")
        for i, (gid, icon, name, desc, cls) in enumerate(GAMES):
            st, row = card(g, i, icon, name, desc)
            ttk.Button(row, text="▶ Play", style="Accent.TButton",
                       command=lambda k=cls: self.act_game(k)).pack(side="left")
        self._apps_refreshed = 0.0

    def _update_apps(self, sd=None):
        if self._on_tab_idx() != 7 or time.time() - self._apps_refreshed < 5:
            return
        self._apps_refreshed = time.time()
        for aid, (st, btn, repo, prog) in self.app_cards.items():
            have = app_installed(aid, repo, prog)
            st.config(text="✔ installed" if have else "", fg=C["green"])
            if repo:
                btn.config(text="⟳ Update" if have else "⬇ Install")
            else:
                btn.config(text="✔ Installed" if have else "⬇ Install", state="disabled" if have else "normal")

    def act_app_install(self, name, repo, cmd):
        have = os.path.isdir(os.path.join(APPS_DIR, repo))
        if not messagebox.askyesno(APP_NAME, f"{'Update' if have else 'Install'} {name} from GitHub?\n\n"
                                             f"It's downloaded into {APPS_DIR}/{repo} and its own installer runs "
                                             "in a terminal window, where you can follow it (and type your password "
                                             "if it asks).", parent=self):
            return
        if not open_terminal(f"Install {name}", repo_install_script(name, repo, cmd)):
            messagebox.showwarning(APP_NAME, "Couldn't open a terminal window (no lxterminal, foot or xterm found).",
                                   parent=self)
            return
        self.log(f"⬇ {'Updating' if have else 'Installing'} {name} (see its window)")
        self._apps_refreshed = 0.0

    def act_apt_install(self, name, pkg, prog):
        if not messagebox.askyesno(APP_NAME, f"Install {name} from Raspberry Pi OS?\n\nIt opens a terminal window "
                                             "and runs apt. It can take a few minutes.", parent=self):
            return
        if open_terminal(f"Install {name}", apt_install_script(name, pkg)):
            self.log(f"⬇ Installing {name} (see its window)")
        else:
            messagebox.showwarning(APP_NAME, "Couldn't open a terminal window.", parent=self)

    def act_app_open(self, what):
        if what.startswith("http"):
            webbrowser.open(what)
            return
        cmd = os.path.expanduser(what)
        prog = shlex.split(cmd)[0]
        if not shutil.which(prog):
            messagebox.showinfo(APP_NAME, "It isn't installed yet (or it's in the menu under another name). "
                                          "Press Install first.", parent=self)
            return
        try:
            subprocess.Popen(shlex.split(cmd), start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            messagebox.showwarning(APP_NAME, f"Couldn't start it: {e}", parent=self)

    def act_game(self, cls):
        cls(self)

    # ---------- Pi settings
    def _build_settings(self, f):
        grid = tk.Frame(f, bg=C["bg"])
        grid.pack(fill="both", expand=True, padx=6, pady=8)
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="set")
        self._scr, self._set_loaded = [], False

        def box(title, r, c, **kw):
            lf = panel(grid)
            lf.grid(row=r, column=c, sticky="nsew", padx=(0, 6) if c < 2 else 0, pady=(0, 6), **kw)
            heading(lf, title).pack(fill="x", padx=10, pady=(8, 4))
            return lf

        def note(parent, text):
            tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=330,
                     anchor="w").pack(fill="x", padx=10, pady=(2, 6))

        def label(parent, text):
            tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").pack(fill="x", padx=10)

        d = box("Screen", 0, 0, rowspan=2)
        label(d, "Screen")
        self.scr_out = ttk.Combobox(d, state="readonly")
        self.scr_out.pack(fill="x", padx=10, pady=(0, 6))
        self.scr_out.bind("<<ComboboxSelected>>", lambda e: self._scr_show())
        label(d, "Resolution and refresh rate (Hz)")
        self.scr_mode = ttk.Combobox(d, state="readonly", height=20)
        self.scr_mode.pack(fill="x", padx=10, pady=(0, 6))
        label(d, "Rotation")
        self.scr_rot = ttk.Combobox(d, state="readonly", values=("Normal", "90° (right)", "180° (upside down)", "270° (left)"))
        self.scr_rot.pack(fill="x", padx=10, pady=(0, 6))
        label(d, "Size of everything (scale)")
        self.scr_scale = ttk.Combobox(d, state="readonly", values=("100%", "125%", "150%", "175%", "200%"))
        self.scr_scale.pack(fill="x", padx=10, pady=(0, 6))
        self.scr_keep = tk.BooleanVar(value=False)
        ttk.Checkbutton(d, text="Keep after restart", variable=self.scr_keep).pack(anchor="w", padx=10)
        ttk.Button(d, text="Apply", style="Accent.TButton", command=self.act_screen_apply).pack(fill="x", padx=10, pady=(8, 4))
        self.scr_note = tk.Label(d, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=330,
                                 anchor="w")
        self.scr_note.pack(fill="x", padx=10)
        note(d, "After a change you have 15 seconds to press Keep, or it goes back by itself — so a setting your "
                "screen can't show never leaves you with a black screen.")
        if shutil.which("raindrop"):
            ttk.Button(d, text="Open Screen Configuration (several screens)",
                       command=lambda: subprocess.Popen(["raindrop"], start_new_session=True)).pack(fill="x", padx=10, pady=(0, 8))

        a = box("Appearance", 0, 1)
        arow = tk.Frame(a, bg=C["panel"])
        arow.pack(fill="x", padx=10, pady=(2, 4))
        self.dark_switch = ToggleSwitch(arow, "Dark mode", False, command=self.act_dark_mode)
        self.dark_switch.pack(side="left")
        self.dark_note = tk.Label(a, text="", bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=330,
                                  anchor="w")
        self.dark_note.pack(fill="x", padx=10)
        note(a, "Switches the desktop's apps and windows between Raspberry Pi's dark (PiXnoir) and light (PiXflat) look.")
        for prog, text in (("pipanel", "Appearance Settings (wallpaper, taskbar, fonts)"),
                           ("rpcc", "Control Centre"), ("rc_gui", "Raspberry Pi Configuration")):
            if shutil.which(prog):
                ttk.Button(a, text=f"Open {text}", command=lambda p=prog: subprocess.Popen([p], start_new_session=True)).pack(
                    fill="x", padx=10, pady=(0, 6))

        s = box("Screen saver & remote login", 1, 1)
        srow = tk.Frame(s, bg=C["panel"])
        srow.pack(fill="x", padx=10, pady=(2, 4))
        self.blank_switch = ToggleSwitch(srow, "Screen blanking", False, command=self.act_blank)
        self.blank_switch.pack(side="left")
        note(s, "Turns the screen off after about 10 minutes with nothing happening. Switch it off for a dashboard "
                "or a screen that should always show something. Applies after a restart.")
        srow2 = tk.Frame(s, bg=C["panel"])
        srow2.pack(fill="x", padx=10, pady=(2, 4))
        self.ssh_switch = ToggleSwitch(srow2, "SSH (log in from another computer)", False, command=self.act_ssh)
        self.ssh_switch.pack(side="left")
        note(s, "SSH lets you log in to the Pi from a PC's terminal. VNC (the whole desktop) is on the Tools tab.")

        i = box("This Pi", 0, 2, rowspan=2)
        self.set_info = {}
        kv = tk.Frame(i, bg=C["panel"])
        kv.pack(fill="x")
        for r, k in enumerate(("Model", "System", "Desktop", "Computer name", "Screen", "Theme")):
            self.set_info[k] = kv_row(kv, r, k)
            self.set_info[k].config(wraplength=230, justify="left")
        note(i, "More settings (keyboard, mouse, printers, sound) are in Control Centre or Raspberry Pi Configuration.")

    def _update_settings(self, sd=None):
        if self._on_tab_idx() != 8 or self._set_loaded:
            return
        self._set_loaded = True
        self._settings_load()

    def _settings_load(self):
        def work():
            data = dict(screens=screens(), blank=run_helper("screen-blank", "status", timeout=10)[1].strip(),
                        ssh=run_helper("ssh-set", "status", timeout=10)[1].strip(), dark=dark_mode_on(),
                        themes=pi_themes())
            self.after(0, lambda: self._settings_shown(data))
        threading.Thread(target=work, daemon=True).start()

    def _settings_shown(self, d):
        self._scr = d["screens"]
        self.scr_out["values"] = [f"{x['name']}  {x['desc']}".strip() for x in self._scr]
        if self._scr:
            self.scr_out.current(0)
            self._scr_show()
        else:
            self.scr_note.config(text="Couldn't read the screens (wlr-randr isn't available on this desktop). "
                                      "Use Screen Configuration instead.", fg=C["amber"])
        self.blank_switch.set(d["blank"] == "on")
        self.ssh_switch.set(d["ssh"] == "on")
        self.dark_switch.set(d["dark"])
        dark, light = d["themes"]
        self.dark_note.config(text="" if dark and light else "Raspberry Pi's dark/light themes weren't both found.",
                              fg=C["amber"])
        model = read_file("/proc/device-tree/model").strip("\x00\n ") or "?"
        osn = next((l.split("=", 1)[1].strip('"') for l in read_file("/etc/os-release").splitlines()
                    if l.startswith("PRETTY_NAME=")), "?")
        desk = os.environ.get("XDG_CURRENT_DESKTOP") or ("Wayland" if os.environ.get("WAYLAND_DISPLAY") else "X11")
        cur = self._scr[0] if self._scr else None
        cm = next((m for m in cur["modes"] if m[4]), None) if cur else None
        self.set_info["Model"].config(text=model)
        self.set_info["System"].config(text=osn)
        self.set_info["Desktop"].config(text=desk)
        self.set_info["Computer name"].config(text=os.uname().nodename)
        self.set_info["Screen"].config(text=f"{cur['name']}: {mode_label(*cm[:3])}" if cm else "—")
        self.set_info["Theme"].config(text="Dark" if d["dark"] else "Light")

    def _scr_cur(self):
        i = self.scr_out.current()
        return self._scr[i] if 0 <= i < len(self._scr) else None

    def _scr_show(self):
        s = self._scr_cur()
        if not s:
            return
        modes = sorted(s["modes"], key=lambda m: (-m[0] * m[1], -m[2]))
        s["sorted"] = modes
        self.scr_mode["values"] = [mode_label(*m[:3]) + ("  (best)" if m[3] else "") + ("  ← now" if m[4] else "")
                                   for m in modes]
        cur = next((i for i, m in enumerate(modes) if m[4]), 0)
        if modes:
            self.scr_mode.current(cur)
        rot = {"normal": 0, "90": 1, "180": 2, "270": 3}.get(s["transform"], 0)
        self.scr_rot.current(rot)
        sc = min(range(5), key=lambda i: abs((1 + i * 0.25) - s["scale"]))
        self.scr_scale.current(sc)
        self.scr_keep.set(screen_kept(s["name"]))
        self.scr_note.config(text=f"Now: {mode_label(*modes[cur][:3])}" if modes else "", fg=C["dim"])

    def act_screen_apply(self):
        s = self._scr_cur()
        if not s or not s.get("sorted"):
            return
        old_mode = next((m for m in s["sorted"] if m[4]), None)
        old = (old_mode[:3] if old_mode else None, s["transform"], s["scale"])
        mode = s["sorted"][self.scr_mode.current()][:3]
        transform = ("normal", "90", "180", "270")[self.scr_rot.current()]
        scale = 1 + self.scr_scale.current() * 0.25
        rc, out = run(screen_args(s["name"], mode, transform, scale), 10)
        if rc != 0:
            self.scr_note.config(text=f"The screen didn't accept that: {out.strip()[:160]}", fg=C["red"])
            return
        keep = self.scr_keep.get()

        def revert():
            run(screen_args(s["name"], old[0], old[1], old[2]), 10)
            self.scr_note.config(text="Went back to the old setting.", fg=C["amber"])
            self._set_loaded = False
            self._settings_load()

        def kept():
            try:
                screen_keep(s["name"], mode, transform, scale, keep)
            except OSError as e:
                self.scr_note.config(text=f"Couldn't save it for next time: {e}", fg=C["amber"])
            self.log(f"🖥 Screen {s['name']}: {mode_label(*mode)}, rotation {transform}, scale {scale:g}"
                     + (" (kept after restart)" if keep else ""))
            self._set_loaded = False
            self._settings_load()
        ConfirmCountdown(self, "Keep these screen settings?", 15, kept, revert)

    def act_dark_mode(self, on):
        ok, msg = set_dark_mode(on)
        self.dark_note.config(text=msg, fg=C["green"] if ok else C["amber"])
        if not ok:
            self.dark_switch.set(not on)
        self.log(("🌙 " if on else "☀ ") + msg, ok=ok)

    def act_blank(self, on):
        self.run_action("Screen blanking " + ("on" if on else "off"),
                        lambda: run_helper("screen-blank", "on" if on else "off", timeout=30))

    def act_ssh(self, on):
        self.run_action("SSH " + ("on" if on else "off"), lambda: run_helper("ssh-set", "on" if on else "off", timeout=30))

    # ---------- Power & lock
    def _build_power(self, f):
        grid = tk.Frame(f, bg=C["bg"])
        grid.pack(fill="both", expand=True, padx=6, pady=8)
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="pow")
        self._pw_loaded = False

        def box(title, r, c, **kw):
            lf = panel(grid)
            lf.grid(row=r, column=c, sticky="nsew", padx=(0, 6) if c < 2 else 0, pady=(0, 6), **kw)
            heading(lf, title).pack(fill="x", padx=10, pady=(8, 4))
            return lf

        def note(parent, text):
            lab = tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=330,
                           anchor="w")
            lab.pack(fill="x", padx=10, pady=(2, 6))
            return lab

        names = [n for n, _ in IDLE_CHOICES]

        def pick(parent, text):
            tk.Label(parent, text=text, bg=C["panel"], fg=C["dim"], font=FONT_S, anchor="w").pack(fill="x", padx=10)
            cb = ttk.Combobox(parent, state="readonly", values=names)
            cb.pack(fill="x", padx=10, pady=(0, 6))
            cb.current(0)
            return cb

        idle = box("When nobody's using the Pi", 0, 0, rowspan=2)
        self.pw_saver = pick(idle, "Slow down (Battery saver) after")
        self.pw_screen = pick(idle, "Turn the screen off after")
        self.pw_lock = pick(idle, "Lock the screen after")
        ttk.Button(idle, text="Save", style="Accent.TButton", command=self.act_idle_save).pack(fill="x", padx=10, pady=(4, 4))
        self.pw_idle_note = note(idle, "")
        note(idle, "A Raspberry Pi can't sleep like a PC (it has no sleep mode), so this is the closest: the screen "
                   "switches off and the CPU slows down, and both come straight back when you move the mouse or "
                   "press a key. The CPU goes back to the mode you'd picked.")
        self.pw_install_btn = ttk.Button(idle, text="Install what's needed", command=self.act_idle_install)

        lk = box("Screen lock", 0, 1)
        ttk.Button(lk, text="🔒  Lock now", style="Accent.TButton", command=self.act_lock_now).pack(fill="x", padx=10)
        note(lk, "Unlock with your Pi password (the one you use for sudo). Set how soon it locks by itself on the left. "
                 "If you've never set a password, set one first in Raspberry Pi Configuration, or you can't unlock.")

        sch = box("Shut down or restart", 1, 1)
        row = tk.Frame(sch, bg=C["panel"])
        row.pack(fill="x", padx=10)
        self.pw_in_what = ttk.Combobox(row, state="readonly", values=("Shut down", "Restart"), width=10)
        self.pw_in_what.current(0)
        self.pw_in_what.pack(side="left")
        tk.Label(row, text=" in ", bg=C["panel"], fg=C["fg"], font=FONT).pack(side="left")
        self.pw_in_min = ttk.Combobox(row, values=("5", "10", "15", "30", "60", "120"), width=5)
        self.pw_in_min.set("30")
        self.pw_in_min.pack(side="left")
        tk.Label(row, text=" minutes", bg=C["panel"], fg=C["fg"], font=FONT).pack(side="left")
        brow = tk.Frame(sch, bg=C["panel"])
        brow.pack(fill="x", padx=10, pady=(6, 0))
        ttk.Button(brow, text="Start timer", command=self.act_power_in).pack(side="left", fill="x", expand=True)
        ttk.Button(brow, text="Cancel", command=lambda: self.run_action("Cancel shut-down timer",
                                                                        lambda: run_helper("power-in", "cancel"),
                                                                        on_done=lambda rc: self._pw_refresh())).pack(side="left", padx=(6, 0))
        self.pw_in_note = note(sch, "")

        day = box("Every day", 0, 2, rowspan=2)
        self.pw_day_what = ttk.Combobox(day, state="readonly", values=("Nothing", "Shut down", "Restart"))
        self.pw_day_what.current(0)
        self.pw_day_what.pack(fill="x", padx=10)
        trow = tk.Frame(day, bg=C["panel"])
        trow.pack(fill="x", padx=10, pady=(6, 0))
        tk.Label(trow, text="at", bg=C["panel"], fg=C["fg"], font=FONT).pack(side="left")
        self.pw_day_at = ttk.Entry(trow, width=7)
        self.pw_day_at.insert(0, "23:00")
        self.pw_day_at.pack(side="left", padx=6)
        tk.Label(trow, text="(24-hour)", bg=C["panel"], fg=C["dim"], font=FONT_S).pack(side="left")
        self.pw_wake_ok = os.path.exists("/sys/class/rtc/rtc0/wakealarm")
        self.pw_wake_var = tk.BooleanVar(value=False)
        wrow = tk.Frame(day, bg=C["panel"])
        wrow.pack(fill="x", padx=10, pady=(6, 0))
        self.pw_wake_cb = ttk.Checkbutton(wrow, text="and start again at", variable=self.pw_wake_var)
        self.pw_wake_cb.pack(side="left")
        self.pw_wake_at = ttk.Entry(wrow, width=7)
        self.pw_wake_at.insert(0, "07:00")
        self.pw_wake_at.pack(side="left", padx=6)
        if not self.pw_wake_ok:
            for w in (self.pw_wake_cb, self.pw_wake_at):
                w.config(state="disabled")
        ttk.Button(day, text="Save", style="Accent.TButton", command=self.act_power_daily).pack(fill="x", padx=10, pady=(8, 4))
        self.pw_day_note = note(day, "")
        note(day, "Starting again by itself needs a Pi 5 / 500 (its real-time clock wakes it up)." if not self.pw_wake_ok else
                  "The Pi 5's real-time clock starts it again at the wake-up time. Without a clock battery that only "
                  "works while it stays plugged in.")
        if self.pw_wake_ok:
            wk = tk.Frame(day, bg=C["panel"])
            wk.pack(fill="x", padx=10, pady=(4, 8))
            tk.Label(wk, text="Shut down now and start again in", bg=C["panel"], fg=C["fg"], font=FONT_S).pack(side="left")
            self.pw_wake_in = ttk.Combobox(wk, values=("10", "30", "60", "120", "480"), width=5)
            self.pw_wake_in.set("60")
            self.pw_wake_in.pack(side="left", padx=4)
            tk.Label(wk, text="min", bg=C["panel"], fg=C["fg"], font=FONT_S).pack(side="left")
            ttk.Button(wk, text="Go", width=4, command=self.act_wake_in).pack(side="left", padx=4)

    def _update_power(self, sd=None):
        if self._on_tab_idx() != 9 or self._pw_loaded:
            return
        self._pw_loaded = True
        cfg = idle_load()
        secs = [s for _, s in IDLE_CHOICES]
        for cb, k in ((self.pw_saver, "saver"), (self.pw_screen, "screen"), (self.pw_lock, "lock")):
            cb.current(secs.index(cfg[k]) if cfg[k] in secs else 0)
        self._idle_status()
        self._pw_refresh()

    def _idle_status(self):
        tools = idle_tools()
        missing = [t for t, ok in tools.items() if not ok]
        if missing:
            self.pw_idle_note.config(text="Needs " + ", ".join(missing) + " (not installed yet).", fg=C["amber"])
            self.pw_install_btn.pack(fill="x", padx=10, pady=(0, 6))
        else:
            self.pw_install_btn.pack_forget()
            on = any(idle_load().values())
            self.pw_idle_note.config(text=("Working ✔" if idle_running() else "Saved, starts with the desktop")
                                     if on else "Off: nothing happens when the Pi is left alone.",
                                     fg=C["green"] if on else C["dim"])

    def _pw_refresh(self):
        def work():
            a = run_helper("power-in", "status", timeout=10)[1].strip()
            b = run_helper("power-daily", "status", timeout=10)[1].strip()
            self.after(0, lambda: self._pw_shown(a, b))
        threading.Thread(target=work, daemon=True).start()

    def _pw_shown(self, timer, daily):
        if timer and timer != "none" and " " in timer:
            mode, at = timer.split(" ", 1)
            self.pw_in_note.config(text=f"{'Restarting' if 'reboot' in mode else 'Shutting down'} at {at}.", fg=C["amber"])
        else:
            self.pw_in_note.config(text="No timer running.", fg=C["dim"])
        parts = daily.split()
        if parts and parts[0] in ("shutdown", "restart") and len(parts) >= 2:
            self.pw_day_what.current(1 if parts[0] == "shutdown" else 2)
            self.pw_day_at.delete(0, "end")
            self.pw_day_at.insert(0, parts[1])
            self.pw_wake_var.set(len(parts) > 2)
            if len(parts) > 2:
                self.pw_wake_at.delete(0, "end")
                self.pw_wake_at.insert(0, parts[2])
            self.pw_day_note.config(text=f"Every day at {parts[1]}: {'shut down' if parts[0] == 'shutdown' else 'restart'}"
                                         + (f", start again at {parts[2]}" if len(parts) > 2 else "") + ".", fg=C["green"])
        else:
            self.pw_day_note.config(text="Nothing scheduled.", fg=C["dim"])

    def act_idle_save(self):
        secs = [s for _, s in IDLE_CHOICES]
        cfg = {"saver": secs[self.pw_saver.current()], "screen": secs[self.pw_screen.current()],
               "lock": secs[self.pw_lock.current()]}
        missing = [t for t, ok in idle_tools().items() if not ok and (t != "swaylock" or cfg["lock"])
                   and (t != "wlopm" or cfg["screen"])]
        if any(cfg.values()) and missing:
            messagebox.showinfo(APP_NAME, "First press “Install what's needed” (" + ", ".join(missing) + ").", parent=self)
            return
        if cfg["lock"] and not messagebox.askyesno(APP_NAME, "Lock the screen when the Pi is left alone?\n\nYou'll need "
                                                             "your Pi password to unlock it. Do you know it?", parent=self):
            return
        ok, msg = idle_apply(cfg)
        self.log(("🌙 " if ok else "✖ ") + "When idle: " + msg, ok=ok)
        self.after(800, self._idle_status)

    def act_idle_install(self):
        if open_terminal("Install screen-off and lock tools",
                         apt_install_script("swayidle, wlopm and swaylock", "swayidle wlopm swaylock").replace(
                             "'swayidle wlopm swaylock'", "swayidle wlopm swaylock")):
            self.log("⬇ Installing swayidle, wlopm and swaylock (see its window)")
        self.after(30000, self._idle_status)

    def act_lock_now(self):
        if not shutil.which("swaylock"):
            messagebox.showinfo(APP_NAME, "The screen lock (swaylock) isn't installed yet. Press “Install what's "
                                          "needed” in the box on the left.", parent=self)
            return
        subprocess.Popen(["swaylock", "-f", "-c", LOCK_COLOR], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def act_power_in(self):
        what = "restart" if self.pw_in_what.current() == 1 else "shutdown"
        m = self.pw_in_min.get().strip()
        if not m.isdigit() or not 1 <= int(m) <= 1440:
            messagebox.showwarning(APP_NAME, "Enter the minutes as a number from 1 to 1440.", parent=self)
            return
        self.run_action(f"{'Restart' if what == 'restart' else 'Shut down'} in {m} min",
                        lambda: run_helper("power-in", what, m), on_done=lambda rc: self._pw_refresh())

    def act_power_daily(self):
        i = self.pw_day_what.current()
        if i == 0:
            self.run_action("No daily shut-down or restart", lambda: run_helper("power-daily", "off"),
                            on_done=lambda rc: self._pw_refresh())
            return
        at = self.pw_day_at.get().strip()
        what = "shutdown" if i == 1 else "restart"
        args = ["power-daily", what, at]
        if what == "shutdown" and self.pw_wake_var.get() and self.pw_wake_ok:
            args.append(self.pw_wake_at.get().strip())
        self.run_action(f"Daily {what} at {at}", lambda: run_helper(*args), on_done=lambda rc: self._pw_refresh())

    def act_wake_in(self):
        m = self.pw_wake_in.get().strip()
        if not m.isdigit() or int(m) < 2:
            messagebox.showwarning(APP_NAME, "Enter at least 2 minutes.", parent=self)
            return
        self.run_action(f"Shut down and start again in {m} min", lambda: run_helper("wake-in", m, timeout=30),
                        confirm=f"Shut the Pi down now?\n\nIt starts again by itself in {m} minutes. Save your work "
                                "first — everything open is closed.")

    # ---------- Web servers
    def _build_sites(self, f):
        self.sites, self._sites_busy = {}, False
        top = tk.Frame(f, bg=C["bg"])
        top.pack(fill="x", padx=6, pady=8)
        self.site_count = tk.Label(top, text="Looking…", bg=C["bg"], fg=C["fg"], font=FONT_B)
        self.site_count.pack(side="left")
        self.site_off_btn = ttk.Button(top, text="⏹ Turn off (Del)", style="Danger.TButton", command=self.act_site_off)
        self.site_off_btn.pack(side="right")
        self.site_open_btn = ttk.Button(top, text="🌐 Open", command=self.act_site_open)
        self.site_open_btn.pack(side="right", padx=6)
        self.site_keep = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Keep it off after a restart", variable=self.site_keep).pack(side="right", padx=8)
        wrap = tk.Frame(f, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=6)
        cols = [("name", "Web server", 270, "w"), ("port", "Port", 80, "center"), ("who", "Who can open it", 170, "w"),
                ("prog", "Program", 230, "w"), ("mem", "Memory", 90, "e"), ("state", "State", 190, "w")]
        t = self.site_tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", selectmode="browse")
        for key, title, width, anchor in cols:
            t.heading(key, text=title, anchor=anchor)
            t.column(key, width=width, anchor=anchor, stretch=key in ("name", "prog"))
        t.tag_configure("off", foreground=C["dim"])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        t.bind("<<TreeviewSelect>>", lambda e: self._site_buttons())
        t.bind("<Double-1>", lambda e: self.act_site_open())
        t.bind("<Return>", lambda e: self.act_site_open())
        tk.Label(f, text="Every program on this Pi that serves a web page. Turning one off doesn't delete anything, and the ones "
                         "that are services stay listed here so you can turn them on again.", bg=C["bg"], fg=C["dim"], font=FONT_S,
                 anchor="w", justify="left", wraplength=1040).pack(fill="x", padx=8, pady=(6, 8))
        self._site_buttons()
        self.after(4000, self._sites_tick)

    def _sites_tick(self):
        if self._on_tab_idx() == 5:
            self._load_sites()
        self.after(4000, self._sites_tick)

    def _load_sites(self):
        if self._sites_busy:
            return
        self._sites_busy = True

        def work():
            rc, out = run_helper("sites", "list", timeout=60)
            try:
                d = json.loads(next(x for x in out.splitlines() if x.startswith("{"))) if rc == 0 else None
            except (ValueError, StopIteration):
                d = None

            def show():
                self._sites_busy = False
                if d is None:
                    self.site_count.config(text="Couldn't look: " + (out.splitlines() or ["no answer"])[-1][:90])
                else:
                    self._show_sites(d)
            self.after(0, show)
        threading.Thread(target=work, daemon=True).start()

    def _show_sites(self, d):
        t = self.site_tree
        sel, y = t.selection(), t.yview()[0]
        t.delete(*t.get_children())
        self.sites = {}
        for s in d["on"]:
            iid = f"on{s['port']}"
            self.sites[iid] = s
            state = ("Part of the system" if s["locked"] else "On · starts with the Pi" if s["boot"] == "yes" else "On")
            t.insert("", "end", iid=iid, values=(s["name"], s["port"], "Only this Pi" if s["local"] else "Your network",
                                                 s["program"], fmt_bytes(s["mem"]) if s["mem"] else "—", state))
        for s in d["off"]:
            iid = "off" + s["id"]
            self.sites[iid] = s
            t.insert("", "end", iid=iid, tags=("off",), values=(s["name"], s["port"], "—", s["program"], "—",
                                                                "Off" + (" · stays off" if s.get("boot_off") else "")))
        if sel and t.exists(sel[0]):
            t.selection_set(sel[0])
            t.focus(sel[0])
        t.yview_moveto(y)
        n = len(d["on"])
        self.site_count.config(text=f"{n} web server{'' if n == 1 else 's'} running" + (f" · {len(d['off'])} turned off" if d["off"] else ""))
        self._site_buttons()

    def _site(self):
        sel = self.site_tree.selection()
        return (sel[0], self.sites.get(sel[0])) if sel else ("", None)

    def _site_buttons(self):
        iid, s = self._site()
        off = iid.startswith("off")
        self.site_off_btn.config(text="▶ Turn on" if off else "⏹ Turn off (Del)", style="Accent.TButton" if off else "Danger.TButton",
                                 state="normal" if s and not s.get("locked") else "disabled")
        self.site_open_btn.config(state="normal" if s and not off else "disabled")

    def act_site_open(self):
        iid, s = self._site()
        if s and not iid.startswith("off"):
            subprocess.Popen(["xdg-open", f"http{'s' if s['tls'] else ''}://localhost:{s['port']}/"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def act_site_off(self):
        iid, s = self._site()
        if not s:
            self.status("Pick a web server first (arrow keys or click).")
            return
        if s.get("locked"):
            return
        again = lambda rc: self._load_sites()   # noqa: E731
        if iid.startswith("off"):
            self.run_action(f"Turn on {s['name']}", lambda: run_helper("sites", "start", s["id"]), on_done=again)
            return
        keep = self.site_keep.get()
        if s["kind"] in ("system", "user"):
            more = ("It won't start with the Pi any more, until you turn it on again here." if keep else
                    "It comes back when the Pi restarts." if s["boot"] == "yes" else "You can turn it on again here.")
        elif s["kind"] == "container":
            more = "You can turn it on again here."
        else:
            more = f"This closes the program “{s['program']}”. To use it again, open it the way you did before."
        if s["self"]:
            more = "That's this Task Manager's own page for phones and PCs. " + more
        self.run_action(f"Turn off {s['name']}", lambda: run_helper("sites", "stop", str(s["port"]), "forever" if keep else ""),
                        confirm=f"Turn off “{s['name']}” (port {s['port']})?\n\n{more}", on_done=again)

    # ---------- logging / actions
    def status(self, text):
        self.status_var.set(text)

    def log(self, text, ok=None):
        self.logbox.config(state="normal")
        self.logbox.insert("end", time.strftime("%H:%M:%S  "), "t")
        self.logbox.insert("end", text + "\n", "ok" if ok else "bad" if ok is False else "")
        self.logbox.see("end")
        self.logbox.config(state="disabled")
        self.status(text.splitlines()[0])

    def run_action(self, label, fn, confirm=None, on_done=None):
        if confirm and not messagebox.askyesno(APP_NAME, confirm, parent=self):
            return
        self.log(f"▶ {label}…")

        def work():
            try:
                rc, out = fn()
            except Exception as e:  # noqa
                rc, out = 1, str(e)

            def done():
                self.log(("✔ " if rc == 0 else "✖ ") + label + (f"\n{out}" if out else ""), ok=rc == 0)
                if on_done:
                    on_done(rc)
            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def act_clean_memory(self):
        self.run_action("Clean & optimize memory", lambda: run_helper("dropcaches"))

    def act_bt_rescue(self):
        self.run_action("Bluetooth rescue", lambda: run_helper("bt-rescue"))

    def act_bt_pair(self):
        w = getattr(self, "_pair_win", None)
        if w is not None and w.winfo_exists():
            w.lift()
            w._focus()
            return
        self._pair_win = BtPairDialog(self, app=self)

    def open_people(self):
        if self.people_win is not None and self.people_win.winfo_exists():
            self.people_win.deiconify()
            self.people_win.lift()
            self.people_win.focus_force()
        else:
            self.people_win = PeopleWindow(self)

    def act_toggle_hotspot(self):
        sd = self.slow.get()
        if sd.get("ap_on"):
            self.run_action("Stop hotspot (reconnecting to your usual Wi-Fi)", lambda: run_helper("ap-down"))
            return
        msg = f"Start the {AP_SSID} hotspot?\n\nPeople nearby join with password {AP_PASS} and reach the Pi at {AP_IP}."
        on = sd.get("joined", {}).get(sd.get("ap_dev"))
        if on:
            msg += (f"\n\nThis disconnects Wi-Fi from “{on['ssid']}”. If you're remoted in over that Wi-Fi, "
                    f"join {AP_SSID} and connect to {AP_IP} instead.")
        self.run_action("Start hotspot", lambda: run_helper("ap-up"), confirm=msg)

    def act_wifi_builtin(self, on):
        self._wifi_bi_busy = time.time()
        keep = self.wifi_bi_keep.get()
        if not on:
            sd = self.slow.get()
            msg = ("Switch off the built-in Wi-Fi?\n\nBluetooth gets the radio to itself. The Pi loses any Wi-Fi "
                   "network it's on through the built-in Wi-Fi")
            if sd.get("ap_on"):
                msg += ", and the hotspot stops if it's using the built-in Wi-Fi"
            msg += (". Ethernet and USB Wi-Fi adapters keep working." +
                    ("\n\nIt stays off after restarts until you switch it back on." if keep else ""))
            if not messagebox.askyesno(APP_NAME, msg, parent=self):
                self.wifi_bi_switch.set(True)
                return
            args = ("wifi-builtin", "off") + (("keep",) if keep else ())
        else:
            args = ("wifi-builtin", "on")
        self.run_action("Built-in Wi-Fi " + ("ON" if on else "OFF" + (" (kept off)" if keep else "")),
                        lambda: run_helper(*args), on_done=lambda rc: setattr(self, "_wifi_bi_busy", 0.0))

    def act_restart_hotspot(self):
        self.run_action("Restart hotspot", lambda: run_helper("ap-restart", timeout=60),
                        confirm=f"Restart the {AP_SSID} hotspot?\n\nDevices on it drop off for a few seconds and then "
                                "join again. Use it when phones or other devices keep trying and can't join. "
                                "Nothing else on the Pi is restarted.")

    def act_governor(self):
        self._gov_touched = time.time()
        g = self.gov_var.get()
        if g != "performance" and self.keep_var.get():
            self.keep_var.set(False)   # the helper stops keeping Full speed when another mode is picked
            self._keep_touched = time.time()
        self.run_action(f"CPU mode → {g}", lambda: run_helper("gov", g))

    def act_cpu_keep(self):
        on = self.keep_var.get()
        self._keep_touched = self._gov_touched = time.time()
        if on:
            self.gov_var.set("performance")

        def done(rc):
            if rc != 0:
                self.keep_var.set(read_cpu_keep())
        self.run_action("Keep Full speed after restarts: " + ("ON" if on else "OFF"),
                        lambda: run_helper("gov-keep", "on" if on else "off"), on_done=done)

    def act_vpn(self, on):
        vpn = self.slow.get().get("vpn") or {}
        self._vpn_busy = time.time() + 600
        if not on:
            def done(rc):
                self._vpn_busy = 0.0
                self.slow.vpn_now = True
            self.run_action("Tailscale off", lambda: run_helper("vpn", "down"), on_done=done)
            return
        steps = [("vpn", "up")]
        if not vpn.get("installed"):
            if not messagebox.askyesno(APP_NAME,
                    "Set up Tailscale?\n\nIt lets you reach this Pi from anywhere (VNC and SSH from your phone or PC, "
                    "even on mobile data) with no router setup. It's free for personal use: you sign in once with a "
                    "Google, Microsoft, Apple or GitHub account.\n\nThe Pi needs internet for the one-minute install.",
                    parent=self):
                self._vpn_busy = 0.0
                self.vpn_switch.set(False)
                return
            steps.insert(0, ("vpn", "install"))
        self.log("▶ Tailscale on…")

        def work():
            res = (0, "")
            for st in steps:
                res = run_helper(*st, timeout=300)
                if res[0] != 0:
                    break
            self.after(0, lambda: self._vpn_after_up(*res))
        threading.Thread(target=work, daemon=True).start()

    def _vpn_after_up(self, rc, out):
        self._vpn_busy = 0.0
        self.slow.vpn_now = True
        last = out.strip().splitlines()[-1] if out.strip() else ""
        if rc == 0 and last.startswith("LOGIN "):
            self.log("Tailscale needs a one-time sign-in. Scan the code with your phone.")
            VpnLoginDialog(self, last.split(" ", 1)[1])
        else:
            self.log(("✔ " if rc == 0 else "✖ ") + "Tailscale on" + (f"\n{out}" if out else ""), ok=rc == 0)

    def act_gpu_level(self):
        lvl = self.gpu_var.get()
        warn = {2: f"Stage 2 runs the graphics chip at {GPU_BOOST_MHZ[2]} MHz with a small voltage step, "
                   "so the Pi runs a little warmer. Most boards handle it.",
                3: f"Stage 3 runs the graphics chip at {GPU_BOOST_MHZ[3]} MHz. "
                   + ("That's the edge of what Pi 5 chips do: the firmware won't give the chip any more voltage, "
                      "so some boards manage it and some don't." if IS_PI5 else
                      "That's the usual top speed for a Pi 4 / 400 graphics chip, with a bigger voltage step "
                      "(over_voltage=6), so the Pi runs warmer. Many boards manage it, some don't.")}.get(lvl)
        if warn and not messagebox.askyesno(
                APP_NAME, warn + "\n\nAfter the reboot, run 🎮 Graphics test. If the screen glitches or the Pi "
                          f"freezes, come back here and pick a lower stage.\n\nSave Stage {lvl}?", parent=self):
            self.gpu_var.set(read_gpu_boost())
            return

        def done(rc):
            self.gpu_var.set(read_gpu_boost())
            if rc == 0 and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                run_helper("reboot")
        arg = "off" if lvl == 0 else str(lvl)
        label = f"off ({GPU_BOOST_MHZ[0]} MHz)" if lvl == 0 else f"stage {lvl} ({GPU_BOOST_MHZ[lvl]} MHz)"
        self.run_action("Graphics boost " + label, lambda: run_helper("gpu-boost", arg), on_done=done)

    def act_gpu_boost(self, on):
        def done(rc):
            self.gpu_switch.set(bool(read_gpu_boost()))
            if rc == 0 and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                run_helper("reboot")
        self.run_action("Graphics boost " + (f"on ({GPU_BOOST_MHZ[1]} MHz)" if on else f"off ({GPU_BOOST_MHZ[0]} MHz)"),
                        lambda: run_helper("gpu-boost", "1" if on else "off"), on_done=done)

    def act_nvme(self, on):
        """NVMe SSD full speed (PCIe Gen 3) on or off."""
        s = nvme_status()
        _, _, info, now_on, usable = nvme_view(s)
        if not usable:   # no SSD, a test already under way, or an SSD that can't go faster
            self.nvme_switch.set(now_on)
            self.log(info)
            return
        self._nvme_busy = time.time() + 8
        if on:
            trial = nvme_can_test()
            msg = ("Run the NVMe SSD at full speed (PCIe Gen 3)?\n\nThat roughly doubles how fast it can read and "
                   "write. Raspberry Pi doesn't certify Gen 3 (some boards and SSDs aren't reliable at it), so ")
            if trial:
                msg += ("the Pi tests it first:\n\n"
                        "• It restarts now, once, at full speed. Save your work first.\n"
                        "• About 30 seconds after the desktop is back, it checks the SSD and keeps full speed only "
                        "if there were no errors. You'll get a message either way.\n"
                        "• If the Pi freezes or doesn't start, unplug it and plug it back in. It starts at normal "
                        "speed with nothing changed.\n\nRestart now and test it?")
            else:
                msg += ("after the reboot, use the Pi for a while. If it freezes or won't start, put the SSD in another "
                        "computer and delete the lines between the 'rpi500-taskmgr nvme full speed' markers at the "
                        f"end of config.txt.\n\nThis edits {CFG_PATH} (a backup is kept). Save it?")
            if not messagebox.askyesno(APP_NAME, msg, parent=self):
                self._nvme_busy = 0.0
                self.nvme_switch.set(False)
                return

            def done(rc):
                self._nvme_busy = 0.0
                st = nvme_status() or {}
                if rc == 0 and not st.get("trial") and st.get("cfg_gen", 2) >= 3 and st.get("gen", 0) < 3 \
                        and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                    run_helper("reboot")
            self.run_action("NVMe full speed: " + ("restarting once to test it" if trial else "on"),
                            lambda: run_helper("nvme", "on", timeout=60), on_done=done)
        else:
            if not messagebox.askyesno(APP_NAME, "Put the NVMe SSD back to normal speed (PCIe Gen 2)?\n\n"
                                       f"This edits {CFG_PATH} (a backup is kept) and takes effect after a reboot.",
                                       parent=self):
                self._nvme_busy = 0.0
                self.nvme_switch.set(True)
                return

            def done(rc):
                self._nvme_busy = 0.0
                if rc == 0 and (nvme_status() or {}).get("gen", 0) >= 3 \
                        and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                    run_helper("reboot")
            self.run_action("NVMe full speed: off", lambda: run_helper("nvme", "off"), on_done=done)

    def act_nvme_test(self):
        if self._nvme_testing:
            return
        if not (nvme_status() or {}).get("present"):
            self.log("No NVMe SSD found, so there's nothing to test.", ok=False)
            return
        self._nvme_testing = True
        self.nvme_test_btn.state(["disabled"])

        def done(rc):
            self._nvme_testing = False
            self.nvme_test_btn.state(["!disabled"])
        self.run_action("SSD speed test (reads 2 GB from the SSD, writes nothing)",
                        lambda: run_helper("nvme", "test", timeout=180), on_done=done)

    def _update_nvme(self, sd):
        if not IS_PI5 or "nvme" not in sd:
            return
        s = sd["nvme"]
        color, light, _, on, _ = nvme_view(s)
        self.t_nvme.set(color, light)
        if time.time() > self._nvme_busy and self.nvme_switch.value != on:
            self.nvme_switch.set(on)
        if not self._nvme_testing:
            self.nvme_test_btn.state(["!disabled"] if s and s["present"] else ["disabled"])
        r = s.get("result") if s else None
        if r and f"{r[0]} {r[1]}" != self._nvme_seen:   # a test finished: say how it went, once
            self._nvme_seen = f"{r[0]} {r[1]}"
            save_setting("nvme_result_seen", self._nvme_seen)
            text = nvme_result_text(s)
            if text and r[1].isdigit() and time.time() - int(r[1]) < 7 * 86400:
                self.after(300, lambda t=text: self._nvme_popup(*t))

    def _nvme_popup(self, good, title, msg):
        self.log(f"{'✔' if good else '✖'} {title}. {msg.splitlines()[0]}", ok=good)
        (messagebox.showinfo if good else messagebox.showwarning)(APP_NAME, f"{title}\n\n{msg}", parent=self)

    def act_stability(self):
        w = getattr(self, "_stab_win", None)
        if w is not None and w.winfo_exists():
            w.lift()
            return
        self._stab_win = StabilityTest(self)

    def act_gfx_test(self):
        w = getattr(self, "_gfx_win", None)
        if w is not None and w.winfo_exists():
            w.lift()
            return
        self._gfx_win = GraphicsTest(self)

    def _check_unfinished_gfx_test(self):
        if not os.path.exists(GFX_MARK):
            return
        try:
            with open(GFX_MARK) as f:
                info = json.load(f)
        except (OSError, ValueError):
            info = {}
        if abs(info.get("boot", 0) - psutil.boot_time()) < 5 and psutil.pid_exists(info.get("pid", -1)):
            return   # still running in this session
        try:
            os.remove(GFX_MARK)
        except OSError:
            pass
        setting = info.get("setting", "the graphics boost")
        self.log(f"✖ The last graphics test (at {setting}) never finished. The Pi probably froze or restarted.", ok=False)
        messagebox.showwarning(APP_NAME,
            f"The last graphics test, at {setting}, never finished.\n\nThat usually means the Pi froze or restarted "
            "while drawing, so this graphics speed isn't stable on your board. Pick a lower Graphics boost setting "
            "on the Tools tab.", parent=self)

    def _check_unfinished_test(self):
        self._check_unfinished_gfx_test()
        if not os.path.exists(STABILITY_MARK):
            return
        try:
            with open(STABILITY_MARK) as f:
                info = json.load(f)
        except (OSError, ValueError):
            info = {}
        same_boot = abs(info.get("boot", 0) - psutil.boot_time()) < 5
        if same_boot and psutil.pid_exists(info.get("pid", -1)):
            return   # a test is still running in this session, not a leftover from a freeze
        try:
            os.remove(STABILITY_MARK)
        except OSError:
            pass
        speed = info.get("speed", "the overclock")
        self.log(f"✖ The last stability test (at {speed}) never finished. The Pi probably froze or restarted.", ok=False)
        messagebox.showwarning(APP_NAME,
            f"The last stability test, at {speed}, never finished.\n\nThat usually means the Pi froze or restarted "
            "under load, so this speed isn't stable on your board. Choose a lower speed on the Tools tab.", parent=self)

    def act_overclock(self, prof, text):
        extra = (f"\n\nStage 3 is the edge of what these chips do. Many boards manage it, some don't. After the "
                 f"reboot, run the Stability test. If the Pi freezes or won't start, go back to {OC_PRESETS[2][2]}."
                 if OC_STAGE.get(prof) == 3 else "")
        msg = (f"Set CPU speed to {text}?{extra}\n\nThis edits {CFG_PATH} (a backup is kept) and takes effect after a reboot. "
               "Faster speeds run warmer and draw more power, so a weak battery bank may trigger the under-voltage light.\n\n"
               "If the Pi ever fails to boot: put the SD card in another computer and delete the lines between "
               "the 'rpi500-taskmgr overclock' markers at the end of config.txt.")

        def done(rc):
            if rc == 0 and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                run_helper("reboot")

        self.run_action(f"Overclock → {text}", lambda: run_helper("oc", prof), confirm=msg, on_done=done)

    def act_oc_extra(self, st):
        on = self.extra_vars[st].get()
        self._extra_touched = time.time()
        in_use = OC_STAGE.get(read_oc_prof()) == st
        if on and not messagebox.askyesno(
                APP_NAME, f"Give the chip a little more voltage at Stage {st}?\n\nTry this if Stage {st} freezes or fails the "
                          "Stability test. The Pi runs warmer, so it needs a fan or good cooling and the proper power supply. "
                          "It can't help every board: the firmware won't go above 1.0 V.", parent=self):
            self.extra_vars[st].set(False)
            return

        def done(rc):
            self.extra_vars[st].set(read_oc_extra(st))
            if rc == 0 and in_use and messagebox.askyesno(APP_NAME, "Saved. Reboot now to apply it?", parent=self):
                run_helper("reboot")
        self.run_action(f"Extra voltage at Stage {st}: " + ("ON" if on else "OFF"),
                        lambda: run_helper("oc-extra", str(st), "on" if on else "off"), on_done=done)

    def act_band(self, five):
        sd = self.slow.get()
        name = "5 GHz" if five else "2.4 GHz"
        if sd.get("ap_on"):
            n = len(sd.get("clients", []))
            msg = (f"Switch the hotspot to {name}?\n\nThe hotspot restarts, so "
                   + (f"the {n} connected device{'s' if n != 1 else ''} will drop off for a few seconds and "
                      "need to rejoin." if n else "it will be off for a few seconds.")
                   + (f"\n\nOlder phones, laptops and gadgets that only have 2.4 GHz Wi-Fi won't see {AP_SSID} "
                      "on 5 GHz." if five else "")
                   + ("\n\nIf you're connected by VNC over the hotspot, you'll need to reconnect." ))
            if not messagebox.askyesno(APP_NAME, msg, parent=self):
                self.band_switch.set(not five)
                return
        self._band_busy = time.time()
        self.run_action(f"Hotspot band → {name}", lambda: run_helper("ap-band", "5" if five else "2.4", timeout=60),
                        on_done=lambda rc: setattr(self, "_band_busy", time.time() - 3))

    def act_adapter(self):
        """The hotspot's adapter drop-down."""
        sd = self.slow.get()
        i = self.adapter_combo.current()
        self.adapter_combo.selection_clear()
        a = self._adapters[i] if 0 <= i < len(self._adapters) else None
        if a is None or a["mac"] == sd.get("ap_adapter") and not sd.get("ap_missing"):
            return
        if not a["ap"]:
            messagebox.showinfo(APP_NAME, f"{a['label']} can't run a hotspot. Its driver doesn't support it.", parent=self)
            self._adapter_busy = 0.0
            self._update_adapter(sd)
            return
        if sd.get("ap_on") and a["dev"] != sd.get("ap_live"):
            n = len(sd.get("clients", []))
            on = sd.get("joined", {}).get(a["dev"])
            msg = (f"Move the hotspot to {a['label']}?\n\nThe hotspot restarts, so "
                   + (f"the {n} connected device{'s' if n != 1 else ''} will drop off for a few seconds and rejoin."
                      if n else "it will be off for a few seconds.")
                   + (f"\n\nThis disconnects that adapter from “{on['ssid']}”." if on else "")
                   + "\n\nIf you're connected by VNC over the hotspot, you'll need to reconnect.")
            if not messagebox.askyesno(APP_NAME, msg, parent=self):
                self._update_adapter(sd)
                return
        self._adapter_busy = time.time() + 90   # leave the drop-down alone until this finishes
        self.run_action(f"Hotspot adapter → {a['label']}", lambda: run_helper("ap-adapter", a["mac"], timeout=90),
                        on_done=lambda rc: setattr(self, "_adapter_busy", time.time() + 3))

    def _update_adapter(self, sd):
        if "adapters" not in sd or time.time() < self._adapter_busy:
            return
        ads = sd["adapters"]
        if ads != self._adapters:
            self._adapters = list(ads)
            self.adapter_combo.config(values=[a["label"] + ("" if a["ap"] else " - no hotspot") for a in ads])
        cur = next((i for i, a in enumerate(ads) if a["mac"] == sd.get("ap_adapter")), None)
        if cur is None:
            self.adapter_var.set("No Wi-Fi adapter found")
        elif self.adapter_combo.current() != cur:
            self.adapter_combo.current(cur)

    def _show_data_info(self):
        self.data_info.config(text=(
            "Wi-Fi for the Pi, mobile data for the internet."
            if self.data_switch.value else
            "Devices use the Pi's own internet (e.g. by Ethernet)."))

    def act_ap_data(self, keep):
        sd = self.slow.get()
        if sd.get("ap_on") and not messagebox.askyesno(
                APP_NAME, "The hotspot restarts to apply this, so connected devices drop off for a few seconds and "
                          "then rejoin by themselves.\n\nGo ahead?", parent=self):
            self.data_switch.set(not keep)
            return
        self._show_data_info()

        def done(rc):
            if rc != 0:
                self.data_switch.set(ap_keeps_mobile_data())
                self._show_data_info()
        self.run_action("Phones keep their mobile data: " + ("ON" if keep else "OFF"),
                        lambda: run_helper("ap-data", "keep" if keep else "share", timeout=60), on_done=done)

    def act_ap_settings(self):
        ApSettingsDialog(self)

    def apply_ap_settings(self, ssid, password):
        """Called by the dialog once its checks pass."""

        def done(rc):
            load_ap_settings()
            self.refresh_ap_labels()
        self.run_action(f"Hotspot name → {ssid}",
                        lambda: run_helper("ap-set", ssid, password, timeout=60), on_done=done)

    def refresh_ap_labels(self):
        self.ap_vals["Network"].config(text=AP_SSID)
        self.ap_vals["Password"].config(text=AP_PASS)
        draw_qr(self.qr, wifi_qr_text(AP_SSID, AP_PASS), self.qsize)

    def act_led(self, on):
        def done(rc):
            if rc != 0:
                self.led_switch.set(led_blink_enabled())
        self.run_action("Flash power light while the hotspot is on: " + ("ON" if on else "OFF"),
                        lambda: run_helper("led", "on" if on else "off"), on_done=done)

    def act_led_test(self):
        self.run_action("Power light test (flashes for 6 seconds)", lambda: run_helper("led", "test", "6"))

    def act_web(self, on):
        if on and not os.path.exists(WEB_PASSWORD_FILE):
            self.web_switch.set(False)
            WebPasswordDialog(self, then_turn_on=True)
            return
        self._web_busy = time.time() + 8
        self.web_info.config(text="Starting…" if on else "Stopping…", fg=C["amber"])

        def done(rc):
            self.slow.vpn_now = True   # re-check the web page's state on the next poll too
            self._web_busy = time.time() + (2 if rc == 0 else 0)
            if rc != 0:
                self.web_switch.set(not on)
        self.run_action("Web page: " + ("ON" if on else "OFF"), lambda: run_helper("web", "on" if on else "off", timeout=40),
                        on_done=done)

    def act_update(self):
        for w in self.winfo_children():
            if isinstance(w, UpdateWindow):
                w.deiconify(); w.lift(); w.focus_force()
                return
        if update_state()[0] != "running":
            if not messagebox.askyesno(
                    APP_NAME, "Update everything on this Pi now?\n\n"
                              "• Raspberry Pi OS and all installed programs, including Tailscale\n"
                              "• Firmware\n"
                              "• The Shelf, the local AI engine and RPi Task Manager itself\n"
                              "• Old versions and leftovers are removed\n\n"
                              "It needs internet and can take 5 to 30 minutes. Keep the Pi plugged in. "
                              "You can keep using the Pi meanwhile.", parent=self):
                return

            def started(rc):
                if rc == 0:
                    UpdateWindow(self)
            self.run_action("Update everything", lambda: run_helper("update", "start", timeout=30), on_done=started)
        else:
            UpdateWindow(self)

    def act_app_update(self):
        """Check GitHub for a newer Task Manager; install just that if there is one."""
        for w in self.winfo_children():
            if isinstance(w, UpdateWindow):
                w.deiconify(); w.lift(); w.focus_force()
                return
        if update_state()[0] == "running":
            UpdateWindow(self)
            return
        have = installed_version()
        self.t_version.config(text=f"This app: version {have}  ·  checking GitHub…", fg=C["amber"])

        def work():
            new, err = remote_version()
            if err == CLOCK_WRONG:   # wrong date: fix the clock, then ask GitHub again
                self.after(0, lambda: self.t_version.config(
                    text=f"This app: version {have}  ·  the Pi's date was wrong, fixing it…", fg=C["amber"]))
                rc, out = run_helper("clock-fix", timeout=60)
                self.after(0, lambda: self.log("🕒 " + (out.strip().splitlines() or ["Clock checked"])[-1], ok=rc == 0))
                new, err = remote_version()
                if err == CLOCK_WRONG:
                    err = ("The Pi's date is wrong and it couldn't be fixed from the internet, so GitHub can't be "
                           f"reached securely (the Pi thinks it's {time.strftime('%b %d, %Y %I:%M %p')}).\n\n"
                           "Set it by hand in a Terminal, then try again:\n  sudo date -s 'YYYY-MM-DD HH:MM'")
            self.after(0, lambda: shown(new, err))

        def shown(new, err):
            if err:
                self.t_version.config(text=f"This app: version {have}  ·  couldn't check", fg=C["red"])
                messagebox.showwarning(APP_NAME, err, parent=self)
                return
            if version_key(new) <= version_key(have):
                self.t_version.config(text=f"This app: version {have}  ·  newest ✔", fg=C["green"])
                messagebox.showinfo(APP_NAME, f"You have the newest version ({have}).", parent=self)
                return
            self.t_version.config(text=f"This app: version {have}  ·  version {new} is available", fg=C["amber"])
            if not messagebox.askyesno(APP_NAME, f"Version {new} of the {APP_NAME} is on GitHub.\n"
                                                 f"This Pi has version {have}.\n\n"
                                                 "Install it now? It takes about a minute and keeps your settings. "
                                                 "Only the Task Manager is updated, not the rest of the Pi.",
                                       parent=self):
                return

            def started(rc):
                if rc == 0:
                    UpdateWindow(self, app_only=True)
            self.run_action(f"Install Task Manager {new}", lambda: run_helper("update", "start", "app", timeout=30),
                            on_done=started)

        threading.Thread(target=work, daemon=True).start()

    def link_label(self, parent, text, command):
        """A clickable, underlined link."""
        lab = tk.Label(parent, text=text, bg=C["panel"], fg=C["accent"], cursor="hand2",
                       font=(FAM, 9, "underline"))
        lab.bind("<Button-1>", lambda e: command())
        lab.bind("<Enter>", lambda e: lab.config(fg=C["fg"]))
        lab.bind("<Leave>", lambda e: lab.config(fg=C["accent"]))
        return lab

    def act_clock_fix(self):
        """Set the date and time from the internet (the helper tries time servers, then web servers)."""
        self.run_action("Fix the date and time", lambda: run_helper("clock-fix", timeout=60))

    def act_reinstall(self):
        """Install the newest Task Manager from GitHub on this Pi, even if it's the same version (a repair)."""
        for w in self.winfo_children():
            if isinstance(w, UpdateWindow):
                w.deiconify(); w.lift(); w.focus_force()
                return
        if update_state()[0] == "running":
            UpdateWindow(self)
            return
        if not messagebox.askyesno(APP_NAME, "Download the newest RPi500+ Task Manager from GitHub and install it on "
                                             "this Pi?\n\nIt fixes the Pi's date first if it's wrong, keeps your "
                                             "settings, and takes about a minute. Use it to update, or to repair "
                                             "the Task Manager if something's broken.", parent=self):
            return

        def started(rc):
            if rc == 0:
                UpdateWindow(self, app_only=True)
        self.run_action("Install the newest Task Manager", lambda: run_helper("update", "start", "reinstall", timeout=30),
                        on_done=started)

    def act_install_link(self):
        """Show the one-line install command (for another Pi) and the GitHub page."""
        w = tk.Toplevel(self)
        w.title("Install link")
        w.configure(bg=C["panel"])
        w.transient(self)
        w.resizable(False, False)
        tk.Label(w, text="🔗  Install links", bg=C["panel"], fg=C["fg"], font=(FAM, 15, "bold")).pack(
            anchor="w", padx=16, pady=(16, 6))
        here = tk.Frame(w, bg=C["panel"])
        here.pack(fill="x", padx=16)
        tk.Label(here, text="This Pi:", bg=C["panel"], fg=C["fg"], font=FONT_B).pack(side="left")
        self.link_label(here, "⬇ Install the newest version now", lambda: (w.destroy(), self.act_reinstall())).pack(
            side="left", padx=8)
        self.link_label(here, "🕒 Fix date & time", self.act_clock_fix).pack(side="left")
        tk.Label(w, text="Both fix the Pi's date first if it's wrong, so downloads work.", bg=C["panel"],
                 fg=C["dim"], font=FONT_S).pack(anchor="w", padx=16, pady=(2, 12))
        tk.Label(w, text="Another Pi:", bg=C["panel"], fg=C["fg"], font=FONT_B).pack(anchor="w", padx=16)
        tk.Label(w, text="On a Raspberry Pi 500+, Pi 500 or Pi 5, open a Terminal, paste this line and press Enter. "
                         "It sets the Pi's date if it's wrong, then downloads the newest version from GitHub and "
                         "installs it. Then restart the Pi.",
                 bg=C["panel"], fg=C["dim"], font=FONT_S, justify="left", wraplength=560).pack(anchor="w", padx=16)
        e = tk.Entry(w, font=("DejaVu Sans Mono", 8), width=110, relief="flat", bg=C["bg"], fg=C["fg"],
                     readonlybackground=C["bg"], insertbackground=C["fg"])
        e.insert(0, INSTALL_CMD)
        e.config(state="readonly")
        e.pack(fill="x", padx=16, pady=10, ipady=6)
        row = tk.Frame(w, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=(0, 14))
        info = tk.Label(row, text="", bg=C["panel"], fg=C["green"], font=FONT_S)

        def copy(text, what):
            self.clipboard_clear()
            self.clipboard_append(text)
            info.config(text=f"✔ {what} copied")
        ttk.Button(row, text="📋  Copy install command", style="Accent.TButton",
                   command=lambda: copy(INSTALL_CMD, "Install command")).pack(side="left")
        ttk.Button(row, text="Copy page link", command=lambda: copy(GITHUB_PAGE, "Page link")).pack(side="left", padx=6)
        self.link_label(row, "Open GitHub page", lambda: webbrowser.open(GITHUB_PAGE)).pack(side="left", padx=4)
        info.pack(side="left", padx=8)
        ttk.Button(row, text="Esc  Close", command=w.destroy).pack(side="right")
        w.bind("<Escape>", lambda ev: w.destroy())
        w.after(150, lambda: w.winfo_exists() and w.focus_force())

    def act_vnc(self):
        self.run_action("Turn on VNC", lambda: run_helper("vnc-enable"))

    def act_autostart(self):
        try:
            if self.autostart_var.get():
                os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
                with open(AUTOSTART_FILE, "w") as f:
                    f.write("[Desktop Entry]\nType=Application\nName=RPi500+ Task Manager\n"
                            f"Exec={LAUNCHER}\nIcon=utilities-system-monitor\nX-GNOME-Autostart-enabled=true\n")
                self.log("Task Manager will open when the desktop starts.", ok=True)
            else:
                if os.path.exists(AUTOSTART_FILE):
                    os.remove(AUTOSTART_FILE)
                self.log("Task Manager won't open by itself anymore.", ok=True)
        except OSError as e:
            self.log(f"Couldn't change startup setting: {e}", ok=False)

    def act_power(self, what):
        word = "Reboot" if what == "reboot" else "Shut down"
        if messagebox.askyesno(APP_NAME, f"{word} the Pi now?", parent=self):
            self.run_action(word, lambda: run_helper(what))

    # ---------- periodic updates
    def fast_tick(self):
        try:
            cur = psutil.net_io_counters(pernic=True)
            for group in (self.header_lights, self.card_lights):
                for n, w in list(group.items()):
                    c, p = cur.get(n), self.fast_prev.get(n)
                    up = read_file(f"/sys/class/net/{n}/carrier") == "1"
                    rx = bool(c and p and c.bytes_recv > p.bytes_recv)
                    tx = bool(c and p and c.bytes_sent > p.bytes_sent)
                    w.set_state(up, rx, tx)
            self.fast_prev = cur
        except Exception:
            pass
        self.after(200, self.fast_tick)

    def proc_tick(self):
        if self._on_tab_idx() == 1:
            try:
                self._refresh_procs()
            except Exception as e:  # noqa
                self.status(f"process list: {e}")
        self.after(2000, self.proc_tick)

    def tick(self):
        sd = self.slow.get()
        if "ap_on" in sd:
            try:
                self.visitors.update(sd.get("clients", []), sd["ap_on"], time.time())
            except Exception as e:  # noqa
                self.status(f"visitor log: {e}")
        n = len(self.visitors.active)
        self.hdr_people.config(text=f"👥 {n} on hotspot" if sd.get("ap_on") else "👥 hotspot off",
                               fg=C["green"] if n else C["fg"])
        for fn in (self._update_overview, self._update_network, self._update_tools, self._update_header,
                   self._update_ai, self._update_time, self._update_apps,
                   self._update_settings, self._update_power):
            try:
                fn(sd)
            except Exception as e:  # noqa
                self.status(f"{fn.__name__}: {e}")
        self.after(1000, self.tick)

    def _update_header(self, sd):
        ips = [a for _, a in ipv4_addrs()]
        self.hdr_ip.config(text="  ·  ".join(ips) if ips else "no network")
        # There's only room for one Wi-Fi adapter up here, so show the one the hotspot uses
        shown = next((n for n in self.header_lights if n.startswith("wl")), None)
        dev = sd.get("ap_dev")
        if shown and dev and dev != shown:
            w = self.header_lights.pop(shown)
            w.name_lbl.config(text=dev)
            self.header_lights[dev] = w
        if not sd.get("bt_present", True):
            self.hdr_bt.set(C["red"], "Bluetooth: no adapter")
        elif not sd.get("bt_powered"):
            self.hdr_bt.set(C["red"], "Bluetooth off")
        elif sd.get("bt_connected"):
            names = sd["bt_connected"]
            label = ", ".join(names)
            self.hdr_bt.set(C["green"], "ᛒ " + (label if len(label) <= 14 else label[:13] + "…"))
        else:
            self.hdr_bt.set(C["amber"], "BT: nothing connected")

    def _update_overview(self, sd):
        cpu = psutil.cpu_percent()
        per = psutil.cpu_percent(percpu=True)
        self.g_cpu.set(cpu, sub=f"{self.ncpu} cores")
        self.cpu_graph.push(cpu)
        self.core_bars.set(per)

        fr = psutil.cpu_freq()
        if fr:
            if fr.max:
                self.g_clk.vmax = max(fr.max, 1000)
            self.g_clk.set(fr.current, text=f"{fr.current:.0f}",
                           sub=f"max {fr.max:.0f}" if fr.max else "MHz")
        g_hz, g_set = sd.get("v3d_hz"), sd.get("gpu_set")
        if g_set:
            self.g_gpu.vmax = max(g_set, 100)
        if g_hz:
            self.g_gpu.set(g_hz / 1e6, text=f"{g_hz / 1e6:.0f}", sub=f"max {g_set}" if g_set else "MHz")
        else:
            self.g_gpu.set(None, sub="no reading" if HAS_VCGEN else "vcgencmd not found")
        t = cpu_temp()
        self.g_temp.set(t, sub="limit 80°C" if t is not None else "")

        vm = psutil.virtual_memory()
        self.g_ram.set(vm.percent, sub=fmt_pair(vm.used, vm.total))
        sw = psutil.swap_memory()
        if sw.total:
            self.g_swap.set(sw.percent, sub=fmt_pair(sw.used, sw.total))
        else:
            self.g_swap.set(None, sub="no swap")
        du = psutil.disk_usage("/")
        free_gb = du.free / 1024 ** 3
        self.g_disk.set(du.percent, sub=f"{free_gb:.0f} GB free" if free_gb >= 10 else f"{fmt_bytes(du.free)} free")

        v = sd.get("vcore")
        self.v_vcore.config(text=f"{v:.3f} V" if v else ("—" if HAS_VCGEN else "vcgencmd not found"))
        a = sd.get("arm_hz")
        self.v_arm.config(text=f"{a / 1e6:.0f} MHz" if a else "—")
        gov = sd.get("governor") or "—"
        self.v_gov.config(text={"powersave": "Battery saver", "ondemand": "Balanced",
                                "performance": "Full speed", "schedutil": "Balanced (schedutil)"}.get(gov, gov))
        self.v_oc.config(text=sd.get("oc", "—"))
        st = sd.get("ssd_temp")
        self.v_ssd.config(text=f"{st:.0f} °C" if st is not None else "no NVMe SSD",
                          fg=C["red"] if st and st >= 70 else C["amber"] if st and st >= 60 else C["fg"])
        fan = sd.get("fan_rpm")
        self.v_fan.config(text=(f"{fan} RPM" if fan else "stopped") if fan is not None else "none (passive cooling)")
        if IS_PI5:
            vin, watts, ma = sd.get("vin"), sd.get("watts"), sd.get("psu_ma")
            self.g_vin.set(vin, text=f"{vin:.2f}V" if vin else None, sub="USB-C in" if vin else "no reading")
            self.g_pwr.set(watts, text=f"{watts:.1f}W" if watts else None, sub="estimated" if watts else "")
            if ma:
                full = ma >= 5000
                self.v_psu.config(text=(f"{ma / 1000:.0f} A · USB ports full power" if full
                                        else f"{ma / 1000:.0f} A · USB ports limited"),
                                  fg=C["fg"] if full else C["amber"])
            else:
                self.v_psu.config(text="—")

        th = sd.get("throttled")
        if th is None:
            for w in self.l_now + self.l_past:
                w.set(None)
            self.power_hint.config(text="Power readings appear once the Pi firmware tools respond.")
        else:
            self.l_now[0].set(C["red"] if th & 0x1 else C["green"], "Under-voltage!" if th & 0x1 else "Power OK")
            for i, bit in ((1, 0x4), (2, 0x2), (3, 0x8)):
                self.l_now[i].set(C["red"] if th & bit else C["green"])
            for i, bit in enumerate((0x10000, 0x40000, 0x20000, 0x80000)):
                self.l_past[i].set(C["amber"] if th & bit else C["off"])
            if th & 0x1:
                hint = ("⚠ The supply voltage is too low right now. On a battery bank: use a short, thick "
                        f"USB-C cable and a port rated {'5' if IS_PI5 else '3'} A, or charge the bank.")
            elif th & 0x10000:
                hint = ("Voltage dipped at some point since boot. Common on battery banks under load — "
                        "watch it when the CPU is busy.")
            else:
                hint = ("Power has been solid since boot." + ("" if IS_PI5 else
                        " (This Pi can't measure its input voltage, only warn when it drops too low.)"))
            ma = sd.get("psu_ma")
            if IS_PI5 and ma and ma < 5000 and not th & 0x1:
                hint += (f" The supply only offers {ma / 1000:.0f} A, so USB ports are limited to 600 mA. That's fine "
                         "for a keyboard, mouse or USB stick, but not for power-hungry drives.")
            self.power_hint.config(text=hint)

        up = time.time() - psutil.boot_time()
        self.sys["Uptime"].config(text=fmt_uptime(up))
        la = os.getloadavg()
        self.sys["Load (1/5/15)"].config(text=f"{la[0]:.2f}  {la[1]:.2f}  {la[2]:.2f}")
        self.sys["Processes"].config(text=str(len(psutil.pids())))
        dio = psutil.disk_io_counters()
        if dio and self.prev_disk:
            self.sys["Disk read"].config(text=fmt_rate(max(0, dio.read_bytes - self.prev_disk.read_bytes)))
            self.sys["Disk write"].config(text=fmt_rate(max(0, dio.write_bytes - self.prev_disk.write_bytes)))
        self.prev_disk = dio

        self.l_vnc.set(C["green"] if sd.get("vnc") else C["red"])
        self.l_ssh.set(C["green"] if sd.get("ssh") else C["off"])
        self.l_ap.set(C["green"] if sd.get("ap_on") else C["off"],
                      f"Hotspot ({len(sd.get('clients', []))} connected)" if sd.get("ap_on") else "Hotspot")
        if "fallback" in sd:
            self.l_fallback.set(C["green"] if sd["fallback"] else C["off"])
        self.l_web.set(C["green"] if sd.get("web") else C["off"],
                       f"Web page :{sd.get('web_port', 8090)}" if sd.get("web") else "Web page")
        vpn = sd.get("vpn") or {}
        self.l_vpn.set(C["green"] if vpn.get("state") == "Running" else C["amber"] if vpn.get("state") == "NeedsLogin"
                       else C["off"], f"Tailscale {vpn['ip']}" if vpn.get("state") == "Running" else "Tailscale")

    def _update_network(self, sd):
        now = time.time()
        cur = psutil.net_io_counters(pernic=True)
        dt = max(0.2, now - self.prev_net_t)
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        nics = sorted(n for n in cur if n != "lo" and not n.startswith(
            ("docker", "veth", "br-", "virbr", "ifb", "dummy", "sit", "ip6tnl", "tunl", "gre", "erspan", "p2p-dev")))
        if nics != sorted(self.cards):
            self._rebuild_cards(nics)
        trx = ttx = 0.0
        for n in nics:
            c = cur[n]
            p = self.prev_net.get(n, c)
            rx = max(0, c.bytes_recv - p.bytes_recv) / dt
            tx = max(0, c.bytes_sent - p.bytes_sent) / dt
            trx += rx
            ttx += tx
            lab = self.cards[n]
            ip = next((a.address for a in addrs.get(n, []) if a.family == socket.AF_INET), "no address")
            lab["ip"].config(text=f"IP  {ip}")
            lab["rate"].config(text=f"↓ {fmt_rate(rx)}     ↑ {fmt_rate(tx)}")
            lab["total"].config(text=f"Since boot: ↓ {fmt_bytes(c.bytes_recv)}  ↑ {fmt_bytes(c.bytes_sent)}")
            carrier = read_file(f"/sys/class/net/{n}/carrier") == "1"
            if n.startswith("wl"):
                on = sd.get("joined", {}).get(n)
                if n == sd.get("ap_live"):
                    fq = sd.get("ap_freq")
                    bandtxt = (f" on {'5' if fq[1] > 4000 else '2.4'} GHz" if fq else "")
                    extra = f"Hosting hotspot {AP_SSID}{bandtxt} · {len(sd.get('clients', []))} connected"
                elif on:
                    sig = on["signal"]
                    extra = f"Joined “{on['ssid']}”" + (f" · {sig} dBm ({signal_words(sig)})" if sig is not None else "")
                else:
                    extra = "Not connected"
            else:
                sp = stats[n].speed if n in stats else 0
                extra = (f"Cable connected · {sp} Mb/s" if sp else "Cable connected") if carrier else "No cable"
            lab["extra"].config(text=extra)
        self.prev_net, self.prev_net_t = cur, now
        self.net_graph.push(trx, ttx)

        clients = sd.get("clients", [])
        existing = self.client_tree.get_children()
        want = [c["mac"] for c in clients]
        if list(existing) != want:
            self.client_tree.delete(*existing)
            for mac in want:
                self.client_tree.insert("", "end", iid=mac)
        for c in clients:
            self.client_tree.item(c["mac"], values=(c.get("ip") or "…", c["mac"], c.get("name") or "—"))

    def _update_tools(self, sd):
        if time.time() - self._wifi_bi_busy > 6:
            found, off, kept = builtin_wifi_state()
            self.wifi_bi_switch.set(not off)
            self.wifi_bi_keep.set(kept)
        if sd.get("ap_on"):
            self.t_ap.set(C["green"], f"Hotspot ON · {len(sd.get('clients', []))} connected")
            self.ap_btn.config(text="⏹  Stop hotspot   (Ctrl+H)")
            self.ap_restart_btn.config(state="normal")
        else:
            self.ap_restart_btn.config(state="disabled")
            self.t_ap.set(C["off"], "Hotspot off" if sd.get("nm", True) else "NetworkManager not found")
            self.ap_btn.config(text="📶  Start hotspot   (Ctrl+H)")
        if "fallback" in sd:
            self.t_fallback.set(C["green"] if sd["fallback"] else C["off"])
        band = sd.get("ap_band", "bg")
        if time.time() - self._band_busy > 5 and "ap_band" in sd:
            self.band_switch.set(band == "a")
        self.band_24.config(fg=C["fg"] if band != "a" else C["dim"])
        self.band_switch.lbl.config(fg=C["fg"] if band == "a" else C["dim"])
        freq = sd.get("ap_freq")
        if sd.get("ap_on") and freq:
            live = "5 GHz" if freq[1] > 4000 else "2.4 GHz"
            text = f"Broadcasting on {live}, channel {freq[0]}."
            if (band == "a") != (freq[1] > 4000):
                text += f" (Set to {'5' if band == 'a' else '2.4'} GHz; 5 GHz wasn't allowed here, so it fell back.)"
        else:
            text = ("5 GHz: faster, shorter range, not seen by older devices." if band == "a"
                    else "2.4 GHz: longest range, works with every device.")
        if sd.get("ap_missing"):
            text += " ⚠ The adapter you picked isn't plugged in, so the built-in Wi-Fi is used."
        elif sd.get("ap_live") and sd.get("ap_adapter") and self._adapters and sd["ap_live"] != next(
                (a["dev"] for a in self._adapters if a["mac"] == sd["ap_adapter"]), sd["ap_live"]):
            text += f" ⚠ It wouldn't start on the adapter you picked, so it's on {sd['ap_live']}."
        if sd.get("ap_clash"):
            text += (f" ⚠ {sd['ap_clash']} is on a network with the same address range as the hotspot, "
                     "so devices may have trouble reaching the Pi.")
        self.band_info.config(text=text)
        self._update_adapter(sd)
        if sd.get("shelf_url"):
            self.ap_vals["The Shelf"].config(text=sd["shelf_url"])
        st, t0, t1, rb, _ = update_state()
        if st == "running":
            self.t_update.config(text=f"Updating now… ({fmt_dur(time.time() - t0)} so far). Press the button to watch.",
                                 fg=C["amber"])
        elif st == "done":
            self.t_update.config(text=f"Last updated {time.strftime('%b %d at %I:%M %p', time.localtime(t1))}."
                                 + (" Restart the Pi to finish." if rb else ""), fg=C["amber"] if rb else C["dim"])
        elif st == "failed":
            self.t_update.config(text="The last update didn't finish. Press the button to try again.", fg=C["red"])
        else:
            self.t_update.config(text="System, firmware, The Shelf, the AI and this app, in one go.", fg=C["dim"])
        self.t_vnc.set(C["green"] if sd.get("vnc") else C["red"],
                       "VNC running on port 5900" if sd.get("vnc") else "VNC not running")
        if "web_enabled" in sd and time.time() > self._web_busy:
            self.web_switch.set(sd["web_enabled"])
            port = sd.get("web_port", 8090)
            if sd.get("web"):
                addrs = " or ".join(f"http://{ip}:{port}" for ip in local_ips()[:2]) or f"this Pi's address, port {port}"
                self.web_info.config(text=f"On. Open {addrs} on any phone or PC on the same network.", fg=C["green"])
            elif sd["web_enabled"]:
                self.web_info.config(text="Starting…", fg=C["amber"])
            else:
                self.web_info.config(text="Off. Anyone can look once it's on; the controls need your web password.",
                                     fg=C["dim"])
        vpn = sd.get("vpn")
        if vpn is not None and time.time() > self._vpn_busy:
            st = vpn.get("state")
            self.vpn_switch.set(st == "Running")
            user = os.environ.get("USER") or "pi"
            if not vpn.get("installed"):
                text, col = "Off. Flip it on to set up (needs internet once, free for personal use).", C["dim"]
            elif st == "Running":
                text, col = (f"On · this Pi is {vpn['ip']}" + (f" ({vpn['name'].split('.')[0]})" if vpn.get("name") else "")
                             + f". From your phone or PC on Tailscale: VNC {vpn['ip']}:5900 · ssh {user}@{vpn['ip']}"
                             + (f" · web http://{vpn['ip']}:{sd.get('web_port', 8090)}" if sd.get("web") else "")), C["green"]
            elif st == "NeedsLogin":
                text, col = "Needs a one-time sign-in. Flip it on to get the sign-in code.", C["amber"]
            else:
                text, col = "Off. You're still signed in, so switching on is instant.", C["dim"]
            self.vpn_info.config(text=text, fg=col)
        chosen = read_oc_prof()
        for prof, text, _ in OC_PRESETS:
            on = prof == chosen
            self.oc_btns[prof].config(text=("◉ " if on else "○ ") + text, style="OCOn.TButton" if on else "OC.TButton")
        fr = psutil.cpu_freq()
        top = round(fr.max) if fr and fr.max else 0   # the speed the Pi started with
        pending = top and chosen and (abs(top - int(chosen)) > 5 if chosen != "stock" else str(top) in OC_STAGE)
        self.t_oc.config(text=f"Current: {sd.get('oc', '—')}" + GPU_LEVEL_TEXT[read_gpu_boost()]
                         + (" · restart to apply" if pending else ""), fg=C["amber"] if pending else C["fg"])
        gov = sd.get("governor")
        if gov == "schedutil":
            gov = "ondemand"  # both count as "Balanced"
        if gov and time.time() - self._gov_touched > 6 and self.gov_var.get() != gov:
            self.gov_var.set(gov)
        for st, var in self.extra_vars.items():
            if time.time() - self._extra_touched > 6 and var.get() != read_oc_extra(st):
                var.set(read_oc_extra(st))
        if time.time() - self._keep_touched > 6 and self.keep_var.get() != read_cpu_keep():
            self.keep_var.set(read_cpu_keep())
        self._update_nvme(sd)


def pair_window():
    """Ctrl+Alt+B: just the Bluetooth window, usable with no mouse, even if the Task Manager is closed."""
    lock_path = os.path.expanduser("~/.cache/rpi500-taskmgr-pair.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock = open(lock_path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return   # already open; don't stack a second window
    root = tk.Tk()
    root.withdraw()
    apply_style(root)
    BtPairDialog(root)
    root.mainloop()


# ---------- one copy only
# If the Task Manager is started again while it's already open (two startup entries, a double-click,
# Ctrl+Shift+Esc), the new copy asks the open one to come to the front and quits, instead of opening
# a second window.
_INSTANCE_LOCK = None


def _instance_paths():
    run = os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache")
    os.makedirs(run, exist_ok=True)
    return os.path.join(run, "rpi500-taskmgr.lock"), os.path.join(run, "rpi500-taskmgr.sock")


def claim_single_instance():
    """True if this is the only copy running. Otherwise wakes the open copy and returns False."""
    global _INSTANCE_LOCK
    lock_path, sock_path = _instance_paths()
    f = open(lock_path, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect(sock_path)
            s.sendall(b"show\n")
            s.close()
        except OSError:
            pass
        return False
    _INSTANCE_LOCK = f      # held until the app closes; the system releases it even after a crash
    return True


def listen_for_second_copy(app):
    """Bring the window to the front whenever another copy is started."""
    _, sock_path = _instance_paths()
    try:
        os.unlink(sock_path)
    except OSError:
        pass
    try:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        srv.listen(4)
    except OSError:
        return
    wake = threading.Event()

    def accept_loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            try:
                conn.settimeout(1)
                conn.recv(16)
            except OSError:
                pass
            conn.close()
            wake.set()

    def check():
        if wake.is_set():
            wake.clear()
            try:
                app.deiconify()
                app.lift()
                app.attributes("-topmost", True)
                app.after(400, lambda: app.attributes("-topmost", False))
                app.focus_force()
            except tk.TclError:
                pass
        app.after(400, check)

    threading.Thread(target=accept_loop, daemon=True).start()
    app.after(400, check)


def main():
    if "--version" in sys.argv:
        print(f"{APP_NAME} {installed_version()}")
        return
    if "--pair" in sys.argv:
        pair_window()
        return
    if not claim_single_instance():
        return          # already open; that window was brought to the front
    app = App()
    listen_for_second_copy(app)
    app.mainloop()


if __name__ == "__main__":
    main()
