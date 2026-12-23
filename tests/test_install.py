"""Exercise installer decisions without modifying the host system."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from subprocess import DEVNULL, CalledProcessError
from unittest.mock import ANY, Mock, call, patch

import install
from airsensor.settings import load_config


@unittest.skipUnless(shutil.which("bash"), "Requires Bash")
class DownloadTests(unittest.TestCase):
    """Exercise the shell wrapper without a Pi, network or root privileges."""

    def _run_wrapper(self, *args):
        script = Path("install.sh").read_text(encoding="utf-8")
        stubs = """
            grep() { return 0; }
            curl() { echo "$2"; }
            tar() { cat; }
            sudo() { echo "$@"; }
        """
        return subprocess.run(["bash", "-c", stubs + script, "install.sh", *args],
                              capture_output=True, text=True, check=False)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "Installer refuses root")
    def test_embedded_release_matches_readme(self):
        """Keep the documented installer and the archive on the same tag."""
        result = self._run_wrapper()
        self.assertEqual(result.returncode, 0, result.stderr)
        url = next(line for line in result.stdout.splitlines() if line.startswith("https://"))
        prefix = "https://codeload.github.com/jerbzz/airsensor/tar.gz/refs/tags/"
        self.assertTrue(url.startswith(prefix))
        tag = url.removeprefix(prefix)
        self.assertIn(f"/refs/tags/{tag}/install.sh", Path("README.md").read_text(encoding="utf-8"))
        self.assertIn("/usr/bin/python3 -I install.py", result.stdout.splitlines())

    def test_old_options_stop_before_download(self):
        """Avoid silently ignoring a requested sensor."""
        result = self._run_wrapper("--scd41")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("without arguments", result.stderr)
        self.assertEqual(result.stdout, "")


class InstallerTests(unittest.TestCase):
    """Run installer code with temporary paths and mocked native commands."""

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())  # pylint: disable=consider-using-with
        self.directory = Path(temporary)
        self.config = self.directory / "config.yaml"
        self.legacy = self.directory / "legacy.yaml"

    def _run_wizard(self, interactive=True, answers=()):
        """Run the CLI through settings publication with native tools mocked."""
        model = self.directory / "model"
        model.write_bytes(b"Raspberry Pi Zero 2 W\0")

        def copy_settings(*args):
            self.assertEqual(args[:5], ("install", "-m", "640", "-g", "airsensor"))
            shutil.copyfile(args[-2], args[-1])

        with (patch.object(install, "MODEL", model), patch.object(install, "ROOT", self.directory),
              patch.object(install, "CONFIG", self.config), patch.object(install, "LEGACY", self.legacy),
              patch.object(sys, "argv", ["install.py"]),
              patch.object(sys.stdin, "isatty", return_value=interactive),
              patch.object(sys.stdout, "isatty", return_value=interactive),
              patch("builtins.input", side_effect=answers) as prompt,
              patch.object(install.os, "geteuid", return_value=0, create=True), patch.object(install.os, "umask"),
              patch.object(install.shutil, "chown", create=True), patch.object(install, "prepare_system"),
              patch.object(install, "run", side_effect=copy_settings), patch.object(install, "build"),
              patch.object(install, "configure_hardware", return_value=False) as hardware,
              patch.object(install, "uart_needs_reboot", return_value=False),
              patch.object(install, "activate") as activate):
            install.main()
        activate.assert_called_once_with(ANY, defer_restart=False)
        return prompt, hardware

    def test_default_hardware_setup_enables_only_i2c_and_spi(self):
        """A normal install leaves UART setup to the existing system configuration."""
        with patch.object(install, "run") as run, patch.object(install, "configure_spi", return_value=True) as spi:
            self.assertTrue(install.configure_hardware(False))
        spi.assert_called_once_with()
        self.assertEqual(run.call_args_list, [
            call("raspi-config", "nonint", "do_i2c", "0"),
            call("raspi-config", "nonint", "do_spi", "0"),
        ])

    def test_uart_is_configured_only_with_explicit_opt_in(self):
        """Use native commands to assign the GPIO UART to the PMS5003."""
        with patch.object(install, "run") as run, patch.object(install, "configure_spi", return_value=False):
            install.configure_hardware(True)
        self.assertEqual(run.call_args_list, [
            call("raspi-config", "nonint", "do_i2c", "0"),
            call("raspi-config", "nonint", "do_spi", "0"),
            call("raspi-config", "nonint", "do_serial_cons", "1"),
            call("raspi-config", "nonint", "do_serial_hw", "0"),
        ])

    def test_spi_overlay_goes_in_an_all_section(self):
        """Apply the LCD setup outside model filters and preserve existing boot bytes."""
        before = "# Pi boot options\r\ndtparam=spi=on\r\n[pi5]\r\ndtoverlay=vc4-kms-v3d"
        after = install.spi_boot_settings(before)
        self.assertEqual(after, before + "\r\n[all]\r\ndtoverlay=spi0-2cs,no_miso\r\n")
        self.assertEqual(install.spi_boot_settings(after), after)

    def test_spi_overlay_already_configured_is_left_alone(self):
        """Keep the existing overlay, chip-select settings, and comment."""
        before = "[all]\ndtoverlay=spi0-2cs,cs1_pin=7,no_miso  # Keep CE1\n[pi5]\n"
        self.assertEqual(install.spi_boot_settings(before), before)

    def test_spi_overlay_flags_conflicting_settings(self):
        """Treat a different or scoped overlay as a conflict before appending."""
        configured = "dtoverlay=spi0-2cs,no_miso\n"
        for config in ("dtoverlay=spi0-1cs\n", "dtoverlay=spi0-2cs\n", "dtoverlay=spi0-2cs,no_miso=off\n",
                       "[pi0]\n" + configured, configured + "device_tree_overlay=spi0-1cs\n"):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "manual review.*GPIO9"):
                install.spi_boot_settings(config)

    def test_spi_repeated_install_detects_a_pending_reboot(self):
        """Keep a single overlay and wait for boot to release the active MISO pin."""
        boot = self.directory / "config.txt"
        boot.write_bytes(b"dtparam=spi=on\n[all]\n")
        with (patch.object(install, "BOOT_CONFIGS", (self.directory / "missing", boot)),
              patch.object(install.shutil, "which", return_value="/usr/bin/pinctrl"),
              patch.object(install.subprocess, "run") as command):
            self.assertTrue(install.configure_spi())
            command.assert_not_called()
            configured = boot.read_bytes()
            self.assertIn(b"[all]\ndtoverlay=spi0-2cs,no_miso\n", configured)
            command.return_value.stdout = "9: a0 -- | lo // GPIO9 = SPI0_MISO"
            self.assertTrue(install.configure_spi())
            command.return_value.stdout = "9: op -- | lo // GPIO9 = output"
            self.assertFalse(install.configure_spi())
        self.assertEqual(boot.read_bytes(), configured)

    @unittest.skipUnless(shutil.which("node"), "Requires Node.js to evaluate the Polkit rule")
    def test_power_off_permissions(self):
        """Exercise the installed rule with a simulated Polkit API, without calling logind."""
        script = """
            const assert = require("node:assert/strict");
            let rule;
            global.polkit = {addRule: fn => rule = fn, Result: {YES: "yes"}};
            require("./installer/50-airsensor.rules");
            for (const user of ["airsensor", "other"]) {
                for (const [action, allowed] of [
                    ["power-off", true], ["power-off-multiple-sessions", true],
                    ["power-off-ignore-inhibit", false], ["reboot", false], ["suspend", false]
                ]) {
                    const id = "org.freedesktop.login1." + action;
                    assert.equal(rule({id}, {user}), user === "airsensor" && allowed ? "yes" : undefined);
                }
            }
        """
        subprocess.run(["node", "-e", script], check=True)

    def test_activation_defers_restart_if_needed(self):
        """Wait for the LCD boot overlay before starting the service."""
        release = self.directory / "candidate"
        for defer_restart in (True, False):
            with (self.subTest(defer_restart=defer_restart),
                  patch.object(install, "UNIT", self.directory / "airsensor.service"),
                  patch.object(install, "CURRENT", self.directory / "current"),
                  patch.object(Path, "symlink_to"), patch.object(Path, "replace"),
                  patch.object(install, "run") as run, patch.object(install.subprocess, "run") as command):
                install.activate(release, defer_restart=defer_restart)
            run.assert_any_call("install", "-m", "644", "installer/50-airsensor.rules", install.POWER_RULE)
            run.assert_any_call("systemctl", "enable", "airsensor")
            self.assertEqual(call("systemctl", "restart", "airsensor") in run.call_args_list, not defer_restart)
            self.assertEqual(command.call_count, int(not defer_restart))

    def test_enter_leaves_both_sensors_off(self):
        """Use the shipped defaults when the user accepts both No answers."""
        prompt, hardware = self._run_wizard(answers=("", ""))
        self.assertEqual(prompt.call_count, 2)
        self.assertTrue(all(question.args[0].endswith("[y/N] ") for question in prompt.call_args_list))
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), install.DEFAULT_CONFIG.read_bytes())

    def test_interactive_pms5003_selection_enables_yaml_and_uart(self):
        """Retry invalid input and apply each sensor choice independently."""
        prompt, hardware = self._run_wizard(answers=("maybe", "YES", "n"))
        self.assertIn("disables the serial login console", prompt.call_args_list[0].args[0])
        self.assertEqual(prompt.call_count, 3)
        hardware.assert_called_once_with(True)
        config = load_config(self.config)
        self.assertTrue(config["pms5003"]["enabled"])
        self.assertFalse(config["scd41"]["enabled"])

    def test_wizard_enables_both_sensors(self):
        """Both Yes answers enable the sensors and configure the UART."""
        prompt, hardware = self._run_wizard(answers=("y", "y"))
        self.assertEqual(prompt.call_count, 2)
        hardware.assert_called_once_with(True)
        config = load_config(self.config)
        self.assertTrue(config["pms5003"]["enabled"])
        self.assertTrue(config["scd41"]["enabled"])

    def test_scd41_alone_leaves_uart_alone(self):
        """An SCD41 install needs only the usual I2C setup."""
        prompt, hardware = self._run_wizard(answers=("n", "y"))
        self.assertEqual(prompt.call_count, 2)
        hardware.assert_called_once_with(False)
        config = load_config(self.config)
        self.assertFalse(config["pms5003"]["enabled"])
        self.assertTrue(config["scd41"]["enabled"])

    def test_no_terminal_uses_defaults(self):
        """Never take over the serial port without consent."""
        prompt, hardware = self._run_wizard(interactive=False)
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), install.DEFAULT_CONFIG.read_bytes())

    def test_removed_options_are_rejected(self):
        """Reject stale commands before preparing the system."""
        for flag in ("--pms5003", "--scd41", "--non-interactive", "--pms5003-uart"):
            with self.subTest(flag=flag), patch.object(sys, "argv", ["install.py", flag]):
                with self.assertRaisesRegex(SystemExit, "without arguments"):
                    install.main()

    def test_existing_or_migrated_yaml_is_preserved_byte_for_byte(self):
        """Skip the wizard for migration and prefer live settings on repeat runs."""
        legacy = b"# legacy settings\r\ngeneral:\r\n  update_interval: 60\r\n"
        self.legacy.write_bytes(legacy)
        prompt, hardware = self._run_wizard()
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), legacy)
        self.assertEqual(self.legacy.read_bytes(), legacy)

        edited = b"# settings edited after migration\npms5003:\n  enabled: true\n  serialport: /dev/ttyUSB0\n"
        self.config.write_bytes(edited)
        prompt, hardware = self._run_wizard()
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), edited)

    def test_native_packages_use_prebuilt_drivers_on_both_architectures(self):
        """Use the distro image libraries on 32-bit installs and skip apt recommendations."""
        common = ("python3-venv", "fonts-dejavu-core", "polkitd", "python3-spidev")
        for is_64_bit, packages in ((True, common), (False, common + ("python3-pil", "python3-numpy"))):
            with self.subTest(is_64_bit=is_64_bit):
                with (patch.object(install, "IS_64_BIT_PYTHON", is_64_bit),
                      patch.object(install, "ROOT", self.directory / "opt"),
                      patch.object(install, "CONFIG", self.config),
                      patch.object(install.shutil, "which", return_value=True),
                      patch.object(install.shutil, "chown", create=True), patch.object(install.subprocess, "run"),
                      patch.object(install, "run") as run):
                    install.prepare_system()
                run.assert_any_call("apt-get", "install", "-y", "--no-install-recommends", *packages)

    def test_service_account_lookup_is_quiet_and_creates_missing_account(self):
        """An absent service account is expected during the first install."""
        for status in (1, 0):
            with (self.subTest(status=status), patch.object(install, "ROOT", self.directory / "opt"),
                  patch.object(install, "CONFIG", self.config),
                  patch.object(install.shutil, "which", return_value=True),
                  patch.object(install.shutil, "chown", create=True), patch.object(install.subprocess, "run") as lookup,
                  patch.object(install, "run") as run):
                lookup.return_value.returncode = status
                install.prepare_system()
                lookup.assert_called_once_with(
                    ["id", "-u", "airsensor"], check=False, stdout=DEVNULL, stderr=DEVNULL,
                )
                additions = [command for command in run.call_args_list if command.args[0] == "useradd"]
                self.assertEqual(additions, [call("useradd", "--system", "--user-group", "--no-create-home",
                                                  "--shell", "/usr/sbin/nologin", "airsensor")] if status else [])

    def test_build_uses_packaged_spi_and_enforces_the_wheel_policy(self):
        """Resolve Airsensor's requirements and run its preflight as the service account."""
        release = self.directory / "candidate"
        release.mkdir()
        with (patch.object(Path, "symlink_to") as link, patch.object(install.shutil, "chown", create=True),
              patch.object(install, "expose_packaged_drivers") as expose, patch.object(install, "run") as run):
            install.build(release, self.config)
        link.assert_called_once_with(install.CONFIG.parent)
        for name in ("__init__.py", "__main__.py", "application.py", "REVISION"):
            self.assertTrue((release / "airsensor" / name).is_file(), name)
        env = release / "venv"
        expose.assert_called_once_with(env)
        python = env / "bin/python"
        self.assertEqual(run.call_args_list, [
            call("runuser", "-u", "airsensor", "--", "/usr/bin/python3", "-m", "venv", env, cwd=release),
            call("runuser", "-u", "airsensor", "--", python, "-m", "pip", "install", "--no-cache-dir",
                 "--only-binary=:all:", "-r", "requirements.txt", cwd=release),
            call("chown", "-R", "root:root", env),
            call("runuser", "-u", "airsensor", "--", python, "-m", "pip", "check", "--no-cache-dir", cwd=release),
            call("runuser", "-u", "airsensor", "--", python, "check.py", self.config, cwd=release),
        ])

    def test_failed_airsensor_preflight_keeps_previous_release(self):
        """A missing driver still stops the install before hardware setup or activation."""
        previous = self.directory / "release-previous"
        previous.mkdir()

        def fail_import_check(*args, cwd=None):
            if "check.py" in args:
                self.assertEqual(cwd.parent, self.directory)
                raise CalledProcessError(1, args)

        with (patch.object(install, "ROOT", self.directory), patch.object(install, "CONFIG", self.config),
              patch.object(Path, "symlink_to"), patch.object(install.shutil, "chown", create=True),
              patch.object(install.shutil, "copytree"), patch.object(install.shutil, "copyfile"),
              patch.object(install, "expose_packaged_drivers"),
              patch.object(install, "run", side_effect=fail_import_check),
              patch.object(install, "configure_hardware") as hardware, patch.object(install, "activate") as activate):
            with self.assertRaises(CalledProcessError):
                install.install_release(False)
        hardware.assert_not_called()
        activate.assert_not_called()
        self.assertEqual(list(self.directory.glob("release-*")), [previous])

    def test_unsupported_host_stops_before_system_preparation(self):
        """Reject a non-Pi model before performing any system work."""
        model = self.directory / "model"
        model.write_bytes(b"Other computer\0")
        with (patch.object(install, "MODEL", model), patch.object(sys, "argv", ["install.py"]),
              patch.object(install, "prepare_system") as prepare):
            with self.assertRaisesRegex(SystemExit, "your Raspberry Pi"):
                install.main()
        prepare.assert_not_called()

    def test_hardware_failure_keeps_previous_release_and_skips_activation(self):
        """Discard only the new candidate if boot configuration fails."""
        previous = self.directory / "release-previous"
        previous.mkdir()
        staged = self.directory / "staged.yaml"
        staged.write_text("pms5003:\n  enabled: true\n", encoding="utf-8")
        with (patch.object(install, "ROOT", self.directory), patch.object(install, "CONFIG", self.config),
              patch.object(install, "build") as build,
              patch.object(install, "configure_hardware", side_effect=SystemExit("raspi-config failed")) as hardware,
              patch.object(install, "activate") as activate):
            with self.assertRaisesRegex(SystemExit, "raspi-config failed"):
                install.install_release(True, staged)
        self.assertEqual(build.call_args.args[1], staged)
        hardware.assert_called_once_with(True)
        activate.assert_not_called()
        self.assertEqual(list(self.directory.glob("release-*")), [previous])
        self.assertFalse(self.config.exists())


class RebootTests(unittest.TestCase):
    """Distinguish boot changes from a service restart during installation."""

    def test_completion_requests_reboot_only_when_hardware_requires_it(self):
        """A pending UART change still allows the service to start for the other sensors."""
        cases = (
            (False, False, False, False),
            (True, False, False, True),
            (True, True, True, True),
            (False, True, True, True),
            (False, True, False, False),
        )
        for spi_pending, pms5003, uart_pending, should_reboot in cases:
            with (self.subTest(spi=spi_pending, pms5003=pms5003, uart=uart_pending),
                  tempfile.TemporaryDirectory() as root, patch.object(install, "ROOT", Path(root)),
                  patch.object(install, "build"), patch.object(install, "configure_hardware", return_value=spi_pending),
                  patch.object(install, "uart_needs_reboot", return_value=uart_pending) as uart,
                  patch.object(install, "activate") as activate, patch("builtins.print") as progress):
                install.install_release(pms5003)
            activate.assert_called_once_with(ANY, defer_restart=spi_pending)
            self.assertEqual(uart.call_count, int(pms5003 and not spi_pending))
            expected = "Airsensor installation complete."
            if should_reboot:
                expected += " Please reboot the Pi."
            self.assertEqual(progress.call_args, call(expected, flush=True))

    def test_uart_reboot_depends_on_live_device_and_console(self):
        """An already configured UART can be reused without a reboot."""
        serial = Mock(spec=Path, name="primary_uart")
        serial.name = "serial0"
        serial.resolve.return_value = Path("/dev/ttyS0")
        consoles = Mock(spec=Path)
        with patch.object(install, "PRIMARY_UART", serial), patch.object(install, "ACTIVE_CONSOLES", consoles):
            serial.exists.return_value = False
            self.assertTrue(install.uart_needs_reboot())
            consoles.read_text.assert_not_called()
            serial.exists.return_value = True
            for active, expected in (("tty1 ttyS0", True), ("serial0", True), ("tty1", False)):
                with self.subTest(active=active):
                    consoles.read_text.return_value = active
                    self.assertEqual(install.uart_needs_reboot(), expected)


class PackagedDriversTests(unittest.TestCase):
    """Verify which parts of the OS Python installation enter a release."""

    def test_only_selected_os_modules_and_metadata_are_exposed(self):
        """Leave unrelated OS distributions outside the venv's import path."""
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            env = directory / "venv"
            version = f"python{sys.version_info.major}.{sys.version_info.minor}"
            site_packages = env / "lib" / version / "site-packages"
            site_packages.mkdir(parents=True)
            os_packages = directory / "dist-packages"
            spi = os_packages / "spidev.so"
            metadata = os_packages / "spidev-3.6.egg-info"
            metadata.mkdir(parents=True)
            (os_packages / "types_seaborn-0.13.2.dist-info").mkdir()
            files = "\n".join(map(str, (os_packages, spi, metadata / "PKG-INFO", directory / "README")))
            with (patch.object(install, "IS_64_BIT_PYTHON", True),
                  patch.object(install, "OS_DIST_PACKAGES", os_packages),
                  patch.object(install.subprocess, "check_output", return_value=files) as list_files,
                  patch.object(Path, "symlink_to", autospec=True) as link):
                install.expose_packaged_drivers(env)

            drivers = directory / "os-python-packages"
            list_files.assert_called_once_with(["dpkg-query", "--listfiles", "python3-spidev"], text=True)
            self.assertEqual(link.call_args_list, [
                call(drivers / metadata.name, metadata, target_is_directory=True),
                call(drivers / spi.name, spi, target_is_directory=False),
            ])
            path_file = site_packages / "airsensor-os-packages.pth"
            self.assertEqual(path_file.read_text(encoding="utf-8"), f"{drivers}\n")
