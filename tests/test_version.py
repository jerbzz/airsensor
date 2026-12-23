"""Check version reporting independently of the developer's Git history."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from airsensor.version import software_version


class VersionTests(unittest.TestCase):
    """The same commit should identify itself in a checkout and an archive."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "airsensor").mkdir()
        self.revision = self.root / "airsensor" / "REVISION"

    def test_archive(self):
        """An unexpanded marker must never be sent to Home Assistant."""
        self.revision.write_text("$Format:%H%n%D$", encoding="utf-8")
        self.assertEqual(software_version(self.root), "unknown")
        self.revision.write_text("a" * 40 + "\n", encoding="utf-8")
        self.assertEqual(software_version(self.root), "v2-dev (aaaaaaa)")
        self.revision.write_text("a" * 40 + "\ntag: v2.0.0\n", encoding="utf-8")
        self.assertEqual(software_version(self.root), "v2.0.0")

    def test_checkout(self):
        """An exact release tag takes precedence over the short hash."""
        (self.root / ".git").mkdir()
        for refs, changes, expected in [
            ("HEAD -> v2", "", "v2-dev (aaaaaaa)"),
            ("HEAD -> v2", " M airsensor/application.py", "v2-dev (aaaaaaa-dirty)"),
            ("HEAD, tag: v2.0.0", "", "v2.0.0"),
        ]:
            with self.subTest(expected=expected):
                with patch("subprocess.check_output", side_effect=["a" * 40 + "\n" + refs, changes]):
                    self.assertEqual(software_version(self.root), expected)

    def test_git_unavailable(self):
        """Missing Git must not stop sensing."""
        (self.root / ".git").mkdir()
        with patch("subprocess.check_output", side_effect=FileNotFoundError), self.assertLogs("airsensor.version"):
            self.assertEqual(software_version(self.root), "unknown")
