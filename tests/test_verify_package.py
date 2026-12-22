#!/usr/bin/env python3
"""Tests for the offline package integrity verifier (see README.md)."""

import copy
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1] / 'scripts'
CLI = HERE / 'verify_package.py'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _probe_symlink_capability() -> bool:
    """Whether os.symlink works in this environment.  On some Windows
    builds it requires elevation or developer mode, so the real-symlink
    fixtures are skipped there (stubbed tests still cover the code paths)."""
    try:
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'target.txt'
            target.write_bytes(b'x')
            link = Path(temp) / 'link.txt'
            os.symlink(str(target), str(link))
            return link.is_symlink()
    except (OSError, ValueError, NotImplementedError):
        return False


CAN_CREATE_SYMLINK = _probe_symlink_capability()


def make_package(root: Path, files: dict) -> Path:
    """Create an extracted package in root: payload files plus a
    generator-format SHA256SUMS (lowercase hex + two spaces + name + LF)."""
    root.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        lines.append(digest(data) + '  ' + name + '\n')
    (root / 'SHA256SUMS').write_text(''.join(lines), encoding='utf-8', newline='')
    return root


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, '-B', str(CLI), *args],
        capture_output=True, text=True, timeout=120,
    )


class VerifyPackage(unittest.TestCase):
    def test_valid_package_exit_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'targets.txt': b'all\n',
                'source/README.md': b'# repo\n',
                'dependencies/Lib-1.3.0.zip': b'\x50\x4b\x03\x04payload',
            })
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 4)
            self.assertEqual(s['files_hashed'], 4)
            self.assertEqual(s['passed'], 4)
            self.assertEqual(s['checksum_mismatches'], 0)
            self.assertEqual(s['missing_files'], 0)
            self.assertEqual(s['unexpected_files'], 0)
            self.assertEqual(s['errors'], 0)
            self.assertEqual(doc['findings'], [])

    def test_missing_file_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'source/README.md': b'# repo\n',
            })
            (root / 'source' / 'README.md').unlink()  # remove after manifest is written
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 2)
            self.assertEqual(s['missing_files'], 1)
            self.assertEqual(s['checksum_mismatches'], 0)
            self.assertEqual(s['passed'], 1)
            reasons = {(f['path'], f['reason']) for f in doc['findings']}
            self.assertIn(('source/README.md', 'missing'), reasons)

    def test_modified_file_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'source/README.md': b'# repo\n',
            })
            (root / 'source' / 'README.md').write_bytes(b'# repo TAMPERED\n')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 2)
            self.assertEqual(s['files_hashed'], 2)
            self.assertEqual(s['passed'], 1)
            self.assertEqual(s['checksum_mismatches'], 1)
            self.assertEqual(s['missing_files'], 0)
            reasons = {(f['path'], f['reason']) for f in doc['findings']}
            self.assertIn(('source/README.md', 'checksum-mismatch'), reasons)

    def test_malformed_manifest_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(b'# repo\n')
            bad = 'ZZ' + '0' * 62  # invalid digest
            (root / 'SHA256SUMS').write_text(bad + '  source/README.md\n', encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('digest', doc['error'])

    def test_duplicate_manifest_entry_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            line = digest(data) + '  source/README.md\n'
            (root / 'SHA256SUMS').write_text(line + line, encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('duplicate', doc['error'])

    def test_unexpected_file_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'source/README.md': b'# repo\n',
            })
            (root / 'extra-surprise.bin').write_bytes(b'not in the manifest')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['unexpected_files'], 1)
            self.assertEqual(s['passed'], 2)
            self.assertEqual(s['missing_files'], 0)
            reasons = {(f['path'], f['reason']) for f in doc['findings']}
            self.assertIn(('extra-surprise.bin', 'unexpected'), reasons)

    def test_filename_with_spaces_exit_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'source/my file.txt': b'hello world\n',
                'dependencies/Lib 1.3.0.zip': b'\x50\x4b\x03\x04z',
            })
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 3)
            self.assertEqual(s['passed'], 3)
            self.assertEqual(s['files_hashed'], 3)
            self.assertEqual(s['unexpected_files'], 0)
            self.assertEqual(doc['findings'], [])

    def test_unicode_filename_exit_zero(self):
        # The Vault exporter supports UTF-8 filenames. An independently
        # generated production-format package containing café.txt (and other
        # non-ASCII names) must verify clean, not be rejected as non-ASCII.
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'café.txt': b'unicode payload\n',
                'documents/résumé 2025.pdf': b'\x50\x4b\x03\x04pdf',
                '文書/データ.txt': '日本語 payload\n'.encode('utf-8'),
            })
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = json.loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 3)
            self.assertEqual(s['passed'], 3)
            self.assertEqual(s['files_hashed'], 3)
            self.assertEqual(s['errors'], 0)
            self.assertEqual(doc['findings'], [])

    def test_missing_manifest_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            (root / 'source').mkdir(parents=True)
            (root / 'source' / 'README.md').write_bytes(b'# repo\n')
            # no SHA256SUMS at all
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('SHA256SUMS', doc['error'])

    def test_empty_manifest_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            (root / 'SHA256SUMS').write_bytes(b'')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('SHA256SUMS', doc['error'])
            self.assertIn('empty', doc['error'])

    def test_manifest_without_trailing_newline_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            # single entry, no trailing newline
            (root / 'SHA256SUMS').write_text(digest(data) + '  source/README.md', encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('line 1', doc['error'])
            self.assertIn('LF-terminated', doc['error'])

    def test_incomplete_final_entry_without_lf_exit_two(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            # Complete first entry, then a truncated second entry at EOF
            # (no LF). Tolerating a missing final LF must not excuse a
            # malformed final entry: it still fails manifest parsing (exit 2).
            (root / 'SHA256SUMS').write_text(
                digest(data) + '  source/README.md\n' + digest(data) + '  source/',
                encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('line 2', doc['error'])
            self.assertIn('LF-terminated', doc['error'])

    def test_malformed_trailing_path_component_exit_two(self):
        # The LF-terminated version of the same malformed final entry: with
        # the line ending present, the empty path component itself is what
        # must be rejected (empty or dot path component).
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            (root / 'SHA256SUMS').write_text(
                digest(data) + '  source/README.md\n' + digest(data) + '  source/\n',
                encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('empty or dot path component', doc['error'])

    def test_oversized_manifest_line_exit_two(self):
        # A physical line over 64 KiB (65537 bytes including its LF) is
        # rejected at parse time with a line-numbered error (exit 2).
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            oversized = 'f' * 65536 + '\n'  # 65537 bytes with the line ending
            (root / 'SHA256SUMS').write_text(
                digest(data) + '  source/README.md\n' + oversized,
                encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('line 2', doc['error'])
            self.assertIn('65536', doc['error'])

    def test_oversized_final_manifest_line_without_lf_exit_two(self):
        # The limit applies the same way when the oversized line is the final
        # one and omits its trailing LF (65537 bytes, no LF).
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            data = b'# repo\n'
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(data)
            oversized = 'f' * 65537  # no line ending, over the 64 KiB limit
            (root / 'SHA256SUMS').write_text(
                digest(data) + '  source/README.md\n' + oversized,
                encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertIn('line 2', doc['error'])
            self.assertIn('65536', doc['error'])

    def test_manifest_line_at_exact_limit_parsed(self):
        # A manifest line of exactly 64 KiB (65536 bytes including its LF)
        # is at the limit, not over it, and the parser must accept it.
        # Verified by calling the parsing helper directly on an in-memory
        # stream: no manifest file, no payload file, no filesystem lookup.
        # Failure messages below stay short so the giant fixture is never
        # dumped into the test output.
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        name = 'a' * (65536 - 64 - 2 - 1)  # digest + two spaces + name + LF
        line = (digest(b'# repo\n') + '  ' + name + '\n').encode('utf-8')
        self.assertEqual(len(line), 65536, 'fixture must be exactly 65536 bytes')
        try:
            expected = verifier._parse_manifest(io.BytesIO(line))
        except Exception as exc:
            self.fail(f'exact-limit line was rejected at parse time: {type(exc).__name__}')
        self.assertEqual(len(expected), 1, 'exactly one entry expected')
        self.assertTrue(all(len(k) == 65536 - 64 - 2 - 1 for k in expected),
                        'entry name has the wrong length')
        self.assertEqual(set(expected.values()), {digest(b'# repo\n')},
                         'entry digest is wrong')

    def test_multichunk_file_exit_zero(self):
        # 3 MiB + 12,345 bytes spans multiple 1 MiB hash chunks
        big = bytes(3 * 1024 * 1024 + 12345)
        small = b'small\n'
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': small,
                'source/big.bin': big,
            })
            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = __import__('json').loads(proc.stdout)
            s = doc['summary']
            self.assertEqual(s['passed'], 2)
            self.assertEqual(s['checksum_mismatches'], 0)
            self.assertEqual(s['bytes_hashed'], len(big) + len(small))
            self.assertEqual(doc['findings'], [])

    def test_listed_prepare_py_not_executed(self):
        # The verifier must never execute package contents.  A listed
        # prepare.py that would create a marker in the test's temporary
        # directory if run must stay inert: only the verifier runs, it
        # exits 0, and the marker never appears.
        prepare = (
            'import pathlib\n'
            'base = pathlib.Path(__file__).resolve().parent.parent\n'
            "base.joinpath('VERIFIER-EXECUTION-MARKER.txt')"
            ".write_text('executed\\n')\n"
        )
        # The fixture must be a *valid* Python program: the marker stays
        # absent only because the verifier never executes package files,
        # not because the payload is a syntax error.  compile() validates
        # the source without running it.
        compile(prepare, 'prepare.py', 'exec')
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / 'VERIFIER-EXECUTION-MARKER.txt'
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'prepare.py': prepare.encode('utf-8'),
                'source/README.md': b'# repo\n',
            })
            self.assertTrue((root / 'prepare.py').is_file())
            proc = run_cli(str(root))
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertFalse(marker.exists(),
                             'verifier must never execute package files')

    def test_human_summary_progress_and_json_purity(self):
        # Human-readable mode: the summary goes to stdout and the
        # throttled progress goes to stderr (never mixed onto stdout).
        # With --json, stdout must be exactly one JSON object.
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'targets.txt': b'all\n',
                'source/README.md': b'# repo\n',
            })
            proc = run_cli(str(root))
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn('Repository Vault package verification', proc.stdout)
            self.assertIn('manifest entries processed : 3', proc.stdout)
            self.assertIn('result: clean (exit 0)', proc.stdout)
            self.assertNotIn('progress', proc.stdout)
            self.assertRegex(proc.stderr, r'progress\s+\d+% \(\d+/\d+\)')
            self.assertIn('100%', proc.stderr)

            proc = run_cli(str(root), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = json.loads(proc.stdout)  # raises if anything is mixed in
            self.assertIsInstance(doc, dict)
            self.assertEqual(doc['exit_code'], 0)
            self.assertNotIn('progress', proc.stdout)
            self.assertNotIn('\r', proc.stdout)


class RootAndLinkSafetyTests(unittest.TestCase):
    """Root-chain and symlink/reparse-point rejection (exit code 2)."""

    def test_reparse_point_flag_detection(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))

        class _with_attrs:
            def __init__(self, value):
                self.st_file_attributes = value

        self.assertEqual(verifier.REPARSE_POINT_ATTRIBUTE, 0x0400)
        self.assertTrue(verifier._is_reparse_point(_with_attrs(0x0400)))
        self.assertTrue(verifier._is_reparse_point(_with_attrs(0x0400 | 0x0020)))
        self.assertFalse(verifier._is_reparse_point(_with_attrs(0x0020)))
        # POSIX stat results never carry st_file_attributes: no false positive.
        self.assertFalse(verifier._is_reparse_point(object()))

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_symlinked_root_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            real = make_package(Path(temp) / 'real-pkg', {'a.txt': b'A\n'})
            link = Path(temp) / 'pkg'
            os.symlink(real, link)
            proc = run_cli(str(link), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('symbolic link or reparse point', doc['error'])

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_symlinked_parent_component_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            realparent = Path(temp) / 'realparent'
            realparent.mkdir()
            make_package(realparent / 'pkg', {'a.txt': b'A\n'})
            os.symlink(realparent, Path(temp) / 'linkparent')
            proc = run_cli(str(Path(temp) / 'linkparent' / 'pkg'), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('symbolic link or reparse point', doc['error'])

    def test_root_not_a_directory_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            blob = Path(temp) / 'not-a-dir'
            blob.write_bytes(b'bytes\n')
            proc = run_cli(str(blob), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('not a directory', doc['error'])

    def test_missing_root_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = run_cli(str(Path(temp) / 'does-not-exist'), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('not a directory', doc['error'])

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_listed_symlink_entry_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            target = Path(temp) / 'outside.bin'
            target.write_bytes(b'data\n')
            os.symlink(target, root / 'source-alias.bin')
            manifest = (root / 'SHA256SUMS').read_text()
            manifest += digest(b'data\n') + '  source-alias.bin\n'
            (root / 'SHA256SUMS').write_text(manifest, encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['errors'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('source-alias.bin', 'symlink'), reasons)

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_unlisted_symlink_entry_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            target = Path(temp) / 'outside.bin'
            target.write_bytes(b'data\n')
            os.symlink(target, root / 'sneaky-link.bin')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['errors'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('sneaky-link.bin', 'symlink'), reasons)
        finding = next(f for f in doc['findings'] if f['path'] == 'sneaky-link.bin')
        self.assertIn('unlisted', finding['detail'])

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_linked_parent_directory_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            realdir = Path(temp) / 'real'
            realdir.mkdir()
            (realdir / 'README.md').write_bytes(b'# linked\n')
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            os.symlink(realdir, root / 'linked-dir')
            manifest = (root / 'SHA256SUMS').read_text()
            manifest += digest(b'# linked\n') + '  linked-dir/README.md\n'
            (root / 'SHA256SUMS').write_text(manifest, encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('linked-dir', 'symlink'), reasons)
        self.assertIn(('linked-dir/README.md', 'linked-parent'), reasons)


class SpecialFileAndHygieneTests(unittest.TestCase):
    """FIFOs, CRLF/NUL manifest lines, and unexpected-file reporting."""

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'os.mkfifo is POSIX-only; stubbed test covers the path')
    def test_listed_fifo_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            os.mkfifo(root / 'pipe.fifo')
            manifest = (root / 'SHA256SUMS').read_text()
            manifest += digest(b'x') + '  pipe.fifo\n'
            (root / 'SHA256SUMS').write_text(manifest, encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['errors'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('pipe.fifo', 'special-file'), reasons)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'os.mkfifo is POSIX-only; stubbed test covers the path')
    def test_unlisted_fifo_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            os.mkfifo(root / 'pipe.fifo')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['errors'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('pipe.fifo', 'special-file'), reasons)
        finding = next(f for f in doc['findings'] if f['path'] == 'pipe.fifo')
        self.assertIn('unlisted', finding['detail'])

    @unittest.skipUnless(hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_NONBLOCK'),
                         'POSIX-only open flags (O_NOFOLLOW/O_NONBLOCK)')
    def test_defensive_open_flags_fail_fast_on_fifo(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        flags = verifier._open_flags_readonly()
        # O_NOFOLLOW: open refuses symlinks; O_NONBLOCK: a FIFO that
        # slipped past lstat fails the open (EAGAIN) instead of blocking.
        # (O_RDONLY is 0 on POSIX: the default read-only access mode.)
        self.assertTrue(flags & os.O_NOFOLLOW)
        self.assertTrue(flags & os.O_NONBLOCK)

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_defensive_open_rejects_symlink(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        with tempfile.TemporaryDirectory() as temp:
            real = Path(temp) / 'real.bin'
            real.write_bytes(b'data\n')
            link = Path(temp) / 'link.bin'
            os.symlink(real, link)
            self.assertRaises(OSError, verifier._open_verified_regular, str(link))

    def test_crlf_manifest_line_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(b'# repo\n')
            (root / 'SHA256SUMS').write_bytes(
                digest(b'# repo\n').encode('utf-8') + b'  source/README.md\r\n')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('CRLF', doc['error'])

    def test_null_byte_in_manifest_name_rejected(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        line = (digest(b'x') + '  bad\x00name\n').encode('utf-8')
        with self.assertRaises(verifier.VerifyError) as ctx:
            verifier._parse_manifest(io.BytesIO(line))
        self.assertIn('control character', str(ctx.exception))

    def test_unexpected_unicode_file_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            (root / 'caf\u00e9-extra.txt').write_bytes(b'surprise\n')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'failures')
        self.assertEqual(doc['summary']['unexpected_files'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('caf\u00e9-extra.txt', 'unexpected'), reasons)


class ExitCodePrecedenceTests(unittest.TestCase):
    """Error findings (exit 2) must beat failure findings (exit 1)."""

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_symlink_error_takes_precedence_over_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            target = Path(temp) / 'outside.bin'
            target.write_bytes(b'data\n')
            os.symlink(target, root / 'alias.bin')
            manifest = (root / 'SHA256SUMS').read_text()
            manifest += digest(b'data\n') + '  alias.bin\n'
            manifest += digest(b'gone\n') + '  missing/gone.txt\n'
            (root / 'SHA256SUMS').write_text(manifest, encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['errors'], 1)
        self.assertEqual(doc['summary']['missing_files'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('alias.bin', 'symlink'), reasons)
        self.assertIn(('missing/gone.txt', 'missing'), reasons)

    @unittest.skipUnless(hasattr(os, 'mkfifo'),
                         'os.mkfifo unavailable; the stubbed-OS tests cover '
                         'special-file rejection on this platform')
    def test_special_file_error_takes_precedence_over_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            (root / 'a.txt').write_bytes(b'A\n')
            os.mkfifo(root / 'pipe.fifo')
            (root / 'SHA256SUMS').write_text(
                digest(b'WRONG\n') + '  a.txt\n'
                + digest(b'x') + '  pipe.fifo\n', encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        self.assertEqual(doc['summary']['checksum_mismatches'], 1)
        self.assertEqual(doc['summary']['errors'], 1)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('a.txt', 'checksum-mismatch'), reasons)
        self.assertIn(('pipe.fifo', 'special-file'), reasons)

    def test_mismatch_missing_unexpected_all_reported_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            root.mkdir()
            (root / 'source').mkdir()
            (root / 'source' / 'README.md').write_bytes(b'# repo\n')
            (root / 'extra.bin').write_bytes(b'surprise\n')
            (root / 'SHA256SUMS').write_text(
                digest(b'WRONG\n') + '  source/README.md\n'
                + digest(b'gone\n') + '  missing/gone.txt\n', encoding='utf-8', newline='')
            proc = run_cli(str(root), '--json')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'failures')
        self.assertEqual(doc['summary']['checksum_mismatches'], 1)
        self.assertEqual(doc['summary']['missing_files'], 1)
        self.assertEqual(doc['summary']['unexpected_files'], 1)
        self.assertEqual(doc['summary']['errors'], 0)
        reasons = {f['reason'] for f in doc['findings']}
        self.assertEqual(reasons, {'checksum-mismatch', 'missing', 'unexpected'})


class InProcessApiTests(unittest.TestCase):
    """Exercise the library API directly (no subprocess boundary)."""

    def _verifier(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        return verifier

    def test_hash_fd_matches_reference(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            data = b'0123456789abcdef' * 100_000  # > 1 MiB, spans two chunks
            blob = Path(temp) / 'payload.bin'
            blob.write_bytes(data)
            fd = verifier._open_verified_regular(str(blob))
            try:
                actual, nbytes = verifier._hash_fd(fd)
            finally:
                os.close(fd)
        self.assertEqual(actual, hashlib.sha256(data).hexdigest())
        self.assertEqual(nbytes, len(data))

    def test_progress_callback_reports_every_entry(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'a.txt': b'A\n', 'b.txt': b'B\n', 'nested/c.txt': b'C\n',
            })
            events = []
            report = verifier.verify_package(
                str(root), progress=lambda done, total: events.append((done, total)))
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        self.assertEqual(events, [(1, 3), (2, 3), (3, 3)])

    def test_verify_package_accepts_relative_root(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            old_cwd = os.getcwd()
            try:
                os.chdir(temp)
                report = verifier.verify_package('pkg')
            finally:
                os.chdir(old_cwd)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')

    def test_report_exit_code_priority(self):
        verifier = self._verifier()
        base = {'manifest_entries': 1, 'files_hashed': 1, 'passed': 1,
                'checksum_mismatches': 0, 'missing_files': 0,
                'unexpected_files': 0, 'errors': 0, 'bytes_hashed': 1}
        clean = verifier.Report(summary=dict(base))
        self.assertEqual(clean.exit_code, 0)
        self.assertEqual(clean.status, 'clean')
        failures = verifier.Report(summary=dict(base, missing_files=1))
        self.assertEqual(failures.exit_code, 1)
        self.assertEqual(failures.status, 'failures')
        both = verifier.Report(summary=dict(base, checksum_mismatches=1, errors=1))
        self.assertEqual(both.exit_code, 2)
        self.assertEqual(both.status, 'error')


class DirfdRelativeOpenTests(unittest.TestCase):
    """The directory-relative open path (``os.open(..., dir_fd=...)``)
    must actually run on supported POSIX builds such as this Linux
    environment rather than silently degrading to the documented
    path-based fallback."""

    def _verifier(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        return verifier

    def test_invalid_utf8_and_control_names(self):
        verifier = self._verifier()
        for name in (b'bad\xff', b'a\x7fb', b'a\xc2\x85b'):
            with self.subTest(name=name), self.assertRaises(verifier.VerifyError):
                verifier._parse_manifest(io.BytesIO(b'0'*64 + b'  ' + name + b'\n'))

    def test_fstat_error_closes_file(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'payload'
            path.write_bytes(b'x')
            fd = os.open(path, os.O_RDONLY)
            with mock.patch.object(os, 'fstat', side_effect=OSError), self.assertRaises(OSError):
                verifier._checked_fd(fd, str(path))
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_reparse_parent_blocks_child_lookup(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'dir/file': b'x'})
            real = os.lstat
            def inspect(path, *args, **kwargs):
                self.assertNotEqual(Path(path), root / 'dir/file')
                if Path(path) == root / 'dir':
                    return types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
                return real(path, *args, **kwargs)
            with mock.patch.object(os, 'lstat', side_effect=inspect):
                report = verifier.verify_package(str(root))
            self.assertEqual(report.exit_code, 2)
            self.assertEqual(report.summary['files_hashed'], 0)

    def test_capability_probe_true_on_supported_posix(self):
        if not (hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY')):
            self.skipTest('non-POSIX build: documented path-based fallback applies')
        verifier = self._verifier()
        self.assertTrue(verifier._supports_dirfd_open(),
                        'os.open(dir_fd=...) is accepted on this POSIX build')

    def test_nested_file_runs_real_dirfd_relative_helper(self):
        """A regular nested file must be opened through the dir_fd-relative
        helper on a supported build, not through the path-based fallback."""
        if not (hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY')):
            self.skipTest('non-POSIX build: documented path-based fallback applies')
        verifier = self._verifier()
        self.assertTrue(verifier._supports_dirfd_open(),
                        'capability probe must pass on this supported build')
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {
                'a.txt': b'A\n',
                'nested/deep/file.bin': b'nested payload\n',
            })
            nested = 'nested/deep/file.bin'
            relative_calls = []
            fallback_paths = []
            original_relative = verifier._open_verified_relative
            original_regular = verifier._open_verified_regular

            def relative_spy(rel, dirfd):
                relative_calls.append(rel)
                return original_relative(rel, dirfd)

            def regular_spy(path):
                fallback_paths.append(path)
                return original_regular(path)

            try:
                verifier._open_verified_relative = relative_spy
                verifier._open_verified_regular = regular_spy
                report = verifier.verify_package(str(root))
            finally:
                verifier._open_verified_relative = original_relative
                verifier._open_verified_regular = original_regular
        self.assertEqual(report.exit_code, 0, report.findings)
        self.assertEqual(report.status, 'clean')
        self.assertIn(nested, relative_calls,
                      'nested payload must be opened by the dir_fd-relative helper')
        self.assertNotIn(str(root / nested), fallback_paths,
                         'nested payload must not be opened by the path-based fallback')


class ManifestPathSafetyGapTests(unittest.TestCase):
    """Reviewer regression list: manifest entries with absolute,
    traversal, drive-qualified, UNC, ADS, control-character, and
    self-listing syntax must be rejected before any filesystem access
    (exit 2), and real filesystem failures (oversized name, unreadable
    file or directory) must surface as errors, not as missing files."""

    @staticmethod
    def _manifest_only(root, names):
        """A package whose only entry is SHA256SUMS with the given names;
        no payload files are created, so a passing test can never rely
        on the verifier reading a file outside the package."""
        root.mkdir(parents=True, exist_ok=True)
        text = ''.join(digest(b'x\n') + '  ' + name + '\n' for name in names)
        (root / 'SHA256SUMS').write_text(text, encoding='utf-8', newline='')
        return root

    def _expect_parse_rejection(self, name, fragment):
        with tempfile.TemporaryDirectory() as temp:
            root = self._manifest_only(Path(temp) / 'pkg', [name])
            proc = run_cli(str(root), '--json')
            self.assertEqual(
                proc.returncode, 2,
                'expected exit 2 for entry %r, got %s\nstdout: %s\nstderr: %s'
                % (name, proc.returncode, proc.stdout, proc.stderr))
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertEqual(doc['status'], 'error')
            self.assertIn(fragment, doc['error'])

    def test_absolute_path_entry_rejected(self):
        self._expect_parse_rejection('/etc/passwd', 'absolute or UNC-style')

    def test_traversal_entry_rejected(self):
        self._expect_parse_rejection('../escape.txt', 'escapes the package')

    def test_drive_qualified_entry_rejected(self):
        self._expect_parse_rejection('C:evil.txt', 'drive-qualified')

    def test_unc_style_entry_rejected(self):
        self._expect_parse_rejection('//server/share.txt', 'absolute or UNC-style')

    def test_backslash_entry_rejected(self):
        self._expect_parse_rejection('dir\\evil.txt', 'backslash')

    def test_alternate_data_stream_entry_rejected(self):
        self._expect_parse_rejection('file.txt:hidden', 'alternate data stream')

    def test_self_listing_manifest_rejected(self):
        self._expect_parse_rejection('SHA256SUMS', 'lists SHA256SUMS itself')

    def test_c0_control_char_in_name_rejected(self):
        self._expect_parse_rejection('evil\x1b.txt', 'control character')

    @unittest.skipUnless(CAN_CREATE_SYMLINK, 'cannot create symbolic links here; stubbed tests cover the path')
    def test_symlinked_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'pkg'
            real = Path(temp) / 'real'
            root.mkdir()
            real.mkdir()
            payload = b'data\n'
            (real / 'payload.txt').write_bytes(payload)
            (real / 'SHA256SUMS').write_text(
                digest(payload) + '  payload.txt\n', encoding='utf-8', newline='')
            os.symlink(str(real / 'SHA256SUMS'), str(root / 'SHA256SUMS'))
            proc = run_cli(str(root), '--json')
            self.assertEqual(
                proc.returncode, 2,
                'expected exit 2 for symlinked SHA256SUMS, got %s\n%s\n%s'
                % (proc.returncode, proc.stdout, proc.stderr))
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertEqual(doc['status'], 'error')
            self.assertIn('must not be a symbolic link', doc['error'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX NAME_MAX (ENAMETOOLONG) behavior')
    def test_oversized_name_reported_unreadable_not_missing(self):
        # A 300-byte path component exceeds NAME_MAX (255) on the
        # filesystems here, so stat fails with a hard error: it must be
        # reported as unreadable (exit 2), not silently as "missing".
        with tempfile.TemporaryDirectory() as temp:
            name = 'a' * 300
            root = self._manifest_only(Path(temp) / 'pkg', [name])
            proc = run_cli(str(root), '--json')
            self.assertEqual(
                proc.returncode, 2,
                'expected exit 2 for oversized name, got %s\n%s\n%s'
                % (proc.returncode, proc.stdout, proc.stderr))
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertEqual(doc['summary']['missing_files'], 0)
            self.assertGreaterEqual(doc['summary']['errors'], 1)
            self.assertTrue(
                any(f['reason'] == 'unreadable' for f in doc['findings']),
                doc['findings'])

    @unittest.skipUnless(hasattr(os, 'geteuid') and os.geteuid() != 0,
                         'requires non-root POSIX (root bypasses file permissions)')
    def test_unreadable_file_reported_unreadable_not_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'locked.txt': b'secret\n'})
            os.chmod(str(root / 'locked.txt'), 0)
            proc = run_cli(str(root), '--json')
            self.assertEqual(
                proc.returncode, 2,
                'expected exit 2 for unreadable file, got %s\n%s\n%s'
                % (proc.returncode, proc.stdout, proc.stderr))
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertEqual(doc['summary']['missing_files'], 0)
            self.assertGreaterEqual(doc['summary']['errors'], 1)
            self.assertTrue(
                any(f['reason'] == 'unreadable' for f in doc['findings']),
                doc['findings'])

    @unittest.skipUnless(hasattr(os, 'geteuid') and os.geteuid() != 0,
                         'requires non-root POSIX (root bypasses file permissions)')
    def test_unreadable_directory_reported_scan_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'open.txt': b'ok\n'})
            secret = root / 'secret'
            secret.mkdir()
            (secret / 'hidden.txt').write_bytes(b'hidden\n')
            os.chmod(str(secret), 0)
            proc = run_cli(str(root), '--json')
            self.assertEqual(
                proc.returncode, 2,
                'expected exit 2 for unreadable directory, got %s\n%s\n%s'
                % (proc.returncode, proc.stdout, proc.stderr))
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 2)
            self.assertEqual(doc['summary']['missing_files'], 0)
            self.assertGreaterEqual(doc['summary']['errors'], 1)
            self.assertTrue(
                any(f['reason'] == 'scan-error' for f in doc['findings']),
                doc['findings'])

class StubbedOsRejectionTests(unittest.TestCase):
    """Symlink/special-file rejection exercised without real OS objects.

    On platforms where os.symlink/os.mkfifo are unavailable (e.g. some
    unprivileged Windows builds) the real-fixture tests above are skipped,
    but these stubs drive the verifier's exact decision code through the
    same error-reporting paths, everywhere.
    """

    def _verifier(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        return verifier

    @staticmethod
    def _stat(mode):
        return types.SimpleNamespace(st_mode=mode)

    def _lstat_stub(self, marker, mode):
        """Replace os.lstat so exactly `marker` reports `mode`."""
        real_lstat = os.lstat

        def fake_lstat(path, *args, **kwargs):
            if os.path.abspath(os.fsdecode(path)) == marker:
                return self._stat(mode)
            return real_lstat(path, *args, **kwargs)

        return fake_lstat

    def test_symlinked_root_rejected_via_lstat_stub(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'linked-root', {'a.txt': b'A\n'})
            fake = self._lstat_stub(os.path.abspath(str(root)),
                                    stat.S_IFLNK | 0o777)
            with mock.patch.object(os, 'lstat', side_effect=fake):
                with self.assertRaises(verifier.VerifyError) as ctx:
                    verifier.verify_package(str(root))
        self.assertIn('symbolic link or reparse point', str(ctx.exception))

    def test_symlinked_manifest_rejected_via_lstat_stub(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            fake = self._lstat_stub(os.path.abspath(str(root / 'SHA256SUMS')),
                                    stat.S_IFLNK | 0o777)
            with mock.patch.object(os, 'lstat', side_effect=fake):
                with self.assertRaises(verifier.VerifyError) as ctx:
                    verifier.verify_package(str(root))
        self.assertIn('SHA256SUMS must not be a symbolic link',
                      str(ctx.exception))

    def test_listed_symlink_entry_rejected_via_lstat_stub(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            fake = self._lstat_stub(os.path.abspath(str(root / 'a.txt')),
                                    stat.S_IFLNK | 0o777)
            with mock.patch.object(os, 'lstat', side_effect=fake):
                report = verifier.verify_package(str(root))
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.summary['missing_files'], 0)
        self.assertEqual(report.summary['errors'], 1)
        self.assertEqual(report.findings[0]['path'], 'a.txt')
        self.assertEqual(report.findings[0]['reason'], 'symlink')

    def test_listed_fifo_rejected_via_lstat_stub(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            # Both entries are listed and present on disk as regular files;
            # only lstat is faked, so the mode check at verify time sees a
            # FIFO and must classify it as a special file, not missing.
            root = make_package(Path(temp) / 'pkg',
                                {'a.txt': b'A\n', 'pipe.fifo': b'pipe\n'})
            fake = self._lstat_stub(os.path.abspath(str(root / 'pipe.fifo')),
                                    stat.S_IFIFO | 0o644)
            with mock.patch.object(os, 'lstat', side_effect=fake):
                report = verifier.verify_package(str(root))
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.summary['missing_files'], 0)
        self.assertEqual(report.summary['unexpected_files'], 0)
        self.assertEqual(report.summary['errors'], 1)
        self.assertEqual(report.findings[0]['path'], 'pipe.fifo')
        self.assertEqual(report.findings[0]['reason'], 'special-file')

    def test_unlisted_symlink_rejected_via_scandir_stub(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            root = make_package(Path(temp) / 'pkg', {'a.txt': b'A\n'})
            marker = os.path.abspath(str(root))

            class FakeLinkEntry:
                name = 'sneaky-link.bin'

                def stat(self, follow_symlinks=True):
                    return types.SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)

            class _Result:
                def __init__(self, items):
                    self._it = iter(items)

                def __iter__(self):
                    return self

                def __next__(self):
                    return next(self._it)

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            real_scandir = os.scandir

            def fake_scandir(path, *args, **kwargs):
                if os.path.abspath(os.fsdecode(path)) == marker:
                    return _Result(list(real_scandir(path)) + [FakeLinkEntry()])
                return real_scandir(path, *args, **kwargs)

            with mock.patch.object(os, 'scandir', side_effect=fake_scandir):
                report = verifier.verify_package(str(root))
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.summary['unexpected_files'], 0)
        self.assertEqual(report.summary['errors'], 1)
        self.assertEqual(report.summary['missing_files'], 0)
        link = [f for f in report.findings if f['path'] == 'sneaky-link.bin']
        self.assertEqual(len(link), 1)
        self.assertEqual(link[0]['reason'], 'symlink')
        self.assertIn('unlisted', link[0]['detail'])


class JsonSerializationTests(unittest.TestCase):
    """build_json is the single JSON contract for callers and the CLI.

    Regression guard: the document must contain exactly the documented
    keys, must be plain-JSON serializable, and building it must never
    mutate the Report or share mutable state with it (the CLI appends
    elapsed_seconds to the returned document in production)."""

    def test_build_json_contract_and_input_untouched(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))

        report = verifier.Report(
            summary={
                'manifest_entries': 2,
                'files_hashed': 1,
                'passed': 1,
                'checksum_mismatches': 1,
                'missing_files': 0,
                'unexpected_files': 0,
                'errors': 0,
                'bytes_hashed': 7,
            },
            findings=[
                {'path': 'source/README.md',
                 'reason': 'checksum-mismatch',
                 'detail': 'expected a, actual b'},
                {'path': 'café.txt',
                 'reason': 'unexpected',
                 'detail': 'present but unlisted'},
            ],
        )
        before_summary = copy.deepcopy(report.summary)
        before_findings = copy.deepcopy(report.findings)

        doc = verifier.build_json(report)

        # Exact documented contract: these keys, no more, no less.
        self.assertEqual(set(doc), {'exit_code', 'status', 'summary', 'findings'})
        self.assertEqual(doc['exit_code'], 1)
        self.assertEqual(doc['status'], 'failures')
        self.assertEqual(doc['summary'], before_summary)
        self.assertEqual(len(doc['findings']), 2)
        for item in doc['findings']:
            self.assertEqual(set(item), {'path', 'reason', 'detail'})

        # It must serialize to exactly one JSON object and round-trip.
        text = json.dumps(doc)
        self.assertEqual(json.loads(text), doc)

        # Caller mutation of the returned document must not leak into the
        # report (main() appends elapsed_seconds to the copy it gets back).
        doc['summary']['elapsed_seconds'] = 0.5
        doc['findings'][0]['reason'] = 'mutated'
        doc['status'] = 'mutated'
        self.assertNotIn('elapsed_seconds', report.summary)
        self.assertEqual(report.summary, before_summary)
        self.assertEqual(report.findings, before_findings)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(report.status, 'failures')


if __name__ == '__main__':
    unittest.main()
