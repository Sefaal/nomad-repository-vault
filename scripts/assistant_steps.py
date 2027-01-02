"""Explain online preparation and offline testing of a saved build.

This module exposes a single pure helper::

    steps(has_selection=False) -> list[tuple[str, str]]

``steps`` returns an *ordered* list of ``(title, body)`` plain-text pairs that
walk a beginner through opening Offline builds, choosing targets, reviewing
gaps, downloading and verifying the package, and then preparing online and
retrying offline on a separate disposable test machine.

``has_selection`` must be ``True`` only when the downloaded package actually
contains saved build choices *and* the ``prepare_selected.py`` helper.  When it
is ``False`` the guide never assumes that helper exists.

The function is pure: it performs no I/O, executes nothing, and no text from
the caller is interpolated into any command string.
"""


def steps(has_selection=False):
    selected = bool(has_selection)

    out = [
        (
            "Open Offline builds",
            "From the dashboard or the repository page, choose the Offline builds "
            "option for the repository. It shows the saved source, the dependency "
            "status, and the download control. It never runs a build on the Vault host.",
        ),
        (
            "Choose targets to prepare",
            "In the 'Choose offline builds' panel, select the targets you want to "
            "prepare on a separate computer. This is optional and only saves your "
            "choices into the package; it does not start a build. Saving a choice is "
            "what makes prepare_selected.py available in the package.",
        ),
        (
            "Review gaps before downloading",
            "Open 'Review libraries and missing items' and the build warnings. Retry "
            "missing downloads while you are still online. An empty or partial list "
            "does not prove that every dependency is present or that the build works "
            "offline.",
        ),
        (
            "Download and extract the ZIP",
            "Choose 'Download offline build package'. Transfer the ZIP to a separate "
            "test computer and extract it into a new, empty folder. Keep the folder together.",
        ),
        (
            "Verify the files and read the guide",
            "From inside the extracted folder, run sha256sum -c SHA256SUMS on Linux "
            "or shasum -a 256 -c SHA256SUMS on macOS. If a checksum fails, stop. "
            "Matching checksums alone cannot prove that a build works. Use an isolated "
            "development computer, never on the Vault host. Review the entire "
            "source and helper files before running anything. Read BUILD-OFFLINE.txt "
            "and inventory.json; they list the detected build files, the warnings, "
            "and the exact offline checks.",
        ),
    ]

    if selected:
        out.append((
            "Prepare online on a disposable test machine",
            "Only for a trusted project you have fully reviewed, on a separate "
            "disposable test machine that holds no secrets and no production data, "
            "run the saved-check shortcut from the extracted folder:\n"
            "\n"
            "    python3 -I prepare_selected.py --trust-source\n"
            "\n"
            "The --trust-source flag is only for source you have reviewed. This is "
            "preparation and uses the network to save tools; it is not the offline "
            "retry.",
        ))
        out.append((
            "Offline retry (different from preparation)",
            "After a successful online preparation, prove the saved tools work "
            "without a network by repeating from the same folder with --offline:\n"
            "\n"
            "    python3 -I prepare_selected.py --trust-source --offline\n"
            "\n"
            "Preparation downloads and saves tools online. The offline retry only "
            "reloads the saved tools and reruns the saved checks with networking "
            "disabled.",
        ))
    else:
        out.append((
            "Prepare online on a disposable test machine",
            "This package has no saved choices, so do not assume a "
            "prepare_selected.py helper exists. BUILD-OFFLINE.txt lists the "
            "per-system helpers that are actually present (for example prepare.py, "
            "prepare_go.py or prepare_projects.py) or tells you to prepare "
            "dependencies separately. Use only a helper that is actually in the "
            "folder. Do this on a separate disposable test machine that holds no "
            "secrets and no production data. This is preparation and uses the "
            "network to save tools; it is not the offline retry.",
        ))
        out.append((
            "Offline retry (different from preparation)",
            "Preparation saves tools online; the offline retry proves they still "
            "work without a network. Only if a helper for your system was actually "
            "present, repeat its documented command from BUILD-OFFLINE.txt with the "
            "--offline flag, from the same folder. Do not invent a --offline command "
            "for a helper that is not in the package.",
        ))

    out.append((
        "Keep the whole folder, tools and output; verify it really runs",
        "Keep the entire extracted folder together and private, including cached "
        "dependencies, toolchains (for example kits/, go-tools.tar or toolchains.tar) "
        "and any report.json output. The offline checks are smoke or consistency "
        "checks only: they do not export a compiled binary, they do not prove the "
        "application works, and they never promise a pass. To trust the build, run "
        "the real target on the offline machine and confirm its actual operation "
        "yourself.",
    ))

    return out
