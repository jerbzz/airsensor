"""Install a staged Airsensor release on Raspberry Pi OS."""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path("/opt/airsensor-v2")
CURRENT = ROOT / "current"
CONFIG = Path("/etc/airsensor/config.yaml")
LEGACY = Path("/opt/airsensor/config/config.yaml")
UNIT = Path("/etc/systemd/system/airsensor.service")
MODEL = Path("/proc/device-tree/model")


def run(*args, cwd=None):
    """Stop the installer if a required command fails."""
    subprocess.run(args, cwd=cwd, check=True)


def prepare_system():
    """Install native packages and migrate settings once."""
    if not shutil.which("raspi-config"):
        raise SystemExit("Raspberry Pi OS with raspi-config is required.")
    run("apt-get", "update")
    run("apt-get", "install", "-y", "python3-venv", "python3-dev", "build-essential",
        "fonts-dejavu-core", "libportaudio2", "libjpeg-dev", "zlib1g-dev", "i2c-tools")
    account = subprocess.run(["id", "-u", "airsensor"], check=False, stdout=subprocess.DEVNULL)
    if account.returncode:
        run("useradd", "--system", "--user-group", "--no-create-home",
            "--shell", "/usr/sbin/nologin", "airsensor")
    run("usermod", "-aG", "gpio,i2c,spi,dialout", "airsensor")
    ROOT.mkdir(exist_ok=True, mode=0o755)
    CONFIG.parent.mkdir(exist_ok=True, mode=0o750)
    shutil.chown(CONFIG.parent, "root", "airsensor")
    if not CONFIG.exists():
        source = LEGACY if LEGACY.exists() else Path("config/config.yaml.default")
        run("install", "-m", "640", "-g", "airsensor", source, CONFIG)
        print(f"Copied {source} to {CONFIG}", flush=True)


def build(release):
    """Build and check the candidate before switching the service."""
    shutil.copytree("src", release / "src")
    shutil.copyfile("requirements.txt", release / "requirements.txt")
    shutil.copyfile("installer/check.py", release / "check.py")
    (release / "config").symlink_to(CONFIG.parent)
    (release / "logs").symlink_to("/var/log/airsensor")
    release.chmod(0o755)
    env = release / "venv"
    env.mkdir()
    shutil.chown(env, "airsensor", "airsensor")

    def as_sensor(*args):
        run("runuser", "-u", "airsensor", "--", *args, cwd=release)

    python = env / "bin/python"
    as_sensor("/usr/bin/python3", "-m", "venv", env)
    as_sensor(python, "-m", "pip", "install", "--no-cache-dir", "-r", "requirements.txt")
    run("chown", "-R", "root:root", env)
    as_sensor(python, "-m", "pip", "check")
    as_sensor(python, "check.py")


def configure_hardware(pms5003_uart):
    """Enable the Enviro+ interfaces and optionally assign the UART to the PMS5003."""
    for interface in ("i2c", "spi"):
        run("raspi-config", "nonint", f"do_{interface}", "0")
    if pms5003_uart:
        run("raspi-config", "nonint", "do_serial_cons", "1")
        run("raspi-config", "nonint", "do_serial_hw", "0")


def activate(release):
    """Keep the original service file for recovery."""
    if UNIT.exists() and not CURRENT.exists():
        backup = ROOT / "original.service"
        if not backup.exists():
            shutil.copy2(UNIT, backup)
    link = release.parent / f"{release.name}.new"
    link.symlink_to(release)
    link.replace(CURRENT)
    run("install", "-m", "644", "airsensor.service", UNIT)
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "airsensor")
    subprocess.run(["systemctl", "reset-failed", "airsensor"], check=False)
    run("systemctl", "restart", "airsensor")
    print("Start requested. Check sudo journalctl -u airsensor -f")
    print("Reboot to apply any I2C, SPI or UART boot changes.")


def main():
    """Install from the root of the downloaded source tree."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pms5003-uart", action="store_true",
                        help="Enable the GPIO UART and disable its serial login console.")
    args = parser.parse_args()
    if not MODEL.is_file() or b"Raspberry Pi" not in MODEL.read_bytes():
        raise SystemExit("Run install.sh on your Raspberry Pi.")
    if os.geteuid():  # pylint: disable=no-member  # The Raspberry Pi check above requires Linux.
        raise SystemExit("Run install.sh on your Raspberry Pi.")
    os.umask(0o022)
    prepare_system()
    release = Path(tempfile.mkdtemp(prefix="release-", dir=ROOT))
    try:
        build(release)
        configure_hardware(args.pms5003_uart)
    except BaseException:
        shutil.rmtree(release)
        raise
    activate(release)


if __name__ == "__main__":
    main()
