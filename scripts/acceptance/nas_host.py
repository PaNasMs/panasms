"""Read-only installed-state probe. Executed locally on the NAS over SSH."""

import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import urllib.request


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_routes(baseline):
    binary = "/usr/lib/panasms/panasms-system-helper"
    inventory = json.loads(subprocess.check_output([binary, "routes"]))
    for key, native_key in [("actions", "goActions"), ("views", "goViews")]:
        all_routes = set(inventory[key])
        require(all_routes == set(inventory[native_key]), "Installed non-native routes: " + key)
        require(set(baseline[key]) <= all_routes, "Previously supported route missing: " + key)
    return {key: len(inventory[key]) for key in baseline}


PRODUCT_DIRECTORIES = (Path("/usr/lib/panasms"), Path("/usr/lib/panasms-cooling"))


def check_payload_path(path):
    require(path.suffix not in (".py", ".pyc", ".pyo") and "__pycache__" not in path.parts,
            "Python runtime payload: " + str(path))


def check_interpreter(path, prefix):
    first_line = prefix.split(b"\n", 1)[0]
    if first_line.startswith(b"#!") and re.search(rb"\bpython(?:[23](?:\.\d+)*)?\b", first_line):
        raise ValueError("Python interpreter in " + str(path))


def inspect_payload(directories):
    for directory in directories:
        for path in directory.rglob("*"):
            check_payload_path(path)
            if path.is_file() and not path.is_symlink():
                with path.open("rb") as stream:
                    check_interpreter(path, stream.readline(256))


def inspect_hooks(prefix=Path("/")):
    roots = {
        "/etc/systemd/system": ("panasms-*.service", "panasms-*.timer", "panasms-*.service.d/*.conf"),
        "/usr/lib/systemd/system": ("panasms-*.service", "panasms-*.timer"),
        "/etc/udev/rules.d": ("*panasms*.rules",),
        "/usr/lib/udev/rules.d": ("*panasms*.rules",),
        "/etc/pam.d": ("panasms",),
        "/etc/NetworkManager/dispatcher.d": ("*panasms*",),
        "/etc/samba": ("*panasms*.conf",),
    }
    count = 0
    retired = re.compile(r"/usr/lib/panasms/management|(?:^|[\s=/])python(?:[23](?:\.\d+)*)?(?:$|\s)")
    for root, patterns in roots.items():
        for pattern in patterns:
            for path in (prefix / root.lstrip("/")).glob(pattern):
                if not path.is_file():
                    continue
                count += 1
                content = path.read_bytes()
                check_interpreter(path, content[:256])
                for line in content.decode().splitlines():
                    if not line.lstrip().startswith("#"):
                        require(not retired.search(line), "Retired runtime in " + str(path))
    require(count, "No installed PaNasMs unit or hook found")
    return count


def inspect_compatibility(registry, arch, version):
    core = Path("/usr/lib/panasms/VERSION").read_text().strip()
    require(re.fullmatch(r"\d+\.\d+\.\d+", core) and
            re.match(re.escape(core) + r"(?:$|[~+\-])", version), "Installed core compatibility version differs")
    operations = {"=": "eq", ">=": "ge", "<=": "le", ">": "gt", "<": "lt"}
    for name, module in registry.items():
        require(module["api"] == 1 and module["architecture"] in (arch, "all"),
                "Installed module ABI mismatch: " + name)
        for term in module["core"].split(","):
            match = re.fullmatch(r"(>=|<=|>|<|=)?(\d+\.\d+\.\d+)", term.strip())
            require(match, "Unknown module constraint: " + name)
            subprocess.run(["dpkg", "--compare-versions", core, operations[match[1] or "="], match[2]],
                           check=True)
    helper = "/usr/lib/panasms/panasms-system-helper"
    catalog = json.loads(subprocess.check_output([helper, "query", os.environ.get("SUDO_USER") or "root"],
                         input=b'{"view":"module-catalog"}', timeout=60))
    require("errors" in catalog and not any(e["repository"] == "panasms-official" for e in catalog["errors"]),
            "Could not verify the official module catalog")
    official = [m for m in catalog["available"] if m["repository"] == "panasms-official"]
    require(official, "Signed official module catalog has no entries")
    return {"core": core, "installedConstraints": len(registry), "officialCatalogEntries": len(official)}


def installed_services(expected, arch):
    units = ["panasms-core", "panasms-agent"]
    cooling = False
    for package in ["panasms-prototype"] + (["panasms-cooling"] if arch == "arm64" else []):
        result = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Eflag} ${db:Status-Status} ${Version}", package],
                                capture_output=True, text=True)
        if package == "panasms-cooling" and (result.returncode == 1 or (
                result.returncode == 0 and result.stdout.split()[:2] in (["ok", "config-files"], ["ok", "not-installed"]))):
            continue
        result.check_returncode()
        require(result.stdout == "ok installed " + expected["version"], "Unexpected package state: " + package)
        if package == "panasms-cooling":
            cooling = True
            units.append(package)
    for name, checksum in expected["binaries"][arch].items():
        if not cooling and name.startswith("/usr/lib/panasms-cooling/"):
            continue
        require(digest(Path(name)) == checksum, "Installed file differs from signed package: " + name)
    return units


def inspect(expected, baseline, listener):
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    require(arch in expected["binaries"], "Unsupported installed architecture")
    units = installed_services(expected, arch)
    require(not subprocess.check_output(["dpkg", "--audit"]).strip(), "dpkg audit reported problems")
    inspect_payload(PRODUCT_DIRECTORIES)
    modules = Path("/var/lib/panasms-modules")
    registry = json.loads((modules / "registry.json").read_bytes())
    for name, module in registry.items():
        if module.get("service") and module.get("enabled"):
            checksum = module["files"]["bin/server"]
            require(digest(modules / name / "bin/server") == checksum, "Module server digest mismatch: " + name)
            units.append("panasms-module-" + name)
    for unit in units:
        subprocess.run(["systemctl", "is-active", "--quiet", unit + ".service"], check=True)
    with urllib.request.urlopen(listener.rstrip("/") + "/api/v1/health", timeout=10) as response:
        health = json.load(response)
    require(health["status"] == "ok" and health["version"] == expected["version"], "Core health mismatch")
    return {"architecture": arch, "version": expected["version"], "registeredModules": len(registry),
            "compatibility": inspect_compatibility(registry, arch, expected["version"]),
            "routes": inspect_routes(baseline), "installedHooks": inspect_hooks(),
            "activeServices": units, "registrySha256": digest(modules / "registry.json")}


if __name__ == "__main__":
    print(json.dumps(inspect(json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3])))
