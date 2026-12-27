#!/usr/bin/env python3
"""Python export offline check: export a tiny wheel-only project, install its
local dependency from a built wheel with no index, and run it offline.

Positive: pip installs the locally-built ``localmath`` wheel from an offline
wheelhouse (``--no-index`` / binary-only) and ``py/main.py`` prints ``42``.
Negative: the identical install fails when the wheelhouse is empty.
"""
import base64
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

# Add the sibling directory to sys.path for importing fixture.py
_FIXTURE_DIR = str(Path(__file__).resolve().parent)
if _FIXTURE_DIR not in sys.path:
    sys.path.insert(0, _FIXTURE_DIR)

from fixture import export_fixture

PKG_NAME = "localmath"
PKG_VERSION = "0.1"
TAG = "py3-none-any"
WHEEL_NAME = f"{PKG_NAME}-{PKG_VERSION}-{TAG}.whl"
DIST_INFO = f"{PKG_NAME}-{PKG_VERSION}.dist-info"


def _run(cmd, cwd=None, env=None, timeout=120):
    """Run a command, return (exit_code, stdout, stderr)."""
    result = subprocess.run(
        cmd, cwd=cwd, env=env, timeout=timeout,
        capture_output=True, text=True,
    )
    return result.returncode, result.stdout, result.stderr


def _b64url_sha256(data: bytes) -> str:
    """Return the RECORD-style ``sha256`` digest (url-safe, no padding)."""
    digest = hashlib.sha256(data).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _build_wheel() -> bytes:
    """Build the ``localmath`` wheel entirely in memory and return its bytes."""
    init = b"answer = 42\n"
    metadata = (
        "Metadata-Version: 2.1\n"
        f"Name: {PKG_NAME}\n"
        f"Version: {PKG_VERSION}\n"
        "Summary: Offline test dependency\n"
    ).encode("utf-8")
    wheel_meta = (
        "Wheel-Version: 1.0\n"
        "Generator: local\n"
        "Root-Is-Purelib: true\n"
        f"Tag: {TAG}\n"
    ).encode("utf-8")

    entries = {
        f"{PKG_NAME}/__init__.py": init,
        f"{DIST_INFO}/METADATA": metadata,
        f"{DIST_INFO}/WHEEL": wheel_meta,
    }
    record_lines = [
        f"{name},sha256={_b64url_sha256(data)},{len(data)}"
        for name, data in entries.items()
    ]
    record_lines.append(f"{DIST_INFO}/RECORD,,")
    record = ("\n".join(record_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
        z.writestr(f"{DIST_INFO}/RECORD", record)
    return buf.getvalue()


def _resolve_pip_wheel() -> str:
    """Locate the offline pip wheel used to run ``python -m pip``."""
    wheel = os.environ.get("PIP_WHEEL")
    if wheel and os.path.exists(wheel):
        return wheel
    kit = os.environ.get("KIT")
    if kit:
        candidates = sorted(Path(kit).glob("pip-*-none-any.whl"))
        if candidates:
            return str(candidates[0])
    return ""


def main() -> int:
    tmp_root = Path(tempfile.mkdtemp(prefix="python-check-"))
    try:
        # Define a tiny wheel-only Python project
        files = {
            "py/requirements.txt": "localmath==0.1\n",
            "py/main.py": "from localmath import answer\nprint(answer)\n",
        }

        # Export the fixture (None = export all discovered projects)
        src_dir = export_fixture(tmp_root, {k: v.encode() for k, v in files.items()},
                                 [("Python", "py/requirements.txt")])
        req = src_dir / "py" / "requirements.txt"
        app = src_dir / "py" / "main.py"
        if not req.exists() or not app.exists():
            print("FAIL: py/requirements.txt and py/main.py not found in exported source")
            return 1

        # Build the offline wheel plus a matching (empty) wheelhouse
        wheelhouse = tmp_root / "wheelhouse"
        wheelhouse.mkdir()
        (wheelhouse / WHEEL_NAME).write_bytes(_build_wheel())
        wheelhouse_empty = tmp_root / "wheelhouse_empty"
        wheelhouse_empty.mkdir()

        pip_wheel = _resolve_pip_wheel()
        if not pip_wheel:
            print("FAIL: PIP_WHEEL is not set and no pip wheel was found in KIT")
            return 1

        base_env = dict(os.environ)
        base_env.update({
            "PIP_NO_INDEX": "1",
            "PIP_NO_CACHE_DIR": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        })
        install_args = [
            sys.executable, "-B", "-m", "pip", "install",
            "--no-index", "--only-binary=:all:", "--ignore-installed", "--no-compile", "--no-cache-dir",
            "-r", str(req),
        ]

        # --- Positive: install the local wheel offline, then run the app ---
        site_dir = tmp_root / "site"
        env_pos = dict(base_env)
        env_pos["PYTHONPATH"] = pip_wheel
        code, out, err = _run(
            install_args + [f"--find-links={wheelhouse}", f"--target={site_dir}"],
            env=env_pos,
        )
        if code != 0:
            print(f"FAIL: offline pip install (exit {code})")
            print(out)
            print(err)
            return 1
        print("offline pip install: OK")

        if not (site_dir / PKG_NAME / "__init__.py").exists():
            print("FAIL: localmath was not installed into the target directory")
            return 1

        env_app = dict(base_env)
        env_app["PYTHONPATH"] = str(site_dir)
        code, out, err = _run([sys.executable, "-B", str(app)], cwd=app.parent, env=env_app)
        if code != 0:
            print(f"FAIL: app exited {code}: {err.strip()}")
            return code
        if out.strip() != "42":
            print(f"FAIL: expected '42', got {out.strip()!r}")
            return 1
        print(f"app output: {out.strip()}")

        # --- Negative: identical install, but from an empty wheelhouse ---
        env_neg = dict(base_env)
        env_neg["PYTHONPATH"] = pip_wheel
        code, out, err = _run(
            install_args + [f"--find-links={wheelhouse_empty}",
                           f"--target={tmp_root / 'site_empty'}"],
            env=env_neg,
        )
        if code == 0:
            print("FAIL: pip install succeeded with an empty wheelhouse (expected failure)")
            return 1
        if "No matching distribution found for localmath" not in err:
            raise RuntimeError(err)
        print("empty wheelhouse install correctly failed (offline, as expected)")

        # Report toolchain versions
        _, version_out, _ = _run([sys.executable, "--version"], env=base_env)
        print(f"Python: {version_out.strip()}")
        _, pip_ver, _ = _run(
            [sys.executable, "-B", "-m", "pip", "--version"], env=env_pos,
        )
        print(f"pip: {pip_ver.strip()}")
        print("PASS")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
