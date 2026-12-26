# Check an offline build package

Use this after **Download offline build package** and before preparing a build. Recovery ZIPs and archive bundles use different formats. The package path is one of two things, and the two entry points are co-equal — same command, same rules, same result:

* a **ZIP package archive**, verified in place against its embedded manifest, or
* an **extracted folder**, the folder containing `SHA256SUMS`.

An archive is verified in place: the manifest and listed members are read from inside it, and nothing is extracted, written, or executed.

1. Save [verify_package.py](../scripts/verify_package.py) from a trusted copy of Repository Vault alongside your offline tools. Keep it outside the package. It needs Python 3.10 or newer and uses only the standard library.
2. Point the command at the ZIP package archive or at the extracted folder. If you saved the script separately, substitute its full path too.

## Verify a ZIP package archive

```sh
python3 -I -B scripts/verify_package.py "/path/to/package.zip"
```

Human-readable output — the summary goes to standard output, progress updates to standard error:

```text
Repository Vault package verification
  manifest entries processed : 1
  files hashed               : 1
  checksum matches           : 1
  checksum mismatches        : 0
  missing files              : 0
  unexpected files           : 0
  errors (unsafe/unreadable) : 0
  bytes hashed               : 6
  elapsed seconds            : 0.001
  result: clean (exit 0)
```

Add `--json` for one machine-readable result on standard output:

```sh
python3 -I -B scripts/verify_package.py "/path/to/package.zip" --json
```

```json
{
  "exit_code": 0,
  "status": "clean",
  "summary": {
    "manifest_entries": 1,
    "files_hashed": 1,
    "passed": 1,
    "checksum_mismatches": 0,
    "missing_files": 0,
    "unexpected_files": 0,
    "errors": 0,
    "bytes_hashed": 6,
    "elapsed_seconds": 0.000804
  },
  "findings": []
}
```

`status` is `clean`, `failures`, or `error` and always matches `exit_code`. Each finding carries `path`, `reason`, and `detail`.

## Verify an extracted folder

Extract the ZIP into a fresh folder and leave it unchanged during verification. Use the folder containing `SHA256SUMS`.

```sh
python3 -I -B scripts/verify_package.py "/path/to/extracted folder"
```

The text and `--json` output are the same documents as the archive example above, for the same package.

| Exit | Result | What to do |
|---|---|---|
| 0 | `clean` | The files match the manifest. Review the source and instructions before running anything. |
| 1 | `failures` | A file changed, is missing or was added. Check for a previous build or extraction in the folder. Try a fresh extraction. |
| 2 | `error` | Check the reported path, permissions and manifest. Use a real local directory without links or `..` components. For ZIP packages, consult the ZIP failure messages below. |

The importable `verify_package(root)` takes either entry point and returns a report with `status`, `exit_code`, `summary` and `findings`. Callers should handle `VerifyError` and `OSError` when verification cannot complete. Counts cover manifest entries, successfully hashed files and bytes, matches, mismatches, missing files, unexpected files and errors. An error takes precedence over a mismatch.

## What the check covers

[Vault's exporter](../build_package.py) lists each payload file once in UTF-8 with 64 lowercase SHA-256 hex digits, two ASCII spaces, a relative slash-separated filename and LF. It excludes the manifest itself. The verifier rejects duplicate paths, CRLF, missing final LF, lines over 64 KiB and control characters. Vault can export names containing DEL or C1 controls. The checker deliberately refuses those names. Rename them in the source and export again if needed.

The checker reads files in 1 MiB chunks and tracks filenames and findings in memory. It rejects detected symlinks, reparse points and special files. On supported POSIX systems it opens payloads relative to directory descriptors without following links. Other systems use path checks. Use a stable, private extraction directory. Concurrent changes can defeat path checks, and the verifier cannot protect the extraction step.

## What a clean result does and does not prove

A matching manifest proves consistency with the bundled `SHA256SUMS` only. It does not authenticate the publisher or establish that the project is safe or builds offline: someone who changes both the payload files and the checksums can still produce a clean result. Verification runs no package code and executes nothing inside the package.

In a ZIP package, the archive's own CRC-32 values are not the verifier's integrity evidence. Python's `zipfile` layer enforces each member's CRC-32 while reading, and a bad CRC surfaces as a `corrupt-member` error (exit 2) — but CRC-32 is a read-time corruption detector. The integrity verdict for every payload member is the SHA-256 comparison against the manifest.

## ZIP packages in detail

Archive members are classified from their central-directory entries before any payload is read, so problems are reported as failures instead of being silently skipped.

The same strict `SHA256SUMS` rules apply, with the manifest read from inside the archive.

**Compression methods.** Supported: stored, deflate, bzip2, and lzma, for the manifest and for every payload member. Any other method is an `unsupported-compression` finding for a payload member and a hard error for the manifest member, instead of an uncaught exception mid-read.

**Rejected member types** (findings that fail the run with exit 2, whether listed in the manifest or not):

* symbolic links — `listed member is a symbolic link; links are rejected for this format` or `unlisted symbolic link; links are rejected for this format`
* special files such as FIFOs, sockets and device nodes — `listed member is a special file` or `unlisted special file in archive`
* encrypted members — `listed member is encrypted; plaintext is required` or `unlisted member is encrypted; plaintext is required`. The manifest member must be plaintext or the run aborts.
* unsafe names — empty, containing a backslash, an absolute or UNC-style path, a drive letter, alternate data stream syntax, a control character, an empty or dot path component, or escaping the archive via `..`. A raw member name that carries an embedded NUL byte is unsafe too: `item\x00tail` truncates to `item`, so it presents exactly like the listed member `item` and its digest matches (a pre-fix check verified such an archive clean). The NUL makes the identity ambiguous, so the member is skipped and the verdict is forced to `error` (exit 2), whether or not it is listed in the manifest.
* duplicate member names — a name that appears more than once is a `duplicate-member` finding; duplicates invalidate verification, so no copy is trusted. A duplicated `SHA256SUMS` manifest member is a hard error before any payload is read.
* file–directory conflicts — a regular file must not also name a directory, i.e. one path is both a file and the parent of another member (file `a` next to file `a/b`). This is a `file-directory-conflict` finding (exit 2). Sharing a prefix is not a conflict: file `a` next to file `ab/c` verifies clean.

**Limits and what they count.** The defaults bound the decompressed bytes the verifier reads and hashes; a run that crosses one is aborted rather than continued.

| Limit | Default | Meaning |
|---|---|---|
| Members per archive | 100,000 | Central-directory member count. Larger archives are rejected before any payload is read. |
| Decompressed size per member | 2 GiB (2,147,483,648 bytes) | A single member that inflates past this aborts the run. Applies to the `SHA256SUMS` manifest member exactly like a payload member. |
| Total decompressed size | 10 GiB (10,737,418,240 bytes) | One running total across the whole run: the manifest read plus every payload member. So the manifest's decompressed size charges both the per-member and the total budgets. |

Only decompressed bytes actually read from the archive are charged; compressed sizes and central-directory metadata never count against these limits.

Plain directory entries — members that carry no payload and are classified as directories by a trailing slash or POSIX directory bits (0o40755) — are allowed and are never findings, matching the folder format. A listed directory entry is compared as the empty payload it carries. But a directory entry carrying non-empty payload bytes is hidden data and is rejected as a `directory_entry_has_payload` finding (exit 1): unlisted trailing-slash members are reported as unexpected content, and listed entries with the POSIX directory bit fail the empty-payload check (trailing-slash names cannot appear in SHA256SUMS at all, since they fail manifest validation).

Two memory caveats. Python's `zipfile` reads the central directory into memory when the archive opens, which happens before the 100,000-member check runs — the count bounds what the verifier will process, not what the directory entries already cost. And because the verifier streams reads in 1 MiB chunks while Python's buffered I/O and decompression internals can transiently hold more than one chunk, these read limits are not a hard process memory ceiling.

ZIP-specific messages that abort the run (exit 2):

| Message | Meaning |
|---|---|
| `package archive is not a readable ZIP file` | Not a valid ZIP signature, or the archive is truncated or corrupt. |
| `archive has … members; the verifier is limited to 100000` | Too many members to scan safely. |
| `SHA256SUMS manifest is missing` | The archive has no `SHA256SUMS` member. |
| `SHA256SUMS manifest member is duplicated` | Two or more `SHA256SUMS` members. |
| `SHA256SUMS is not a plaintext member` | The manifest member is encrypted. |
| `SHA256SUMS is not a regular file member` | The manifest member is a directory, link, or other non-file type. |
| `SHA256SUMS manifest is empty` / `has no entries` | The manifest member carries no parseable lines. |
| `SHA256SUMS member uses an unsupported compression method …` | The manifest is not stored, deflate, bzip2, or lzma. |
| `… exceeds the 2147483648-byte per-member limit` | A member inflates past the per-member bound. |
| `archive exceeds the 10737418240-byte total decompressed limit` | All members combined exceed the total bound. |
| `corrupt ZIP member name: stored member name is not valid UTF-8` (or `…name for …: header name is not valid UTF-8`) | A UTF-8-flagged (general-purpose bit 11) member name whose stored bytes are not valid UTF-8; the name is corrupt, not a problem with the manifest. |

Per-member findings in the JSON document (exit 2 unless noted):

| Finding | Message |
|---|---|
| `symlink` | `listed member is a symbolic link; links are rejected for this format` or `unlisted symbolic link; links are rejected for this format` |
| `special-file` | `listed member is a special file` or `unlisted special file in archive` |
| `encrypted-member` | `… encrypted; plaintext is required` |
| `unsupported-compression` | `… uses an unsupported compression method` (stored, deflate, bzip2, and lzma are the supported methods) |
| `duplicate-member` | `member appears more than once in the archive`; duplicates invalidate verification and no copy is trusted |
| `unsafe-name` | `member name is empty`, `member name contains a backslash`, `member name is an absolute or UNC-style path`, `member name is drive-qualified`, `member name contains alternate data stream syntax`, `member name contains a control character`, `member name contains an empty or dot path component`, `member name escapes the archive via ..`, or `member name contains an embedded NUL byte in the raw archive header; the stored name is truncated and ambiguous` (the member is skipped and the verdict forced to error) |
| `file-directory-conflict` | `a regular file must not also name a directory: it is the parent of another member in the same archive` (file `a` next to `a/b`) |
| `corrupt-member` | A listed member cannot be decompressed or read |
| `checksum-mismatch` | `expected …, actual …` (exit 1) |
| `missing` | `manifest entry not found in archive` (exit 1) |
| `unexpected` | `present in archive but not listed in SHA256SUMS` (exit 1) |
| `directory_entry_has_payload` | `directory entry carries … payload bytes; directory entries must be empty` (exit 1; unlisted members carry this detail, listed members say `listed directory entry carries …`) |

## Tested edge cases

The cases below were exercised against purpose-built archives on this branch; the output shown is the verifier's exact `--json` result.

**NUL byte in a member name (exit 2).** `item\x00tail` truncates to `item`, so it presents exactly like the listed member `item` and its digest matches — a pre-fix check verified such an archive clean. The embedded NUL makes the member's identity ambiguous, so it is skipped and the verdict is forced to `error`:

```json
{
  "exit_code": 2,
  "status": "error",
  "summary": {
    "manifest_entries": 1,
    "files_hashed": 1,
    "passed": 1,
    "checksum_mismatches": 0,
    "missing_files": 0,
    "unexpected_files": 0,
    "errors": 1,
    "bytes_hashed": 2,
    "elapsed_seconds": 0.000772
  },
  "findings": [
    {
      "path": "item",
      "reason": "unsafe-name",
      "detail": "member name contains an embedded NUL byte in the raw archive header; the stored name is truncated and ambiguous"
    }
  ]
}
```

**File–directory conflict (exit 2).** File `a` next to file `a/b` makes `a` both a regular file and the parent of another member:

```json
{
  "exit_code": 2,
  "status": "error",
  "summary": {
    "manifest_entries": 1,
    "files_hashed": 1,
    "passed": 1,
    "checksum_mismatches": 0,
    "missing_files": 0,
    "unexpected_files": 0,
    "errors": 1,
    "bytes_hashed": 3,
    "elapsed_seconds": 0.000802
  },
  "findings": [
    {
      "path": "a",
      "reason": "file-directory-conflict",
      "detail": "a regular file must not also name a directory: it is the parent of another member in the same archive"
    }
  ]
}
```

Sharing a prefix is not a conflict: file `a` next to file `ab/c` (and unlisted empty directory entries such as `a/`) verify `clean` (exit 0). A directory entry that does carry payload is rejected — `secret/` with 6 payload bytes is a `directory_entry_has_payload` finding:

```json
{
  "exit_code": 1,
  "status": "failures",
  "summary": {
    "manifest_entries": 1,
    "files_hashed": 1,
    "passed": 1,
    "checksum_mismatches": 0,
    "missing_files": 0,
    "unexpected_files": 1,
    "errors": 0,
    "bytes_hashed": 2,
    "elapsed_seconds": 0.000786
  },
  "findings": [
    {
      "path": "secret/",
      "reason": "directory_entry_has_payload",
      "detail": "directory entry carries 6 payload bytes; directory entries must be empty"
    }
  ]
}
```

**Malformed archive (exit 2).** A truncated archive (bad or missing end-of-central-directory) is not a readable ZIP, surfaced as a `VerifyError`:

```json
{
  "exit_code": 2,
  "status": "error",
  "error": "package archive is not a readable ZIP file: File is not a zip file",
  "summary": {
    "elapsed_seconds": 0.000152
  }
}
```

**What the check does not cover.** Member timestamps, permissions, and the other header metadata are ignored; only member names, type, compression method, and payload bytes matter. The integrity verdict is consistency with the bundled manifest, not publisher authenticity.

## Testing

Run `python3 -B -m unittest discover -s tests -p test_verify_package.py` for the checker or the full Vault suite for the download and tampering test. Tested on Linux. Native Windows and macOS testing is outstanding.
