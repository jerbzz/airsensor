#!/bin/bash
# Download a clean v2 checkout. Run as your normal Raspberry Pi OS user.
set -euo pipefail

if (( EUID == 0 )) || ! grep -aq 'Raspberry Pi' /proc/device-tree/model; then
    echo "Run as a normal user on Raspberry Pi OS." >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf '%s\n' 'Downloading Airsensor v2 from GitHub.'
curl -fsSL https://codeload.github.com/jerbzz/airsensor/tar.gz/refs/heads/v2 |
    tar -xz --strip-components=1 -C "$work"
cd "$work"
sudo /usr/bin/python3 -I install.py "$@"
