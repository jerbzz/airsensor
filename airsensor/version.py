"""Identify the running checkout or the commit stamped into its source archive."""

import logging
import re
import subprocess
from pathlib import Path


def software_version(root: Path = Path(__file__).resolve().parents[1]) -> str:
    """Read once at startup, independently of the service working directory."""
    def git(*args):
        # The development checkout belongs to the Pi user, not the service account.
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-c", f"safe.directory={root}", *args],
            cwd=root, text=True, stderr=subprocess.PIPE, timeout=3,
        ).strip()

    try:
        dirty = False
        if (root / ".git").exists():
            revision = git("log", "-1", "--format=%H%n%D")
            dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
        else:
            revision = (root / "airsensor" / "REVISION").read_text(encoding="utf-8")
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        logging.getLogger(__name__).warning("Cannot identify Airsensor version: %s", exc)
        return "unknown"

    commit, _, refs = revision.partition("\n")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        return "unknown"
    tag = re.search(r"(?:^|, )tag: (v[0-9][^,\s]*)", refs)
    suffix = "-dirty" if dirty else ""
    return tag[1] + suffix if tag else f"v2-dev ({commit[:7]}{suffix})"
