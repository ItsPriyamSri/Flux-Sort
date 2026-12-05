#!/usr/bin/env python3
"""Build a host-native Flutter bundle with a self-contained Python engine."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import queue
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
HOSTS = {"Linux": "linux", "Windows": "windows", "Darwin": "macos"}
ENGINE_VERSION = "3.0.0"


def run(argv: list[str], cwd: Path = ROOT) -> None:
    # Rendering is for diagnostics only; arguments are never passed to a shell.
    print("+ " + shlex.join(str(arg) for arg in argv), flush=True)
    subprocess.run([str(arg) for arg in argv], cwd=cwd, check=True)


def rooted(value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else ROOT / path).resolve()


def smoke_test(executable: Path) -> None:
    """Verify the frozen engine works without a checkout or installed Python."""
    with tempfile.TemporaryDirectory(prefix="fluxsort-smoke-") as directory:
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "FLUXSORT_ROOT", "FLUXSORT_PYTHON"):
            env.pop(key, None)
        token = secrets.token_hex(32)
        env.update(FLUXSORT_TOKEN=token, FLUXSORT_CONFIG_DIR=directory)
        with tempfile.TemporaryFile(mode="w+b") as errors:
            child = subprocess.Popen(
                [str(executable)], cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                text=True,
            )
            lines: queue.Queue[str] = queue.Queue()
            reader = threading.Thread(
                target=lambda: lines.put(child.stdout.readline()), daemon=True,
            )
            reader.start()
            try:
                ready = json.loads(lines.get(timeout=30))
                port = ready.get("port")
                if type(port) is not int or not 1 <= port <= 65535:
                    raise RuntimeError("Engine returned an invalid loopback port")
                if ready.get("version") != ENGINE_VERSION:
                    raise RuntimeError("Engine returned an incompatible version")
                url = f"http://127.0.0.1:{port}/api/desktop/health"
                # Never send local authentication via a configured HTTP proxy.
                client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                try:
                    with client.open(url, timeout=10):
                        raise RuntimeError("Engine accepted an unauthenticated request")
                except urllib.error.HTTPError as error:
                    if error.code != 401:
                        raise
                request = urllib.request.Request(
                    url, headers={"Authorization": f"Bearer {token}"},
                )
                with client.open(request, timeout=10) as response:
                    health = json.load(response)
                if health != {"status": "ok", "version": ENGINE_VERSION}:
                    raise RuntimeError("Engine health check failed")
                def api(route, payload=None):
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/desktop/{route}",
                        data=json.dumps(payload).encode() if payload is not None else None,
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    )
                    with client.open(request, timeout=15) as response:
                        return json.load(response)

                def finished(job):
                    deadline = time.monotonic() + 30
                    while job["status"] == "running":
                        if time.monotonic() >= deadline:
                            raise RuntimeError("Frozen engine operation timed out")
                        time.sleep(0.05)
                        job = api(f"jobs/{job['id']}")
                    if job["status"] != "completed":
                        raise RuntimeError(f"Frozen engine operation failed: {job.get('error')}")
                    return job["result"]

                root = Path(directory) / "files"
                root.mkdir()
                source = root / "notes.txt"
                source.write_text("Disposable packaging verification", encoding="utf-8")
                plan = finished(api("scans", {"directory": str(root)}))
                if plan["summary"]["move"] != 1 or not source.exists():
                    raise RuntimeError("Frozen preview changed a file or omitted its move")
                batch = finished(api(f"plans/{plan['id']}/execute", {
                    "revision": plan["revision"], "idempotency_key": "packaging-apply",
                }))
                destination = root / "Documents" / "notes.txt"
                if batch["successful_moves"] != 1 or source.exists() or not destination.is_file():
                    raise RuntimeError("Frozen apply did not move the approved file")
                preview = api(f"history/{batch['id']}/preview-undo", {"directory": str(root)})
                if len(preview["ready"]) != 1:
                    raise RuntimeError("Frozen undo preflight did not verify the moved file")
                undone = finished(api(f"history/{batch['id']}/undo", {
                    "directory": str(root), "idempotency_key": "packaging-undo",
                }))
                if (undone["successful_undos"] != 1 or destination.exists()
                        or source.read_text(encoding="utf-8") != "Disposable packaging verification"):
                    raise RuntimeError("Frozen undo did not restore the original file")
                child.stdin.close()
                if child.wait(timeout=15) != 0:
                    raise RuntimeError("Engine did not shut down cleanly")
            except Exception as error:
                errors.seek(0)
                detail = errors.read(8192).decode("utf-8", errors="replace")
                detail = detail.replace(token, "[redacted]")
                raise RuntimeError(f"Frozen engine smoke test failed: {error}\n{detail}") from error
            finally:
                if not child.stdin.closed:
                    child.stdin.close()
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
                reader.join(timeout=2)
                child.stdout.close()
    print("Frozen engine auth, scan, preview, apply, undo, and stdin shutdown passed.")


def freeze_engine(work: Path) -> Path:
    run([
        sys.executable, "-m", "PyInstaller", "--onedir", "--name", "fluxsort-engine",
        "--distpath", str(work / "dist"), "--workpath", str(work / "pyinstaller"),
        "--specpath", str(work), "--paths", str(ROOT),
        # Uvicorn selects these modules dynamically at runtime.
        "--collect-submodules", "uvicorn",
        # Legacy AI remains installable but is not part of the desktop engine.
        "--exclude-module", "google.generativeai",
        str(ROOT / "scripts" / "engine_entry.py"),
    ])
    return work / "dist" / "fluxsort-engine"


def flutter_release(host: str) -> Path:
    if host == "linux":
        candidates = list((DESKTOP / "build" / "linux").glob("*/release/bundle"))
        candidates = [path for path in candidates if (path / "fluxsort").is_file()]
    elif host == "windows":
        candidates = list((DESKTOP / "build" / "windows").glob("*/runner/Release"))
        candidates = [path for path in candidates if (path / "fluxsort.exe").is_file()]
    else:
        candidates = [DESKTOP / "build" / "macos" / "Build" / "Products" / "Release" / "fluxsort.app"]
        candidates = [path for path in candidates if path.is_dir()]
    if len(candidates) != 1:
        raise RuntimeError(f"Expected one {host} Flutter release, found: {candidates}")
    return candidates[0]


def archive_bundle(bundle: Path, host: str) -> Path:
    # Exclusive creation prevents overwriting an existing artifact. Tar retains
    # POSIX permissions and macOS framework symlinks; Windows gets a portable zip.
    if host == "windows":
        archive = bundle.with_suffix(".zip")
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as target:
            for path in sorted(bundle.rglob("*")):
                target.write(path, path.relative_to(bundle.parent))
    else:
        archive = bundle.with_suffix(".tar.gz")
        with tarfile.open(archive, "x:gz", dereference=False) as target:
            target.add(bundle, arcname=bundle.name)
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=tuple(HOSTS.values()),
                        help="Native host only; defaults to the current OS")
    parser.add_argument("--engine-only", action="store_true",
                        help="Freeze, smoke-test, and archive only the Python sidecar")
    parser.add_argument("--output-dir", default="dist/desktop",
                        help="Artifact parent directory (relative paths use the repository root)")
    parser.add_argument("--work-dir", default="build/desktop",
                        help="Parent for isolated temporary PyInstaller work directories")
    parser.add_argument("--flutter", default="flutter", help="Flutter executable path or command")
    args = parser.parse_args()
    host = HOSTS.get(platform.system())
    if host is None:
        parser.error("Only Linux, Windows, and macOS hosts are supported")
    if args.platform is not None and args.platform != host:
        parser.error("Cross-compilation is unsupported; build on the target OS")
    output = rooted(args.output_dir)
    work_parent = rooted(args.work_dir)
    output.mkdir(parents=True, exist_ok=True)
    work_parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="engine-", dir=work_parent) as temporary:
            sidecar = freeze_engine(Path(temporary))
            binary = "fluxsort-engine.exe" if host == "windows" else "fluxsort-engine"
            smoke_test(sidecar / binary)
            release = None
            if not args.engine_only:
                flutter = shutil.which(args.flutter)
                if flutter is None:
                    raise RuntimeError("Flutter was not found; install Flutter or use --flutter PATH")
                run([flutter, "pub", "get"], DESKTOP)
                run([flutter, "build", host, "--release"], DESKTOP)
                release = flutter_release(host)
            kind = "engine" if args.engine_only else "desktop"
            # A fresh directory on every run: never delete or merge user output.
            bundle = Path(tempfile.mkdtemp(
                prefix=f"fluxsort-{kind}-{host}-{platform.machine().lower()}-", dir=output,
            ))
            if args.engine_only:
                destination = bundle / "sidecar"
            elif host == "macos":
                app = bundle / "fluxsort.app"
                shutil.copytree(release, app, symlinks=True)
                destination = app / "Contents" / "Resources" / "sidecar"
            else:
                shutil.copytree(release, bundle, dirs_exist_ok=True, symlinks=True)
                destination = bundle / "sidecar"
            # Copy the ENTIRE onedir output, including _internal and runtime libs.
            shutil.copytree(sidecar, destination, symlinks=True)
            if host == "macos" and not args.engine_only:
                # Inserting the engine invalidates Flutter's original signature.
                # Ad-hoc signing permits local testing, not trusted distribution.
                run(["codesign", "--force", "--deep", "--sign", "-", str(app)])
            smoke_test(destination / binary)
            archive = archive_bundle(bundle, host)
            print(f"Bundle: {bundle}\nArchive: {archive}")
        return 0
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Build failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
