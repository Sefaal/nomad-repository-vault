"""Routing tests for prepare_selected.run, with subprocess.run fully patched."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import prepare_selected as selected


def result(code=0):
    return type('Result', (), {'returncode': code})()


def write_plan(root, pairs):
    (root / 'inventory.json').write_text(
        json.dumps(dict(revision='abc',
                        selected_builds=[list(p) for p in pairs])))


def calls_by_script(run):
    out = {}
    for call in run.call_args_list:
        out.setdefault(call.args[0][2], []).append(call.args[0])
    return out


class SelectedHelpers(unittest.TestCase):
    def test_mixed_selection_dispatches_each_helper_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [
                ('PlatformIO', 'env'), ('Go', 'go.mod'),
                ('Python', 'a/requirements.txt'),
                ('Rust', 'b/Cargo.lock'), ('npm', 'c/package-lock.json')])
            with patch('prepare_selected.subprocess.run',
                       return_value=result(0)) as run:
                self.assertTrue(selected.run(root, False))
            calls = calls_by_script(run)
            self.assertEqual(set(calls), {'prepare.py', 'prepare_go.py',
                                          'prepare_projects.py'})
            self.assertTrue(all(len(v) == 1 for v in calls.values()), calls)

    def test_flag_routing_and_no_unselected_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [('Python', 'a/requirements.txt')])
            with patch('prepare_selected.subprocess.run',
                       return_value=result(0)) as run:
                self.assertTrue(selected.run(root, False))
            calls = calls_by_script(run)
            self.assertEqual(set(calls), {'prepare_projects.py'})
            args = calls['prepare_projects.py'][0]
            self.assertIn('--selected', args)
            self.assertNotIn('--all', args)

    def test_flags_per_helper_in_mixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [('PlatformIO', 'env'), ('Go', 'go.mod'),
                              ('npm', 'c/package-lock.json')])
            with patch('prepare_selected.subprocess.run',
                       return_value=result(0)) as run:
                selected.run(root, False)
            calls = calls_by_script(run)
            self.assertIn('--all', calls['prepare.py'][0])
            pio, go, proj = (calls[s][0] for s in ('prepare.py',
                                                    'prepare_go.py',
                                                    'prepare_projects.py'))
            self.assertNotIn('--all', go)
            self.assertNotIn('--all', proj)
            self.assertNotIn('--selected', go)
            self.assertNotIn('--selected', pio)
            self.assertIn('--selected', proj)

    def test_offline_flag_only_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [('PlatformIO', 'env'), ('Go', 'go.mod'),
                              ('Python', 'a/requirements.txt')])
            with patch('prepare_selected.subprocess.run',
                       return_value=result(0)) as run:
                selected.run(root, False)
            for script, args_lists in calls_by_script(run).items():
                self.assertNotIn('--offline', args_lists[0], script)
            with patch('prepare_selected.subprocess.run',
                       return_value=result(0)) as run:
                selected.run(root, True)
            calls = calls_by_script(run)
            self.assertEqual(len(calls), 3)
            for script, args_lists in calls.items():
                self.assertIn('--offline', args_lists[0], script)

    def test_nonzero_helper_exit_fails_overall(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [('PlatformIO', 'env'), ('Go', 'go.mod'),
                              ('Python', 'a/requirements.txt')])

            def fake_run(args, cwd=None):
                return result(1 if args[2] == 'prepare_go.py' else 0)

            with patch('prepare_selected.subprocess.run',
                       side_effect=fake_run) as run:
                self.assertFalse(selected.run(root, False))
            self.assertEqual(len(run.call_args_list), 3,
                             'all helpers should still run')

    def test_empty_selection_raises_without_subprocess(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_plan(root, [])
            with patch('prepare_selected.subprocess.run') as run:
                with self.assertRaises(ValueError):
                    selected.run(root, False)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()