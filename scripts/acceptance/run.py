"""Run coordinated release acceptance and write a private JSON report."""

import argparse
import hashlib
import datetime
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile

from release import release_arguments, require, verify_release


HERE = Path(__file__).resolve().parent


def hosted_checks(entry):
    match = re.fullmatch(r"https://github\.com/(PaNasMs/(?:backend|frontend|panasms))/actions/runs/(\d+)", entry["run"])
    require(match, "Unknown package build URL")
    repo, run_id = match.groups()
    tag = entry["tag"]
    command = ["gh", "run", "view", run_id, "--repo", repo]
    if entry["channel"] == "testing":
        attempt = re.fullmatch(r"testing-" + run_id + r"-([1-9]\d*)", tag)
        require(attempt, "Signed Testing tag does not identify a build attempt")
        command += ["--attempt", attempt[1]]
    fields = "workflowName,conclusion,headSha,jobs,attempt,url"
    run = json.loads(subprocess.check_output(command + ["--json", fields], timeout=120))
    source = {"PaNasMs/backend": "backend", "PaNasMs/frontend": "frontend", "PaNasMs/panasms": "build"}[repo]
    require(run["headSha"] == entry["sources"][source]["commit"], "Build SHA differs from signed source")
    require(run["workflowName"] == "Build PaNasMs" and run["conclusion"] == "success", "Build was not successful")
    names = {job["name"].split(" / ")[-1]: job for job in run["jobs"]}
    for arch in ("amd64", "arm64"):
        jobs = [job for name, job in names.items() if name.startswith(f"package ({arch},")]
        require(len(jobs) == 1 and jobs[0]["conclusion"] == "success", f"Missing successful {arch} build")
        passed = {step["name"] for step in jobs[0]["steps"] if step["conclusion"] == "success"}
        require({"Test backend, PAM bindings and race safety", "Test and build frontend",
                 "Build packages and verify their contents"} <= passed, f"Incomplete {arch} checks")
    browser = names.get("Browser acceptance")
    if browser is not None:
        required_step = "Test packaged local login, operation confirmations and system updates"
        require(browser["conclusion"] == "success" and any(
            step["name"] == required_step and step["conclusion"] == "success" for step in browser["steps"]),
            "Hosted browser acceptance did not pass")
    return {"run": entry["run"], "attempt": run["attempt"], "architectures": ["amd64", "arm64"],
            "browserPassed": browser is not None}


def private_report(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as report:
        json.dump(data, report, indent=2)
        report.write("\n")
    os.replace(report.name, path)


def live_environment(file):
    env = os.environ.copy()
    if file:
        path = Path(file).expanduser()
        with path.open() as stream:
            mode = os.fstat(stream.fileno())
            require(stat.S_ISREG(mode.st_mode) and mode.st_uid == os.getuid() and not mode.st_mode & 0o077,
                    "Local-account environment file must be private and owned by the runner")
            for line in stream:
                tokens = shlex.split(line, comments=True)
                if tokens and tokens[0] == "export":
                    tokens = tokens[1:]
                if tokens:
                    name, sep, value = tokens[0].partition("=")
                    require(len(tokens) == 1 and sep and name in {
                        "PANASMS_E2E_URL", "PANASMS_E2E_USERNAME", "PANASMS_E2E_PASSWORD"},
                        "Invalid local-account environment file")
                    env[name] = value
    return env


def runner_digest():
    digest = hashlib.sha256()
    for path in sorted(HERE.iterdir()):
        if path.suffix in (".py", ".sh", ".json", ".mjs"):
            digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def reuse_candidate(report, identity, architecture="amd64"):
    with report.open() as stream:
        mode = os.fstat(stream.fileno())
        require(stat.S_ISREG(mode.st_mode) and mode.st_uid == os.getuid() and not mode.st_mode & 0o022,
                "Untrusted candidate report owner or permissions")
        previous = json.load(stream)
    require(previous.get("runner") == runner_digest(), "Candidate report used a different acceptance suite")
    require(previous.get("status") == "candidate-passed" and previous.get("candidate") == identity,
            "Candidate report does not match this signed release")
    checks = previous["checks"]
    required = ["build", "disposable-vm"]
    if not checks["build"]["details"]["browserPassed"]:
        required.append("browser-fixture")
    require(all(checks[name]["status"] == "passed" for name in required), "Incomplete candidate evidence")
    require(checks["disposable-vm"]["details"]["checks"]["baseline"]["architecture"] == architecture,
            "Candidate VM architecture does not match the site")
    if "pre-install-registry" in checks:
        require(checks["pre-install-registry"]["status"] == "passed", "Missing pre-install registry evidence")
        required.append("pre-install-registry")
    return {name: checks[name] for name in required}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    release_arguments(parser)
    parser.add_argument("--site", type=Path, required=True, help="Local JSON with vm and nas settings")
    parser.add_argument("--report", type=Path, required=True)
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--candidate-only", action="store_true", help="Run the build and VM gate before installation")
    stage.add_argument("--candidate-report", type=Path, help="Reuse a matching private pre-install report")
    args = parser.parse_args()
    if args.candidate_report and args.candidate_report.resolve() == args.report.resolve():
        parser.error("Use a separate output path for the installed report")
    started = datetime.datetime.now(datetime.timezone.utc).isoformat()
    result = {"version": args.version, "backend": args.backend_sha, "started": started,
              "status": "incomplete", "runner": runner_digest(), "checks": {}}
    checks = result["checks"]
    private_report(args.report, result)

    def check(name, run):
        print(f"Running {name}", file=sys.stderr, flush=True)
        try:
            details = run()
            checks[name] = {"status": "passed", "details": details}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            checks[name] = {"status": "failed", "error": str(error)}
        private_report(args.report, result)
        return checks[name].get("details")

    def child(script, params, env=None):
        output = subprocess.run([sys.executable, HERE / script, *params], stdout=subprocess.PIPE,
                                text=True, env=env)
        if output.returncode:
            # Child reports contain individual checks, including successful independent steps.
            try:
                details = json.loads(output.stdout)
            except ValueError:
                details = {"returncode": output.returncode}
            raise ValueError(json.dumps(details))
        return json.loads(output.stdout)

    def site():
        config = json.loads(args.site.read_text())
        for section, required in [("vm", ("pve", "template", "snapshot")), ("nas", ("ssh-target", "frontend"))]:
            require(isinstance(config.get(section), dict) and all(config[section].get(k) for k in required),
                    "Missing " + section + " setting")
        return config

    def signed_candidate():
        require(args.manifest.resolve() == (args.packages / "testing.json").resolve(),
                "The VM and NAS must use the same Testing manifest and detached signature")
        require(Path(str(args.manifest) + ".asc").resolve() == (args.packages / "testing.json.asc").resolve(),
                "Detached signature path differs")
        return verify_release(args)

    # Keep site-specific settings and secret paths out of the evidence.
    try:
        config = site()
    except (OSError, KeyError, TypeError, ValueError) as error:
        result.update(status="failed", error=str(error))
        private_report(args.report, result)
        return 1
    nas, vm = config["nas"], config["vm"]
    release = check("signed-release", signed_candidate)
    if release:
        entry = next(e for e in json.loads(args.manifest.read_text())["releases"] if e["version"] == args.version)
        identity = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        result["candidate"] = identity
        if args.candidate_report:
            reused = check("candidate-report", lambda: reuse_candidate(args.candidate_report, identity, vm.get("arch", "amd64")))
            if reused:
                checks["candidate-report"]["details"] = {"candidate": identity}
                checks.update(reused)
        else:
            hosted = check("build", lambda: hosted_checks(entry))
            clean_env = {k: v for k, v in os.environ.items() if not k.startswith("PANASMS_E2E_")}
            if hosted and not hosted["browserPassed"]:
                def local_browser():
                    core = next(p["file"] for p in entry["packages"]["amd64"] if p["name"] == "panasms-prototype")
                    with tempfile.TemporaryDirectory() as temp:
                        output = Path(temp) / "browser.json"
                        frontend = Path(nas["frontend"])
                        sha = subprocess.check_output(["git", "-C", frontend, "rev-parse", "HEAD"], text=True).strip()
                        require(sha == release["sources"]["frontend"], "Fixture checkout differs from signed frontend")
                        changes = subprocess.check_output(["git", "-C", frontend, "status", "--porcelain"], text=True)
                        require(not changes.strip(), "Fixture checkout has local changes")
                        proc = subprocess.run([sys.executable, HERE / "ci.py", "--frontend", frontend, "--package",
                                               args.packages / core, "--report", output], env=clean_env, stdout=sys.stderr)
                        require(proc.returncode == 0, "Local browser fixture failed")
                        return json.loads(output.read_text())
                check("browser-fixture", local_browser)
            vm_args = ["--signed-dir", args.packages, "--version", args.version]
            for key in ("pve", "template", "snapshot", "baseline-dir", "ssh-config", "arch"):
                if key in vm:
                    vm_args.extend(["--" + key, str(vm[key])])
            check("disposable-vm", lambda: child("vm.py", vm_args, clean_env))
        if args.candidate_only and nas.get("preserve-registry"):
            def registry():
                output = subprocess.check_output(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                    "-o", "ConnectTimeout=10", "--", nas["ssh-target"],
                    "sudo -n sha256sum /var/lib/panasms-modules/registry.json"], text=True, timeout=30)
                digest = output.split()[0]
                require(re.fullmatch(r"[a-f0-9]{64}", digest), "Missing old registry digest")
                return {"target": nas["ssh-target"], "sha256": digest}
            check("pre-install-registry", registry)
        if args.candidate_report and not reused:
            checks["physical-nas"] = {"status": "skipped", "reason": "Candidate evidence failed verification"}
        elif not args.candidate_only:
            nas_args = ["--manifest", args.manifest, "--keyring", args.keyring, "--version", args.version,
                        "--backend-sha", args.backend_sha, "--packages", args.packages,
                        "--ssh-target", nas["ssh-target"], "--frontend", nas["frontend"]]
            if nas.get("listener-url"):
                nas_args.extend(["--listener-url", nas["listener-url"]])

            def physical():
                if args.candidate_report and nas.get("preserve-registry"):
                    before = checks["pre-install-registry"]["details"]
                    require(before["target"] == nas["ssh-target"], "Pre-install registry belongs to another NAS")
                    nas_args.extend(["--registry-sha256", before["sha256"]])
                return child("nas.py", nas_args, live_environment(nas.get("credentials")))
            check("physical-nas", physical)
    result["status"] = "passed" if all(c["status"] == "passed" for c in checks.values()) else "failed"
    if args.candidate_only and result["status"] == "passed":
        result["status"] = "candidate-passed"
    private_report(args.report, result)
    print(f'{result["status"]}: {args.report}')
    return 0 if result["status"] in ("passed", "candidate-passed") else 1


if __name__ == "__main__":
    sys.exit(main())
