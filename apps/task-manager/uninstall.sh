#!/bin/bash
# Removes RPi500+ Task Manager.   Run:  sudo bash uninstall.sh
# Leaves VNC, desktop auto-login, any overclock and NVMe full speed alone (change those in raspi-config
# or with the Stock button / NVMe switch in the app before uninstalling).
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo:  sudo bash uninstall.sh"; exit 1; }
USER_NAME="${SUDO_USER:-$(getent passwd 1000 | cut -d: -f1)}"
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"

/usr/local/bin/rpi500-helper led stop >/dev/null 2>&1
systemctl disable --now rpi500-web.service 2>/dev/null
rm -f /etc/systemd/system/rpi500-web.service /usr/local/bin/rpi500-web
rm -f "$USER_HOME/.config/rpi500-taskmgr/web-password.json"
rm -f /etc/NetworkManager/dispatcher.d/90-rpi500-led /etc/rpi500-taskmgr.conf
systemctl disable --now rpi500-clock.timer rpi500-power.timer 2>/dev/null
rm -f /etc/systemd/system/rpi500-power.timer /etc/systemd/system/rpi500-power.service
rm -f /etc/systemd/system/rpi500-clock.timer /etc/systemd/system/rpi500-clock.service /etc/systemd/system/rpi500-clock.timer.manual
systemctl disable --now rpi500-cpumode.service 2>/dev/null
rm -f /etc/systemd/system/rpi500-cpumode.service
systemctl disable --now rpi500-nvme-check.service 2>/dev/null   # only there while an NVMe full-speed test is pending
rm -f /etc/systemd/system/rpi500-nvme-check.service
for f in /boot/firmware/tryboot.txt /boot/tryboot.txt; do
    grep -qsxF "# >>> rpi500-taskmgr nvme full speed >>>" "$f" && rm -f "$f"   # ours, from a test that never ran
done
systemctl disable --now rpi500-fallback-ap.service 2>/dev/null
rm -f /etc/systemd/system/rpi500-fallback-ap.service
systemctl daemon-reload
nmcli con delete RPI500-OPEN 2>/dev/null
rm -rf /opt/rpi500-taskmgr
rm -f /usr/local/bin/rpi500-taskmgr /usr/local/bin/rpi500-helper /usr/local/sbin/rpi500-fallback-ap
rm -f /etc/sudoers.d/rpi500-taskmgr /usr/share/applications/rpi500-taskmgr.desktop
rm -f "$USER_HOME/.config/autostart/rpi500-taskmgr.desktop"
for f in "$USER_HOME/.config/labwc/rc.xml" "$USER_HOME/.config/openbox/lxde-pi-rc.xml" "$USER_HOME/.config/wayfire.ini"; do
    [ -f "$f" ] && sed -i '/rpi500/d' "$f"
done
pkill -HUP -x labwc 2>/dev/null
sudo -u "$USER_NAME" DISPLAY=:0 openbox --reconfigure >/dev/null 2>&1
echo "RPi500+ Task Manager removed."
if command -v tailscale >/dev/null; then
    echo "Tailscale was left installed (other programs may use it). To remove it:  sudo apt remove tailscale"
fi
if command -v ollama >/dev/null; then
    echo "The local AI engine (Ollama) and its models were left installed."
    echo "To remove them too:  sudo systemctl disable --now ollama && sudo rm -rf /usr/local/bin/ollama /usr/local/lib/ollama /usr/share/ollama /etc/systemd/system/ollama.service"
fi
