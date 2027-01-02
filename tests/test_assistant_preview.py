"""Focused tests for scripts/preview_assistant.py CLI and build_document."""

import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / 'scripts' / 'preview_assistant.py'


def _run_cli(cwd: str) -> subprocess.CompletedProcess:
    """Run the preview CLI with an absolute script path from *cwd*."""
    return subprocess.run(
        [sys.executable, '-B', str(_SCRIPT)],
        cwd=cwd,
        capture_output=True,
        timeout=30,
    )


def _import_build_document():
    """Return the build_document callable from the project source tree."""
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))
    from scripts.preview_assistant import build_document
    return build_document


class TestCLI(unittest.TestCase):
    """CLI behaviour from an empty temporary cwd."""

    def test_zero_exit_and_isolated_cwd(self):
        """Zero exit, decodable output, no files created in cwd."""
        with tempfile.TemporaryDirectory() as td:
            before = set(Path(td).iterdir())
            cp = _run_cli(td)
            after = set(Path(td).iterdir())
            stderr = cp.stderr.decode('utf-8', errors='replace')
            self.assertEqual(cp.returncode, 0, msg=stderr)
            text = cp.stdout.decode('utf-8')  # raises if not valid UTF-8
            self.assertTrue(text, 'stdout is empty')
            self.assertEqual(before, after, 'files created in cwd')

    def test_output_structure(self):
        """Output is a complete HTML document (DOCTYPE start, </html> end)."""
        with tempfile.TemporaryDirectory() as td:
            cp = _run_cli(td)
            self.assertEqual(cp.returncode, 0)
            text = cp.stdout.decode('utf-8')
            self.assertTrue(text.lstrip().startswith('<!DOCTYPE html>'))
            self.assertTrue(text.rstrip().endswith('</html>'))


class TestBuildDocument(unittest.TestCase):
    """build_document() unit tests (imported directly, no subprocess)."""

    def test_six_example_sections(self):
        build_document = _import_build_document()
        doc = build_document()
        self.assertEqual(
            doc.count('<article class="example">'), 6,
            'expected exactly six example sections',
        )

    def test_busy_and_unsaved_guidance(self):
        build_document = _import_build_document()
        doc = build_document()
        # Busy example → next_step from _TABLE['busy'] in offline_assistant
        self.assertIn('Wait for the current update to finish', doc)
        # Unsaved example → next_step from _TABLE['unsaved'] in offline_assistant
        self.assertIn('Complete the first download', doc)


class TestExamplesIsolation(unittest.TestCase):
    """examples() returns fresh objects each call (no shared mutable state)."""

    def test_no_mutation_between_calls(self):
        if str(_ROOT) not in sys.path:
            sys.path.insert(0, str(_ROOT))
        from scripts.assistant_examples import examples
        a = copy.deepcopy(examples())
        b = examples()
        self.assertEqual(a, b, 'examples() results differ between calls')
        # Mutating one result must not affect a subsequent call
        a[0]['row']['id'] = 'MUTATED'
        c = examples()
        self.assertNotEqual(a[0]['row']['id'], c[0]['row']['id'])


if __name__ == '__main__':
    unittest.main()
