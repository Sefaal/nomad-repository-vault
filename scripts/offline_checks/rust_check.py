#!/usr/bin/env python3
"""Rust export offline check: export a tiny Rust 2021 binary project.

Authors a minimal Rust 2021 package with one locally authored path
dependency in a child folder (no crates.io dependencies, no build.rs, no
proc macros), seeds ``Cargo.lock`` offline with
``cargo generate-lockfile --offline`` in a disposable folder, then exports
only the known sources, both ``Cargo.toml`` manifests and the root
``Cargo.lock`` through the shared ``fixture.export_fixture`` path with the
``('Rust', 'Cargo.lock')`` target selected.  The exported source is built
fully offline with

    cargo build --frozen -j 2

using a fresh temporary ``CARGO_HOME`` and the environment-provided
``CARGO_BUILD_TARGET`` / musl linker, and the resulting binary must print
exactly ``42``.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Add the sibling directory to sys.path for importing fixture.py
_FIXTURE_DIR = str(Path(__file__).resolve().parent)
if _FIXTURE_DIR not in sys.path:
    sys.path.insert(0, _FIXTURE_DIR)

from fixture import export_fixture  # noqa: E402

TARGETS = [("Rust", "Cargo.lock")]
BINARY_NAME = "vault-answer"

# Locally authored fixture: tiny Rust 2021 binary + path dependency.
ROOT_MANIFEST = (
    "[package]\n"
    'name = "vault-answer"\n'
    'version = "0.1.0"\n'
    'edition = "2021"\n'
    "\n"
    "[dependencies]\n"
    'answer-core = { path = "answer-core" }\n'
)
LIB_MANIFEST = (
    "[package]\n"
    'name = "answer-core"\n'
    'version = "0.1.0"\n'
    'edition = "2021"\n'
)
LIB_RS = (
    "pub fn answer() -> i32 {\n"
    "    6 * 7\n"
    "}\n"
)
MAIN_RS = (
    "fn main() {\n"
    '    println!("{}", answer_core::answer());\n'
    "}\n"
)
KNOWN_FILES = {
    "Cargo.toml": ROOT_MANIFEST,
    "src/main.rs": MAIN_RS,
    "answer-core/Cargo.toml": LIB_MANIFEST,
    "answer-core/src/lib.rs": LIB_RS,
}


def _run(cmd, cwd=None, env=None, timeout=300):
    """Run a command, return (exit_code, stdout, stderr)."""
    result = subprocess.run(
        cmd, cwd=cwd, env=env, timeout=timeout,
        capture_output=True, text=True,
    )
    return result.returncode, result.stdout, result.stderr


def main() -> int:
    tmp_root = tempfile.mkdtemp(prefix="rust-check-")
    try:
        # 1. Seed: generate the lockfile offline in a disposable folder.
        seed = Path(tmp_root) / "seed"
        for rel, data in KNOWN_FILES.items():
            target = seed / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data)
        code, _out, err = _run(
            ["cargo", "generate-lockfile", "--offline"],
            cwd=str(seed), env=dict(os.environ), timeout=120,
        )
        if code != 0:
            print(f"FAIL: cargo generate-lockfile --offline (exit {code}): {err.strip()}")
            return code
        lock = seed / "Cargo.lock"
        if not lock.is_file():
            print("FAIL: seed did not write Cargo.lock")
            return 1
        lock_text = lock.read_text()
        if "vault-answer" not in lock_text or "answer-core" not in lock_text:
            print("FAIL: Cargo.lock does not list both packages")
            return 1
        print("seed lockfile: ok")

        # 2. Export only the known sources, manifests and the root lockfile.
        files = dict(KNOWN_FILES)
        files["Cargo.lock"] = lock_text
        src = export_fixture(tmp_root, {k: v.encode() for k, v in files.items()}, TARGETS)

        # 4. Build in the verified exported root with a fresh temporary
        #    CARGO_HOME; keep the env-provided musl target and linker.
        target = os.environ.get("CARGO_BUILD_TARGET")
        if not target:
            print("FAIL: CARGO_BUILD_TARGET is not provided by the environment")
            return 1
        if not os.environ.get(f"CARGO_TARGET_{target.upper().replace('-', '_')}_LINKER"):
            print(f"FAIL: linker for {target} is not provided by the environment")
            return 1
        build_env = dict(os.environ)
        build_env["CARGO_HOME"] = str(Path(tmp_root) / "cargo-home-build")
        build_env["CARGO_NET_OFFLINE"] = "true"

        code, _out, err = _run(
            ["cargo", "build", "--frozen", "-j", "2"],
            cwd=str(src), env=build_env, timeout=300,
        )
        if code != 0:
            print(f"FAIL: cargo build --frozen -j 2 (exit {code}): {err.strip()[-400:]}")
            return code
        print("cargo build --frozen: ok")

        binary = src / "target" / target / "debug" / BINARY_NAME
        if not binary.is_file():
            print(f"FAIL: binary missing at target/{target}/debug/{BINARY_NAME}")
            return 1
        code, out, err = _run([str(binary)], env=build_env, timeout=30)
        if code != 0:
            print(f"FAIL: binary exited {code}: {err.strip()}")
            return code
        if out != "42\n":
            print(f"FAIL: expected exactly '42', got {out!r}")
            return 1
        print("binary prints exactly 42")
        print("PASS")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
