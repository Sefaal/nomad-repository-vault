"""Explain how to read the offline verification report (``report.json``).

This module is a pure, standard-library-only helper. It exposes::

    report_help() -> list[tuple[str, str]]

``report_help`` returns an *ordered* list of ``(heading, body)`` plain-text
pairs that explain, for a beginner, how the offline verification report works:
where ``report.json`` is created, how it is opened locally (never uploaded),
how the commit/revision must match, what the different check statuses mean,
what a passing check really proves, the difference between online preparation
and the offline reload, why none of it changes the repository's library status,
and what to do when there is no report at all.

The text is fixed, human-written guidance. The function performs no I/O,
parses nothing, never reads a report at runtime, and does not invent, run or
modify any check, helper, parser or UI module.
"""


def report_help():
    """Return fixed, beginner-friendly help text about verification reports.

    Each element is a ``(heading, body)`` pair of plain-text strings, ordered
    so the list reads top-to-bottom as a short guide. The result is a new list
    on every call; it is deterministic and carries no caller-supplied data.
    """
    return [
        (
            "Where report.json comes from",
            "report.json is not something the Vault server writes. It is created "
            "by an offline helper on your own test computer, into a new folder "
            "inside the extracted package. Firmware checks write to firmware-*/ "
            "and Python, npm or Rust checks write to verification-*/. The Go helper "
            "prints its result in the terminal and does not create report.json.",
        ),
        (
            "Open it locally; it is never uploaded",
            "On the repository's Offline builds page, expand 'View offline test "
            "results' and choose the report.json file. The page reads it in your "
            "browser, on your machine, and never sends it to the server. This panel "
            "only appears when the repository actually contains a supported offline "
            "helper (a platformio.ini or one of the supported project manifests), "
            "and the results are self-reported evidence, not a server-side check.",
        ),
        (
            "The report must match this commit",
            "Every report is stamped with the commit it was produced from, and the "
            "page stamps the commit you are looking at. If the two differ, the page "
            "refuses the file and says the revision is missing or different: choose "
            "a report generated for this same commit. A report from an older or "
            "newer revision describes different source and cannot be read here.",
        ),
        (
            "Passed, pending, failed, and empty builds",
            "Each line is one check. A check starts as Pending while its helper is "
            "still running and then becomes a result. In a firmware report the "
            "results are 'Offline build passed' or 'Built without firmware files'; "
            "in a project report they are 'Passed'. 'Failed' marks a check whose "
            "helper errored, and it carries the kind of error. A run that is only "
            "partly successful leaves a mix of these: the helper still writes "
            "report.json, but a non-zero result means some checks did not pass, so "
            "do not treat the file as proof that everything built.",
        ),
        (
            "What a passing check actually proves",
            "A pass is a smoke or consistency check, not a guarantee. It confirms "
            "the helper ran in the saved offline environment and produced the "
            "expected candidate artifacts: for firmware, the built firmware files "
            "with their checksums; for a project, that its documented check ran. "
            "It does not hand you a finished program, it does not prove the "
            "application works, and it never promises success. To trust the build, "
            "still run the real target on the offline machine and confirm it "
            "behaves as expected yourself.",
        ),
        (
            "Preparation versus the offline reload",
            "The report records which mode was used. 'prepare' is online: the "
            "helper downloads and saves the tools it needs so they are available "
            "later. 'reload' is offline: the helper reuses that saved environment "
            "without any network, which is the test that matters. Preparation saves "
            "tools; the offline reload proves they still work without a connection. "
            "A report from a 'prepare' run is not the same as a 'reload' run, so "
            "look at the mode before trusting it.",
        ),
        (
            "This never changes your library status",
            "Reading a report is purely local and informational. The results apply "
            "only to the specific checks listed in that file, and they do not "
            "change the repository's library status or readiness shown on the "
            "Vault. Server-side dependency and release checks verify only the files "
            "the server downloaded; your offline report stays on your own computer.",
        ),
        (
            "Invalid files, size, and empty reports",
            "The page only accepts a small, well-formed JSON report: 8 MiB or less, "
            "one to 25,000 checks, and only the recognized statuses with the "
            "expected fields. If any of that is off, or the JSON is broken, it "
            "rejects the file with a generic 'Choose a valid Vault report.json' "
            "message. When there are many passing checks it shows the first 2,048 "
            "and notes that more exist. These are guards against accidental or "
            "oversized files, not a judgment about your build.",
        ),
        (
            "No report yet? Do not invent one",
            "Check BUILD-OFFLINE.txt for the helper that matches your target. "
            "If it produces reports, check its exit code and output directory. "
            "Never create a replacement report by hand. For Go, keep the terminal output.",
        ),
    ]
