from argparse import Namespace
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "acceptance"))
import vm
import vm_guest


class GuestDispatcherTest(unittest.TestCase):
    def test_selects_dispatcher_after_package_change(self):
        with patch.object(Path, "is_file", side_effect=[True, False]), patch.object(
                vm_guest.subprocess, "run") as run:
            run.return_value.stdout = "{}"
            vm_guest.call("owner", "plan", {})
            vm_guest.call("owner", "query", {})
        self.assertEqual([item.args[0] for item in run.call_args_list], [
            [sys.executable, "/usr/lib/panasms/management/main.py", "plan", "owner"],
            [vm_guest.HELPER, "query", "owner"],
        ])

    def test_waits_until_new_package_can_answer(self):
        with patch.object(vm_guest, "STATE") as state, patch.object(
                vm_guest, "call") as query, patch.object(vm_guest.time, "sleep"):
            state.read_text.side_effect = [
                '{"id":"old","phase":"checked"}',
                '{"id":"new","phase":"installing"}',
                '{"id":"new","phase":"complete"}',
            ]
            query.return_value = {"busy": False, "state": {"id": "new", "phase": "complete"}}
            self.assertEqual(vm_guest.wait_job("owner", "old", "complete"), "new")
            query.assert_called_once_with("owner", "query", {"view": "system-updates"})


class VMIsolationTest(unittest.TestCase):
    args = Namespace(pve="fixture", ssh_config=None, template=200, snapshot="baseline")
    safe = "net0: virtio,link_down=1\nscsi0: local-lvm:vm-200-disk-0,size=16G"
    shared = safe + "\nivshmem: size=32,name=shared"

    def test_refuse_shared_memory_before_allocating_clone(self):
        with patch.object(vm.Proxmox, "output", return_value=self.shared) as output:
            with self.assertRaisesRegex(RuntimeError, "ivshmem"):
                vm.matrix(self.args, {})
        output.assert_called_once_with("qm", "config", 200, "--snapshot", "baseline")

    def test_refuse_shared_memory_before_starting_guest(self):
        pve = vm.Proxmox("fixture", None)
        with patch.object(pve, "output", return_value=self.shared) as output:
            with self.assertRaisesRegex(RuntimeError, "ivshmem"):
                pve.start(201)
        output.assert_called_once_with("qm", "config", 201)

    def test_remove_owned_partial_iso_after_upload_failure(self):
        remote = "/var/lib/vz/template/iso/acceptance-random.iso"
        with patch.object(vm, "Proxmox") as factory, patch.object(vm, "medium", return_value=Path(__file__)):
            pve = factory.return_value
            pve.output.side_effect = [self.safe, "201", remote, ""]
            pve.run.side_effect = subprocess.CalledProcessError(255, ["ssh"])
            with self.assertRaises(subprocess.CalledProcessError):
                vm.matrix(self.args, {})
        self.assertEqual(pve.output.call_args_list[-1], call("rm", "--", remote))
        self.assertFalse(any(args.args[:2] == ("qm", "clone") for args in pve.output.call_args_list))


if __name__ == "__main__":
    unittest.main()
