#!/usr/bin/env python3
"""Build an immutable, private candidate. Run as python3 -m ci.candidate."""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from . import contracts as c, licenses, materials
from .contracts import ROOT, require


def run(*args, env=None, timeout=1800, cwd=ROOT):
    subprocess.run(list(map(str, args)), check=True, timeout=timeout, cwd=cwd, env=env)


def git(*args):
    return subprocess.check_output(["git", *args], text=True, cwd=ROOT).strip()


def trusted_checkout(version, event, env):
    commit = git("rev-parse", "--verify", "HEAD")
    c.check_ref(version, commit)
    require(not git("status", "--porcelain", "--untracked-files=all"), "A clean checkout is required")
    require(not git("submodule", "status"), "Unexpected submodules")
    from src.desktop import __version__
    require(version == __version__, "Version differs from packaged code")
    if event == "workflow_dispatch":
        require(env.get("GITHUB_EVENT_NAME") == event and env.get("GITHUB_REPOSITORY") == c.REPOSITORY
                and env.get("GITHUB_SHA") == commit and env.get("GITHUB_REF") == "refs/heads/main"
                and env.get("GITHUB_ACTOR_ID") == str(c.OWNER)
                and env.get("GITHUB_TRIGGERING_ACTOR") == c.REPOSITORY.split("/")[0]
                and env.get("GITHUB_RUN_ID", "").isdigit(), "Expected an owner-dispatched main revision")
    else:
        require(event == "local" and env.get("GITHUB_ACTIONS") != "true", "Unexpected build event")
    return commit


def decoder_source(cache, output):
    """Package corresponding source, unmodified upstream archive and reproducible build recipe."""
    pairs = [(cache / materials.FFMPEG, "cache/" + materials.FFMPEG)]
    for f in ("awdecode.c", "exports.map", "build.sh", "README.md"):
        pairs.append((ROOT / "packaging/decoder" / f, f))
    with output.open("xb") as handle, gzip.GzipFile(filename="", fileobj=handle, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as tar:
            for path, name in pairs:
                entry = tarfile.TarInfo("decoder-source/" + name)
                entry.size = c.safe_file(path).stat().st_size
                entry.mode = 0o755 if name == "build.sh" else 0o644
                with path.open("rb") as source:
                    tar.addfile(entry, source)


def check_sources(working, payload):
    for package in ("desktop", "android_workspace"):
        original = ROOT / "src" / package
        duplicate = payload / "app" / package
        materials.stage.verify_sources(original, duplicate)
        for source in original.rglob("*.py"):
            if "tests" in source.parts or source.name.startswith("test_"):
                continue
            require(git("hash-object", str(source)) == git("rev-parse", "HEAD:" + source.relative_to(ROOT).as_posix()),
                    "Checkout changed during staging")
    require(working.resolve() in payload.resolve().parents, "Unexpected build location")


def build_runtimes(working, cache, version):
    helpers = working / "helpers"
    env = dict(os.environ, OUTDIR=str(helpers), GOPROXY="off", GOTOOLCHAIN="local",
               GOPATH=str(working / "go"), GOCACHE=str(working / "gocache"))
    os.environ.update(env)
    run("sh", "src/usbssh/build.sh")
    licenses.collect(cache, helpers)
    for target in ("linux", "windows"):
        decoder = working / ("decoder-" + target)
        run("bash", "packaging/decoder/build.sh", target, cache, decoder)
        payload = working / target
        run("python3", "-B", "packaging/runtime/stage.py", "--target", target, "--cache", cache / "runtime",
            "--helpers", helpers, "--server", cache / materials.SCRCPY, "--decoder-dir", decoder,
            "--version", version, "--revision", git("rev-parse", "HEAD"), "--output", payload)
        check_sources(working, payload)


def run_tests(working, captures):
    """Only isolated fixtures. Never start a host ADB daemon or a real desktop."""
    env = dict(os.environ, ANDROID_WORKSPACE_OFFLINE="1", ANDROID_WORKSPACE_SYNTHETIC="1",
               PYTHONPATH=str(ROOT / "src") + os.pathsep + str(ROOT), QT_QPA_PLATFORM="offscreen")
    files = [p.name for p in sorted((ROOT / "tests").glob("test_*.py"))]
    legacy = {"test_console.py", "test_layout.py", "test_legacy_install.py", "test_mux_layout.py",
              "test_screen.py", "test_xfce_harness.py"}
    tests = ["tests/" + name for name in files if name not in legacy and not name.startswith("test_ci_")]
    run(working / "linux/python/bin/python3.12", "-B", "-m", "unittest", *tests, env=env)
    run("python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_ci_*.py", env=env)
    exe = working / "linux/bin/android-workspace"
    run(exe, "--self-test", env=env)
    for kind in ("dashboard", "xfce"):
        profiles = {key: value for key, value in c.LINUX.items() if key.startswith(kind + "/")}
        for attempt in range(2):
            try:
                if kind == "xfce":
                    run("bash", "scripts/test_xfce.sh", captures / "xfce", timeout=500)
                else:
                    for profile in profiles:
                        run(exe, "--capture-synthetic", captures / profile, "--size", profile.split("/")[1],
                            timeout=100, env=env)
                c.screenshot_index(captures, profiles)
                break
            except (OSError, ValueError, subprocess.SubprocessError):
                if attempt:
                    raise
                if (captures / kind).exists():
                    shutil.rmtree(captures / kind)
                print("Repeating incomplete synthetic suite in a clean session", flush=True)
    return c.screenshot_index(captures, c.LINUX)


def unpack_debian(package: Path, destination: Path, version: str):
    """Use the real package manager against a new, unprivileged installation root."""
    require(c.VERSION.fullmatch(version), "Invalid package version")
    require(destination.is_absolute() and not destination.exists() and not destination.is_symlink(),
            "Use an empty, private Debian install root")
    destination.mkdir(mode=0o700)
    admin = destination / "var/lib/dpkg"
    admin.mkdir(parents=True)
    (admin / "status").touch()
    # Only a generated control record is expected. Never run maintainer scripts.
    data = subprocess.check_output(["dpkg-deb", "--ctrl-tarfile", str(package)], timeout=30)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        members = [m for m in archive if not (m.isdir() and m.name == ".")]
        require(len(members) == 1 and members[0].isfile() and members[0].name in
                ("control", "./control"), "Unexpected Debian control files")
    run("dpkg", f"--root={destination}", f"--log={admin / 'unpack.log'}",
        "--force-not-root", "--no-triggers", "--unpack", package)
    state = subprocess.check_output(
        ["dpkg-query", f"--admindir={admin}", "-W", "-f=${Status} ${Version}", "android-workspace"],
        text=True, timeout=30,
    )
    require(state == "install ok unpacked " + version.replace("-preview.", "~preview."),
            "The Debian package failed to unpack on a clean installation")
    require(os.access(destination / "usr/bin/android-workspace", os.X_OK), "Missing desktop command")
    print("Clean unprivileged dpkg unpack passed", flush=True)


def validate_packages(assets, version, work):
    packages = {key: assets / filename for key, filename in c.names(version).items()}
    for path in packages.values():
        c.safe_file(path)
    with zipfile.ZipFile(packages["windows-portable"]) as archive:
        require(not archive.testzip(), "Corrupt portable archive")
        for f in archive.namelist():
            if f.startswith("app/") and f.endswith(".py"):
                compile(archive.read(f), f, "exec")
        require(archive.read("AndroidWorkspace.exe")[:2] == b"MZ", "Missing native Windows launcher")
    with packages["windows-installer"].open("rb") as installer:
        require(installer.read(2) == b"MZ", "Invalid installer")
    run("dpkg-deb", "--info", packages["linux-deb"])
    unpack_debian(packages["linux-deb"], work / "deb", version)
    run(work / "deb/usr/lib/android-workspace/bin/android-workspace", "--self-test")
    with tarfile.open(packages["linux-portable"], "r:gz") as portable:
        portable.extractall(work / "portable", filter="data")
    run(work / f"portable/android-workspace-{version}-linux-x86_64/bin/android-workspace", "--self-test")
    # Initialize a separate unprivileged installation. Only the private OSTree
    # repository is used, so no live session or system installation is needed.
    home = work / "flatpak-check"
    repo = home / "repo"
    env = dict(os.environ, FLATPAK_USER_DIR=str(home), XDG_DATA_HOME=str(work / "data"))
    run("flatpak", "--user", "list", "--app", env=env)
    run("flatpak", "build-import-bundle", repo, packages["linux-flatpak"], env=env)
    verify_flatpak_commit(repo, work / "flatpak-commit", version)


def verify_flatpak_commit(repo, original, version):
    branch = "beta" if c.is_preview(version) else "stable"
    ref = repo / "refs/heads/app/io.github.newdarwindev.AndroidWorkspace/x86_64" / branch
    expected = c.safe_file(original, 128).read_text("ascii").strip()
    actual = c.safe_file(ref, 128).read_text("ascii").strip()
    require(c.SHA256.fullmatch(expected) and expected == actual, "Flatpak content changed during import")


def records(output, working, cache, version, revision, event, screenshots):
    packages = c.names(version)
    decoder_source(cache, output / "decoder-source.tar.gz")
    components = {
        "schema": 1, "version": version, "revision": revision,
        "inputs": {name: {"url": url, "sha256": sha} for name, (url, sha) in materials.inputs().items()},
        "go": (working / "helpers/licenses/usbssh/versions.txt").read_text().splitlines(),
        "targets": {},
    }
    for target in ("linux", "windows"):
        payload = working / target
        components["targets"][target] = {
            "notices": (payload / "THIRD_PARTY_NOTICES.txt").read_text().splitlines(),
            "files": c.load(payload / "components.json", 12_000_000)["files"],
        }
    c.save(output / "components.json", components)
    tools = Path("/opt/aw/ubuntu-packages.sha256")
    c.save(output / "build.json", {
        "schema": 1, "version": version, "revision": revision, "repository": c.REPOSITORY,
        "event": event, "created": c.utc(), "run_id": int(os.environ.get("GITHUB_RUN_ID", 0)),
        "actor_id": int(os.environ.get("GITHUB_ACTOR_ID", 0)),
        "toolchain": c.digest(tools) if tools.is_file() else None,
        "windows_signature": "unsigned", "artifacts": packages,
        "payload_manifests": {target: c.digest(working / target / "components.json")
                              for target in ("linux", "windows")},
        "files": [c.file_info(output / p) for p in packages.values()],
        "additional": {name: c.digest(output / name) for name in c.SUPPLEMENTAL if name != "build.json"},
        "synthetic": screenshots,
    })
    (output / "SHA256SUMS").write_text(c.checksum_text(output, [*packages.values(), *c.SUPPLEMENTAL]), "ascii")
    c.verify_candidate(output, version, revision, allow_local=event == "local")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--cache", type=Path, default=Path("/opt/aw/cache"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--local", action="store_true", help="exercise a build locally without release eligibility")
    args = parser.parse_args()
    event = "local" if args.local else "workflow_dispatch"
    revision = trusted_checkout(args.version, event, os.environ)
    cache = args.cache.resolve(strict=True)
    materials.obtain(cache, False)
    out = args.output.resolve()
    require(not out.exists() and ROOT not in out.parents, "Use a new output folder outside the checkout")
    with tempfile.TemporaryDirectory(prefix="workspace-build-") as job:
        working = Path(job)
        os.environ.update(TMPDIR=job, AW_CONTAINER_BUILD="1", GOPROXY="off", GOTOOLCHAIN="local", GOMAXPROCS="4", JOBS="4",
                          PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        build_runtimes(working, cache, args.version)
        screenshots = run_tests(working, working / "synthetic")
        assets = working / "assets"
        for target in ("linux", "windows"):
            run("python3", "-B", f"packaging/{target}/package.py", "--version", args.version,
                "--payload", working / target, "--output", assets,
                env=dict(os.environ, AW_FLATPAK_COMMIT=str(working / "flatpak-commit")))
        validate_packages(assets, args.version, working)
        records(assets, working, cache, args.version, revision, event, screenshots)
        require(not git("status", "--porcelain", "--untracked-files=all"), "Build modified the checkout")
        out.mkdir(mode=0o700, parents=True)
        shutil.move(str(working / "synthetic"), out / "synthetic")
        shutil.move(str(assets), out / "assets")
        print("All five packages verified. Awaiting native and physical-device acceptance.")
        print("Candidate checksum record", c.digest(out / "assets/SHA256SUMS"))


if __name__ == "__main__":
    main()
