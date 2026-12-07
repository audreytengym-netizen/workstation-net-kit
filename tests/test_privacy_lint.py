#!/usr/bin/env python3
"""Behavior tests for bin/wnk-privacy-lint.py, git staged hook, AND full-repo zero-leak check."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


LINT = load_mod("wnk_privacy_lint", "bin/wnk-privacy-lint.py")


class TestPrivacyLint(unittest.TestCase):
    def test_catches_real_ips_keys_tailnet_paths_tokens_and_secrets(self) -> None:
        sample = "\n".join([
            "vps_ip = 45.77.12.34",  # privacy-lint:fixture
            "ts_ip = 100.88.77.66",  # privacy-lint:fixture
            "tailnet3 = tail9a8b7c.ts.net",  # privacy-lint:fixture
            "mac_win = AA-BB-CC-DD-EE-FF",  # privacy-lint:fixture
            "path = /Users/johndoe_real/work",  # privacy-lint:fixture
            "password: MySuperRealProdPassword99!",  # privacy-lint:fixture
            "tskey-auth-kMockSecretTokenPayload123456",  # privacy-lint:fixture
            "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
            "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYMockKeyBytes123456 user@host",  # privacy-lint:fixture
        ])
        findings = LINT.scan_text("sample.txt", sample, extra_terms=[])
        rules = {f["rule"] for f in findings}
        self.assertIn("real-ipv4", rules)
        self.assertIn("tailscale-domain", rules)
        self.assertIn("mac-address", rules)
        self.assertIn("personal-home-path", rules)
        self.assertIn("hardcoded-secret", rules)
        self.assertIn("token-prefix", rules)
        self.assertIn("private-key", rules)
        self.assertIn("ssh-pubkey", rules)

    def test_allows_rfc5737_magicdns_and_placeholder_examples(self) -> None:
        clean = "\n".join([
            "primary = 203.0.113.10",
            "secondary = 198.51.100.20",
            "residential = 192.0.2.30",
            "lan = 192.168.50.10",
            "tailscale = 100.64.0.10",
            "magicdns = 100.100.100.100",
            "tailnet = node.example.ts.net",
            "mac = 02:00:00:11:22:33",
            "home = /Users/alice/work",
            'password: "REPLACE_WITH_HY2_PASSWORD"',
        ])
        self.assertEqual(LINT.scan_text("clean.yaml", clean, extra_terms=[]), [])

    def test_staged_mode_catches_cjk_filename_deleted_after_add_and_local_deny(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            subprocess.run(["git", "-C", str(r), "init", "-q"], check=True)
            (r / ".privacy-deny.local").write_text("MyPrivateCodename\n", encoding="utf-8")

            # Stage a CJK-named file with a local-deny match, then DELETE it from working tree before commit!
            leak_file = r / "笔记_测试.md"
            leak_file.write_text("contains MyPrivateCodename inside\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(r), "add", "笔记_测试.md"], check=True)
            leak_file.unlink()

            rc_fail = LINT.main(["--staged", "--root", str(r)])
            self.assertEqual(rc_fail, 1)

            # Replace with clean staged file -> passes (git rm --cached works before initial HEAD exists)
            subprocess.run(["git", "-C", str(r), "rm", "--cached", "-q", "笔记_测试.md"], check=True)
            clean_file = r / "clean.md"
            clean_file.write_text("Primary example: 203.0.113.10\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(r), "add", "clean.md"], check=True)
            rc_ok = LINT.main(["--staged", "--root", str(r)])
            self.assertEqual(rc_ok, 0)

    def test_entire_repository_passes_privacy_lint(self) -> None:
        rc = LINT.main(["--all", "--root", str(REPO)])
        self.assertEqual(rc, 0, "Repository itself must have zero privacy-lint findings")


if __name__ == "__main__":
    unittest.main()
