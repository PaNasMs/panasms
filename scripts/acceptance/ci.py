#!/usr/bin/env python3
"""Exercise the packaged local-login stack and browser regression fixtures."""

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import signal
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


IMAGE = "debian@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4"


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def wait_for_url(url, alive, version=None):
    for _ in range(120):
        if not alive():
            raise RuntimeError("The test server exited before becoming ready")
        try:
            with urlopen(url, timeout=1) as response:
                if version is not None:
                    health = json.load(response)
                    if health.get("status") != "ok" or health.get("version") != version:
                        raise ValueError("Packaged core health differs from candidate")
                return
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.25)
    raise RuntimeError("The test server did not become ready")


@contextlib.contextmanager
def packaged_server(package, temp, version):
    password = secrets.token_urlsafe(32)
    credentials = temp / "credentials"
    credentials.write_text(f"acceptance:{password}\n")
    credentials.chmod(0o600)
    script = Path(__file__).with_name("ci-container.sh").resolve()
    container = "panasms-acceptance-" + secrets.token_hex(8)
    try:
        subprocess.run([
            "docker", "run", "--detach", "--name", container, "--init",
            "--publish", "127.0.0.1::18080",
            "--volume", f"{package}:/candidate.deb:ro",
            "--volume", f"{script}:/acceptance.sh:ro",
            "--volume", f"{credentials}:/run/acceptance-credentials:ro",
            IMAGE, "sh", "/acceptance.sh",
        ], check=True, stdout=subprocess.DEVNULL)
        address = output("docker", "port", container, "18080/tcp")
        url = f"http://{address}"
        def alive():
            return output("docker", "inspect", "-f", "{{.State.Running}}", container) == "true"
        wait_for_url(url + "/api/v1/health", alive, version=version)
        yield url, password
    finally:
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)


@contextlib.contextmanager
def vite(frontend, temp):
    # Let the listener allocate its port, including concurrent local runs.
    url_file = temp / "vite-url"
    launcher = """
        import {createServer} from 'vite';
        import {writeFileSync} from 'node:fs';
        const s = await createServer({server: {host:'127.0.0.1', port:0}});
        await s.listen();
        writeFileSync(process.argv[1], 'http://127.0.0.1:' + s.httpServer.address().port);
    """
    with subprocess.Popen(["node", "--input-type=module", "-e", launcher, str(url_file)],
                          cwd=frontend) as server:
        try:
            for _ in range(120):
                if url_file.exists() and url_file.stat().st_size:
                    break
                if server.poll() is not None:
                    raise RuntimeError("Vite exited before listening")
                time.sleep(0.25)
            url = url_file.read_text()
            wait_for_url(url, lambda: server.poll() is None)
            yield url
        finally:
            server.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--trace-dir", type=Path, help="Save a failed loopback fixture trace here")
    args = parser.parse_args()
    frontend = args.frontend.resolve(strict=True)
    package = args.package.resolve(strict=True)
    report = {"platform": platform.machine(), "checks": []}

    def check(name, command, env):
        row = {"name": name, "status": "failed"}
        report["checks"].append(row)
        subprocess.run(command, cwd=frontend, env=env, check=True, timeout=480)
        row["status"] = "passed"

    try:
        if output("dpkg-deb", "-f", str(package), "Package") != "panasms-prototype":
            raise ValueError("Expected the panasms-prototype package")
        report["version"] = output("dpkg-deb", "-f", str(package), "Version")
        report["architecture"] = output("dpkg-deb", "-f", str(package), "Architecture")
        with package.open("rb") as stream:
            report["package_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        report["frontend"] = output("git", "-C", str(frontend), "rev-parse", "HEAD")
        env = os.environ.copy()
        for key in ("PANASMS_E2E_URL", "PANASMS_E2E_USERNAME", "PANASMS_E2E_PASSWORD"):
            env.pop(key, None)
        with tempfile.TemporaryDirectory(prefix="panasms-acceptance-") as directory:
            temp = Path(directory)
            with packaged_server(package, temp, report["version"]) as (url, password):
                login_env = dict(env, PANASMS_E2E_URL=url, PANASMS_E2E_USERNAME="acceptance",
                                 PANASMS_E2E_PASSWORD=password)
                check("local PAM login, authenticated reload and logout",
                      ["npm", "run", "test:e2e", "--", "--reporter=list"], login_env)
            if args.trace_dir:
                env["PANASMS_FIXTURE_TRACE_DIR"] = str(args.trace_dir.resolve())
            with vite(frontend, temp) as url:
                for suite, variable in [("operation-confirmations", "OPERATION_CONFIRMATIONS_TEST_URL"),
                                        ("system-updates", "FRONTEND_TEST_URL")]:
                    check(suite, ["node", f"tests/{suite}-browser.mjs"], dict(env, **{variable: url}))
        report["status"] = "passed"
    finally:
        report.setdefault("status", "failed")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    def interrupted(signum, frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, interrupted)
    main()
