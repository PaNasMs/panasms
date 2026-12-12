"""Verify the signed release and derive installed-file digests from its packages."""

import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile

from nas_host import PRODUCT_DIRECTORIES, check_interpreter, check_payload_path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def release_arguments(parser):
    parser.add_argument("--manifest", type=Path, required=True,
                        help="Signed channel JSON with its detached .asc alongside")
    parser.add_argument("--keyring", type=Path, required=True,
                        help="Trusted PaNasMs update keyring from the backend checkout")
    parser.add_argument("--version", required=True)
    parser.add_argument("--backend-sha", required=True)
    parser.add_argument("--packages", type=Path, required=True,
                        help="Directory containing the downloaded release .deb files")


def package_binaries(package, paths):
    result = {}
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", package], stdout=subprocess.PIPE) as process:
        with process.stdout, tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            for member in archive:
                path = Path("/") / member.name
                if not any(path.is_relative_to(directory) for directory in PRODUCT_DIRECTORIES):
                    continue
                check_payload_path(path)
                expected_binary = str(path) in paths
                if expected_binary:
                    require(member.isfile() and str(path) not in result, "Invalid binary entry: " + str(path))
                if not member.isfile():
                    continue
                with archive.extractfile(member) as binary:
                    prefix = binary.read(256)
                    check_interpreter(path, prefix)
                    if expected_binary:
                        require(prefix.startswith(b"\x7fELF"), "Expected ELF: " + str(path))
                        digest = hashlib.sha256(prefix)
                        for block in iter(lambda: binary.read(1 << 20), b""):
                            digest.update(block)
                        result[str(path)] = digest.hexdigest()
        require(process.wait() == 0, "Failed to read " + package.name)
    require(result.keys() == paths, "Missing native binaries in " + package.name)
    return result


def verify_release(args):
    manifest = args.manifest.resolve()
    subprocess.run(["gpgv", "--keyring", args.keyring.resolve(), str(manifest) + ".asc", manifest],
                   check=True)
    channel = json.loads(manifest.read_bytes())
    require(channel["channel"] in {"testing", "stable"}, "Unknown update channel")
    expires = datetime.datetime.fromisoformat(channel["expiresAt"].replace("Z", "+00:00"))
    require(expires > datetime.datetime.now(datetime.timezone.utc), "Signed channel has expired")
    matches = [entry for entry in channel["releases"] if entry["version"] == args.version]
    require(len(matches) == 1, "Expected one signed release matching the requested version")
    entry = matches[0]
    sources = {key: value["commit"] for key, value in entry["sources"].items()}
    require(all(re.fullmatch(r"[a-f0-9]{40}", sha) for sha in sources.values())
            and {"build", "backend", "frontend", "files", "terminal"} <= sources.keys(),
            "Signed source provenance incomplete")
    require(sources["backend"] == args.backend_sha, "Signed backend differs from requested commit")
    require(entry["channel"] == channel["channel"], "Release channel mismatch")
    core = {"/usr/lib/panasms/panasms-" + name for name in
            ("admin", "agent", "core", "system-helper", "package-hook", "updater")}
    binaries = {}
    for arch in ("amd64", "arm64"):
        packages = entry["packages"][arch]
        expected = ["panasms-prototype"] + (["panasms-cooling"] if arch == "arm64" else [])
        require(sorted(item["name"] for item in packages) == sorted(expected),
                "Incorrect package set for " + arch)
        binaries[arch] = {}
        for item in packages:
            filename = item["file"]
            require(filename == Path(filename).name and filename.endswith(".deb"), "Invalid filename")
            path = args.packages / filename
            require(item["architecture"] == arch and item["version"] == args.version,
                    "Manifest metadata mismatch for " + filename)
            require(path.stat().st_size == item["size"], "Size mismatch: " + filename)
            with path.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            require(checksum == item["sha256"], "Digest mismatch: " + filename)
            for field, value in [("Package", item["name"]), ("Version", args.version), ("Architecture", arch)]:
                actual = subprocess.check_output(["dpkg-deb", "-f", path, field], text=True).strip()
                require(actual == value, field + " mismatch: " + filename)
            paths = core if item["name"] == "panasms-prototype" else {"/usr/lib/panasms-cooling/panasms-cooling"}
            binaries[arch].update(package_binaries(path, paths))
    return {"version": args.version, "sources": sources, "binaries": binaries,
            "channel": channel["channel"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    release_arguments(parser)
    print(json.dumps(verify_release(parser.parse_args())))
