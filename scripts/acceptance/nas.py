"""Verify a signed release, audit its installation, then run local-account browser smoke."""

import argparse
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import signal
import shlex
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import urllib.request

from ci import interrupted, run_check
from release import release_arguments, require, verify_release


def origin(url):
    endpoint = urlsplit(url)
    require(endpoint.scheme in ("http", "https") and endpoint.hostname and endpoint.path in ("", "/")
            and endpoint.username is None and endpoint.password is None and not endpoint.query and not endpoint.fragment,
            "Expected an HTTP(S) origin without credentials, path or query parameters")
    require(endpoint.port is None or endpoint.port > 0, "Invalid listener port")
    return endpoint


@contextmanager
def browser_endpoint(target, url, version, listener):
    endpoint = origin(url)
    destination = origin(listener)
    tunnel = endpoint.hostname in ("127.0.0.1", "::1", "localhost")
    require(endpoint.scheme == "https" or tunnel, "Use HTTPS or a loopback SSH forward on a private port")
    if tunnel:
        require(endpoint.scheme == destination.scheme and endpoint.port and endpoint.port > 1023,
                "Loopback browser origin must use a private port and the NAS listener scheme")
    with tempfile.TemporaryDirectory(prefix="panasms-e2e-ssh-") as directory:
        socket = str(Path(directory) / "control")
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
        if tunnel:
            local = "[::1]" if endpoint.hostname == "::1" else "127.0.0.1"
            host = f"[{destination.hostname}]" if ":" in destination.hostname else destination.hostname
            port = destination.port or (443 if destination.scheme == "https" else 80)
            subprocess.run([*ssh, "-S", socket, "-M", "-fNT", "-o", "ExitOnForwardFailure=yes",
                            "-L", f"{local}:{endpoint.port}:{host}:{port}", "--", target], check=True)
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
    parser.add_argument("--listener-url", default="http://127.0.0.1:80",
                        help="Panel HTTP(S) listener origin as reached from the NAS")
    args = parser.parse_args()
    try:
        origin(args.listener_url)
    except ValueError as error:
        parser.error(str(error))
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
            cmd = shlex.join(["sudo", "-n", "python3", "-", json.dumps(release), json.dumps(baseline), args.listener_url])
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
            with browser_endpoint(args.ssh_target, os.environ["PANASMS_E2E_URL"], args.version, args.listener_url):
                run_check(["npm", "run", "test:e2e"], args.frontend, os.environ.copy(),
                          stdout=sys.stderr, timeout=150)
            return {"frontend": sha}

        run("installed-nas", host)
        run("local-login", browser)
    print(json.dumps({"version": args.version, "checks": checks}))
    return 0 if len(checks) == 3 and all(item["status"] == "passed" for item in checks.values()) else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    sys.exit(main())
