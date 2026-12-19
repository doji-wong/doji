"""Nothing that looks like a secret is in a file git tracks."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = {
    "a private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY"),
    "an AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "a GitHub token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}\b"),
    "an API key": re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}\b"),
    "a Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{20,}\b"),
}


# These hold made-up keys on purpose, to check that Doji's guard and this scan notice a key.
FAKES = {"tests_linux/test_guard.py", "tests_linux/test_repo_hygiene.py"}


def tracked() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    return [ROOT / name for name in out.decode().split("\0") if name]


class SecretScanTests(unittest.TestCase):
    def test_no_tracked_file_holds_a_secret(self) -> None:
        files = tracked()
        if not files:
            self.skipTest("not a git checkout")
        found = []
        for path in files:
            if path.suffix in {".png", ".wav", ".jpg", ".ico", ".svg"} or not path.is_file() or str(path.relative_to(ROOT)) in FAKES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for name, pattern in SECRETS.items():
                if pattern.search(text):
                    found.append(f"{path.relative_to(ROOT)}: {name}")
        self.assertEqual(found, [])

    def test_the_scan_knows_a_key_when_it_sees_one(self) -> None:
        self.assertTrue(SECRETS["a GitHub token"].search("token ghp_" + "a" * 36))
        self.assertTrue(SECRETS["a private key"].search("-----BEGIN OPENSSH PRIVATE KEY-----"))
        self.assertIsNone(SECRETS["an API key"].search("sk-short"))


if __name__ == "__main__":
    unittest.main()
