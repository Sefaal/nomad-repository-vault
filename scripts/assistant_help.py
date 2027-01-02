"""Troubleshoot common offline-build issues with safe, fixed guidance.

This module exposes a single pure, standard-library-only helper::

    troubleshooting() -> list[tuple[str, str]]

``troubleshooting`` returns an *ordered* list of ``(symptom, next_step)``
plain-text pairs that help a beginner identify and safely resolve the most
common problems encountered when preparing or testing an offline build
package on a separate, isolated machine.

The function is pure: it performs no I/O, executes nothing, downloads
nothing, and never interpolates caller text into any command string.
Every string is fixed, human-written guidance.
"""

__all__ = ['troubleshooting']


def troubleshooting():
    """Return a fixed list of ``(symptom, next_step)`` troubleshooting pairs.

    Each element is a pair of plain-text strings: the first names the
    symptom and the second gives a specific, brief, safe next step.
    The list is deterministic, covers the common offline-build issues,
    and is validated inline for unique nonempty entries before returning.
    """
    out = [
        (
            "Missing packages",
            "Check BUILD-OFFLINE.txt and the requirements list for which "
            "packages are absent. If you are still online, run the "
            "preparation helper documented in the package to save them "
            "locally. If you are offline you cannot fetch new packages; "
            "note which ones are missing, keep the saved source, and retry "
            "the preparation step on a connected machine later.",
        ),
        (
            "System SDKs not found",
            "PlatformIO and other toolchains need SDKs that are only present "
            "if the online preparation step saved them. Read BUILD-OFFLINE.txt "
            "for the documented preparation command and run it on a "
            "disposable test machine that is connected. Keep a known working "
            "kit until the replacement is verified working offline before "
            "removing the old one.",
        ),
        (
            "Incompatible architecture",
            "Note your CPU with `uname -m` (or `echo %PROCESSOR_ARCHITECTURE%` "
            "on Windows). If the toolchain image was built for a different "
            "architecture the container will fail to start. This cannot be "
            "fixed offline: note the mismatch and use a machine with a "
            "matching architecture, or an emulated Docker setup that "
            "supports the required architecture.",
        ),
        (
            "Docker unavailable",
            "Run `docker version` and `docker info` to confirm both a client "
            "and a running server are present. If they are missing, install "
            "Docker and start a Linux-container engine. This requires network "
            "access; do it on a disposable test machine, never on the Vault "
            "host. Verify with `docker info` that the server reports "
            "Linux containers before retrying the offline check.",
        ),
        (
            "Insufficient disk space",
            "Check free space with `df -h` (or `wsl -d Ubuntu -- df -h` in "
            "a WSL shell). The package, saved toolchains, and build output "
            "must all fit on the test machine. If space is low, move large "
            "unrelated files to another volume or machine first. Never delete "
            "the only copy of saved tools, source, or the ZIP archive to make "
            "room.",
        ),
        (
            "Checksum failure",
            "Re-verify with `sha256sum -c SHA256SUMS` (Linux) or "
            "`shasum -a 256 -c SHA256SUMS` (macOS). A mismatch means the "
            "file was damaged or altered during transfer. Do not bypass the "
            "checksum check. If you have another verified copy of the "
            "package, use it. Otherwise re-extract from the original ZIP "
            "or re-download it. Keep the original ZIP as the reference copy.",
        ),
        (
            "Stale revisions",
            "If the toolchain or report was saved for an older commit it may "
            "not match the current source. Re-run the preparation and "
            "offline check from the same commit you are reviewing. Do not "
            "mix toolchains from different revisions. Before discarding an "
            "old kit, test that a restore from the saved package works on a "
            "separate machine so you have a verified fallback.",
        ),
        (
            "Attempted downloads while offline",
            "A `pip install` without `--no-index`, an `npm ci` without "
            "`--offline`, or any helper that tries to reach the network will "
            "fail when the network is disabled. This is expected: the "
            "offline check runs with `--network=none` and `--pull=never`. "
            "If a command attempts a download, the saved tools are "
            "incomplete. Go back to the online preparation step on a "
            "connected machine. Do not disable network isolation or remove "
            "`--no-index` to force a download.",
        ),
        (
            "A missing report",
            "The Go helper prints its result in the terminal without writing report.json. "
            "For other targets, check BUILD-OFFLINE.txt and the helper exit code. "
            "Look for a new verification or firmware folder. Do not fabricate a "
            "passing file. Keep the saved source, and verify that a restore "
            "from the package works separately before trusting the result.",
        ),
        (
            "Machine not truly offline",
            "If the network is still reachable the offline test is invalid. "
            "Confirm the machine is disconnected: on Windows, Settings > "
            "Network & internet > Status should show 'No internet access'; on "
            "macOS, the menu-bar icon should show a slashed symbol; on Linux, "
            "the network applet should show 'Not connected'. Check all network adapters. "
            "A ping timeout alone cannot confirm disconnection. "
            "Do not use elevated commands to force disconnection.",
        ),
    ]

    # Inline validation: every entry must be a unique pair of nonempty
    # strings.  This runs on every call and is the only runtime logic.
    seen = set()
    for symptom, step in out:
        if not isinstance(symptom, str) or not symptom.strip():
            raise ValueError('symptom must be a nonempty string')
        if not isinstance(step, str) or not step.strip():
            raise ValueError('next_step must be a nonempty string')
        key = (symptom, step)
        if key in seen:
            raise ValueError('duplicate entry: %r' % (symptom,))
        seen.add(key)
    return out