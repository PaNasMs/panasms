"""Verify a signed release, audit its installation, then run local-account browser smoke."""

import argparse
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import urllib.request

from release import release_arguments, require, verify_release


@contextmanager
def browser_endpoint(target, url, version):
    endpoint = urlsplit(url)
    require(not endpoint.username and not endpoint.password and not endpoint.query and not endpoint.fragment,
            "Expected an endpoint URL without credentials or query parameters")
    require(endpoint.scheme == "https" or (endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
            and endpoint.port and endpoint.port > 1023), "Use HTTPS or a loopback SSH forward on a private port")
    with tempfile.TemporaryDirectory(prefix="panasms-e2e-ssh-") as directory:
        socket = str(Path(directory) / "control")
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
        tunnel = endpoint.scheme == "http"
        if tunnel:
            subprocess.run([*ssh, "-S", socket, "-M", "-fNT", "-o", "ExitOnForwardFailure=yes",
                            "-L", f"127.0.0.1:{endpoint.port}:127.0.0.1:80", "--", target], check=True)
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/v1/health", timeout=10) as response:
                health = json.load(response)
            require(health.get("status") == "ok" and health.get("version") == version,
                    "Browser endpoint does not serve the expected installed version")
            yield
        finally:
            if tunnel:
                subprocess.run([*ssh, "-S", socket, "-O", "exit", "--", target], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    release_arguments(parser)
    parser.add_argument("--ssh-target", required=True, help="Preconfigured SSH hostname or user@hostname")
    parser.add_argument("--frontend", type=Path, required=True,
                        help="Frontend checkout at the signed commit with npm dependencies installed")
    parser.add_argument("--registry-sha256", help="Pre-upgrade digest of the installed module registry")
    args = parser.parse_args()
    if args.registry_sha256 and not re.fullmatch(r"[a-f0-9]{64}", args.registry_sha256):
        parser.error("--registry-sha256 must be a lowercase SHA-256 digest")
    checks = {}

    def run(name, action):
        try:
            result = action()
            checks[name] = {"status": "passed", "result": result}
            return result
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            checks[name] = {"status": "failed", "error": str(error)}
            return None

    release = run("signed-release", lambda: verify_release(args))
    if release:
        def host():
            baseline = json.loads(Path(__file__).with_name("nas-routes.json").read_text())
            cmd = shlex.join(["sudo", "-n", "python3", "-", json.dumps(release), json.dumps(baseline)])
            with Path(__file__).with_name("nas_host.py").open("rb") as script:
                result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                                         "-o", "ConnectTimeout=10", "--", args.ssh_target, cmd],
                                        stdin=script, stdout=subprocess.PIPE, timeout=90, check=True)
            installed = json.loads(result.stdout)
            if args.registry_sha256:
                require(installed["registrySha256"] == args.registry_sha256,
                        "Installed module registry differs from the pre-upgrade baseline")
            return installed

        def browser():
            for variable in ("PANASMS_E2E_URL", "PANASMS_E2E_USERNAME", "PANASMS_E2E_PASSWORD"):
                require(os.environ.get(variable), variable + " is required for local-account login")
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.frontend, text=True).strip()
            require(sha == release["sources"]["frontend"], "E2E checkout differs from signed frontend commit")
            files = ["package.json", "package-lock.json", "playwright.config.mjs", "tests/e2e"]
            pending = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all", "--", *files],
                                              cwd=args.frontend, text=True)
            require(not pending, "Local-login test inputs differ from the signed frontend checkout")
            with browser_endpoint(args.ssh_target, os.environ["PANASMS_E2E_URL"], args.version):
                subprocess.run(["npm", "run", "test:e2e"], cwd=args.frontend, stdout=sys.stderr,
                               check=True, timeout=150)
            return {"frontend": sha}

        run("installed-nas", host)
        run("local-login", browser)
    print(json.dumps({"version": args.version, "checks": checks}))
    return 0 if len(checks) == 3 and all(item["status"] == "passed" for item in checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
