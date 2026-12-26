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
import warnings
import zipfile
import zlib
try:
    import lzma  # optional CPython extension, absent on minimal builds
except ImportError:
    lzma = None
from pathlib import Path
from unittest import mock

import test_offline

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


# ZIP local file header and central directory entry layouts, as offsets
# from the 4-byte signature: (name_len_off, flags_off, method_off, name_off).
_ZIP_HEADER_TARGETS = (
    (b'PK\x03\x04', 26, 6, 8, 30),   # local file header
    (b'PK\x01\x02', 28, 8, 10, 46),  # central directory entry
)


def patch_zip_member(path: Path, name: str, flags: int = None,
                     compress_type: int = None) -> Path:
    """Rewrite one member's raw header metadata in a ZIP archive.

    CPython's zipfile writer silently clears flag bits it does not
    understand (e.g. the encryption bit) and refuses to emit compress
    methods it cannot decompress, so hostile archives (encrypted
    members, exotic compression methods) are crafted by writing the
    archive normally and patching the bytes afterward.  ``flags`` are
    ORed into the existing header flag field; ``compress_type``
    replaces the method field.  Every matching local and central
    directory entry is patched.
    """
    data = bytearray(path.read_bytes())
    name_bytes = name.encode('utf-8')
    for signature, nlen_off, flags_off, method_off, name_off in _ZIP_HEADER_TARGETS:
        i = 0
        while (i := data.find(signature, i)) != -1:
            nlen = int.from_bytes(data[i + nlen_off:i + nlen_off + 2], 'little')
            if data[i + name_off:i + name_off + nlen] == name_bytes:
                if flags is not None:
                    cur = int.from_bytes(data[i + flags_off:i + flags_off + 2], 'little')
                    data[i + flags_off:i + flags_off + 2] = (cur | flags).to_bytes(2, 'little')
                if compress_type is not None:
                    data[i + method_off:i + method_off + 2] = compress_type.to_bytes(2, 'little')
            i += 1
    path.write_bytes(bytes(data))
    return path


def craft_nul_truncated_name(path: Path, name: str, nul_index: int) -> Path:
    """Replace the *nul_index*-th character of every occurrence of member
    name *name* (local header and central directory) with a NUL byte.

    CPython's ``zipfile`` refuses to write such a name, so the archive is
    crafted after the fact: a same-length byte swap keeps every header
    offset valid, but the raw stored name now contains ``\\x00`` and
    ``ZipInfo.filename`` (which truncates at the first NUL) no longer
    matches the raw ``ZipInfo.orig_filename``.
    """
    name_bytes = name.encode('utf-8')
    data = bytearray(path.read_bytes())
    hits = 0
    # (signature, name offset, filename-length offset) per header type;
    # the two headers do not keep their length field in the same place.
    for signature, name_offset, nlen_offset in (
            (b'PK\x03\x04', 30, 26), (b'PK\x01\x02', 46, 28)):
        i = 0
        while (i := data.find(signature, i)) != -1:
            nlen = int.from_bytes(data[i + nlen_offset:i + nlen_offset + 2],
                                 'little')
            if nlen == len(name_bytes) \
                    and data[i + name_offset:i + name_offset + len(name_bytes)] \
                    == name_bytes:
                data[i + name_offset + nul_index] = 0
                hits += 1
            i += 1
    assert hits >= 2, f'expected the name in both headers, patched {hits}'
    path.write_bytes(bytes(data))
    return path


def make_zip(path: Path, members: dict, member_options: dict = None,
             compression: int = zipfile.ZIP_STORED) -> Path:
    """Create a ZIP archive at *path* from {name: bytes}.

    ``member_options`` maps a member name to raw header metadata
    (``flags``, ``compress_type``) applied via :func:`patch_zip_member`
    after the archive is written.  The SHA256SUMS digest lines follow
    the generator format (lowercase hex + two spaces + name + LF) and
    exclude the manifest itself.
    """
    options = member_options or {}
    manifest = ''.join(
        digest(data) + '  ' + name + '\n' for name, data in members.items()
        if name != 'SHA256SUMS')
    with zipfile.ZipFile(path, 'w', compression=compression) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        if manifest:
            zf.writestr('SHA256SUMS', manifest)
    for name, opt in options.items():
        patch_zip_member(path, name, flags=opt.get('flags'),
                         compress_type=opt.get('compress_type'))
    return path


def zip_corrupt_member_data(data: bytes, name: str, offset: int = 0,
                            length: int = 8) -> bytes:
    """Return *data* with *length* bytes flipped inside the local file
    data of member *name*, starting *offset* bytes after that member's
    local header.

    The local header, central directory, and every other member stay
    byte-identical, so member lookup and archive structure remain valid
    and the damage surfaces only while the member stream is read -- the
    shape of a torn write or bit rot.  Callers choose offset/length to
    land inside the compressed payload.
    """
    needle = name.encode('utf-8')
    idx = 0
    while True:
        start = data.find(b'PK\x03\x04', idx)
        if start < 0:
            raise AssertionError(f'no local file header for {name!r}')
        nlen = int.from_bytes(data[start + 26:start + 28], 'little')
        elen = int.from_bytes(data[start + 28:start + 30], 'little')
        if data[start + 30:start + 30 + nlen] == needle:
            base = start + 30 + nlen + elen + offset
            if base + length > len(data):
                raise AssertionError(
                    'corruption window runs past end of archive')
            out = bytearray(data)
            for j in range(base, base + length):
                out[j] ^= 0xFF
            return bytes(out)
        idx = start + 4


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, '-B', str(CLI), *args],
        capture_output=True, text=True, timeout=120,
    )


def zip_posix_member(zf: zipfile.ZipFile, name: str, mode: int,
                     payload: bytes = b'plain-bytes') -> None:
    """Add a ZIP member whose POSIX file type comes from Unix mode bits
    in ``external_attr`` with ``create_system = 3`` (e.g. 0o120777 for
    a symbolic link, 0o010600 for a FIFO).  The payload is inert
    bytes only: no real link or special device is ever created."""
    info = zipfile.ZipInfo(name)
    info.create_system = 3
    info.external_attr = (mode & 0o77777777777) << 16
    info.compress_type = zipfile.ZIP_STORED
    zf.writestr(info, payload)


def make_streamed_zip(temp: str) -> Path:
    """Streamed-payload / Unicode-name regression fixture (fixture creation
    only; the tests verify).  A ZIP_DEFLATED archive with an empty member
    named 'café folder/空.txt' and 'big file.bin' holding
    b'0123456789abcdef' repeated 1,048,576 times followed by b'end'
    (1,048,576 * 16 + 3 == 16,777,219 payload bytes, ~16 MiB)."""
    payload = b'0123456789abcdef' * 1_048_576 + b'end'
    return make_zip(Path(temp) / 'streamed.zip',
                    {'café folder/空.txt': b'', 'big file.bin': payload},
                    compression=zipfile.ZIP_DEFLATED)


def invalid_utf8_name_zip(path: Path, flag_local: bool,
                          flag_central: bool) -> Path:
    """Build a clean one-member ZIP and replace the stored name of
    member ``a.txt`` with a same-length run of bytes that is not valid
    UTF-8 (same length, so all header offsets stay valid), re-flagging
    the UTF-8 bit per header when requested.

    CPython's ``zipfile`` refuses to write such a name, so the archive
    is crafted after the fact.  Only the requested headers are patched:
    flagging both covers the central-directory decode path, while
    ``flag_local`` alone leaves the central directory clean so the
    failure surfaces when the member is opened instead.
    """
    zp = make_zip(path, {'a.txt': b'A\n'})
    raw = bytearray(zp.read_bytes())
    bad = b'\xff\xfe\xfd\xfc\xfb'
    idx = raw.find(b'PK\x03\x04')
    if flag_local:
        raw[idx + 30:idx + 35] = bad
        raw[idx + 6:idx + 8] = (0x0800).to_bytes(2, 'little')
    idx = raw.find(b'PK\x01\x02')
    if flag_central:
        raw[idx + 46:idx + 51] = bad
        raw[idx + 8:idx + 10] = (0x0800).to_bytes(2, 'little')
    zp.write_bytes(bytes(raw))
    return zp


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


class ZipPackageTests(unittest.TestCase):
    """ZIP archive packages (the generator export format), verified in
    place without extraction.  The hostile fixtures (encrypted members,
    unsupported compression methods) are crafted by raw-patching the
    written headers, because CPython's zipfile writer would clear or
    reject those fields itself."""

    def test_zip_happy_path_stored(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {
                'BUILD-OFFLINE.txt': b'build offline\n',
                'source/README.md': b'# repo\n',
                'dependencies/Lib-1.3.0.zip': b'PK\x03\x04payload',
            })
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        s = doc['summary']
        self.assertEqual(s['manifest_entries'], 3)
        self.assertEqual(s['files_hashed'], 3)
        self.assertEqual(s['passed'], 3)
        self.assertEqual(s['checksum_mismatches'], 0)
        self.assertEqual(s['missing_files'], 0)
        self.assertEqual(s['unexpected_files'], 0)
        self.assertEqual(s['errors'], 0)
        self.assertGreater(s['bytes_hashed'], 0)
        self.assertEqual(doc['findings'], [])
        self.assertEqual(doc['status'], 'clean')

    def test_zip_happy_path_deflated(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'data.txt': b'hello\n'},
                          compression=zipfile.ZIP_DEFLATED)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['checksum_mismatches'], 0)

    def test_streamed_unicode_names_deflated_payload(self):
        """Permanent regression: a deflated archive with UTF-8 folder and
        file names and a ~16 MiB payload must verify clean in place via
        the CLI -- streamed, never extracted -- hashing exactly the
        payload bytes (the empty member contributes none)."""
        with tempfile.TemporaryDirectory() as temp:
            zp = make_streamed_zip(temp)
            before_zip = zp.read_bytes()
            before_dir = sorted(p.name for p in Path(temp).iterdir())

            proc = run_cli(str(zp), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 0)
            self.assertEqual(doc['status'], 'clean')
            self.assertEqual(doc['findings'], [])
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 2)
            self.assertEqual(s['files_hashed'], 2)
            self.assertEqual(s['passed'], 2)
            self.assertEqual(s['checksum_mismatches'], 0)
            self.assertEqual(s['missing_files'], 0)
            self.assertEqual(s['unexpected_files'], 0)
            self.assertEqual(s['errors'], 0)
            self.assertEqual(s['bytes_hashed'], 16_777_219)

            # Verification must not alter the ZIP bytes or the directory
            # (no extraction of the payload or the empty Unicode member).
            self.assertEqual(zp.read_bytes(), before_zip)
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()),
                             before_dir)

    def test_zip_happy_path_bzip2_and_lzma(self):
        for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            with self.subTest(method=method):
                with tempfile.TemporaryDirectory() as temp:
                    zp = make_zip(Path(temp) / 'pkg.zip',
                                  {'data.txt': b'hello\n' * 64},
                                  compression=method)
                    proc = run_cli(str(zp))
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

    def test_zip_directory_member_is_not_unexpected(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('data.txt', b'hello\n')
                zf.writestr('subdir/', b'')  # plain directory entry
                zf.writestr('SHA256SUMS', digest(b'hello\n') + '  data.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)['findings'], [])

    def test_zip_directory_entry_with_payload_exit_one(self):
        """Regression: a trailing-slash entry with a non-empty payload used
        to be skipped before any payload check and pass clean.  Directory
        entries carry no payload bytes, so the hidden data is now rejected
        as unexpected content (exit 1), while the well-formed file member
        still verifies."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('data.txt', b'hello\n')
                zf.writestr('extra/', b'not empty')
                zf.writestr('SHA256SUMS',
                            digest(b'hello\n') + '  data.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'failures')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('extra/', 'directory_entry_has_payload'), reasons)
        self.assertEqual(doc['summary']['unexpected_files'], 1)
        self.assertEqual(doc['summary']['errors'], 0)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['bytes_hashed'], 6)

    def test_zip_directory_entry_with_payload_deflated_exit_one(self):
        """Regression: the same rejection when the hidden payload is
        deflated — the verifier rejects on the recorded payload size,
        with no decompression performed."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('data.txt', b'hello\n' * 8)
                zf.writestr('extra/', b'hidden payload here')
                zf.writestr('SHA256SUMS',
                            digest(b'hello\n' * 8) + '  data.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('extra/', 'directory_entry_has_payload'), reasons)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['bytes_hashed'], 48)

    def test_zip_listed_posix_dir_bit_payload_exit_one(self):
        """Regression: an entry carrying the POSIX directory bit
        (0o40755) but no trailing slash used to classify as a regular
        file, so a listed member whose manifest digest matched the
        hidden payload verified clean.  The directory bit classifies it
        as a directory, so the non-empty payload is now rejected
        (exit 1) while the well-formed file member still verifies."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('data.txt', b'hello\n')
                zip_posix_member(zf, 'extra', 0o40755, b'not empty')
                zf.writestr('SHA256SUMS',
                            digest(b'not empty') + '  extra\n'
                            + digest(b'hello\n') + '  data.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'failures')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('extra', 'directory_entry_has_payload'), reasons)
        self.assertEqual(doc['summary']['checksum_mismatches'], 1)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['bytes_hashed'], 6)

    def test_zip_unlisted_empty_dir_encrypted_flag(self):
        """Regression: an unlisted *empty* directory entry carrying the
        encryption flag (bit 0) used to be skipped before any flag check
        and verified clean.  The flag is a per-member error condition,
        so the run must fail with an 'encrypted-member' error (exit 2)
        in both JSON and human output, while the well-formed file
        member still verifies.  The manifest cannot list the entry
        (trailing-slash names fail manifest validation), so the archive
        is built with an explicit manifest and raw-patched headers."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zf.writestr('empty/', b'')  # unlisted plain directory entry
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            patch_zip_member(zp, 'empty/', flags=0x1)
            # Sanity: the raw patch survived the round trip in both the
            # local and the central directory header.
            self.assertTrue(zipfile.ZipFile(zp).getinfo('empty/').flag_bits
                            & 0x1)
            proc = run_cli(str(zp), '--json')
            doc = json.loads(proc.stdout)
            text_proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('empty/', 'encrypted-member'), reasons)
        detail = next(f for f in doc['findings']
                      if f['path'] == 'empty/')['detail']
        self.assertIn('encrypted', detail)
        self.assertEqual(doc['summary']['errors'], 1)
        self.assertEqual(doc['summary']['unexpected_files'], 0)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['bytes_hashed'], len(b'fine\n'))
        # Human mode surfaces the same finding with the error verdict.
        self.assertEqual(text_proc.returncode, 2,
                         text_proc.stderr + text_proc.stdout)
        self.assertNotIn('Traceback', text_proc.stderr)
        self.assertIn('errors (unsafe/unreadable) : 1', text_proc.stdout)
        self.assertIn('result: error (exit 2)', text_proc.stdout)
        line = next(l for l in text_proc.stdout.splitlines()
                    if 'empty/' in l)
        self.assertIn('[encrypted-member]', line)

    def test_zip_unlisted_empty_dir_unsupported_compression(self):
        """Regression: an unlisted *empty* directory entry recorded with
        an unsupported compression method (99) used to be skipped before
        any method check and verified clean.  The unsupported method is
        a per-member error condition, so the run must fail with an
        'unsupported-compression' error (exit 2) in both JSON and human
        output, while the well-formed file member still verifies."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zf.writestr('empty/', b'')  # unlisted plain directory entry
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            patch_zip_member(zp, 'empty/', compress_type=99)
            # Sanity: the raw patch survived the writer round trip.
            self.assertEqual(zipfile.ZipFile(zp).getinfo('empty/')
                             .compress_type, 99)
            proc = run_cli(str(zp), '--json')
            doc = json.loads(proc.stdout)
            text_proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertNotIn('NotImplementedError', proc.stderr)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('empty/', 'unsupported-compression'), reasons)
        detail = next(f for f in doc['findings']
                      if f['path'] == 'empty/')['detail']
        self.assertIn('unsupported', detail)
        self.assertEqual(doc['summary']['errors'], 1)
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['bytes_hashed'], len(b'fine\n'))
        # Human mode surfaces the same finding with the error verdict.
        self.assertEqual(text_proc.returncode, 2,
                         text_proc.stderr + text_proc.stdout)
        self.assertNotIn('Traceback', text_proc.stderr)
        self.assertIn('errors (unsafe/unreadable) : 1', text_proc.stdout)
        self.assertIn('result: error (exit 2)', text_proc.stdout)
        line = next(l for l in text_proc.stdout.splitlines()
                    if 'empty/' in l)
        self.assertIn('[unsupported-compression]', line)

    def test_zip_checksum_mismatch_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                # Deliberately wrong recorded digest for a.txt.
                zf.writestr('SHA256SUMS', digest(b'B\n') + '  a.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('a.txt', 'checksum-mismatch'), reasons)
        self.assertEqual(doc['summary']['checksum_mismatches'], 1)

    def test_zip_missing_listed_member_exit_one(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('SHA256SUMS',
                            digest(b'gone\n') + '  missing/gone.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('missing/gone.txt', 'missing'), reasons)
        self.assertEqual(doc['summary']['missing_files'], 1)


    def test_zip_duplicate_member(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with warnings.catch_warnings():
                # Writing a duplicate name is exactly what we want to test;
                # silence the writer's own warning about it.
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(zp, 'w') as zf:
                    zf.writestr('dup.txt', b'one\n')
                    zf.writestr('dup.txt', b'two\n')
                    zf.writestr('SHA256SUMS', digest(b'one\n') + '  dup.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('dup.txt', 'duplicate-member'), reasons)

    def test_zip_file_directory_name_conflict(self):
        """A regular file must not also name a directory in the same archive:
        one path cannot be both a file and the parent of another member.

        Both explicit directory entries and slash-delimited ancestors are
        checked against the regular-file names (including SHA256SUMS), in
        every archive order, while a legitimate directory tree, a shared
        parent, and an unrelated file name all stay clean.
        """
        # (members in archive order, conflicting names expected as findings)
        cases = (
            # Rejected: 'a' is a regular file and also the parent of a/b.
            ({'a': b'one\n', 'a/b': b'two\n'}, ('a',)),
            ({'a/b': b'two\n', 'a': b'one\n'}, ('a',)),
            # Rejected: 'a' is a regular file and an explicit directory entry.
            ({'a': b'one\n', 'a/': b''}, ('a',)),
            ({'a/': b'', 'a': b'one\n'}, ('a',)),
            # Rejected: 'a' is a regular file but an empty explicit
            # directory a/b/ sits beneath it, in both archive orders.
            ({'a': b'one', 'a/b/': b''}, ('a',)),
            ({'a/b/': b'', 'a': b'one'}, ('a',)),
            # Rejected: a deeper empty directory a/b/c/ still implies the
            # directory 'a' that the regular file 'a' also occupies.
            ({'a': b'one', 'a/b/c/': b''}, ('a',)),
            ({'a/b/c/': b'', 'a': b'one'}, ('a',)),
            # Punctuation can sort between a file and its descendants.
            ({'a': b'x', 'a-': b'y', 'a/b': b'z', 'a/b/c/': b''}, ('a', 'a/b')),
            ({'a/' + 'd/' * 2000: b'', 'a': b'x'}, ('a',)),
            ({'a': b'x', 'a/' + 'd/' * 2000 + 'file': b'y'}, ('a',)),
            # Accepted: nested explicit directories a/ and a/b/ with a regular
            # file a/b/c living inside them; no file is named a or a/b, so the
            # nested directory entries must not produce a conflict.
            ({'a/': b'', 'a/b/': b'', 'a/b/c': b'data\n'}, ()),
            # Accepted: a/ is a directory alongside a/b (no file named a).
            ({'a/': b'', 'a/b': b'two\n'}, ()),
            # Accepted: a/b and a/c share the parent directory a/.
            ({'a/b': b'one\n', 'a/c': b'two\n'}, ()),
            # Accepted: unrelated file a and file ab/c (a is not ab's parent).
            ({'a': b'one\n', 'ab/c': b'two\n'}, ()),
        )
        for members, expected_conflicts in cases:
            with tempfile.TemporaryDirectory() as temp:
                zp = Path(temp) / 'pkg.zip'
                # Directory entries (trailing slash) are never listed in the
                # manifest; only the regular files carry digest lines.
                manifest = ''.join(
                    digest(data) + '  ' + name + '\n'
                    for name, data in members.items()
                    if not name.endswith('/'))
                with zipfile.ZipFile(zp, 'w') as zf:
                    for name, data in members.items():
                        zf.writestr(name, data)
                    zf.writestr('SHA256SUMS', manifest)
                proc = run_cli(str(zp), '--json')
            doc = json.loads(proc.stdout)
            conflicts = tuple(sorted(
                f['path'] for f in doc['findings']
                if f['reason'] == 'file-directory-conflict'))
            if expected_conflicts:
                self.assertEqual(proc.returncode, 2,
                                 'members=%r -> %s' % (members, proc.stdout))
                self.assertEqual(conflicts, expected_conflicts,
                                 'members=%r -> %s' % (members, proc.stdout))
            else:
                self.assertEqual(proc.returncode, 0,
                                 'members=%r -> %s' % (members, proc.stdout))
                self.assertEqual(conflicts, (),
                                 'members=%r -> %s' % (members, proc.stdout))

    def test_zip_unsafe_names_in_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'x\n')
                zf.writestr('../etc/passwd', b'pwn\n')
                zf.writestr('a\\b.txt', b'pwn\n')
                zf.writestr('/abs.txt', b'pwn\n')
                zf.writestr('SHA256SUMS', digest(b'x\n') + '  ok.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('../etc/passwd', 'unsafe-name'), reasons)
        self.assertIn(('a\\b.txt', 'unsafe-name'), reasons)
        self.assertIn(('/abs.txt', 'unsafe-name'), reasons)

    def test_zip_encrypted_listed_member(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'secret.txt': b'x\n'},
                          member_options={'secret.txt': {'flags': 0x1}})
            # Sanity: the raw patch survived the round trip through zipfile.
            self.assertTrue(zipfile.ZipFile(zp).getinfo('secret.txt')
                            .flag_bits & 0x1)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('secret.txt', 'encrypted-member'), reasons)
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_encrypted_unlisted_member(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip',
                          {'ok.txt': b'x\n', 'hidden.txt': b'y\n'},
                          member_options={'hidden.txt': {'flags': 0x1}})
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('hidden.txt', 'encrypted-member'), reasons)

    def test_zip_unsupported_compression_listed_member(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'odd.bin': b'xyz'},
                          member_options={'odd.bin': {'compress_type': 99}})
            self.assertEqual(zipfile.ZipFile(zp).getinfo('odd.bin')
                             .compress_type, 99)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('odd.bin', 'unsupported-compression'), reasons)
        # The failure must be a clean finding, not a leaked exception.
        self.assertNotIn('Traceback', proc.stderr)
        self.assertNotIn('NotImplementedError', proc.stderr)

    def test_zip_unsupported_compression_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'odd.bin': b'xyz'},
                          member_options={'SHA256SUMS': {'compress_type': 99}})
            self.assertEqual(zipfile.ZipFile(zp).getinfo('SHA256SUMS')
                             .compress_type, 99)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertIn('unsupported compression', doc['error'])
        self.assertNotIn('Traceback', proc.stderr)
        self.assertNotIn('NotImplementedError', proc.stderr)

    def test_zip_file_without_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('data.txt', b'hello\n')
            proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertIn('SHA256SUMS manifest is missing', proc.stderr)

    def test_zip_garbage_file_is_not_a_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            zp.write_bytes(b'this is not a zip archive at all\n')
            proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertIn('does not exist or is not a directory', proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_listed_symlink_member_cannot_pass(self):
        """A member carrying Unix symlink mode bits (0o120777) is a
        'symlink' finding even when its payload digest is listed
        correctly: it must not be hashed, followed, opened as a local
        path, or extracted, and the run must not come back clean."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zip_posix_member(zf, 'alias.txt', 0o120777)
                zf.writestr('SHA256SUMS',
                            digest(b'fine\n') + '  ok.txt\n'
                            + digest(b'plain-bytes') + '  alias.txt\n')
            # Sanity: the POSIX type survived the writer round trip.
            self.assertEqual(zipfile.ZipFile(zp).getinfo('alias.txt')
                             .external_attr >> 28, 0xA)
            proc = run_cli(str(zp), '--json')
            on_disk = sorted(p.name for p in Path(temp).iterdir())
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('alias.txt', 'symlink'), reasons)
        detail = next(f for f in doc['findings']
                      if f['path'] == 'alias.txt')['detail']
        self.assertIn('listed member is a symbolic link', detail)
        self.assertIn('links are rejected for this format', detail)
        s = doc['summary']
        # The symlink member itself was never hashed (not followed).
        self.assertEqual(s['passed'], 1)
        self.assertEqual(s['files_hashed'], 1)
        self.assertEqual(s['bytes_hashed'], len(b'fine\n'))
        self.assertEqual(s['errors'], 1)
        self.assertEqual(s['missing_files'], 0)
        self.assertEqual(s['unexpected_files'], 0)
        self.assertEqual(on_disk, ['pkg.zip'])  # nothing extracted

    def test_zip_listed_fifo_member_rejected(self):
        """A member carrying Unix FIFO mode bits (0o010600) is a
        'special-file' finding, not a clean hash, even with a correct
        digest listed."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zip_posix_member(zf, 'pipe', 0o010600)
                zf.writestr('SHA256SUMS',
                            digest(b'plain-bytes') + '  pipe\n')
            # Sanity: the POSIX type survived the writer round trip.
            self.assertEqual(zipfile.ZipFile(zp).getinfo('pipe')
                             .external_attr >> 28, 0x1)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('pipe', 'special-file'), reasons)
        detail = next(f for f in doc['findings']
                      if f['path'] == 'pipe')['detail']
        self.assertIn('special file', detail)
        s = doc['summary']
        self.assertEqual(s['passed'], 0)
        self.assertEqual(s['files_hashed'], 0)
        self.assertEqual(s['errors'], 1)

    def test_zip_unlisted_symlink_and_fifo_rejected(self):
        """Symlink and FIFO members absent from a valid manifest are
        per-member 'symlink'/'special-file' errors (exit 2), not mere
        'unexpected' files (exit 1)."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zip_posix_member(zf, 'sneaky/link', 0o120777)
                zip_posix_member(zf, 'sneaky/pipe', 0o010600)
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('sneaky/link', 'symlink'), reasons)
        self.assertIn(('sneaky/pipe', 'special-file'), reasons)
        link_detail = next(f for f in doc['findings']
                           if f['path'] == 'sneaky/link')['detail']
        pipe_detail = next(f for f in doc['findings']
                           if f['path'] == 'sneaky/pipe')['detail']
        self.assertIn('unlisted symbolic link', link_detail)
        self.assertIn('unlisted special file', pipe_detail)
        self.assertEqual(doc['summary']['errors'], 2)
        self.assertEqual(doc['summary']['unexpected_files'], 0)
        self.assertEqual(doc['summary']['passed'], 1)

    def test_zip_unexpected_ordinary_file_exit_one(self):
        """An unlisted *ordinary* file in a valid manifest archive is
        an exit-1 'unexpected' finding, distinct from the exit-2
        disallowed member types (symlink/special-file)."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zf.writestr('extra/notes.txt', b'surprise\n')
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 1)
        self.assertEqual(doc['status'], 'failures')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('extra/notes.txt', 'unexpected'), reasons)
        self.assertNotIn('symlink', {r for _, r in reasons})
        self.assertNotIn('special-file', {r for _, r in reasons})
        self.assertEqual(doc['summary']['unexpected_files'], 1)
        self.assertEqual(doc['summary']['errors'], 0)
        self.assertEqual(doc['summary']['passed'], 1)

    def test_zip_disallowed_members_text_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zip_posix_member(zf, 'alias.txt', 0o120777)
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertIn('errors (unsafe/unreadable) : 1', proc.stdout)
        self.assertIn('result: error (exit 2)', proc.stdout)
        line = next(l for l in proc.stdout.splitlines()
                    if 'alias.txt' in l)
        self.assertIn('[symlink]', line)
        self.assertIn('links are rejected for this format', line)

    def test_zip_unexpected_file_text_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'fine\n')
                zf.writestr('extra/notes.txt', b'surprise\n')
                zf.writestr('SHA256SUMS', digest(b'fine\n') + '  ok.txt\n')
            proc = run_cli(str(zp))
        self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
        self.assertNotIn('Traceback', proc.stderr)
        self.assertIn('unexpected files           : 1', proc.stdout)
        self.assertIn('result: failures (exit 1)', proc.stdout)
        line = next(l for l in proc.stdout.splitlines()
                    if 'extra/notes.txt' in l)
        self.assertIn('[unexpected]', line)
        self.assertIn('not listed in SHA256SUMS', line)

    def _corrupt_zip(self, temp: str, *, compression: int,
                     offset: int, length: int) -> Path:
        """A two-member archive (payload + manifest) with one damage
        window inside the payload member's local file data; the local
        and central headers and the manifest stay intact, so the damage
        surfaces only when the payload stream is read."""
        payload = b'0123456789abcdef' * 40
        zp = Path(temp) / 'pkg.zip'
        with zipfile.ZipFile(zp, 'w', compression=compression) as zf:
            zf.writestr('payload.bin', payload)
            zf.writestr('SHA256SUMS', digest(payload) + '  payload.bin\n')
        zp.write_bytes(zip_corrupt_member_data(
            zp.read_bytes(), 'payload.bin', offset, length))
        with zipfile.ZipFile(zp) as zf:  # structure must stay intact
            self.assertEqual(zf.namelist(), ['payload.bin', 'SHA256SUMS'])
        return zp

    def test_zip_malformed_digest_line_exit_two(self):
        """A manifest line with an invalid digest is a controlled error
        (exit 2, status 'error') in both text and --json output -- never
        a traceback."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                # 'zz' is not a 64-character lowercase hex digest.
                zf.writestr('SHA256SUMS', 'zz  a.txt\n')
            json_proc = run_cli(str(zp), '--json')
            text_proc = run_cli(str(zp))
        self.assertEqual(json_proc.returncode, 2,
                         json_proc.stderr + json_proc.stdout)
        doc = json.loads(json_proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('invalid sha256 digest', doc['error'])
        self.assertNotIn('Traceback', json_proc.stderr)
        self.assertEqual(text_proc.returncode, 2,
                         text_proc.stderr + text_proc.stdout)
        self.assertNotIn('Traceback', text_proc.stderr)
        self.assertIn('invalid sha256 digest', text_proc.stderr)

    def test_zip_duplicate_manifest_path_exit_two(self):
        """Listing the same path twice in SHA256SUMS is a controlled
        error (exit 2, status 'error') -- not a crash or a clean pass."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                line = digest(b'A\n') + '  a.txt\n'
                zf.writestr('SHA256SUMS', line + line)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertIn('duplicate entry', doc['error'])
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_corrupt_compressed_member_exit_two(self):
        """A damaged DEFLATE payload (a zlib-level decode failure,
        e.g. 'invalid code lengths set') is a 'corrupt-member' error
        finding with exit 2 -- the zlib.error must not escape as a
        traceback.  The recorded digest is correct; only the compressed
        stream is damaged."""
        with tempfile.TemporaryDirectory() as temp:
            zp = self._corrupt_zip(temp, compression=zipfile.ZIP_DEFLATED,
                                   offset=0, length=8)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('payload.bin', 'corrupt-member'), reasons)
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_stored_member_crc_failure_exit_two(self):
        """A damaged STORED payload fails its CRC-32 check on read and
        must map to the same 'corrupt-member' error finding (exit 2)."""
        with tempfile.TemporaryDirectory() as temp:
            zp = self._corrupt_zip(temp, compression=zipfile.ZIP_STORED,
                                   offset=5, length=1)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('payload.bin', 'corrupt-member'), reasons)
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_corrupt_vs_wrong_checksum_distinct(self):
        """Corrupted bytes (an unreadable stream) and merely wrong
        bytes (a valid payload with a mismatching digest) are different
        failure classes: corrupt-member exits 2, checksum-mismatch
        exits 1."""
        with tempfile.TemporaryDirectory() as temp:
            corrupt_zip = self._corrupt_zip(
                temp, compression=zipfile.ZIP_DEFLATED,
                offset=0, length=8)
            corrupt_proc = run_cli(str(corrupt_zip), '--json')

            wrong_zip = Path(temp) / 'wrong.zip'
            with zipfile.ZipFile(wrong_zip, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                # Well-formed digest for different content.
                zf.writestr('SHA256SUMS', digest(b'B\n') + '  a.txt\n')
            wrong_proc = run_cli(str(wrong_zip), '--json')

        self.assertNotEqual(corrupt_proc.returncode, wrong_proc.returncode)
        corrupt_doc = json.loads(corrupt_proc.stdout)
        self.assertEqual(corrupt_doc['exit_code'], 2)
        self.assertEqual(corrupt_doc['status'], 'error')
        self.assertIn(('payload.bin', 'corrupt-member'),
                      {(f['path'], f['reason'])
                       for f in corrupt_doc['findings']})
        wrong_doc = json.loads(wrong_proc.stdout)
        self.assertEqual(wrong_doc['exit_code'], 1)
        self.assertEqual(wrong_doc['status'], 'failures')
        self.assertIn(('a.txt', 'checksum-mismatch'),
                      {(f['path'], f['reason'])
                       for f in wrong_doc['findings']})
        self.assertNotIn('Traceback', corrupt_proc.stderr)
        self.assertNotIn('Traceback', wrong_proc.stderr)

    def test_zip_json_contract_no_traceback(self):
        """Every controlled ZIP failure mode -- bad manifest digest,
        duplicate manifest path, damaged deflate stream, damaged stored
        CRC -- emits a parseable JSON object whose exit_code matches the
        process exit status, and never a Python traceback on stderr, in
        either --json or text mode."""
        with tempfile.TemporaryDirectory() as temp:
            cases = []
            zp = Path(temp) / 'digest.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                zf.writestr('SHA256SUMS', 'zz  a.txt\n')
            cases.append(zp)
            zp = Path(temp) / 'duplicate.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                line = digest(b'A\n') + '  a.txt\n'
                zf.writestr('SHA256SUMS', line + line)
            cases.append(zp)
            cases.append(self._corrupt_zip(
                temp, compression=zipfile.ZIP_DEFLATED,
                offset=0, length=8))
            cases.append(self._corrupt_zip(
                temp, compression=zipfile.ZIP_STORED,
                offset=5, length=1))

            for zp in cases:
                with self.subTest(package=zp.name):
                    proc = run_cli(str(zp), '--json')
                    self.assertEqual(proc.returncode, 2,
                                     proc.stderr + proc.stdout)
                    doc = json.loads(proc.stdout)  # must parse
                    self.assertEqual(doc['exit_code'], 2)
                    self.assertEqual(doc['status'], 'error')
                    self.assertNotIn('Traceback', proc.stderr)
                    text_proc = run_cli(str(zp))
                    self.assertEqual(text_proc.returncode, 2,
                                     text_proc.stderr + text_proc.stdout)
                    self.assertNotIn('Traceback', text_proc.stderr)


    def test_zip_truncated_eocd_exit_two(self):
        """A ZIP whose end-of-central-directory record is truncated
        (torn write / partial transfer) is rejected with exit 2,
        valid JSON, and no traceback on stderr."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'trunc.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                zf.writestr('SHA256SUMS', digest(b'A\n') + '  a.txt\n')
            raw = zp.read_bytes()
            # Chop off the last 35 bytes (EOCD signature + fields).
            zp.write_bytes(raw[:len(raw) - 35])
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_local_central_name_mismatch_listed(self):
        """A local file header name that differs from the central-directory
        name for a *listed* member is reported as 'corrupt-member' (exit 2),
        not confused with a checksum mismatch."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'nm.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                zf.writestr('SHA256SUMS', digest(b'A\n') + '  a.txt\n')
            raw = bytearray(zp.read_bytes())
            # Rename local header 'a.txt' to 'b.txt' (same length).
            idx = raw.find(b'PK\x03\x04')
            self.assertGreaterEqual(idx, 0)
            nlen = int.from_bytes(raw[idx + 26:idx + 28], 'little')
            self.assertEqual(raw[idx + 30:idx + 30 + nlen], b'a.txt')
            raw[idx + 30:idx + 30 + nlen] = b'b.txt'
            zp.write_bytes(bytes(raw))
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        self.assertIn(('a.txt', 'corrupt-member'), reasons)
        for f in doc['findings']:
            self.assertNotEqual(f['reason'], 'checksum-mismatch')
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_local_central_name_mismatch_manifest(self):
        """A local file header name that differs from the central-directory
        name for SHA256SUMS is a controlled error (exit 2, valid JSON,
        no traceback)."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'nm2.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('a.txt', b'A\n')
                zf.writestr('SHA256SUMS', digest(b'A\n') + '  a.txt\n')
            raw = bytearray(zp.read_bytes())
            # Rename local header 'SHA256SUMS' to 'ZHA256SUMS' (same len).
            idx = 0
            found = False
            while True:
                idx = raw.find(b'PK\x03\x04', idx)
                if idx == -1:
                    break
                nlen = int.from_bytes(raw[idx + 26:idx + 28], 'little')
                if raw[idx + 30:idx + 30 + nlen] == b'SHA256SUMS':
                    raw[idx + 30:idx + 30 + nlen] = b'ZHA256SUMS'
                    found = True
                    break
                idx += 1
            self.assertTrue(found, 'local SHA256SUMS header not found')
            zp.write_bytes(bytes(raw))
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertNotIn('Traceback', proc.stderr)

    def test_zip_invalid_utf8_flagged_name_exit_two(self):
        """A member name containing invalid UTF-8 bytes with the UTF-8
        flag (bit 0x0800) set is rejected with exit 2, valid JSON, no
        traceback, and a diagnostic attributed to the corrupt member
        name -- never to the manifest, whose content is well-formed."""
        with tempfile.TemporaryDirectory() as temp:
            zp = invalid_utf8_name_zip(Path(temp) / 'badutf.zip',
                                       flag_local=True, flag_central=True)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertNotIn('Traceback', proc.stderr)
        self.assertIn('corrupt ZIP member', doc['error'])
        self.assertNotIn('manifest', doc['error'])

    def test_zip_invalid_utf8_flagged_local_name_exit_two(self):
        """A UTF-8-flagged *local* header name with invalid bytes (the
        central directory stays clean, so the failure surfaces when the
        member is opened rather than at archive construction) is still
        rejected with exit 2 and a corrupt-member diagnostic, never
        mislabeled as a manifest problem."""
        with tempfile.TemporaryDirectory() as temp:
            zp = invalid_utf8_name_zip(Path(temp) / 'badutf.zip',
                                       flag_local=True, flag_central=False)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertNotIn('Traceback', proc.stderr)
        self.assertIn('corrupt ZIP member', doc['error'])
        self.assertNotIn('manifest', doc['error'])

    def test_zip_valid_utf8_member_name_verifies_clean(self):
        """A UTF-8-flagged member name with *valid* UTF-8 bytes is a
        normal, accepted member: the strict codec failure must never
        fire for well-formed names."""
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'cafe.zip', {'café.txt': b'C\n'})
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'clean')
        self.assertEqual(doc['summary']['passed'], 1)
        self.assertEqual(doc['summary']['errors'], 0)

    def test_zip_mixed_symlink_missing_mismatch_precedence(self):
        """A single ZIP can carry error-level and failure-level findings
        at once; the documented precedence must hold: the symlink error
        beats the co-present mismatch and missing entries (exit 2,
        'error'), while the same fixture without the link degrades to
        the exit 1 'failures' state.  All three finding kinds stay
        co-present in the report; nothing is masked by the others."""
        with tempfile.TemporaryDirectory() as temp:
            def build(with_link: bool) -> Path:
                zp = Path(temp) / 'pkg.zip'
                with zipfile.ZipFile(zp, 'w') as zf:
                    zf.writestr('ok.txt', b'fine\n')
                    zf.writestr('bad.txt', b'data\n')
                    if with_link:
                        # POSIX symlink type bits in external_attr only;
                        # no real filesystem link is ever created.
                        zip_posix_member(zf, 'alias.bin', 0o120777)
                    zf.writestr('SHA256SUMS',
                                digest(b'fine\n') + '  ok.txt\n'
                                + digest(b'WRONG\n') + '  bad.txt\n'
                                + digest(b'gone\n') + '  missing/gone.txt\n')
                return zp

            zp = build(True)
            # Sanity: the POSIX symlink type survived the writer round trip.
            self.assertEqual(zipfile.ZipFile(zp).getinfo('alias.bin')
                             .external_attr >> 28, 0xA)

            # --json: exactly one parseable document, no progress noise.
            proc = run_cli(str(zp), '--json')
            doc = json.loads(proc.stdout)  # raises if anything is mixed in
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertEqual(proc.returncode, doc['exit_code'])
            self.assertEqual(doc['status'], 'error')
            self.assertNotIn('Traceback', proc.stderr)
            self.assertNotIn('progress', proc.stdout)
            self.assertNotIn('\r', proc.stdout)
            s = doc['summary']
            self.assertEqual(s['manifest_entries'], 3)
            # The symlink member was never hashed (not followed).
            self.assertEqual(s['files_hashed'], 2)
            self.assertEqual(s['passed'], 1)
            self.assertEqual(s['checksum_mismatches'], 1)
            self.assertEqual(s['missing_files'], 1)
            self.assertEqual(s['errors'], 1)
            self.assertEqual(s['unexpected_files'], 0)
            reasons = {(f['path'], f['reason']) for f in doc['findings']}
            self.assertEqual(reasons, {
                ('bad.txt', 'checksum-mismatch'),
                ('missing/gone.txt', 'missing'),
                ('alias.bin', 'symlink'),
            })

            # Same fixture without the disallowed link: only exit-1
            # failure findings remain, so the run must not be an error.
            proc = run_cli(str(build(False)), '--json')
            doc = json.loads(proc.stdout)
            self.assertEqual(proc.returncode, 1, proc.stderr + proc.stdout)
            self.assertEqual(proc.returncode, doc['exit_code'])
            self.assertEqual(doc['status'], 'failures')
            self.assertEqual(doc['summary']['errors'], 0)
            self.assertEqual(doc['summary']['checksum_mismatches'], 1)
            self.assertEqual(doc['summary']['missing_files'], 1)
            reasons = {(f['path'], f['reason']) for f in doc['findings']}
            self.assertEqual(reasons, {
                ('bad.txt', 'checksum-mismatch'),
                ('missing/gone.txt', 'missing'),
            })

            # Human mode: useful diagnostics on stdout, throttled
            # progress on stderr only, and no traceback anywhere.
            proc = run_cli(str(build(True)))
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertIn('result: error (exit 2)', proc.stdout)
            for fragment in ('[checksum-mismatch] bad.txt',
                             '[missing] missing/gone.txt',
                             '[symlink] alias.bin'):
                self.assertIn(fragment, proc.stdout)
            self.assertNotIn('progress', proc.stdout)
            self.assertRegex(proc.stderr, r'progress\s+\d+% \(\d+/\d+\)')
            self.assertNotIn('Traceback', proc.stdout + proc.stderr)


class ZipVerifierInProcessTests(unittest.TestCase):
    """Library API on ZIP packages: limit enforcement and exception
    containment, where the in-process boundary is what matters."""

    def _verifier(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        return verifier

    def test_verify_package_zip_returns_report(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'a.txt': b'A\n'})
            report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        self.assertEqual(report.findings, [])
        self.assertEqual(report.summary['passed'], 1)

    def test_max_entries_limit(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'a.txt': b'A\n'})
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'limited to 1') as cm:
                verifier.verify_package(str(zp), max_entries=1)
        self.assertIn('members', str(cm.exception))

    def test_max_entries_boundary_pair(self):
        """The entry limit counts SHA256SUMS: an archive of exactly
        ``max_entries`` members verifies clean, and one entry over the
        limit is rejected.  Stored and deflated fixtures exercise the
        same bound."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                members = {'a.txt': b'A\n', 'b.txt': b'B\n'}
                zp = make_zip(Path(temp) / f'pkg-{method}.zip', members,
                              compression=method)
                with zipfile.ZipFile(zp) as zf:
                    self.assertEqual(len(zf.namelist()), 3)  # + SHA256SUMS
                with self.subTest(compression=method):
                    report = verifier.verify_package(str(zp),
                                                     max_entries=3)
                    self.assertEqual(report.exit_code, 0)
                    self.assertEqual(report.status, 'clean')
                    self.assertEqual(report.findings, [])
                    self.assertEqual(report.summary['passed'], 2)
                with self.subTest(compression=method):
                    with self.assertRaisesRegex(
                            verifier.VerifyError,
                            r'limited to 2') as cm:
                        verifier.verify_package(str(zp), max_entries=2)
                self.assertIn('members', str(cm.exception))

    def test_max_entry_bytes_limits_manifest(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            members = {f'f{i:03d}.txt': (f'file {i}\n').encode('ascii')
                       for i in range(20)}  # a manifest well past 100 bytes
            zp = make_zip(Path(temp) / 'pkg.zip', members)
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'per-member limit') as cm:
                verifier.verify_package(str(zp), max_entry_bytes=100)
        self.assertIn('SHA256SUMS', str(cm.exception))

    def test_max_entry_bytes_boundary_pair_payload(self):
        """A payload of exactly ``max_entry_bytes`` verifies clean and one
        byte over is rejected.  The payload (100 B) is larger than the
        manifest (75 B), so the manifest cannot trip the bound first.
        The bound is on decompressed bytes: the deflated fixture's
        compressed size is well under the limit, yet it is still
        admitted at the exact decompressed size and rejected one byte
        past it."""
        verifier = self._verifier()
        limit = 100
        with tempfile.TemporaryDirectory() as temp:
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                zp = make_zip(Path(temp) / f'pkg-{method}.zip',
                              {'data.txt': b'x' * limit},
                              compression=method)
                with zipfile.ZipFile(zp) as zf:
                    self.assertLess(zf.getinfo('SHA256SUMS').file_size,
                                    limit)  # manifest smaller than payload
                with self.subTest(compression=method):
                    report = verifier.verify_package(str(zp),
                                                     max_entry_bytes=limit)
                    self.assertEqual(report.exit_code, 0)
                    self.assertEqual(report.status, 'clean')
                    self.assertEqual(report.findings, [])
                    self.assertEqual(report.summary['passed'], 1)
                    self.assertEqual(report.summary['bytes_hashed'], limit)
                over = make_zip(Path(temp) / f'over-{method}.zip',
                                {'data.txt': b'x' * (limit + 1)},
                                compression=method)
                if method == zipfile.ZIP_DEFLATED:
                    with zipfile.ZipFile(over) as zf:
                        self.assertLess(zf.getinfo('data.txt').compress_size,
                                        limit)
                with self.subTest(compression=method):
                    with self.assertRaisesRegex(
                            verifier.VerifyError,
                            r'per-member limit') as cm:
                        verifier.verify_package(str(over),
                                                max_entry_bytes=limit)
                msg = str(cm.exception)
                self.assertIn('data.txt', msg)
                self.assertNotIn('SHA256SUMS', msg)

    def test_max_total_bytes_limit(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            big = b'x' * (16 * 1024)
            zp = make_zip(Path(temp) / 'pkg.zip', {'big.bin': big})
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total') as cm:
                verifier.verify_package(str(zp), max_total_bytes=1024)
        self.assertIn('1024', str(cm.exception))

    def test_total_bytes_limit_counts_manifest(self):
        """The decompressed manifest bytes count toward the archive
        total limit, not just the payload bytes."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'data.txt': b'1234'})
            total = sum(info.file_size
                        for info in zipfile.ZipFile(zp).infolist())
            self.assertEqual(total, 79)  # 4 payload + 75 manifest bytes
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit') as cm:
                verifier.verify_package(str(zp), max_total_bytes=total - 1)
            self.assertIn(str(total - 1), str(cm.exception))
            report = verifier.verify_package(str(zp), max_total_bytes=total)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        self.assertEqual(report.findings, [])
        self.assertEqual(report.summary['passed'], 1)
        self.assertEqual(report.summary['bytes_hashed'], 4)

    def test_total_bytes_limit_manifest_alone(self):
        """The manifest by itself can exceed the archive total limit
        and must fail before any payload is hashed."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'a.txt': b'A\n'})
            with zipfile.ZipFile(zp) as zf:
                manifest = zf.getinfo('SHA256SUMS').file_size
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit') as cm:
                verifier.verify_package(str(zp),
                                        max_total_bytes=manifest - 1)
        self.assertIn(str(manifest - 1), str(cm.exception))

    def test_total_bytes_limit_cumulative_across_payloads(self):
        """The total limit accumulates across the manifest read and
        several payloads; a budget covering only the manifest and the
        first payload must reject the second."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip',
                          {'a.bin': b'x' * 10, 'b.bin': b'y' * 10})
            with zipfile.ZipFile(zp) as zf:
                manifest = zf.getinfo('SHA256SUMS').file_size
            payload = 10
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit'):
                verifier.verify_package(
                    str(zp), max_total_bytes=manifest + payload)
            report = verifier.verify_package(
                str(zp), max_total_bytes=manifest + 2 * payload)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        self.assertEqual(report.summary['bytes_hashed'], 20)

    def test_total_bytes_limit_exact_boundary_utf8_two_files(self):
        """Two distinct listed files (one with a UTF-8 name): the exact
        total of encoded SHA256SUMS bytes plus both payloads must pass;
        one byte less must raise.  Reversing the physical payload order
        in the archive preserves both outcomes.  bytes_hashed excludes
        the manifest."""
        verifier = self._verifier()
        payload_a = b'AA'
        payload_b = b'BB'
        name_utf8 = 'café.txt'
        name_plain = 'plain.txt'

        def _exact_total(members: dict) -> int:
            manifest = ''.join(
                digest(data) + '  ' + name + '\n'
                for name, data in members.items()
                if name != 'SHA256SUMS')
            return (len(manifest.encode('utf-8'))
                    + sum(len(data) for name, data in members.items()
                          if name != 'SHA256SUMS'))

        with tempfile.TemporaryDirectory() as temp:
            # --- order 1: UTF-8 file first ---
            members1 = {name_utf8: payload_a, name_plain: payload_b}
            zp1 = make_zip(Path(temp) / 'pkg1.zip', members1)
            total1 = _exact_total(members1)
            self.assertLess(total1, 8192, 'fixture must stay under 8 KiB')

            report1 = verifier.verify_package(
                str(zp1), max_total_bytes=total1)
            self.assertEqual(report1.exit_code, 0)
            self.assertEqual(report1.status, 'clean')
            self.assertEqual(report1.summary['bytes_hashed'],
                             len(payload_a) + len(payload_b))

            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit'):
                verifier.verify_package(
                    str(zp1), max_total_bytes=total1 - 1)

            # --- order 2: plain file first (reversed physical order) ---
            members2 = {name_plain: payload_b, name_utf8: payload_a}
            zp2 = make_zip(Path(temp) / 'pkg2.zip', members2)
            total2 = _exact_total(members2)
            self.assertEqual(total1, total2,
                             'total must be order-independent')

            report2 = verifier.verify_package(
                str(zp2), max_total_bytes=total2)
            self.assertEqual(report2.exit_code, 0)
            self.assertEqual(report2.status, 'clean')
            self.assertEqual(report2.summary['bytes_hashed'],
                             len(payload_a) + len(payload_b))

            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit'):
                verifier.verify_package(
                    str(zp2), max_total_bytes=total2 - 1)

    def test_streamed_payload_reads_bounded_by_chunk_size(self):
        """A large fixture alone does not prove bounded memory: assert the
        ~16 MiB regression payload is read in bounded CHUNK_SIZE reads at
        the stream boundary, never as one large read.  Deterministic --
        it checks the verifier's own chunk constant, not OS behavior."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_streamed_zip(temp)
            read_sizes = []
            real_open = zipfile.ZipFile.open

            def tracked_open(self_zf, name, *args, **kwargs):
                stream = real_open(self_zf, name, *args, **kwargs)
                original_read = stream.read

                def read(n=None):
                    if n is not None:
                        read_sizes.append(n)
                    return original_read(n)

                stream.read = read
                return stream

            with mock.patch.object(zipfile.ZipFile, 'open', tracked_open):
                report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        self.assertEqual(report.findings, [])
        self.assertEqual(report.summary['passed'], 2)
        self.assertEqual(report.summary['bytes_hashed'], 16_777_219)
        # The payload spans >16 chunk reads; every read must stay bounded.
        self.assertTrue(read_sizes)
        self.assertGreater(len(read_sizes), 2)
        self.assertLessEqual(max(read_sizes), verifier.CHUNK_SIZE)


    def test_unsupported_compression_manifest_raises_verify_error(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'odd.bin': b'xyz'},
                          member_options={'SHA256SUMS': {'compress_type': 99}})
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'unsupported') as cm:
                verifier.verify_package(str(zp))
        self.assertNotIsInstance(cm.exception, NotImplementedError)

    def test_encrypted_manifest_member_raises_verify_error(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'a.txt': b'A\n'},
                          member_options={'SHA256SUMS': {'flags': 0x1}})
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'plaintext'):
                verifier.verify_package(str(zp))

    def _corrupt_open_archive(self, temp, exc):
        """An archive whose payload member raises *exc* when opened."""
        verifier = self._verifier()
        zp = make_zip(Path(temp) / 'pkg.zip', {'data.txt': b'x\n'})
        real_open = zipfile.ZipFile.open

        def flaky_open(self_zf, name, *args, **kwargs):
            if name != 'SHA256SUMS':
                raise exc('simulated failure reading member')
            return real_open(self_zf, name, *args, **kwargs)

        return verifier, zp, flaky_open

    def test_runtime_error_maps_to_corrupt_member(self):
        with tempfile.TemporaryDirectory() as temp:
            verifier, zp, flaky_open = self._corrupt_open_archive(
                temp, RuntimeError)
            with mock.patch.object(zipfile.ZipFile, 'open', flaky_open):
                report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 2)
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('data.txt', 'corrupt-member'), reasons)

    def test_not_implemented_error_maps_to_corrupt_member(self):
        with tempfile.TemporaryDirectory() as temp:
            verifier, zp, flaky_open = self._corrupt_open_archive(
                temp, NotImplementedError)
            with mock.patch.object(zipfile.ZipFile, 'open', flaky_open):
                report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 2)
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('data.txt', 'corrupt-member'), reasons)

    def _zlib_corrupt_zip(self, temp: str, corrupt_member: str) -> Path:
        """A deflate archive whose *corrupt_member* has a damaged
        compressed payload; the raw stream really does fail to
        decompress (zlib.error is the trigger), all other structure is
        intact."""
        payload = b'0123456789abcdef' * 40
        manifest = digest(payload) + '  data.bin\n'
        zp = Path(temp) / 'pkg.zip'
        with zipfile.ZipFile(zp, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('data.bin', payload)
            zf.writestr('SHA256SUMS', manifest)
        zp.write_bytes(zip_corrupt_member_data(
            zp.read_bytes(), corrupt_member, 0, 8))
        with zipfile.ZipFile(zp) as zf:
            self.assertEqual(zf.namelist(), ['data.bin', 'SHA256SUMS'])
            with self.assertRaises(zlib.error):
                with zf.open(corrupt_member) as fh:
                    fh.read()
        return zp

    def test_zlib_error_maps_to_corrupt_member(self):
        """A genuinely damaged deflate stream raises zlib.error inside
        the member read boundary; it must degrade to a 'corrupt-member'
        finding (exit 2) and never escape the library call."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = self._zlib_corrupt_zip(temp, 'data.bin')
            report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.status, 'error')
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('data.bin', 'corrupt-member'), reasons)

    def test_zlib_error_in_manifest_maps_to_verify_error(self):
        """A damaged deflate stream on the SHA256SUMS member itself
        must raise VerifyError at the manifest boundary -- not leak
        zlib.error to the caller."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = self._zlib_corrupt_zip(temp, 'SHA256SUMS')
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'cannot be read'):
                verifier.verify_package(str(zp))

    def test_eof_error_maps_to_corrupt_member(self):
        with tempfile.TemporaryDirectory() as temp:
            verifier, zp, flaky_open = self._corrupt_open_archive(
                temp, EOFError)
            with mock.patch.object(zipfile.ZipFile, 'open', flaky_open):
                report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 2)
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('data.txt', 'corrupt-member'), reasons)

    def test_eof_error_in_manifest_maps_to_verify_error(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'data.txt': b'x\n'})
            real_open = zipfile.ZipFile.open

            def manifest_eof(self_zf, name, *args, **kwargs):
                if name == 'SHA256SUMS':
                    raise EOFError(
                        'Compressed file ended before the end-of-data '
                        'marker was reached')
                return real_open(self_zf, name, *args, **kwargs)

            with mock.patch.object(zipfile.ZipFile, 'open', manifest_eof):
                with self.assertRaisesRegex(verifier.VerifyError,
                                           r'cannot be read'):
                    verifier.verify_package(str(zp))

    @unittest.skipUnless(lzma is not None,
                         'lzma module not available in this build')
    def test_lzma_error_maps_to_corrupt_member(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = self._lzma_corrupt_zip(temp, 'data.bin')
            report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 2)
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('data.bin', 'corrupt-member'), reasons)

    @unittest.skipUnless(lzma is not None,
                         'lzma module not available in this build')
    def test_lzma_error_in_manifest_maps_to_verify_error(self):
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = self._lzma_corrupt_zip(temp, 'SHA256SUMS')
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'cannot be read'):
                verifier.verify_package(str(zp))

    def _lzma_corrupt_zip(self, temp: str, corrupt_member: str) -> Path:
        """An lzma archive whose *corrupt_member* carries a genuinely
        damaged lzma stream: a raw read fails with lzma.LZMAError while
        the archive structure and the other member stay intact."""
        payload = b'0123456789abcdef' * 40
        manifest = digest(payload) + '  data.bin\n'
        zp = Path(temp) / 'pkg.zip'
        with zipfile.ZipFile(zp, 'w', compression=zipfile.ZIP_LZMA) as zf:
            zf.writestr('data.bin', payload)
            zf.writestr('SHA256SUMS', manifest)
        zp.write_bytes(zip_corrupt_member_data(
            zp.read_bytes(), corrupt_member, 4, 8))
        with zipfile.ZipFile(zp) as zf:
            self.assertEqual(sorted(zf.namelist()),
                             ['SHA256SUMS', 'data.bin'])
            with self.assertRaises(lzma.LZMAError):
                with zf.open(corrupt_member) as fh:
                    fh.read()
        return zp

    def test_zip_progress_callback_monotonic_stable_complete(self):
        """Public progress callback on a valid multi-member ZIP (an
        empty file, a nested file, and a top-level file): the
        processed count is monotonic, the manifest total is stable
        across every event, and the final event reaches the total.
        Verification must also leave the archive bytes and the
        directory listing unchanged."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {
                'empty.txt': b'',
                'nested/inner/data.txt': b'payload\n',
                'top.txt': b'top\n',
            })
            before_zip = zp.read_bytes()
            before_dir = sorted(p.name for p in Path(temp).iterdir())
            events = []
            report = verifier.verify_package(
                str(zp), progress=lambda done, total: events.append(
                    (done, total)))
            self.assertEqual(zp.read_bytes(), before_zip)
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()),
                             before_dir)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')
        total = report.summary['manifest_entries']
        self.assertEqual(total, 3)
        # One event per manifest entry; the stable total is the
        # manifest size and the final processed count is complete.
        self.assertEqual(len(events), total)
        done = [d for d, t in events]
        totals = [t for d, t in events]
        self.assertEqual(totals, [total] * total)
        self.assertTrue(all(b >= a for a, b in zip(done, done[1:])),
                        done)
        self.assertEqual(done[-1], total)
        self.assertEqual(sorted(done), list(range(1, total + 1)))

    def test_zip_missing_listed_payload_preserves_input(self):
        """Non-clean ZIP result: a manifest listing a member the
        archive does not carry must fail (exit 1) without altering
        the archive bytes or the surrounding directory -- nothing
        is extracted, created, or removed."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('ok.txt', b'present\n')
                zf.writestr('SHA256SUMS',
                            digest(b'present\n') + '  ok.txt\n'
                            + digest(b'gone\n') + '  missing/gone.txt\n')
            before_zip = zp.read_bytes()
            before_dir = sorted(p.name for p in Path(temp).iterdir())
            report = verifier.verify_package(str(zp))
            self.assertEqual(zp.read_bytes(), before_zip)
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()),
                             before_dir)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(report.status, 'failures')
        self.assertEqual(report.summary['passed'], 1)
        self.assertEqual(report.summary['missing_files'], 1)
        reasons = {(f['path'], f['reason']) for f in report.findings}
        self.assertIn(('missing/gone.txt', 'missing'), reasons)

    def test_zip_aborted_verification_does_not_report_full_progress(self):
        """An aborted ZIP verification (total decompressed budget
        exceeded on the second payload) must not report full
        progress: the callback stops short of the manifest total.
        The archive and its directory must still be untouched."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip',
                          {'a.bin': b'x' * 10, 'b.bin': b'y' * 10})
            with zipfile.ZipFile(zp) as zf:
                manifest = zf.getinfo('SHA256SUMS').file_size
            before_zip = zp.read_bytes()
            before_dir = sorted(p.name for p in Path(temp).iterdir())
            events = []
            with self.assertRaisesRegex(verifier.VerifyError,
                                       r'total decompressed limit'):
                verifier.verify_package(
                    str(zp), max_total_bytes=manifest + 10,
                    progress=lambda done, total: events.append(
                        (done, total)))
            self.assertEqual(zp.read_bytes(), before_zip)
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()),
                             before_dir)
        # Exactly one entry completed; the abort on the second must
        # not be reported as processed==total.
        self.assertEqual(events, [(1, 2)])
        self.assertNotIn((2, 2), events)

    def test_zip_invalid_utf8_flagged_name_raises_verify_error(self):
        """A UTF-8-flagged member name with invalid bytes (both
        headers flagged, so the failure surfaces at archive
        construction) must surface as VerifyError -- the documented
        API failure -- not as a raw UnicodeDecodeError leaking to the
        caller."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = invalid_utf8_name_zip(Path(temp) / 'badutf.zip',
                                       flag_local=True, flag_central=True)
            with self.assertRaises(verifier.VerifyError) as cm:
                verifier.verify_package(str(zp))
        self.assertNotIsInstance(cm.exception, UnicodeDecodeError)
        self.assertIn('corrupt ZIP member', str(cm.exception))

    def test_zip_invalid_utf8_flagged_local_name_raises_verify_error(self):
        """Same contract when only the *local* header name is invalid:
        the failure surfaces when the member is opened, still as
        VerifyError (a corrupt member name), never as a raw
        UnicodeDecodeError."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = invalid_utf8_name_zip(Path(temp) / 'badutf.zip',
                                       flag_local=True, flag_central=False)
            with self.assertRaises(verifier.VerifyError) as cm:
                verifier.verify_package(str(zp))
        self.assertNotIsInstance(cm.exception, UnicodeDecodeError)
        self.assertIn('corrupt ZIP member', str(cm.exception))

    def test_zip_valid_utf8_member_name_verifies_clean(self):
        """A UTF-8-flagged member name with *valid* UTF-8 bytes is a
        normal, accepted member: the strict codec failure must never
        fire for well-formed names."""
        verifier = self._verifier()
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'cafe.zip', {'café.txt': b'C\n'})
            report = verifier.verify_package(str(zp))
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.status, 'clean')


class OfflineExporterZipIntegrationTests(unittest.TestCase):
    """Direct ZIP regression against the synthetic offline exporter.

    Reuses the fixture from tests/test_offline.py (setup, tick(), export())
    and runs the CLI on the exported ZIP itself -- unlike
    OfflineBuild.test_verify_downloaded_build_package, which only covers
    the extracted directory.  The archive is never unpacked."""

    request = test_offline.OfflineBuild.request

    def setUp(self):
        ob = test_offline.OfflineBuild
        for name in ('response', 'tick', 'export'):
            setattr(self, name, getattr(ob, name).__get__(self))
        ob.setUp(self)  # temp root is removed via self.addCleanup

    def test_exported_zip_verifies_clean_without_unpacking(self):
        self.tick()
        status, archive = self.export(self.oid)
        self.assertEqual(status, 200)
        archive = bytes(archive)
        names = zipfile.ZipFile(io.BytesIO(archive)).namelist()
        # A successful synthetic export carries the sample source file and
        # the manifest alongside the payload files.
        self.assertIn('source/demo.bin', names)
        self.assertIn('SHA256SUMS', names)
        # Payload expectation derived from the fixture archive (every listed
        # member except the manifest), not a hardcoded count.
        expected_passed = len(names) - 1

        with tempfile.TemporaryDirectory() as temp:
            zip_path = Path(temp) / 'actual Vault export.zip'
            zip_path.write_bytes(archive)
            before_zip = zip_path.read_bytes()
            before_dir = sorted(p.name for p in Path(temp).iterdir())

            proc = run_cli(str(zip_path), '--json')
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = json.loads(proc.stdout)
            self.assertEqual(doc['exit_code'], 0)
            self.assertEqual(doc['status'], 'clean')
            self.assertEqual(doc['findings'], [])
            self.assertEqual(doc['summary']['passed'], expected_passed)

            # Verification must not alter the ZIP bytes or the directory.
            self.assertEqual(zip_path.read_bytes(), before_zip)
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()),
                             before_dir)

    def test_tampered_copies_report_failures_not_corruption(self):
        """Rebuilt disposable copies of the export, with the manifest kept
        untouched: a tampered payload reports a checksum mismatch (exit 1,
        correct path and counts, not a corrupt-stream error), a removed
        listed file reports missing (exit 1), and an added plain file
        reports unexpected (exit 1). The original archive stays
        byte-identical and no files are extracted during verification."""
        self.tick()
        status, archive = self.export(self.oid)
        self.assertEqual(status, 200)
        archive = bytes(archive)
        names = zipfile.ZipFile(io.BytesIO(archive)).namelist()
        self.assertIn('source/demo.bin', names)
        self.assertIn('SHA256SUMS', names)
        total = len(names) - 1  # every member except the manifest

        def rebuild(path: Path, mutate=None, drop=(), add=()) -> None:
            """Copy the export into a new ZIP, keeping member names, order
            and directory entries; the writer recomputes every CRC, so all
            members read cleanly. Only the chosen payload bytes change and
            the manifest is copied through byte-for-byte."""
            with zipfile.ZipFile(io.BytesIO(archive)) as zin, \
                    zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    name = info.filename
                    if name in drop:
                        continue
                    if info.is_dir():
                        zout.writestr(name, b'')
                    else:
                        data = zin.read(name)
                        if mutate and name in mutate:
                            data = mutate[name]
                        zout.writestr(name, data)
                for name, data in add:
                    zout.writestr(name, data)

        def run_copy(path: Path):
            proc = run_cli(str(path), '--json')
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / 'original export.zip'
            original.write_bytes(archive)
            original_bytes = original.read_bytes()
            listed = [p.name for p in root.iterdir()]

            # 1) Tampered payload: manifest intact, ZIP CRCs valid.
            tampered = root / 'tampered export.zip'
            rebuild(tampered, mutate={'source/demo.bin': b'tampered-bytes\n'})
            doc = run_copy(tampered)
            self.assertEqual(doc['exit_code'], 1)
            self.assertEqual(doc['status'], 'failures')
            self.assertEqual(doc['summary']['checksum_mismatches'], 1)
            self.assertEqual(doc['summary']['missing_files'], 0)
            self.assertEqual(doc['summary']['unexpected_files'], 0)
            self.assertEqual(doc['summary']['errors'], 0)
            self.assertEqual(doc['summary']['passed'], total - 1)
            self.assertEqual(len(doc['findings']), 1)
            self.assertEqual(doc['findings'][0]['path'], 'source/demo.bin')
            self.assertEqual(doc['findings'][0]['reason'], 'checksum-mismatch')

            # 2) Missing listed file on a separate copy.
            missing_copy = root / 'missing export.zip'
            rebuild(missing_copy, drop={'source/demo.bin'})
            doc = run_copy(missing_copy)
            self.assertEqual(doc['summary']['checksum_mismatches'], 0)
            self.assertEqual(doc['summary']['missing_files'], 1)
            self.assertEqual(doc['summary']['unexpected_files'], 0)
            self.assertEqual(doc['summary']['errors'], 0)
            self.assertEqual(doc['summary']['passed'], total - 1)
            self.assertEqual(len(doc['findings']), 1)
            self.assertEqual(doc['findings'][0]['path'], 'source/demo.bin')
            self.assertEqual(doc['findings'][0]['reason'], 'missing')

            # 3) Extra plain file on a separate copy.
            extra_copy = root / 'extra export.zip'
            rebuild(extra_copy, add=[('extra.txt', b'not listed\n')])
            doc = run_copy(extra_copy)
            self.assertEqual(doc['summary']['checksum_mismatches'], 0)
            self.assertEqual(doc['summary']['missing_files'], 0)
            self.assertEqual(doc['summary']['unexpected_files'], 1)
            self.assertEqual(doc['summary']['errors'], 0)
            self.assertEqual(doc['summary']['passed'], total)
            self.assertEqual(len(doc['findings']), 1)
            self.assertEqual(doc['findings'][0]['path'], 'extra.txt')
            self.assertEqual(doc['findings'][0]['reason'], 'unexpected')

            # Original export is untouched; no extracted files appeared.
            self.assertEqual(original.read_bytes(), original_bytes)
            self.assertEqual(sorted(p.name for p in root.iterdir()),
                             sorted(listed + ['tampered export.zip',
                                              'missing export.zip',
                                              'extra export.zip']))


class PairedFolderZipComparisonTests(unittest.TestCase):
    """Paired folder-vs-ZIP regression: the same in-memory package
    content, materialized independently as an extracted folder and as a
    ZIP archive (the archive is never extracted), must produce matching
    public ``verify_package`` reports for the four ordinary outcomes:
    clean, changed payload, missing listed file, and unexpected
    ordinary file.

    Each fixture is generated independently from one in-memory source
    (payload dict + manifest text): the folder is written file by file
    and the ZIP is written with ``zipfile``.  A divergence between the
    two reports is therefore a contract violation, not a fixture
    artifact.  Comparisons cover status, exit code, affected paths
    (finding path/reason pairs), and the common summary counters;
    diagnostic detail text, elapsed time, and format-specific metadata
    are deliberately not compared because the two formats phrase
    findings differently by design."""

    BASE_FILES = {
        'BUILD-OFFLINE.txt': b'build offline\n',
        'targets.txt': b'all\n',
        'source/README.md': b'# repo\n',
    }

    def _verifier(self):
        sys.path.insert(0, str(HERE))
        try:
            import verify_package as verifier
        finally:
            sys.path.remove(str(HERE))
        return verifier

    def _manifest_text(self) -> str:
        # Always derived from the base (original) payloads: every
        # scenario mutates the materialized fixtures, never this
        # manifest, so both formats verify against identical entries.
        return ''.join(digest(payload) + '  ' + name + '\n'
                       for name, payload in sorted(self.BASE_FILES.items()))

    def _build_pair(self, temp: str, files: dict):
        """Write *files* + the base manifest as an extracted folder and,
        independently, as a ZIP archive; the archive is never unpacked.
        Returns (folder_path, zip_path)."""
        manifest = self._manifest_text()
        folder = Path(temp) / 'folder'
        folder.mkdir()
        for name, data in files.items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (folder / 'SHA256SUMS').write_text(manifest, encoding='utf-8',
                                           newline='')
        zp = Path(temp) / 'package.zip'
        with zipfile.ZipFile(zp, 'w', compression=zipfile.ZIP_STORED) as zf:
            for name, data in files.items():
                zf.writestr(name, data)
            zf.writestr('SHA256SUMS', manifest)
        return str(folder), str(zp)

    def test_paired_reports_agree(self):
        verifier = self._verifier()
        scenarios = (
            # name, materialized files, (expected status, exit code,
            # expected (path, reason) findings, expected common counters)
            ('clean',
             dict(self.BASE_FILES),
             ('clean', 0, (),
              {'manifest_entries': 3, 'files_hashed': 3, 'passed': 3,
               'checksum_mismatches': 0, 'missing_files': 0,
               'unexpected_files': 0, 'errors': 0, 'bytes_hashed': 25})),
            ('changed-payload',
             {**self.BASE_FILES, 'source/README.md': b'# repo TAMPERED\n'},
             ('failures', 1,
              (('source/README.md', 'checksum-mismatch'),),
              {'manifest_entries': 3, 'files_hashed': 3, 'passed': 2,
               'checksum_mismatches': 1, 'missing_files': 0,
               'unexpected_files': 0, 'errors': 0, 'bytes_hashed': 34})),
            ('missing-file',
             {name: payload for name, payload in self.BASE_FILES.items()
              if name != 'source/README.md'},
             ('failures', 1, (('source/README.md', 'missing'),),
              {'manifest_entries': 3, 'files_hashed': 2, 'passed': 2,
               'checksum_mismatches': 0, 'missing_files': 1,
               'unexpected_files': 0, 'errors': 0, 'bytes_hashed': 18})),
            ('unexpected-file',
             {**self.BASE_FILES, 'extra/notes.txt': b'unlisted\n'},
             ('failures', 1, (('extra/notes.txt', 'unexpected'),),
              {'manifest_entries': 3, 'files_hashed': 3, 'passed': 3,
               'checksum_mismatches': 0, 'missing_files': 0,
               'unexpected_files': 1, 'errors': 0, 'bytes_hashed': 25})),
        )
        for name, files, (status, exit_code, affected, counters) in scenarios:
            with self.subTest(scenario=name), \
                    tempfile.TemporaryDirectory() as temp:
                folder, zp = self._build_pair(temp, files)
                folder_report = verifier.verify_package(folder)
                zip_report = verifier.verify_package(zp)

                # Absolute contract for both formats.
                for report in (folder_report, zip_report):
                    self.assertEqual(report.status, status)
                    self.assertEqual(report.exit_code, exit_code)
                    self.assertEqual(
                        {(f['path'], f['reason']) for f in report.findings},
                        set(affected))
                    for key, value in counters.items():
                        self.assertEqual(report.summary[key], value, key)

                # Paired comparison: the two reports must agree with each
                # other on status, exit code, affected paths, and the
                # common summary counters.  (Finding detail wording is
                # intentionally excluded: 'not found in package' vs 'in
                # archive' and similar phrasing is format-specific.)
                self.assertEqual(folder_report.status, zip_report.status)
                self.assertEqual(folder_report.exit_code,
                                 zip_report.exit_code)
                self.assertEqual({f['path'] for f in folder_report.findings},
                                 {f['path'] for f in zip_report.findings})
                self.assertEqual(
                    {(f['path'], f['reason']) for f in folder_report.findings},
                    {(f['path'], f['reason']) for f in zip_report.findings})
                for key in counters:
                    self.assertEqual(folder_report.summary[key],
                                     zip_report.summary[key], key)


class ZipNulTruncationTests(unittest.TestCase):
    """NUL bytes inside raw member names.

    ``ZipInfo.filename`` truncates the stored name at the first NUL byte,
    so a crafted member named ``item\\x00tail`` presents exactly like
    ``item``.  The verifier must consult the raw name
    (``ZipInfo.orig_filename``) and reject such members as unsafe instead
    of trusting the truncated identity; every crafted scenario must be
    rejected with a non-zero exit, a non-clean status, an unsafe-name
    finding, and structured output containing no NUL byte or traceback.
    """

    def _assert_rejected(self, zp, expected_paths):
        proc = run_cli(str(zp), '--json')
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn('Traceback', proc.stdout + proc.stderr)
        self.assertNotIn(b'\x00', proc.stdout.encode('utf-8'))
        self.assertNotIn(b'\x00', proc.stderr.encode('utf-8'))
        doc = json.loads(proc.stdout.encode('utf-8').decode('utf-8'))
        self.assertEqual(doc['exit_code'], 2)
        self.assertEqual(doc['status'], 'error')
        self.assertNotEqual(doc['status'], 'clean')
        self.assertEqual(doc['exit_code'], proc.returncode)
        reasons = {(f['path'], f['reason']) for f in doc['findings']}
        for path in expected_paths:
            self.assertIn((path, 'unsafe-name'), reasons)
        self.assertGreaterEqual(doc['summary']['errors'],
                                len(expected_paths))
        return doc

    def test_nul_truncated_listed_payload_is_rejected(self):
        """Regression: ``item\\x00tail`` truncates to ``item``, which
        matches the manifest entry and digest, so the pre-fix run
        verified clean.  The raw name contains a NUL, so the member must
        be an unsafe-name error and the run must fail instead."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_STORED) as zf:
                zf.writestr('itemxtail', b'ok')
                zf.writestr('SHA256SUMS', digest(b'ok') + '  item\n')
            craft_nul_truncated_name(zp, 'itemxtail', 4)
            # Sanity: zipfile itself reports the truncated identity.
            info = zipfile.ZipFile(zp).getinfo('item')
            self.assertEqual(info.filename, 'item')
            self.assertIn('\x00', info.orig_filename)
            self._assert_rejected(zp, ('item',))

    def test_nul_suffixed_manifest_member_is_rejected(self):
        """A manifest member whose raw name is ``SHA256SUMS\\x00`` must
        never let the archive verify clean, even though its truncated
        name selects and reads it as the manifest."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_STORED) as zf:
                zf.writestr('item', b'ok\n')
                zf.writestr('SHA256SUMSX', digest(b'ok\n') + '  item\n')
            craft_nul_truncated_name(zp, 'SHA256SUMSX', 10)
            self._assert_rejected(zp, ('SHA256SUMS',))

    def test_nul_truncated_unlisted_member_is_rejected(self):
        """A NUL-truncated member outside the manifest (``secret\\x00tail``
        presenting like ``secret``) is also an unsafe-name error."""
        with tempfile.TemporaryDirectory() as temp:
            zp = Path(temp) / 'pkg.zip'
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_STORED) as zf:
                zf.writestr('secretxtail', b'no\n')
                zf.writestr('item', b'ok\n')
                zf.writestr('SHA256SUMS', digest(b'ok\n') + '  item\n')
            craft_nul_truncated_name(zp, 'secretxtail', 6)
            self._assert_rejected(zp, ('secret',))

    def test_plain_ascii_zip_still_verifies_clean(self):
        """Control: names without a raw NUL keep verifying clean, so the
        NUL check does not over-reject ordinary packages."""
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'item': b'ok'})
            info = zipfile.ZipFile(zp).getinfo('item')
            self.assertEqual(info.orig_filename, info.filename)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'clean')
        self.assertEqual(doc['findings'], [])
        self.assertEqual(doc['summary']['errors'], 0)

    def test_unicode_names_still_verify_clean(self):
        """Control: non-ASCII names are not NUL bytes and keep verifying
        clean."""
        with tempfile.TemporaryDirectory() as temp:
            zp = make_zip(Path(temp) / 'pkg.zip', {'данные/файл.txt': 'ю'.encode('utf-8')})
            info = zipfile.ZipFile(zp).getinfo('данные/файл.txt')
            self.assertEqual(info.orig_filename, info.filename)
            proc = run_cli(str(zp), '--json')
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['status'], 'clean')
        self.assertEqual(doc['summary']['errors'], 0)


if __name__ == '__main__':
    unittest.main()
