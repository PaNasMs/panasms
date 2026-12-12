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


def inspect_hooks():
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
            for path in Path(root).glob(pattern):
                if not path.is_file():
                    continue
                count += 1
                for line in path.read_text().splitlines():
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


def inspect(expected, baseline):
    arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
    require(arch in expected["binaries"], "Unsupported installed architecture")
    for package in ["panasms-prototype"] + (["panasms-cooling"] if arch == "arm64" else []):
        status = subprocess.check_output(["dpkg-query", "-W", "-f=${Status} ${Version}", package], text=True)
        require(status == "install ok installed " + expected["version"], "Unexpected version: " + package)
    require(not subprocess.check_output(["dpkg", "--audit"]).strip(), "dpkg audit reported problems")
    for name, checksum in expected["binaries"][arch].items():
        require(digest(Path(name)) == checksum, "Installed file differs from signed package: " + name)
    product = Path("/usr/lib/panasms")
    require(not any(product.rglob("*.py")) and not any(product.rglob("*.pyc")), "Python runtime payload remains")
    units = ["panasms-core", "panasms-agent"]
    if arch == "arm64":
        units.append("panasms-cooling")
    modules = Path("/var/lib/panasms-modules")
    registry = json.loads((modules / "registry.json").read_bytes())
    for name, module in registry.items():
        if module.get("service") and module.get("enabled"):
            checksum = module["files"]["bin/server"]
            require(digest(modules / name / "bin/server") == checksum, "Module server digest mismatch: " + name)
            units.append("panasms-module-" + name)
    for unit in units:
        subprocess.run(["systemctl", "is-active", "--quiet", unit + ".service"], check=True)
    with urllib.request.urlopen("http://127.0.0.1/api/v1/health", timeout=10) as response:
        health = json.load(response)
    require(health["status"] == "ok" and health["version"] == expected["version"], "Core health mismatch")
    return {"architecture": arch, "version": expected["version"], "registeredModules": len(registry),
            "compatibility": inspect_compatibility(registry, arch, expected["version"]),
            "routes": inspect_routes(baseline), "installedHooks": inspect_hooks(),
            "activeServices": units, "registrySha256": digest(modules / "registry.json")}


if __name__ == "__main__":
    print(json.dumps(inspect(json.loads(sys.argv[1]), json.loads(sys.argv[2]))))
