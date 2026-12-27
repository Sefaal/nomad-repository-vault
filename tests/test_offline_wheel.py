"""Exercise the real in-memory ``localmath`` wheel from python_check.

Loads the actual scripts/offline_checks/python_check.py ``_build_wheel``
(no mocks, no main, no pip, no installs; standard library only) and inspects
the returned in-memory ZIP: unique members, the METADATA package name and
version, the expected pure-Python wheel tag, and RECORD coverage.
Independently recomputes every recorded SHA256 digest (url-safe base64,
without padding) and verifies the recorded byte lengths, including the
blank RECORD self fields. RECORD is parsed with ``csv.reader``.
"""
import base64
import csv
import hashlib
import importlib.util
import io
import sys
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_CHECK = ROOT / "scripts" / "offline_checks" / "python_check.py"


def _load_python_check():
    spec = importlib.util.spec_from_file_location("offline_python_check_wheel", PYTHON_CHECK)
    module = importlib.util.module_from_spec(spec)
    # Keep the sibling fixture import private, even if another test loaded one.
    with patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules):
        sys.modules.pop("fixture", None)
        spec.loader.exec_module(module)
    return module


def _b64url_sha256(data: bytes) -> str:
    """Independent RECORD-style digest: url-safe base64, no padding."""
    digest = hashlib.sha256(data).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class BuildWheelMetadata(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pc = _load_python_check()
        cls.wheel_bytes = cls.pc._build_wheel()
        cls.archive = zipfile.ZipFile(io.BytesIO(cls.wheel_bytes))
        cls.addClassCleanup(cls.archive.close)
        cls.members = cls.archive.namelist()
        cls.dist_info = f"{cls.pc.PKG_NAME}-{cls.pc.PKG_VERSION}.dist-info"
        cls.record_name = f"{cls.dist_info}/RECORD"

    def test_wheel_bytes_and_unique_members(self):
        self.assertIsInstance(self.wheel_bytes, (bytes, bytearray))
        self.assertTrue(self.wheel_bytes, "wheel must be non-empty")
        self.assertEqual(
            len(self.members),
            len(set(self.members)),
            "wheel must not contain duplicate members",
        )
        expected = {
            f"{self.pc.PKG_NAME}/__init__.py",
            f"{self.dist_info}/METADATA",
            f"{self.dist_info}/WHEEL",
            self.record_name,
        }
        self.assertEqual(set(self.members), expected)
        for name in self.members:
            self.assertTrue(name.endswith((".py", "METADATA", "WHEEL", "RECORD")), name)
            self.assertTrue(all(part for part in name.split("/")), f"empty path segment in {name!r}")
            self.assertNotIn("//", name)
            self.assertFalse(name.startswith("/"))

    def test_metadata_name_and_version(self):
        self.assertEqual(self.pc.PKG_NAME, "localmath")
        self.assertEqual(self.pc.PKG_VERSION, "0.1")
        metadata = self.archive.read(f"{self.dist_info}/METADATA").decode("utf-8")
        fields = {
            line.split(":", 1)[0]: line.split(":", 1)[1].strip()
            for line in metadata.splitlines()
            if ":" in line
        }
        self.assertEqual(fields.get("Name"), self.pc.PKG_NAME)
        self.assertEqual(fields.get("Version"), self.pc.PKG_VERSION)

    def test_pure_python_wheel_tag(self):
        self.assertEqual(self.pc.TAG, "py3-none-any")
        self.assertEqual(self.pc.WHEEL_NAME, "localmath-0.1-py3-none-any.whl")
        wheel = self.archive.read(f"{self.dist_info}/WHEEL").decode("utf-8")
        fields = {
            line.split(":", 1)[0]: line.split(":", 1)[1].strip()
            for line in wheel.splitlines()
            if ":" in line
        }
        self.assertEqual(fields.get("Tag"), "py3-none-any")
        self.assertEqual(fields.get("Root-Is-Purelib"), "true")

    def _record_rows(self):
        text = self.archive.read(self.record_name).decode("utf-8")
        return [row for row in csv.reader(io.StringIO(text)) if row]

    def test_record_covers_every_member_exactly_once(self):
        rows = self._record_rows()
        recorded = [row[0] for row in rows]
        self.assertEqual(
            len(recorded),
            len(set(recorded)),
            "RECORD must not list the same path twice",
        )
        self.assertEqual(
            sorted(recorded),
            sorted(self.members),
            "RECORD must cover every wheel member exactly once",
        )
        self.assertIn(self.record_name, recorded)

    def test_record_digests_byte_lengths_and_blank_self_fields(self):
        rows = {row[0]: row for row in self._record_rows()}
        self.assertEqual(set(rows), set(self.members))
        for member in self.members:
            row = rows[member]
            self.assertEqual(len(row), 3, f"RECORD row for {member!r} must have 3 fields")
            if member == self.record_name:
                self.assertEqual(row[1], "", "RECORD self digest must be blank")
                self.assertEqual(row[2], "", "RECORD self byte length must be blank")
                continue
            data = self.archive.read(member)
            self.assertTrue(row[1].startswith("sha256="), f"bad digest field for {member!r}: {row[1]!r}")
            digest = row[1][len("sha256="):]
            self.assertRegex(digest, r"^[A-Za-z0-9_-]+$", f"digest must be url-safe base64 without padding for {member!r}")
            self.assertEqual(len(digest), 43, f"sha256 digest must be 43 unpadded url-safe base64 chars for {member!r}")
            self.assertEqual(digest, _b64url_sha256(data), f"digest mismatch for {member!r}")
            self.assertRegex(row[2], r"^[0-9]+$", f"byte length must be a decimal integer for {member!r}")
            self.assertEqual(int(row[2]), len(data), f"recorded byte length mismatch for {member!r}")


if __name__ == "__main__":
    unittest.main()
