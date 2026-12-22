#!/bin/bash
# Download a tagged release. Run as your normal Raspberry Pi OS user.
set -euo pipefail

version=v2.0.0-rc.1
if (( $# )); then
    echo "Run bash $0 without arguments." >&2
    exit 1
fi

if (( EUID == 0 )) || ! grep -aq 'Raspberry Pi' /proc/device-tree/model; then
    echo "Run as a normal user on Raspberry Pi OS." >&2
    exit 1
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf 'Downloading Airsensor %s from GitHub.\n' "$version"
curl -fsSL "https://codeload.github.com/jerbzz/airsensor/tar.gz/refs/tags/$version" |
    tar -xz --strip-components=1 -C "$work"
cd "$work"
sudo /usr/bin/python3 -I install.py
