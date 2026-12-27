"""Cover export_fixture input-validation rejection of unsafe fixture paths.

Loads the real scripts/offline_checks/fixture.py export_fixture (no mocks, no
network, no language tools, stdlib only) and asserts that every unsafe file
name or non-bytes entry is rejected with a ValueError *before* any repository
is created. The rejection is verified three ways per case: the ValueError is
raised, the scratch sentinel stays byte-for-byte unchanged, and neither the
repo directory nor the export artifact ever appears. Each case carries one
valid entry ahead of the bad entry in the same mapping.
"""
import importlib.util
import tempfile
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "scripts" / "offline_checks" / "fixture.py"

# targets is never reached on the rejection path (validation raises first);
# kept only to satisfy the export_fixture signature.
TARGETS = [("Python", "requirements.txt")]

# A single known-good entry placed before the bad one in every mapping.
VALID_NAME = "requirements.txt"
VALID_CONTENT = b"localmath==0.1\n"

# The sentinel written into each scratch root before the call.
SENTINEL = b"sentinel-bytes-untouched"


def _load_fixture():
    spec = importlib.util.spec_from_file_location("offline_export_fixture", FIXTURE)
    module = importlib.util.module_from_spec(spec)
    # The standalone helper prepends its checkout paths during import.
    with patch.object(sys, "path", sys.path.copy()):
        spec.loader.exec_module(module)
    return module


class ExportFixturePathValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = _load_fixture()

    def _assert_rejected_before_repo(self, make_bad):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            sentinel = root / "sentinel"
            sentinel.write_bytes(SENTINEL)
            bad_name, bad_content = make_bad(root)
            # One valid entry ahead of the bad one in the same mapping.
            files = {VALID_NAME: VALID_CONTENT, bad_name: bad_content}
            with self.assertRaises(ValueError):
                self.fixture.export_fixture(root, files, TARGETS)
            # The scratch sentinel must be byte-for-byte unchanged.
            self.assertEqual(sentinel.read_bytes(), SENTINEL)
            # Nothing should have been created before the rejection:
            self.assertFalse((root / "repo").exists(), "repo dir was created")
            self.assertFalse((root / "fixture-export.zip").exists(),
                             "export artifact was created")

    def test_unsafe_fixture_paths_rejected_before_repo(self):
        cases = [
            ("parent traversal",
             lambda r: ("a/../../b", b"bad")),
            ("absolute path within scratch",
             lambda r: (str(r / "secret" / "data"), b"bad")),
            ("backslash",
             lambda r: ("a\\b", b"bad")),
            ("empty segments",
             lambda r: ("a//b", b"bad")),
            ("dot segment",
             lambda r: ("a/./b", b"bad")),
            (".git segment",
             lambda r: ("a/.git/config", b"bad")),
            ("nonbytes content",
             lambda r: ("good/name.txt", "not-bytes")),
        ]
        for label, make_bad in cases:
            with self.subTest(case=label):
                self._assert_rejected_before_repo(make_bad)


if __name__ == "__main__":
    unittest.main()
