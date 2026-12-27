#!/usr/bin/env python3
"""Run the trusted offline checks with one opt-in command.

Usage:
    python3 -IB scripts/offline_checks/run_checks.py            # all five
    python3 -IB scripts/offline_checks/run_checks.py fixture go # subset

Names are a fixed allowlist mapped to sibling scripts in this directory;
nothing arbitrary is ever executed.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CHECKS = {
    "fixture": "fixture.py",
    "go": "go_check.py",
    "npm": "npm_check.py",
    "rust": "rust_check.py",
    "python": "python_check.py",
}
ORDER = list(CHECKS)
TIMEOUT = 600
DIAG_MAX = 300


def _tail(text):
    text = (text or "").strip()
    return text[-DIAG_MAX:] if len(text) > DIAG_MAX else text


def _name(value):
    if value not in CHECKS:
        raise argparse.ArgumentTypeError(
            f"unknown check {value!r}; expected one of: {', '.join(ORDER)}")
    return value


def _run_check(name):
    script = HERE / CHECKS[name]
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"offline-{name}-") as scratch:
        env = dict(os.environ)
        env["HOME"] = scratch
        env["TMPDIR"] = scratch
        env["CARGO_HOME"] = str(Path(scratch) / "cargo-home")
        try:
            proc = subprocess.run(
                [sys.executable, "-IB", str(script)],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return False, time.monotonic() - started, f"timed out after {TIMEOUT}s"
        except (OSError, ValueError) as exc:
            return False, time.monotonic() - started, f"launch error: {_tail(str(exc))}"
    elapsed = time.monotonic() - started
    if proc.returncode != 0:
        detail = _tail(proc.stderr or proc.stdout)
        reason = f"exit {proc.returncode}"
        if detail:
            reason += f": {detail}"
        return False, elapsed, reason
    if not any(line.strip() == "PASS" for line in proc.stdout.splitlines()):
        return False, elapsed, "missing standalone PASS line"
    return True, elapsed, None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the offline checks; with no names, run all five.")
    parser.add_argument(
        "names", nargs="*", type=_name,
        help=f"checks to run in order ({', '.join(ORDER)}); default: all")
    args = parser.parse_args(argv)
    if len(set(args.names)) != len(args.names):
        parser.error("duplicate check names are not allowed")
    selected = ORDER if not args.names else args.names
    failed = []
    for name in selected:
        ok, elapsed, reason = _run_check(name)
        status = "PASS" if ok else "FAIL"
        line = f"{status} {name} ({elapsed:.1f}s)"
        if reason:
            line += f": {reason}"
        print(line)
        if not ok:
            failed.append(name)
    if failed:
        print(f"RESULT FAIL: {len(failed)}/{len(selected)} failed: {', '.join(failed)}")
        return 1
    print(f"RESULT PASS: {len(selected)}/{len(selected)} passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
