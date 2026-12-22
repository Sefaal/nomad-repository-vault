# Check an offline build package

Use this after **Download offline build package** and before preparing a build. Recovery ZIPs and archive bundles use different formats.

1. Save [verify_package.py](../scripts/verify_package.py) from a trusted copy of Repository Vault alongside your offline tools. Keep it outside the package. It needs Python 3.10 or newer and uses only the standard library.
2. Extract the ZIP into a fresh folder. Use the folder containing `SHA256SUMS`. Leave it unchanged during verification.
3. From the Vault source checkout run the command below. Replace the quoted path with the extracted folder. If you saved the script separately, substitute its full path too.

```sh
python3 -I -B scripts/verify_package.py "/path/to/extracted folder"
```

| Exit | Result | What to do |
|---|---|---|
| 0 | `clean` | The files match the manifest. Review the source and instructions before running anything. |
| 1 | `failures` | A file changed, is missing or was added. Check for a previous build or extraction in the folder. Try a fresh extraction. |
| 2 | `error` | Check the reported path, permissions and manifest. Use a real local directory without links or `..` components. |

Add `--json` for one machine-readable result. Human progress goes to standard error. The importable `verify_package(root)` returns a report with `status`, `exit_code`, `summary` and `findings`. Callers should handle `VerifyError` and `OSError` when verification cannot complete. Counts cover manifest entries, successfully hashed files and bytes, matches, mismatches, missing files, unexpected files and errors. An error takes precedence over a mismatch.

## What the check covers

[Vault's exporter](../build_package.py) lists each payload file once in UTF-8 with 64 lowercase SHA-256 hex digits, two ASCII spaces, a relative slash-separated filename and LF. It excludes the manifest itself. The verifier rejects duplicate paths, CRLF, missing final LF, lines over 64 KiB and control characters. Vault can export names containing DEL or C1 controls. The checker deliberately refuses those names. Rename them in the source and export again if needed.

The checker reads files in 1 MiB chunks and tracks filenames and findings in memory. It rejects detected symlinks, reparse points and special files. On supported POSIX systems it opens payloads relative to directory descriptors without following links. Other systems use path checks. Use a stable, private extraction directory. Concurrent changes can defeat path checks, and the verifier cannot protect the extraction step.

A matching manifest cannot authenticate the publisher. Someone who changes both files and checksums can still produce a clean result. Verification runs no package code and cannot establish whether the project is safe or builds offline.

## Testing

Run `python3 -B -m unittest discover -s tests -p test_verify_package.py` for the checker or the full Vault suite for the download and tampering test. Tested on Linux. Native Windows and macOS testing is outstanding.
