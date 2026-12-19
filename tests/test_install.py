"""Exercise installer decisions without modifying the host system."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import install


class InstallerTests(unittest.TestCase):
    """Run installer code with temporary paths and mocked native commands."""

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())  # pylint: disable=consider-using-with
        self.directory = Path(temporary)

    def test_default_hardware_setup_enables_only_i2c_and_spi(self):
        """A normal install leaves UART setup to the existing system configuration."""
        with patch.object(install, "run") as run:
            install.configure_hardware(False)
        self.assertEqual(run.call_args_list, [
            call("raspi-config", "nonint", "do_i2c", "0"),
            call("raspi-config", "nonint", "do_spi", "0"),
        ])

    def test_uart_is_configured_only_with_explicit_opt_in(self):
        """Use native commands to assign the GPIO UART to the PMS5003."""
        with patch.object(install, "run") as run:
            install.configure_hardware(True)
        self.assertEqual(run.call_args_list, [
            call("raspi-config", "nonint", "do_i2c", "0"),
            call("raspi-config", "nonint", "do_spi", "0"),
            call("raspi-config", "nonint", "do_serial_cons", "1"),
            call("raspi-config", "nonint", "do_serial_hw", "0"),
        ])

    def test_configuration_is_seeded_once_and_preserved_on_repeat(self):
        """Copy legacy settings or fresh defaults only when the live file is absent."""
        config = self.directory / "etc" / "config.yaml"
        legacy = self.directory / "legacy.yaml"
        legacy.write_bytes(b"general:\n  update_interval: 60\n")

        def run(*args):
            if args[0] == "install":
                shutil.copyfile(args[-2], args[-1])

        with (patch.object(install, "ROOT", self.directory / "opt"), patch.object(install, "CONFIG", config),
              patch.object(install, "LEGACY", legacy), patch.object(install.shutil, "which", return_value=True),
              patch.object(install.shutil, "chown", create=True), patch.object(install, "run", side_effect=run),
              patch.object(install.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))):
            install.prepare_system()
            self.assertEqual(config.read_bytes(), legacy.read_bytes())
            edited = b"general:\n  update_interval: 30\n"
            config.write_bytes(edited)
            install.prepare_system()
            self.assertEqual(config.read_bytes(), edited)
            config.unlink()
            legacy.unlink()
            install.prepare_system()
            self.assertEqual(config.read_bytes(), Path("config/config.yaml.default").read_bytes())

    def test_build_uses_service_account_and_no_pip_cache(self):
        """Stage dependencies without relying on a service account home directory."""
        release = self.directory / "candidate"
        release.mkdir()
        with (patch.object(Path, "symlink_to"), patch.object(install.shutil, "chown", create=True),
              patch.object(install, "run") as run):
            install.build(release)
        python = release / "venv/bin/python"
        run.assert_any_call("runuser", "-u", "airsensor", "--", python, "-m", "pip", "install", "--no-cache-dir",
                            "-r", "requirements.txt", cwd=release)
        run.assert_any_call("runuser", "-u", "airsensor", "--", python, "check.py", cwd=release)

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
        model = self.directory / "model"
        model.write_bytes(b"Raspberry Pi Zero 2 W\0")
        previous = self.directory / "release-previous"
        previous.mkdir()
        with (patch.object(install, "MODEL", model), patch.object(install, "ROOT", self.directory),
              patch.object(sys, "argv", ["install.py", "--pms5003-uart"]),
              patch.object(install.os, "geteuid", return_value=0, create=True), patch.object(install.os, "umask"),
              patch.object(install, "prepare_system"), patch.object(install, "build") as build,
              patch.object(install, "configure_hardware", side_effect=SystemExit("raspi-config failed")) as hardware,
              patch.object(install, "activate") as activate):
            with self.assertRaisesRegex(SystemExit, "raspi-config failed"):
                install.main()
        build.assert_called_once()
        hardware.assert_called_once_with(True)
        activate.assert_not_called()
        self.assertEqual(list(self.directory.glob("release-*")), [previous])
