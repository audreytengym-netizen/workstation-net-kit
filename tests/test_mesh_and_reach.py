#!/usr/bin/env python3
"""Behavior tests for bin/wnk-ssh-reach.py and bin/wnk-mesh.py."""
from __future__ import annotations

import importlib.util
import os
import socket
import sys
import tempfile
import threading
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


REACH = load_mod("wnk_ssh_reach", "bin/wnk-ssh-reach.py")
MESH = load_mod("wnk_mesh", "bin/wnk-mesh.py")


def start_banner_server(reply: bytes) -> tuple[socket.socket, int, threading.Thread]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def _serve():
        try:
            conn, _ = srv.accept()
            with conn:
                conn.settimeout(1.0)
                try:
                    conn.recv(64)
                except OSError:
                    pass
                if reply:
                    conn.sendall(reply)
        except OSError:
            pass
        finally:
            srv.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    return srv, port, t


class TestMeshAndReach(unittest.TestCase):
    def test_ssh_reach_accepts_non_22_and_caches_atomically(self) -> None:
        _, port, t = start_banner_server(b"")
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("WNK_REACH_CACHE_DIR")
            os.environ["WNK_REACH_CACHE_DIR"] = td
            try:
                rc1 = REACH.main(["127.0.0.1", str(port), "1.0"])
                t.join(timeout=2.0)
                self.assertEqual(rc1, 0)
                rc2 = REACH.main(["127.0.0.1", str(port), "0.2"])
                self.assertEqual(rc2, 0)
                rc3 = REACH.main(["--no-cache", "127.0.0.1", str(port), "0.2"])
                self.assertEqual(rc3, 1)
            finally:
                if old is None:
                    os.environ.pop("WNK_REACH_CACHE_DIR", None)
                else:
                    os.environ["WNK_REACH_CACHE_DIR"] = old

    def test_ssh_flag_enforces_banner_on_custom_ports(self) -> None:
        _, ssh_port, t1 = start_banner_server(b"SSH-2.0-OpenSSH_9.9\r\n")
        rc_ok = REACH.main(["--ssh", "--no-cache", "127.0.0.1", str(ssh_port), "1.5"])
        t1.join(timeout=2.0)
        self.assertEqual(rc_ok, 0)

        _, fake_port, t2 = start_banner_server(b"HTTP/1.1 200 OK\r\n")
        rc_bad = REACH.main(["--ssh", "--no-cache", "127.0.0.1", str(fake_port), "1.5"])
        t2.join(timeout=2.0)
        self.assertEqual(rc_bad, 1)

        _, silent_port, t3 = start_banner_server(b"")
        rc_silent = REACH.main(["--ssh", "--no-cache", "127.0.0.1", str(silent_port), "1.0"])
        t3.join(timeout=2.0)
        self.assertEqual(rc_silent, 1)

    def test_mesh_apply_inserts_before_host_wildcard_and_is_idempotent(self) -> None:
        peers_txt = (REPO / "templates/peers.example.conf").read_text(encoding="utf-8")
        peers = MESH.parse_peers(peers_txt)
        block = MESH.render_ssh_block(peers, self_name="macbook", reach_cmd="/usr/bin/python3 -I -S /opt/wnk-ssh-reach.py")
        self.assertIn("Host macbook\n  HostName 127.0.0.1", block)
        self.assertIn('Match originalhost workstation-linux exec "/usr/bin/python3 -I -S /opt/wnk-ssh-reach.py --ssh 192.168.50.10 22"', block)
        self.assertIn("Host workstation-linux\n  HostName 100.64.0.10", block)

        existing = "Host github.com\n  User git\n\nHost *\n  ServerAliveInterval 60\n"
        merged1 = MESH.merge_ssh_config(existing, block)
        merged2 = MESH.merge_ssh_config(merged1, block)
        self.assertEqual(merged1, merged2)
        self.assertLess(merged1.index("# workstation-net-kit begin"), merged1.index("Host *"))
        self.assertIn("Host github.com\n  User git", merged2)

    def test_parse_peers_rejects_injection_in_ip(self) -> None:
        with self.assertRaises(ValueError):
            MESH.parse_peers("node1 192.168.50.10;id alice")
        with self.assertRaises(ValueError):
            MESH.parse_peers("node1 192.168.50.10 alice port=99999")

    def test_sync_authorized_keys_deduplicates_with_options_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kdir = Path(td) / "keys"
            kdir.mkdir()
            (kdir / "node-a.pub").write_text(
                'command="/bin/true" ssh-ed25519 PLACEHOLDERKEYMATERIALA node-a\n'
                "ssh-ed25519 PLACEHOLDERKEYMATERIALA dup-without-opt\n",
                encoding="utf-8",
            )
            auth = Path(td) / "authorized_keys"
            self.assertEqual(MESH.sync_authorized_keys(kdir, auth), 1)
            self.assertEqual(MESH.sync_authorized_keys(kdir, auth), 0)
            self.assertEqual(len(auth.read_text(encoding="utf-8").splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
