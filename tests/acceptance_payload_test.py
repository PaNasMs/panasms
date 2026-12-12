import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "acceptance"))
from nas_host import inspect_hooks, inspect_payload
from release import package_binaries


class PayloadAcceptanceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "stage"
        control = self.root / "DEBIAN/control"
        control.parent.mkdir(parents=True)
        control.write_text("Package: fixture\nVersion: 1\nArchitecture: all\n"
                           "Maintainer: Test <test@example.invalid>\nDescription: fixture\n")
        self.roots = [self.root / "usr/lib" / name for name in ("panasms", "panasms-cooling")]
        self.package = Path(temp.name) / "fixture.deb"
        self.binary = self.roots[1] / "panasms-cooling"
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b"\x7fELF" + b"x" * 280)

    def verify_package(self):
        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", self.root, self.package],
                       stdout=subprocess.DEVNULL, check=True)
        key = "/usr/lib/panasms-cooling/panasms-cooling"
        return package_binaries(self.package, {key})[key]

    def test_signed_and_installed_payload_checks_cover_both_product_directories(self):
        for root in self.roots:
            for name in ("obsolete.py", "obsolete.pyc", "obsolete.pyo", "__pycache__/entry", "worker"):
                with self.subTest(root=root.name, name=name):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"#!/usr/bin/env -S python3.13 -I\n" if name == "worker" else b"old")
                    for check in (self.verify_package, lambda: inspect_payload(self.roots)):
                        with self.assertRaisesRegex(ValueError, "Python"):
                            check()
                    path.unlink()
                    if path.parent.name == "__pycache__":
                        path.parent.rmdir()
        inspect_payload(self.roots)
        self.assertEqual(self.verify_package(), hashlib.sha256(self.binary.read_bytes()).hexdigest())

    def test_dispatcher_checks_shebang_and_allows_comments(self):
        hook = self.root / "etc/NetworkManager/dispatcher.d/99-panasms-test"
        hook.parent.mkdir(parents=True)
        hook.write_text("#!/usr/bin/python3.13 -I\n")
        hook.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "Python interpreter"):
            inspect_hooks(self.root)
        hook.write_text("#!/bin/sh\n# Migrated from /usr/bin/python3\nexit 0\n")
        self.assertEqual(inspect_hooks(self.root), 1)


class InstalledSiteTest(unittest.TestCase):
    def test_optional_arm64_cooling(self):
        from unittest.mock import patch
        from nas_host import installed_services

        binary = "/usr/lib/panasms/panasms-core"
        cooling = "/usr/lib/panasms-cooling/panasms-cooling"
        expected = {"version": "1", "binaries": {"arm64": {binary: "ab", cooling: "cd"}}}
        for rc, status, present in [(1, "", False), (0, "ok config-files 0", False), (0, "ok installed 1", True)]:
            with self.subTest(status=status):
                def query(args, **kw):
                    if args[-1] == "panasms-cooling":
                        return subprocess.CompletedProcess(args, rc, status)
                    return subprocess.CompletedProcess(args, 0, "ok installed 1")

                with patch("nas_host.subprocess.run", side_effect=query), patch("nas_host.digest",
                        side_effect=lambda path: expected["binaries"]["arm64"][str(path)]) as hashes:
                    units = installed_services(expected, "arm64")
                self.assertEqual("panasms-cooling" in units, present)
                self.assertEqual([str(call.args[0]) for call in hashes.call_args_list],
                                 [binary, cooling] if present else [binary])

        with patch("nas_host.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 0, "ok installed 1"),
                subprocess.CompletedProcess([], 0, "ok unpacked 1")]):
            with self.assertRaisesRegex(ValueError, "Unexpected package state"):
                installed_services(expected, "arm64")

    def test_browser_and_ssh_listener_origins(self):
        from io import BytesIO
        from unittest.mock import patch
        from nas import browser_endpoint

        for browser, listener, forwarding in [
                ("http://127.0.0.1:18619", "http://127.0.0.1:8080", "127.0.0.1:18619:127.0.0.1:8080"),
                ("https://[::1]:18619", "https://[::1]:8443", "[::1]:18619:[::1]:8443"),
                ("https://nas.example:8443", "https://nas.example:8443", None)]:
            with self.subTest(browser=browser):
                with patch("nas.subprocess.run") as ssh, patch("nas.urllib.request.urlopen",
                        return_value=BytesIO(b'{"version":"1","status":"ok"}')) as health:
                    with browser_endpoint("physical-nas", browser, "1", listener):
                        pass
                health.assert_called_once_with(browser + "/api/v1/health", timeout=10)
                if forwarding:
                    self.assertIn(forwarding, ssh.call_args_list[0].args[0])
                    self.assertEqual(ssh.call_count, 2)
                else:
                    ssh.assert_not_called()
        with self.assertRaisesRegex(ValueError, "scheme"):
            with browser_endpoint("nas", "http://127.0.0.1:18619", "1", "https://nas.example"):
                pass
