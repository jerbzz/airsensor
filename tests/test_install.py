"""Exercise installer decisions without modifying the host system."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import install
from src.settings import load_config


class InstallerTests(unittest.TestCase):
    """Run installer code with temporary paths and mocked native commands."""

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())  # pylint: disable=consider-using-with
        self.directory = Path(temporary)
        self.config = self.directory / "config.yaml"
        self.legacy = self.directory / "legacy.yaml"

    def run_wizard(self, *flags, interactive=True, answers=()):
        """Run the CLI through settings publication with native tools mocked."""
        model = self.directory / "model"
        model.write_bytes(b"Raspberry Pi Zero 2 W\0")

        def copy_settings(*args):
            self.assertEqual(args[:5], ("install", "-m", "640", "-g", "airsensor"))
            shutil.copyfile(args[-2], args[-1])

        with (patch.object(install, "MODEL", model), patch.object(install, "ROOT", self.directory),
              patch.object(install, "CONFIG", self.config), patch.object(install, "LEGACY", self.legacy),
              patch.object(sys, "argv", ["install.py", *flags]),
              patch.object(sys.stdin, "isatty", return_value=interactive),
              patch.object(sys.stdout, "isatty", return_value=interactive),
              patch("builtins.input", side_effect=answers) as prompt,
              patch.object(install.os, "geteuid", return_value=0, create=True), patch.object(install.os, "umask"),
              patch.object(install.shutil, "chown", create=True), patch.object(install, "prepare_system"),
              patch.object(install, "run", side_effect=copy_settings), patch.object(install, "build"),
              patch.object(install, "configure_hardware") as hardware, patch.object(install, "activate") as activate):
            install.main()
        activate.assert_called_once()
        return prompt, hardware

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

    def test_enter_leaves_both_sensors_off(self):
        """Use the shipped defaults when the user accepts both No answers."""
        prompt, hardware = self.run_wizard(answers=("", ""))
        self.assertEqual(prompt.call_count, 2)
        self.assertTrue(all(question.args[0].endswith("[y/N] ") for question in prompt.call_args_list))
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), install.DEFAULT_CONFIG.read_bytes())

    def test_interactive_pms5003_selection_enables_yaml_and_uart(self):
        """Retry invalid input and apply each sensor choice independently."""
        prompt, hardware = self.run_wizard(answers=("maybe", "YES", "n"))
        self.assertIn("disables the serial login console", prompt.call_args_list[0].args[0])
        self.assertEqual(prompt.call_count, 3)
        hardware.assert_called_once_with(True)
        config = load_config(self.config)
        self.assertTrue(config["pms5003"]["enabled"])
        self.assertFalse(config["scd41"]["enabled"])

    def test_unattended_flags_enable_both_sensors_without_prompting(self):
        """Explicit flags suppress prompts even when a terminal is available."""
        prompt, hardware = self.run_wizard("--pms5003", "--scd41")
        prompt.assert_not_called()
        hardware.assert_called_once_with(True)
        config = load_config(self.config)
        self.assertTrue(config["pms5003"]["enabled"])
        self.assertTrue(config["scd41"]["enabled"])

    def test_scd41_alone_leaves_uart_alone(self):
        """An unattended SCD41 install needs only the usual I2C setup."""
        prompt, hardware = self.run_wizard("--scd41", interactive=False)
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        config = load_config(self.config)
        self.assertFalse(config["pms5003"]["enabled"])
        self.assertTrue(config["scd41"]["enabled"])

    def test_unattended_defaults_skip_prompts(self):
        """Support both a non-terminal launch and an explicit non-interactive run."""
        for flags, interactive in (((), False), (("--non-interactive",), True)):
            with self.subTest(flags=flags):
                prompt, hardware = self.run_wizard(*flags, interactive=interactive)
                prompt.assert_not_called()
                hardware.assert_called_once_with(False)
                self.assertEqual(self.config.read_bytes(), install.DEFAULT_CONFIG.read_bytes())
                self.config.unlink()

    def test_existing_or_migrated_yaml_is_preserved_byte_for_byte(self):
        """Skip the wizard for migration and prefer live settings on repeat runs."""
        legacy = b"# legacy settings\r\ngeneral:\r\n  update_interval: 60\r\n"
        self.legacy.write_bytes(legacy)
        prompt, hardware = self.run_wizard("--pms5003", "--scd41")
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), legacy)
        self.assertEqual(self.legacy.read_bytes(), legacy)

        edited = b"# settings edited after migration\ngeneral:\n  update_interval: 30\n"
        self.config.write_bytes(edited)
        prompt, hardware = self.run_wizard("--pms5003", "--scd41")
        prompt.assert_not_called()
        hardware.assert_called_once_with(False)
        self.assertEqual(self.config.read_bytes(), edited)

        prompt, hardware = self.run_wizard("--pms5003-uart")
        prompt.assert_not_called()
        hardware.assert_called_once_with(True)
        self.assertEqual(self.config.read_bytes(), edited)

    def test_build_uses_service_account_and_no_pip_cache(self):
        """Stage dependencies without relying on a service account home directory."""
        release = self.directory / "candidate"
        release.mkdir()
        with (patch.object(Path, "symlink_to"), patch.object(install.shutil, "chown", create=True),
              patch.object(install, "run") as run):
            install.build(release, self.config)
        python = release / "venv/bin/python"
        run.assert_any_call("runuser", "-u", "airsensor", "--", python, "-m", "pip", "install", "--no-cache-dir",
                            "-r", "requirements.txt", cwd=release)
        run.assert_any_call("runuser", "-u", "airsensor", "--", python, "check.py", self.config, cwd=release)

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
