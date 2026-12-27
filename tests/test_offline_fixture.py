"""Exercise a real Vault export round trip through the shared offline fixture.

Loads the actual scripts/offline_checks/fixture.py export_fixture (no mocks, no
language builds, stdlib + Git + Vault only) inside a TemporaryDirectory and
checks exact exported paths/bytes, the returned unpacked/source directory, the
saved inventory selection and untested status, and that two independent roots
never leak files into one another.
"""
import importlib.util
import json
import tempfile
import sys
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "scripts" / "offline_checks" / "fixture.py"


def _load_fixture():
    spec = importlib.util.spec_from_file_location("offline_export_fixture", FIXTURE)
    module = importlib.util.module_from_spec(spec)
    # The standalone helper prepends its checkout paths during import.
    with patch.object(sys, "path", sys.path.copy()):
        spec.loader.exec_module(module)
    return module


def _rel_files(source):
    return sorted(str(p.relative_to(source)) for p in source.rglob("*") if p.is_file())


def _source_members(archive):
    with zipfile.ZipFile(archive) as archive_zip:
        return sorted(n for n in archive_zip.namelist() if n.startswith("source/"))


class OfflineFixtureRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = _load_fixture()

    def test_round_trip_paths_bytes_source_and_inventory(self):
        files = {
            "requirements.txt": b"localmath==0.1\n",
            "assets/data.bin": b"\x00\xff\xfe\x80roundtrip",
        }
        targets = [("Python", "requirements.txt")]
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            source = self.fixture.export_fixture(root, files, targets)

            # Correct returned unpacked/source directory.
            self.assertEqual(source, root / "unpacked" / "source")
            self.assertTrue(source.is_dir())

            # Exact unpacked paths and bytes on the returned source directory.
            self.assertEqual(_rel_files(source), ["assets/data.bin", "requirements.txt"])
            self.assertEqual((source / "requirements.txt").read_bytes(), b"localmath==0.1\n")
            self.assertEqual(
                (source / "assets" / "data.bin").read_bytes(), b"\x00\xff\xfe\x80roundtrip"
            )

            # Exact exported paths and bytes read straight from the archive.
            archive = root / "fixture-export.zip"
            self.assertTrue(archive.is_file())
            self.assertEqual(
                _source_members(archive),
                ["source/assets/data.bin", "source/requirements.txt"],
            )
            with zipfile.ZipFile(archive) as archive_zip:
                self.assertEqual(archive_zip.read("source/requirements.txt"), b"localmath==0.1\n")
                self.assertEqual(archive_zip.read("source/assets/data.bin"), b"\x00\xff\xfe\x80roundtrip")
                inventory = json.loads(archive_zip.read("inventory.json"))

            # Exact saved inventory selection and untested status.
            self.assertEqual(inventory["selected_builds"], [["Python", "requirements.txt"]])
            self.assertEqual(inventory["offline_build"], "untested")
            self.assertEqual(inventory["build_warnings"], [])
            self.assertRegex(inventory["revision"], r"^[0-9a-f]{40}$")

    def test_two_roots_do_not_leak_between_runs(self):
        files_one = {
            "requirements.txt": b"localmath==0.1\n",
            "one/secret.bin": b"\x00one\x00",
        }
        files_two = {
            "requirements.txt": b"other==9.9\n",
            "two/secret.bin": b"\xfftwo\xff",
        }
        targets = [("Python", "requirements.txt")]
        with tempfile.TemporaryDirectory() as raw_a, tempfile.TemporaryDirectory() as raw_b:
            root_a, root_b = Path(raw_a), Path(raw_b)
            source_a = self.fixture.export_fixture(root_a, files_one, targets)
            source_b = self.fixture.export_fixture(root_b, files_two, targets)

            self.assertNotEqual(source_a, source_b)

            # Each root's unpacked source holds only its own files.
            self.assertEqual(_rel_files(source_a), ["one/secret.bin", "requirements.txt"])
            self.assertEqual(_rel_files(source_b), ["requirements.txt", "two/secret.bin"])
            self.assertNotIn("two/secret.bin", _rel_files(source_a))
            self.assertNotIn("one/secret.bin", _rel_files(source_b))

            # Per-root requirements.txt bytes stay isolated to their own input.
            self.assertEqual((source_a / "requirements.txt").read_bytes(), b"localmath==0.1\n")
            self.assertEqual((source_b / "requirements.txt").read_bytes(), b"other==9.9\n")

            # Each archive contains exactly its own source files.
            self.assertEqual(
                _source_members(root_a / "fixture-export.zip"),
                ["source/one/secret.bin", "source/requirements.txt"],
            )
            self.assertEqual(
                _source_members(root_b / "fixture-export.zip"),
                ["source/requirements.txt", "source/two/secret.bin"],
            )


if __name__ == "__main__":
    unittest.main()
