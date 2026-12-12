"""Run updater acceptance on a fresh, disconnected Proxmox snapshot clone."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import secrets
import signal
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import UUID


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_config(raw):
    return dict(line.split(": ", 1) for line in raw.splitlines() if ": " in line)


def isolated(config):
    for key, value in config.items():
        if re.fullmatch(r"net\d+", key):
            require("link_down=1" in value.split(","), "Guest NIC must be disconnected")
        if re.fullmatch(r"(scsi|sata|ide|virtio)\d+", key):
            volume = value.split(",")[0]
            require(re.fullmatch(r"[\w.-]+:[\w./-]+|none", volume) and ".." not in volume,
                    "Only storage-managed guest disks are supported")
        require(not key.startswith(("hostpci", "usb", "virtiofs", "hookscript", "args",
                                    "parallel", "rng", "ivshmem")) and
                (not key.startswith("serial") or value == "socket"),
                f"Unsupported host device {key}")


class Proxmox:
    def __init__(self, host, config):
        self.ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                    "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3"]
        if config:
            self.ssh.extend(["-F", str(config)])
        self.ssh.extend(["--", host])

    def run(self, *args, **kw):
        return subprocess.run(self.ssh + [shlex.join(list(map(str, args)))],
                              check=True, **kw)

    def output(self, *args):
        return self.run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()

    def guest(self, vm, *command):
        raw = self.output("qm", "guest", "exec", vm, "--synchronous", "0", "--", *command)
        pid = int(json.loads(raw)["pid"])
        deadline = time.monotonic() + 1200
        while time.monotonic() < deadline:
            time.sleep(2)
            result = json.loads(self.output("qm", "guest", "exec-status", vm, pid))
            if result.get("exited"):
                if result.get("err-data"):
                    print(result["err-data"], file=sys.stderr)
                require(result.get("exitcode") == 0, "Guest command failed: " + str(command))
                return result.get("out-data", "").strip()
        raise TimeoutError("Guest scenario exceeded 20 minutes")

    def start(self, vm):
        isolated(read_config(self.output("qm", "config", vm)))
        self.output("qm", "start", vm)
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            try:
                self.run("qm", "guest", "cmd", vm, "ping", stderr=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL)
                return
            except subprocess.CalledProcessError:
                time.sleep(2)
        raise TimeoutError("Guest agent unavailable")


def medium(args, root):
    files = root / "files"
    files.mkdir()
    for name in ("testing.json", "testing.json.asc"):
        shutil.copyfile(args.signed_dir / name, files / name)
    manifest = json.loads((files / "testing.json").read_text())
    require(manifest["channel"] == "testing", "Expected Testing manifest")
    release = next(r for r in manifest["releases"] if r["version"] == args.version)
    for package in release["packages"][args.arch]:
        name = package["file"]
        require(Path(name).name == name, "Unsafe package filename")
        source = args.signed_dir / name
        with source.open("rb") as stream:
            source_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        require(source.stat().st_size == package["size"] and
                source_digest == package["sha256"],
                "Package does not match manifest")
        shutil.copyfile(source, files / name)
    if args.baseline_dir:
        baseline = files / "baseline"
        baseline.mkdir()
        for source in args.baseline_dir.glob("*.deb"):
            shutil.copyfile(source, baseline / source.name)
    shutil.copyfile(Path(__file__).with_name("vm_guest.py"), files / "guest.py")
    iso = root / "fixture.iso"
    subprocess.run(["genisoimage", "-quiet", "-R", "-J", "-V", "PANASMS_ACCEPT",
                    "-o", iso, files], check=True)
    return iso


def matrix(args, checks):
    pve = Proxmox(args.pve, args.ssh_config)
    original = read_config(pve.output("qm", "config", args.template, "--snapshot", args.snapshot))
    isolated(original)
    vm = int(pve.output("pvesh", "get", "/cluster/nextid"))
    require(vm != args.template, "A fresh guest ID is required")
    name = "panasms-accept-" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory() as tmp:
        iso = medium(args, Path(tmp))
        remote_iso = pve.output("mktemp", "--suffix=.iso",
                                "--tmpdir=/var/lib/vz/template/iso", name + "-XXXXXXXX")
        local_iso = "local:iso/" + Path(remote_iso).name
        try:
            with iso.open("rb") as stream:
                pve.run("dd", "of=" + remote_iso, "status=none", stdin=stream)
            print("Creating disconnected acceptance clone", file=sys.stderr, flush=True)
            try:
                # A cancelled SSH client can leave qm clone running remotely. Finish the
                # allocation before handling signals so cleanup sees its final ownership.
                blocked = {signal.SIGINT, signal.SIGTERM}
                old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, blocked)
                try:
                    pve.output("qm", "clone", args.template, vm, "--snapname", args.snapshot,
                               "--name", name, "--full", "1")
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
                cfg = read_config(pve.output("qm", "config", vm))
                isolated(cfg)
                require(cfg["name"] == name and "ide3" not in cfg, "Unexpected clone configuration")
                clone_uuid = str(UUID(re.search(r"(?:^|,)uuid=([^,]+)", cfg["smbios1"])[1]))
                require(clone_uuid not in original.get("smbios1", ""), "Clone UUID did not change")
                pve.output("qm", "set", vm, "--ide3", local_iso + ",media=cdrom")
                pve.start(vm)

                def scenario(stage):
                    print("Guest " + stage, file=sys.stderr, flush=True)
                    pve.guest(vm, "mkdir", "-p", "/mnt/panasms-accept")
                    pve.guest(vm, "mount", "-o", "ro,nosuid,nodev,noexec",
                              "/dev/disk/by-label/PANASMS_ACCEPT", "/mnt/panasms-accept")
                    return json.loads(pve.guest(vm, "python3", "/mnt/panasms-accept/guest.py",
                                                clone_uuid, stage, args.version, args.arch))

                checks["baseline"] = scenario("prepare")
                pve.output("qm", "shutdown", vm, "--timeout", "90")
                pve.output("qm", "snapshot", vm, "acceptbaseline")
                pve.start(vm)
                checks["interruption"] = scenario("interruption")
                pve.output("qm", "shutdown", vm, "--timeout", "90")
                pve.output("qm", "rollback", vm, "acceptbaseline")
                pve.start(vm)
                checks["upgrade"] = scenario("upgrade")
            finally:
                rows = (line.split() for line in pve.output("qm", "list").splitlines())
                if any(row[:2] == [str(vm), name] for row in rows):
                    owned = read_config(pve.output("qm", "config", vm))
                    require(owned.get("name") == name, "Refusing cleanup of unrelated VM")
                    if pve.output("qm", "status", vm) != "status: stopped":
                        pve.output("qm", "stop", vm)
                    pve.output("qm", "destroy", vm, "--purge", "1")
        finally:
            pve.output("rm", "--", remote_iso)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pve", required=True, help="SSH host alias with qm privileges")
    parser.add_argument("--ssh-config", type=Path)
    parser.add_argument("--template", required=True, type=int)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--signed-dir", required=True, type=Path)
    parser.add_argument("--baseline-dir", type=Path, help="Optional offline old core and dependency debs")
    parser.add_argument("--version", required=True)
    parser.add_argument("--arch", choices=("amd64", "arm64"), default="amd64")
    def cancel(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, cancel)
    args = parser.parse_args()
    checks = {}
    try:
        matrix(args, checks)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "failed", "checks": checks, "error": str(error)}))
        raise SystemExit(1) from error
    print(json.dumps({"status": "passed", "checks": checks}))
