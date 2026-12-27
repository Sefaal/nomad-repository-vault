#!/usr/bin/env python3
"""Go export offline check: export a tiny Go module and build it."""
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

from fixture import export_fixture


def _run(cmd, cwd=None, env=None, timeout=120):
    """Run a command, return (exit_code, stdout, stderr)."""
    result = subprocess.run(
        cmd, cwd=cwd, env=env, timeout=timeout,
        capture_output=True, text=True,
    )
    return result.returncode, result.stdout, result.stderr


def main() -> int:
    tmp_root = tempfile.mkdtemp(prefix="go-check-")
    try:
        # Define a tiny Go module with a local subpackage
        files = {
            "go.mod": "module example.com/check\n\ngo 1.21\n",
            "main.go": (
                "package main\n\n"
                "import (\n\t\"fmt\"\n\n\t\"example.com/check/subpkg\"\n)\n\n"
                "func main() {\n\tfmt.Println(subpkg.Value())\n}\n"
            ),
            "subpkg/value.go": "package subpkg\n\nfunc Value() int {\n\treturn 42\n}\n",
        }

        src_dir = export_fixture(tmp_root, {k: v.encode() for k, v in files.items()}, [("Go", "go.mod")])

        # Isolated Go environment
        go_cache = Path(tmp_root) / "go-cache"
        go_path = Path(tmp_root) / "go-path"
        env = dict(os.environ)
        env.update({
            "GOPROXY": "off",
            "GOWORK": "off",
            "CGO_ENABLED": "0",
            "GOTOOLCHAIN": "local",
            "GOCACHE": str(go_cache),
            "GOPATH": str(go_path),
            "GOTELEMETRY": "off",
        })

        # go mod verify
        code, out, err = _run(["go", "mod", "verify"], cwd=str(src_dir), env=env)
        if code != 0:
            print(f"FAIL: go mod verify (exit {code}): {err.strip()}")
            return code
        print(f"go mod verify: {out.strip()}")

        # go build
        exe_path = Path(tmp_root) / "check"
        code, out, err = _run(
            ["go", "build", "-mod=readonly", "-o", str(exe_path), "."],
            cwd=str(src_dir), env=env,
        )
        if code != 0:
            print(f"FAIL: go build (exit {code}): {err.strip()}")
            return code

        # Run the executable and verify output
        code, out, err = _run([str(exe_path)], env=env)
        if code != 0:
            print(f"FAIL: executable exited {code}: {err.strip()}")
            return code
        if out != "42\n":
            print(f"FAIL: expected '42', got {out.strip()!r}")
            return 1

        # Report Go version
        _, version_out, _ = _run(["go", "version"], env=env)
        print(f"Go version: {version_out.strip()}")
        print("PASS")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
