#!/usr/bin/env python3
"""npm export offline check: export a package with a local file: dependency.

Exports a minimal npm project — one local ``file:`` dependency and a build
script that must compute the expected result (42) — through the shared
``fixture.export_fixture`` path, selecting the ``web/package-lock.json``
npm project.  The exported ``web/`` folder is then verified fully offline:

    npm ci --offline --ignore-scripts --no-audit --no-fund
    npm run build

No registry packages are used and nothing is installed globally; each npm
invocation gets a fresh HOME and cache under the run's scratch directory.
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

TARGETS = [("npm", "web/package-lock.json")]


def _run(cmd, cwd=None, env=None, timeout=180):
    """Run a command, return (exit_code, stdout, stderr)."""
    result = subprocess.run(
        cmd, cwd=cwd, env=env, timeout=timeout,
        capture_output=True, text=True,
    )
    return result.returncode, result.stdout, result.stderr


def _npm_env(tmp_root, name):
    """Isolated npm environment with a fresh HOME and cache under *tmp_root*."""
    home = Path(tmp_root) / f"home-{name}"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "npm_config_cache": str(Path(tmp_root) / f"cache-{name}"),
        "npm_config_offline": "true",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_update_notifier": "false",
    })
    return env


def main() -> int:
    tmp_root = tempfile.mkdtemp(prefix="npm-check-")
    try:
        package_json = (
            "{\n"
            '  "name": "check",\n'
            '  "version": "1.0.0",\n'
            '  "private": true,\n'
            '  "scripts": {\n'
            '    "build": "node build.js"\n'
            "  },\n"
            '  "dependencies": {\n'
            '    "local-math": "file:./lib/local-math"\n'
            "  }\n"
            "}\n"
        )
        lib_package_json = (
            "{\n"
            '  "name": "local-math",\n'
            '  "version": "1.0.0",\n'
            '  "main": "index.js"\n'
            "}\n"
        )
        lib_index_js = (
            '"use strict";\n'
            "\n"
            "module.exports = {\n"
            "  answer() {\n"
            "    return 6 * 7;\n"
            "  },\n"
            "};\n"
        )
        build_js = (
            '"use strict";\n'
            'const fs = require("node:fs");\n'
            'const { answer } = require("local-math");\n'
            "\n"
            "const value = answer();\n"
            "if (value !== 42) {\n"
            "  console.error(`FAIL: expected 42, got ${value}`);\n"
            "  process.exit(1);\n"
            "}\n"
            'fs.mkdirSync("dist", { recursive: true });\n'
            'fs.writeFileSync("dist/result.txt", `${value}\\n`);\n'
            'console.log("build ok");\n'
        )
        known = {
            "web/package.json": package_json,
            "web/lib/local-math/package.json": lib_package_json,
            "web/lib/local-math/index.js": lib_index_js,
            "web/build.js": build_js,
        }

        # Seed: generate the package lock offline against the local file:
        # dependency only, then include the generated lock in the fixture.
        seed_root = Path(tmp_root) / "seed"
        for rel, data in known.items():
            target = seed_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data)
        seed_web = seed_root / "web"
        seed_env = _npm_env(tmp_root, "seed")
        code, _out, err = _run(
            ["npm", "install", "--package-lock-only", "--offline",
             "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=str(seed_web), env=seed_env,
        )
        if code != 0:
            print(f"FAIL: seed lockfile generation (exit {code}): {err.strip()}")
            return code
        lockfile = seed_web / "package-lock.json"
        if not lockfile.is_file():
            print("FAIL: npm did not write web/package-lock.json")
            return 1
        print(f"seed lockfile: {lockfile}")

        files = dict(known)
        files["web/package-lock.json"] = lockfile.read_text()

        # Export the fixture with the npm project selected.
        src = export_fixture(tmp_root, {k: v.encode() for k, v in files.items()}, TARGETS)
        web_dir = src / "web"

        # Offline install of the exported package with a fresh cache.
        build_env = _npm_env(tmp_root, "ci")
        code, _out, err = _run(
            ["npm", "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=str(web_dir), env=build_env,
        )
        if code != 0:
            print(f"FAIL: npm ci --offline (exit {code}): {err.strip()}")
            return code
        print("npm ci --offline: ok")

        code, out, err = _run(["npm", "run", "build"], cwd=str(web_dir), env=build_env)
        if code != 0:
            print(f"FAIL: npm run build (exit {code}): {err.strip()}")
            return code
        if "build ok" not in out:
            print(f"FAIL: build output missing 'build ok': {out.strip()!r}")
            return 1

        # The real JS build must have imported the local library and produced 42.
        result = (web_dir / "dist" / "result.txt").read_text()
        if result != "42\n":
            print(f"FAIL: expected dist/result.txt == '42\\n', got {result!r}")
            return 1
        print("dist/result.txt: 42")

        _, node_out, _ = _run(["node", "--version"], env=build_env)
        _, npm_out, _ = _run(["npm", "--version"], env=build_env)
        print(f"node: {node_out.strip()}  npm: {npm_out.strip()}")
        print("PASS")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
