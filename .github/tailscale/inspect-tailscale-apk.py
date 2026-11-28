"""Inspect the single OpenWrt APK without installing it or running its scripts."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile

import yaml


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE).stdout


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_metadata(metadata, version):
    info = metadata["info"]
    for key, expected in {"name": "tailscale", "version": version, "arch": "x86_64"}.items():
        require(info.get(key) == expected, f"Unexpected APK {key}")
    require(set(info["depends"]) == {"ca-bundle", "kmod-tun", "libc"},
            f"Unexpected APK dependencies: {info['depends']!r}")
    require(not metadata.get("triggers"), "Unexpected APK triggers")
    scripts = metadata["scripts"]
    require(set(scripts) == {"post-install", "post-upgrade", "pre-deinstall"},
            "Unexpected APK lifecycle hooks")
    require(all(isinstance(body, str) and body.startswith("#!/bin/sh")
                for body in scripts.values()), "Unexpected APK lifecycle script format")

    expected = {
        "etc/config/tailscale",
        "etc/init.d/tailscale",
        "usr/sbin/tailscaled",
        "usr/sbin/tailscale",
        "lib/upgrade/keep.d/tailscale",
        "lib/apk/packages/tailscale.list",
        "lib/apk/packages/tailscale.conffiles",
        "lib/apk/packages/tailscale.conffiles_static",
    }
    parents = {str(parent) for name in expected for parent in PurePosixPath(name).parents}
    actual = set()
    directories = set()
    for entry in metadata["paths"]:
        folder = entry.get("name", "") or "."
        require(folder in parents and folder not in directories,
                f"Unexpected APK directory: {folder!r}")
        directories.add(folder)
        for item in entry.get("files") or []:
            name = item["name"]
            path = str(PurePosixPath(folder) / name)
            require("/" not in name and path in expected and path not in actual,
                    f"Unexpected APK file: {path!r}")
            actual.add(path)
    require(actual == expected, f"APK files missing: {expected - actual}")
    return actual


def main():
    lock_path = Path(os.environ["LOCK"])
    lock = json.loads(lock_path.read_text())
    version = f"{lock['tailscale_version']}-r{lock['tailscale_release']}"
    sdk = Path("sdk")
    candidates = sorted((sdk / "bin").rglob("tailscale-*.apk"))
    require(len(candidates) == 1 and candidates[0].name == f"tailscale-{version}.apk",
            f"Expected exactly one tailscale-{version}.apk: {candidates}")
    package = candidates[0]
    apk = sdk / "staging_dir/host/bin/apk"
    dump = run(apk, "adbdump", package)
    metadata = yaml.safe_load(dump)
    expected = inspect_metadata(metadata, version)

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        run(apk, "--allow-untrusted", "extract", "--no-chown", "--destination", root, package)
        payload = {}
        for path in root.rglob("*"):
            mode = path.lstat().st_mode
            require(not mode & (stat.S_ISUID | stat.S_ISGID), f"Privileged mode: {path}")
            if not stat.S_ISDIR(mode):
                payload[path.relative_to(root).as_posix()] = mode
        require(payload.keys() == expected, "Extracted APK payload differs from the allowlist")
        cli = root / "usr/sbin/tailscale"
        require(stat.S_ISLNK(payload["usr/sbin/tailscale"]) and os.readlink(cli) == "tailscaled",
                "Unexpected tailscale symlink")
        for path in expected - {"usr/sbin/tailscale"}:
            require(stat.S_ISREG(payload[path]), f"Expected regular file: {path}")
        for path in ("usr/sbin/tailscaled", "etc/init.d/tailscale"):
            require(payload[path] & stat.S_IXUSR, f"File is not executable: {path}")
        for name, source in {
            "etc/init.d/tailscale": "tailscale.init",
            "etc/config/tailscale": "tailscale.conf",
        }.items():
            require((root / name).read_bytes() ==
                    (Path("pinned-packages/net/tailscale/files") / source).read_bytes(),
                    f"Unexpected installed file contents: {name}")

        keep_file = root / "lib/upgrade/keep.d/tailscale"
        require(keep_file.read_bytes() == b"/etc/tailscale/\n",
                "Unexpected sysupgrade keep-list contents")

        binary = root / "usr/sbin/tailscaled"
        elf = run("readelf", "-W", "-h", "-l", "-d", binary)
        require(re.search(r"(?m)^\s*Class:\s+ELF64$", elf)
                and re.search(r"(?m)^\s*Machine:\s+Advanced Micro Devices X86-64$", elf),
                "Expected an x86-64 ELF64 binary")
        require("Requesting program interpreter: /lib/ld-musl-x86_64.so.1]" in elf,
                "Expected OpenWrt x86-64 musl interpreter")
        minor = lock["go_version"].rsplit(".", 1)[0]
        go = sorted(sdk.glob(f"staging_dir/*/lib/go-{minor}/bin/go"))
        require(len(go) == 1, f"Expected one staged Go compiler: {go}")
        os.environ["GOTOOLCHAIN"] = "local"
        require(run(go[0], "version").strip() == f"go version go{lock['go_version']} linux/amd64",
                "Unexpected staged Go version")
        build_info = run(go[0], "version", "-m", binary)
        require(build_info.splitlines()[0].split()[-1] == "go" + lock["go_version"]
                and re.search(r"(?m)^\s*path\s+tailscale\.com/cmd/tailscaled$", build_info),
                "Unexpected Go build info")
        require(lock["tailscale_version"].encode() + b"-" +
                str(lock["tailscale_release"]).encode() + b" (OpenWrt)" in binary.read_bytes(),
                "Missing OpenWrt version stamp")

    output = Path("output")
    output.mkdir()
    shutil.copyfile(package, output / package.name)
    (output / "apk-metadata.txt").write_text(dump)
    (output / "elf-and-go-buildinfo.txt").write_text(elf + "\n" + build_info)
    shutil.copyfile(lock_path, output / lock_path.name)
    for name in ("sha256sums", "sha256sums.asc", "feeds.buildinfo", "version.buildinfo",
                 "signature-status.txt", "tailscale-tag.txt", "recipe-changes.patch"):
        shutil.copyfile(Path("verified") / name, output / ("openwrt-" + name if name.startswith("sha256") else name))
    provenance = {
        "apk": {"name": package.name, "sha256": sha256(output / package.name)},
        "lock_sha256": sha256(lock_path),
        "materials": lock,
        "build": {key: os.environ[key] for key in (
            "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_WORKFLOW_REF",
            "GITHUB_WORKFLOW_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT",
            "GITHUB_SERVER_URL", "RUNNER_OS", "RUNNER_ARCH",
        )},
        "runner_image": os.environ.get("ImageVersion"),
        "upx": False,
    }
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")


if __name__ == "__main__":
    main()
