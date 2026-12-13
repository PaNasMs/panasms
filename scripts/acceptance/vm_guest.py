"""Private-to-the-guest part of the disconnected package acceptance matrix."""
import functools
import grp
import hashlib
import http.server
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import ssl
import subprocess
import sys
import time
from urllib.parse import urlparse


MEDIA = Path("/mnt/panasms-accept")
WORK = Path("/var/lib/panasms-accept")
REGISTRY = Path("/var/lib/panasms-modules/registry.json")
STATE = Path("/var/lib/panasms-updates/state.json")
PKG = "panasms-prototype"
HELPER = "/usr/lib/panasms/panasms-system-helper"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=300).strip()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def guard(uuid):
    require(os.getuid() == 0 and command("systemd-detect-virt", "--vm") in ("kvm", "qemu"),
            "A disposable QEMU guest is required")
    require(Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() == uuid,
            "Guest UUID mismatch")
    for interface in Path("/sys/class/net").iterdir():
        if interface.name == "lo" or not (interface / "device").exists():
            continue
        require((interface / "operstate").read_text().strip() in ("down", "lowerlayerdown"),
                "Guest physical NIC must be disconnected")


def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=WORK / "www")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(WORK / "tls.crt", WORK / "tls.key")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


def hook(version):
    marker = WORK / "unpacked"
    if (os.getenv("DPKG_HOOK_ACTION") == "unpack" and not marker.exists() and
            command("dpkg-query", "-W", "-f=${Status} ${Version}", PKG) ==
            "install ok unpacked " + version):
        require(json.loads(STATE.read_text())["phase"] == "installing", "Unexpected worker phase")
        marker.touch()
        # systemd terminates this job's children when the test kills its main process.
        time.sleep(240)


def package_status():
    return command("dpkg-query", "-W", "-f=${Status} ${Version}", PKG)


def call(user, mode, request):
    legacy = Path("/usr/lib/panasms/management/main.py")
    dispatcher = [sys.executable, str(legacy)] if legacy.is_file() else [HELPER]
    p = subprocess.run([*dispatcher, mode, user], input=json.dumps(request), text=True,
                       stdout=subprocess.PIPE, check=True, timeout=30)
    value = json.loads(p.stdout)
    require("error" not in value, value.get("error"))
    return value


def operation(user, action, params=None):
    req = {"action": "system.update." + action, "params": params or {}}
    plan = call(user, "plan", req)
    call(user, "execute", dict(req, fingerprint=plan["fingerprint"], confirmation=plan["confirmation"]))


def wait_for(predicate, failure):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(.25)
    raise TimeoutError(failure)


def wait_job(user, previous, phase):
    def completed():
        # Package replacement can remove the running version's dispatcher.
        state = json.loads(STATE.read_text())
        if state["id"] == previous or state["phase"] not in (
                "checked", "complete", "rolled-back", "failed", "recovery-required"):
            return False
        q = call(user, "query", {"view": "system-updates"})
        s = q["state"]
        if q["busy"] or s["id"] == previous:
            return False
        require(s["phase"] == phase, f"Expected {phase}, got {s['phase']}: {s.get('error', '')}")
        return s["id"]
    return wait_for(completed, "Updater did not reach " + phase)


def preserved(record, version):
    require(package_status() == "install ok installed " + version, "Incorrect installed core")
    require(not command("dpkg", "--audit"), "dpkg audit failed")
    require(digest(REGISTRY) == record["registry"] and digest(Path("/etc/fstab")) == record["fstab"],
            "Module registry or mount configuration changed")
    user = pwd.getpwnam(record["user"])
    marker = Path(record["marker"])
    require(user.pw_uid == record["uid"] == marker.stat().st_uid and
            digest(marker) == record["data"], "Fixture user or home data changed")
    for unit in ["panasms-agent", "panasms-core", *record["units"]]:
        command("systemctl", "is-active", "--quiet", unit)


def prepare(uuid, version, arch):
    require(command("dpkg", "--print-architecture") == arch, "Guest architecture differs")
    WORK.mkdir(mode=0o700)
    command("systemctl", "mask", "systemd-networkd-wait-online.service")
    command("systemctl", "stop", "panasms-update-check.timer")
    baseline = list((MEDIA / "baseline").glob("*.deb"))
    if baseline:
        core = [p for p in baseline if command("dpkg-deb", "-f", p, "Package") == PKG]
        require(len(core) == 1, "Baseline requires exactly one old core")
        deps = [p for p in baseline if p not in core]
        if deps:
            command("dpkg", "-i", *deps)
        command("panasms-maintenance", "dpkg", "-i", *core)
        command("systemctl", "start", "panasms-agent", "panasms-core")
    old = command("dpkg-query", "-W", "-f=${Version}", PKG)
    command("dpkg", "--compare-versions", old, "lt", version)
    command("gpgv", "--keyring", "/usr/share/keyrings/panasms-updates.gpg",
            MEDIA / "testing.json.asc", MEDIA / "testing.json")
    feed = json.loads((MEDIA / "testing.json").read_text())
    release = next(r for r in feed["releases"] if r["version"] == version)
    channel = WORK / "www/updates/channels"
    channel.mkdir(parents=True)
    for name in ("testing.json", "testing.json.asc"):
        shutil.copyfile(MEDIA / name, channel / name)
    for package in release["packages"][arch]:
        url = urlparse(package["url"])
        require(url.hostname in ("github.com", "panasms.github.io") and url.scheme == "https"
                and ".." not in Path(url.path).parts, "Unsupported signed package URL")
        target = WORK / "www" / url.path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        source = MEDIA / package["file"]
        require(digest(source) == package["sha256"], "Signed package digest mismatch")
        shutil.copyfile(source, target)
    command("openssl", "req", "-new", "-x509", "-nodes", "-newkey", "rsa:2048",
            "-days", "2", "-subj", "/CN=panasms.github.io", "-addext",
            "subjectAltName=DNS:panasms.github.io,DNS:github.com", "-keyout", WORK / "tls.key",
            "-out", WORK / "tls.crt")
    for unit in ("panasms-update", "panasms-update-recover", "panasms-update-check"):
        folder = Path("/etc/systemd/system") / (unit + ".service.d")
        folder.mkdir(exist_ok=True)
        (folder / "acceptance.conf").write_text(f"[Service]\nEnvironment=SSL_CERT_FILE={WORK}/tls.crt\n")
    command("systemctl", "daemon-reload")
    admin = next(pwd.getpwnam(u) for u in grp.getgrnam("sudo").gr_mem if pwd.getpwnam(u).pw_uid >= 1000)
    marker = Path(admin.pw_dir) / ("acceptance-" + uuid + ".txt")
    with marker.open("xb") as out:
        out.write(os.urandom(64))
    os.chown(marker, admin.pw_uid, admin.pw_gid)
    modules = json.loads(REGISTRY.read_text())
    units = ["panasms-module-" + mid + ".service" for mid, item in modules.items()
             if item.get("enabled") and item.get("service")]
    require(units, "At least one enabled module is required for compatibility checks")
    record = dict(old=old, user=admin.pw_name, uid=admin.pw_uid, marker=str(marker), data=digest(marker),
                  registry=digest(REGISTRY), fstab=digest(Path("/etc/fstab")), units=units)
    (WORK / "record.json").write_text(json.dumps(record))
    preserved(record, old)
    return dict(previous=old, candidate=version, modules=len(units), architecture=arch)


def scenario(uuid, stage, version):
    record = json.loads((WORK / "record.json").read_text())
    user = record["user"]
    preserved(record, record["old"])
    command("systemctl", "stop", "panasms-update-check.timer")
    # cloud-init may regenerate /etc/hosts on every boot.
    with Path("/etc/hosts").open("a") as out:
        out.write("\n127.0.0.1 panasms.github.io github.com\n")
    for host in ("panasms.github.io", "github.com"):
        require(socket.gethostbyname(host) == "127.0.0.1", "Fixture mirror is not local")
    command("systemd-run", "--unit=panasms-accept-feed", sys.executable,
            str(MEDIA / "guest.py"), uuid, "serve", version, "unused")
    operation(user, "settings", {"channel": "testing", "mode": "notify", "hour": 3})
    old_id = json.loads(STATE.read_text())["id"]
    operation(user, "check")
    checked = wait_job(user, old_id, "checked")
    candidate = call(user, "query", {"view": "system-updates"})["candidate"]
    require(candidate and candidate["version"] == version, "Updater selected a different candidate")
    if stage == "interruption":
        import shlex
        invoke = shlex.join([sys.executable, str(MEDIA / "guest.py"), uuid, "hook", version, "unused"])
        cfg = Path("/etc/dpkg/dpkg.cfg.d/97-panasms-accept")
        with cfg.open("x") as out:
            out.write("post-invoke=" + invoke + "\n")
        operation(user, "install")
        def unpacked():
            state = json.loads(STATE.read_text())
            if state["id"] != checked and state["phase"] in (
                    "failed", "complete", "recovery-required", "rolled-back"):
                raise RuntimeError(f"Install ended before unpack hook: {state['phase']} {state.get('error', '')}")
            return (WORK / "unpacked").exists()

        wait_for(unpacked, "Candidate never reached unpack-before-configure")
        command("systemctl", "kill", "--kill-whom=main", "--signal=KILL", "panasms-update.service")
        wait_job(user, checked, "rolled-back")
        preserved(record, record["old"])
        return dict(interrupted="unpacked", recovered=record["old"], modules=len(record["units"]))
    operation(user, "install")
    installed = wait_job(user, checked, "complete")
    preserved(record, version)
    operation(user, "rollback")
    wait_job(user, installed, "rolled-back")
    preserved(record, record["old"])
    return dict(installed=version, rolledBack=record["old"], modules=len(record["units"]))


if __name__ == "__main__":
    guest_uuid, stage, version, arch = sys.argv[1:]
    guard(guest_uuid)
    if stage == "serve":
        serve()
    elif stage == "hook":
        hook(version)
    elif stage == "prepare":
        print(json.dumps(prepare(guest_uuid, version, arch)))
    elif stage in ("interruption", "upgrade"):
        print(json.dumps(scenario(guest_uuid, stage, version)))
    else:
        raise ValueError(stage)
