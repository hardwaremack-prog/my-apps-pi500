#!/bin/bash
# RPi500+ Task Manager: one-line install (or reinstall / update) straight from GitHub.
# In a Terminal on the Pi:
#   curl -fsSL https://raw.githubusercontent.com/hardwaremack-prog/Pi-Task-Manager-HotSpot/main/rpi500-taskmgr/get.sh | sudo bash
# Install options work too, e.g.:  ... | sudo SKIP_AI=1 bash
# Everything is inside main() so bash reads the whole script before running any of it.
main() {
    set -e
    local repo="hardwaremack-prog/Pi-Task-Manager-HotSpot" tmp web now diff
    if [ "$(id -u)" -ne 0 ]; then
        echo "Please run it with sudo, like this:"
        echo "  curl -fsSL https://raw.githubusercontent.com/$repo/main/rpi500-taskmgr/get.sh | sudo bash"
        exit 1
    fi
    command -v curl >/dev/null || { apt-get update -qq || true; apt-get install -y curl; }

    # A Pi has no clock battery. If its date is far off, https downloads fail, so check it first against a
    # web server's clock: plain http (works while the date is wrong), then, on networks that block plain http,
    # only the Date header over https without checking the certificate (nothing is downloaded that way).
    local u d
    web=""
    for u in http://deb.debian.org/debian/ http://archive.raspberrypi.com/ http://www.google.com/ \
             http://www.msftconnecttest.com/connecttest.txt http://1.1.1.1/ -k:https://github.com/; do
        if [ "${u#-k:}" != "$u" ]; then d=$(curl -skI --max-time 6 "${u#-k:}" 2>/dev/null)
        else d=$(curl -fsI --max-time 6 "$u" 2>/dev/null); fi
        d=$(printf '%s' "$d" | tr -d '\r' | sed -n 's/^[Dd]ate: *//p' | head -1)
        [ -n "$d" ] && web=$(date -d "$d" +%s 2>/dev/null) && break
        web=""
    done
    if [ -n "$web" ]; then
        now=$(date +%s); diff=$(( web - now )); diff=${diff#-}
        if [ "$diff" -gt 120 ]; then
            echo "==> The Pi's clock was wrong ($(date '+%b %d, %Y %I:%M %p')). Fixing it."
            date -s "@$web" >/dev/null
            timedatectl set-ntp true >/dev/null 2>&1 || true
            command -v fake-hwclock >/dev/null && fake-hwclock save >/dev/null 2>&1 || true
            hwclock -w >/dev/null 2>&1 || true
        fi
    else
        echo "==> Couldn't check the Pi's clock (no internet?). If the download fails, set the date and try again."
    fi

    tmp=$(mktemp -d /tmp/rpi500-get.XXXXXX)
    trap 'rm -rf "$tmp"' EXIT
    echo "==> Downloading the newest RPi500+ Task Manager from github.com/$repo"
    curl -fsSL --retry 2 --max-time 300 "https://github.com/$repo/archive/HEAD.tar.gz" \
        | tar -xz -C "$tmp" --strip-components=1
    [ -f "$tmp/rpi500-taskmgr/install.sh" ] || { echo "The download didn't have the installer in it."; exit 1; }
    echo "   Version $(cat "$tmp/rpi500-taskmgr/VERSION")"
    cd "$tmp/rpi500-taskmgr"
    bash install.sh < /dev/null
    echo
    echo "Installed. Restart the Pi to finish:   sudo reboot"
}
main "$@"
