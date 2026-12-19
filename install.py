"""Install a staged Airsensor release on Raspberry Pi OS."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("/opt/airsensor-v2")
CURRENT = ROOT / "current"
CONFIG = Path("/etc/airsensor/config.yaml")
LEGACY = Path("/opt/airsensor/config/config.yaml")
UNIT = Path("/etc/systemd/system/airsensor.service")
MODEL = Path("/proc/device-tree/model")
DEFAULT_CONFIG = Path("config/config.yaml.default")
BOOT_CONFIGS = (Path("/boot/firmware/config.txt"), Path("/boot/config.txt"))
PRIMARY_UART = Path("/dev/serial0")
ACTIVE_CONSOLES = Path("/sys/class/tty/console/active")
OS_DIST_PACKAGES = Path("/usr/lib/python3/dist-packages")
# A 32-bit Python can run on a 64-bit kernel.
IS_64_BIT_PYTHON = sys.maxsize > 2**32


def run(*args, cwd=None):
    """Stop the installer if a required command fails."""
    subprocess.run(args, cwd=cwd, check=True)


def packaged_drivers():
    """Name the OS packages that supply Python modules to this release."""
    if IS_64_BIT_PYTHON:
        return ("python3-spidev",)
    return ("python3-spidev", "python3-pil", "python3-numpy")


def prepare_system():
    """Install native packages and prepare service account directories."""
    if not shutil.which("raspi-config"):
        raise SystemExit("Raspberry Pi OS with raspi-config is required.")
    print("Installing Raspberry Pi OS packages.", flush=True)
    run("apt-get", "update")
    run("apt-get", "install", "-y", "--no-install-recommends", "python3-venv", "fonts-dejavu-core",
        *packaged_drivers())
    account = subprocess.run(["id", "-u", "airsensor"], check=False,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if account.returncode:
        print("Creating the airsensor service account.", flush=True)
        run("useradd", "--system", "--user-group", "--no-create-home",
            "--shell", "/usr/sbin/nologin", "airsensor")
    run("usermod", "-aG", "gpio,i2c,spi,dialout", "airsensor")
    ROOT.mkdir(exist_ok=True, mode=0o755)
    CONFIG.parent.mkdir(exist_ok=True, mode=0o750)
    shutil.chown(CONFIG.parent, "root", "airsensor")


def ask_to_enable(question):
    """Ask a yes/no question with No as the default."""
    while True:
        try:
            answer = input(f"{question} [y/N] ").strip().lower()
        except EOFError:
            return False
        if answer in ("y", "yes"):
            return True
        if answer in ("", "n", "no"):
            return False
        print("Please answer yes or no.")


def new_sensor_settings(args):
    """Use explicit choices for unattended installs and prompt on a terminal."""
    if args.non_interactive or args.pms5003 or args.scd41 or args.pms5003_uart:
        return args.pms5003, args.scd41
    if sys.stdin.isatty() and sys.stdout.isatty():
        pms5003 = ask_to_enable("Use a PMS5003 on the Enviro+ socket? This disables the serial login console.")
        scd41 = ask_to_enable("Use an SCD41 CO2 sensor?")
        return pms5003, scd41
    return False, False


def stage_settings(directory, source, pms5003, scd41):
    """Stage readable settings for validation without changing the live file."""
    staged = directory / CONFIG.name
    sensors = [name for name, enabled in (("pms5003", pms5003), ("scd41", scd41)) if enabled]
    if sensors:
        source = directory / "selected.yaml"
        source.write_text("".join(f"{name}:\n  enabled: true\n" for name in sensors), encoding="utf-8")
    run("install", "-m", "640", "-g", "airsensor", source, staged)
    return staged


def expose_packaged_drivers(env):
    """Expose only the required OS modules and their package metadata to pip."""
    files = subprocess.check_output(["dpkg-query", "--listfiles", *packaged_drivers()], text=True)
    entries = set()
    for name in files.splitlines():
        path = Path(name)
        if path != OS_DIST_PACKAGES and path.is_relative_to(OS_DIST_PACKAGES):
            entries.add(path.relative_to(OS_DIST_PACKAGES).parts[0])
    if not entries:
        raise RuntimeError("No packaged Python drivers found in the OS package directory.")

    # Keep these links outside the venv so pip leaves the OS packages in place.
    drivers = env.parent / "os-python-packages"
    drivers.mkdir()
    for entry in sorted(entries):
        source = OS_DIST_PACKAGES / entry
        (drivers / entry).symlink_to(source, target_is_directory=source.is_dir())

    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site_packages = env / "lib" / version / "site-packages"
    (site_packages / "airsensor-os-packages.pth").write_text(f"{drivers}\n", encoding="utf-8")


def build(release, config_path):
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
    print("Creating the Airsensor Python environment.", flush=True)
    as_sensor("/usr/bin/python3", "-m", "venv", env)
    expose_packaged_drivers(env)
    print("Installing Python packages.", flush=True)
    as_sensor(python, "-m", "pip", "install", "--no-cache-dir", "--only-binary=:all:", "-r", "requirements.txt")
    run("chown", "-R", "root:root", env)
    print("Checking dependencies and settings.", flush=True)
    as_sensor(python, "-m", "pip", "check", "--no-cache-dir")
    as_sensor(python, "check.py", config_path)


def spi_boot_settings(text):
    """Append the LCD overlay under [all] unless SPI0 already has an overlay."""
    section = None
    configured = False
    for line in text.splitlines():
        directive = line.partition("#")[0].strip()
        if directive.startswith("["):
            section = directive
        key, _, value = directive.partition("=")
        if key.strip() not in ("dtoverlay", "device_tree_overlay"):
            continue
        overlay, *options = (part.strip() for part in value.split(","))
        if not overlay.startswith("spi0-"):
            continue
        miso = [option for option in options if option.partition("=")[0].strip() == "no_miso"]
        if (configured or section not in (None, "[all]") or overlay not in ("spi0-2cs", "spi0-cs")
                or miso not in (["no_miso"], ["no_miso=on"])):
            raise ValueError(f"existing {overlay} overlay needs manual review to free GPIO9 and retain CE1")
        configured = True

    if configured:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    separator = newline if text and not text.endswith(("\r", "\n")) else ""
    all_header = "" if section == "[all]" else f"[all]{newline}"
    return f"{text}{separator}{all_header}dtoverlay=spi0-2cs,no_miso{newline}"


def configure_spi():
    """Apply the overlay once and report if a reboot is needed to free GPIO9."""
    boot_config = next((path.resolve() for path in BOOT_CONFIGS if path.is_file()), None)
    if boot_config is None:
        raise SystemExit("Could not find the Raspberry Pi boot config.txt to free GPIO9.")
    current = boot_config.read_bytes().decode("utf-8")
    try:
        updated = spi_boot_settings(current)
    except ValueError as error:
        raise SystemExit(f"{boot_config}: {error}.") from None
    if updated != current:
        with tempfile.TemporaryDirectory(dir=boot_config.parent) as directory:
            staged = Path(directory) / boot_config.name
            staged.write_bytes(updated.encode("utf-8"))
            shutil.copymode(boot_config, staged)
            staged.replace(boot_config)
        print(f"Configured SPI0 without MISO in {boot_config}.", flush=True)
        return True

    pinctrl = shutil.which("pinctrl")
    if pinctrl:
        pin = subprocess.run([pinctrl, "get", "9"], capture_output=True, text=True, check=False)
        return "SPI0_MISO" in pin.stdout
    return False


def configure_hardware(pms5003_uart):
    """Enable the Enviro+ interfaces and report if GPIO9 still needs a reboot."""
    for interface in ("i2c", "spi"):
        run("raspi-config", "nonint", f"do_{interface}", "0")
    if pms5003_uart:
        run("raspi-config", "nonint", "do_serial_cons", "1")
        run("raspi-config", "nonint", "do_serial_hw", "0")
    return configure_spi()


def uart_needs_reboot():
    """Check whether the requested UART is ready on the running system."""
    if not PRIMARY_UART.exists():
        return True
    consoles = ACTIVE_CONSOLES.read_text(encoding="ascii").split()
    return PRIMARY_UART.name in consoles or PRIMARY_UART.resolve().name in consoles


def activate(release, reboot_required=False):
    """Keep the original service file for recovery."""
    print("Installing and enabling the Airsensor service.", flush=True)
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
    if not reboot_required:
        print("Restarting the Airsensor service.", flush=True)
        subprocess.run(["systemctl", "reset-failed", "airsensor"], check=False)
        run("systemctl", "restart", "airsensor")


def install_release(pms5003_uart, staged_config=None):
    """Check the candidate and configure hardware before publishing new settings."""
    release = Path(tempfile.mkdtemp(prefix="release-", dir=ROOT))
    try:
        build(release, staged_config or CONFIG)
        print("Configuring hardware interfaces.", flush=True)
        spi_needs_reboot = configure_hardware(pms5003_uart)
        reboot_required = spi_needs_reboot or (pms5003_uart and uart_needs_reboot())
        if staged_config is not None:
            # A hard link publishes the completed file and fails if settings already exist.
            CONFIG.hardlink_to(staged_config)
            print(f"Created {CONFIG}", flush=True)
    except BaseException:
        shutil.rmtree(release)
        raise
    activate(release, spi_needs_reboot)
    message = "Airsensor installation complete."
    if reboot_required:
        message += " Please reboot the Pi."
    print(message, flush=True)


def main():
    """Install from the root of the downloaded source tree."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pms5003", action="store_true",
                        help="On fresh installs, enable the PMS5003 and replace the GPIO serial console with it.")
    parser.add_argument("--scd41", action="store_true", help="On fresh installs, enable the SCD41.")
    parser.add_argument("--non-interactive", action="store_true", help="Skip the optional sensor prompts.")
    parser.add_argument("--pms5003-uart", action="store_true",
                        help="Enable the GPIO UART and disable its serial login console without changing YAML.")
    args = parser.parse_args()
    if not MODEL.is_file() or b"Raspberry Pi" not in MODEL.read_bytes():
        raise SystemExit("Run install.sh on your Raspberry Pi.")
    if os.geteuid():  # pylint: disable=no-member  # The Raspberry Pi check above requires Linux.
        raise SystemExit("Run install.sh on your Raspberry Pi.")

    print("Starting the Airsensor installer.", flush=True)
    existing = CONFIG.exists() or CONFIG.is_symlink()
    migrating = not existing and LEGACY.exists()
    pms5003, scd41 = False, False
    if existing:
        print(f"Keeping existing settings in {CONFIG}.", flush=True)
    elif migrating:
        print(f"Migrating saved settings from {LEGACY}.", flush=True)
    else:
        pms5003, scd41 = new_sensor_settings(args)
        print(f"Fresh settings: PMS5003 {'enabled' if pms5003 else 'disabled'}, "
              f"SCD41 {'enabled' if scd41 else 'disabled'}.", flush=True)
    if (existing or migrating) and (args.pms5003 or args.scd41):
        print("--pms5003 and --scd41 apply only to fresh configurations.", flush=True)

    os.umask(0o022)
    prepare_system()
    if existing:
        install_release(args.pms5003_uart)
    else:
        with tempfile.TemporaryDirectory(dir=CONFIG.parent) as temporary:
            directory = Path(temporary)
            shutil.chown(directory, "root", "airsensor")
            directory.chmod(0o750)
            source = LEGACY if migrating else DEFAULT_CONFIG
            staged = stage_settings(directory, source, pms5003, scd41)
            install_release(pms5003 or args.pms5003_uart, staged)


if __name__ == "__main__":
    main()
