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


# This frontend predates both synthetic browser fixtures. Its Playwright dependencies
# match the first signed frontend that included the local-account suite.
HISTORICAL_HARNESSES = {
    "d7608c2460e05d6fb9167987bb6dbe254c509722": "ef21032d262f814837d8c1decb9a08081dfe437e",
}
SUITES = [("operation-confirmations", "OPERATION_CONFIRMATIONS_TEST_URL"),
          ("system-updates", "FRONTEND_TEST_URL")]


def browser_harness(frontend, revision, temp):
    harness = HISTORICAL_HARNESSES.get(revision)
    if not harness:
        return frontend, revision
    directory = temp / "browser-harness"
    (directory / "tests/e2e").mkdir(parents=True)
    for name in ("package.json", "playwright.config.mjs", "tests/e2e/login.mjs",
                 "tests/e2e/logout.mjs", "tests/e2e/session.spec.mjs"):
        content = subprocess.check_output(["git", "-C", frontend, "show", f"{harness}:{name}"])
        (directory / name).write_bytes(content)
    (directory / "node_modules").symlink_to(frontend / "node_modules", target_is_directory=True)
    return directory, harness


def interrupted(signum, frame):
    raise SystemExit(128 + signum)


def run_check(command, cwd, env, timeout=480, stdout=None):
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=stdout, start_new_session=True) as process:
        try:
            code = process.wait(timeout=timeout)
            if code:
                raise subprocess.CalledProcessError(code, command)
        finally:
            # npm can exit before its test workers. Signal the whole session's
            # original process group even if its leader has already exited.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    process.poll()
                    os.killpg(process.pid, 0)
                    time.sleep(0.05)
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()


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
    member_password = secrets.token_urlsafe(32)
    credentials = temp / "credentials"
    credentials.write_text(f"acceptance:{password}\nmember:{member_password}\n")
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
        yield url, password, member_password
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
        const s = await createServer({
            server: {host:'127.0.0.1', port:0},
            plugins: [{name:'isolate-fixtures', configureServer(server) {
                server.middlewares.use('/api', (_, response) => {
                    response.statusCode = 503;
                    response.end();
                });
            }}],
        });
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

    def check(name, command, cwd, env):
        row = {"name": name, "status": "failed"}
        report["checks"].append(row)
        run_check(command, cwd, env)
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
        for key in ("PANASMS_E2E_URL", "PANASMS_E2E_USERNAME", "PANASMS_E2E_PASSWORD", "PANASMS_MEMBER_PASSWORD"):
            env.pop(key, None)
        with tempfile.TemporaryDirectory(prefix="panasms-acceptance-") as directory:
            temp = Path(directory)
            workspace, harness = browser_harness(frontend, report["frontend"], temp)
            report["login_harness"] = harness
            roles = ["node", str(Path(__file__).with_name("roles.mjs").resolve()), str(frontend)]
            with packaged_server(package, temp, report["version"]) as (url, password, member_password):
                login_env = dict(env, PANASMS_E2E_URL=url, PANASMS_E2E_USERNAME="acceptance",
                                 PANASMS_E2E_PASSWORD=password)
                check("local PAM login, authenticated reload and logout",
                      ["npm", "run", "test:e2e", "--", "--reporter=list"], workspace, login_env)
                if report["frontend"] not in HISTORICAL_HARNESSES:
                    check("PAM member and administrator access",
                          roles + ["pam"],
                          frontend, dict(login_env, PANASMS_MEMBER_PASSWORD=member_password))
            if args.trace_dir:
                env["PANASMS_FIXTURE_TRACE_DIR"] = str(args.trace_dir.resolve())
            if report["frontend"] in HISTORICAL_HARNESSES:
                for suite in ["PAM member and administrator access", "synthetic role, keyboard and contrast matrix",
                              *(name for name, _ in SUITES)]:
                    report["checks"].append({"name": suite, "status": "not-applicable",
                                             "reason": "The locked frontend predates this fixture"})
            else:
                with vite(frontend, temp) as url:
                    check("synthetic role, keyboard and contrast matrix",
                          roles + ["fixture"],
                          frontend, dict(env, FRONTEND_TEST_URL=url))
                    for suite, variable in SUITES:
                        check(suite, ["node", f"tests/{suite}-browser.mjs"], frontend,
                              dict(env, **{variable: url}))
        report["status"] = "passed"
    finally:
        report.setdefault("status", "failed")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    main()
