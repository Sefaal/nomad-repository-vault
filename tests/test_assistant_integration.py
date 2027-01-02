import json
import unittest
from unittest.mock import patch
from pathlib import Path

import build_package
from prepare_projects import RECIPES
from scripts.assistant_examples import examples
from scripts.assistant_requirements import requirements
from scripts.assistant_view import assistant_html
from scripts.preview_assistant import build_document


class AssistantIntegration(unittest.TestCase):
    def test_ineligible_states_suppress_instructions_even_with_selection(self):
        for coverage, last, busy in [
            ('Rust · 1 outstanding', 'saved', False),
            ('Dependency scan pending', 'saved', False),
            ('No recognized build manifest', 'saved', False),
            ('Detected Python', '', False),
            ('Detected Python', 'saved', True),
        ]:
            with self.subTest(coverage=coverage, last=last, busy=busy):
                page = assistant_html(dict(last=last, coverage=coverage, arduino='', packages=''),
                                      ['requirements.txt'], busy=busy, has_selection=True)
                self.assertEqual(page.count('class="rv-a-next"'), 3)
                for marker in ['rv-a-build', 'prepare_selected.py', 'rv-a-platform', 'rv-a-reqs']:
                    self.assertNotIn(marker, page)

    def test_offline_commands_match_exported_recipes(self):
        records = requirements(list(RECIPES))
        self.assertEqual({r['target'] for r in records}, set(RECIPES))
        for record in records:
            self.assertEqual(record['check'], RECIPES[record['target']][2])

    def test_samples(self):
        first = examples()[0]
        self.assertIn('Cargo.lock', first['names'])
        self.assertEqual(requirements(first['names'])[0]['system'], 'Rust')
        page = build_document()
        self.assertEqual(page.count('class="rv-a-build"'), 1)
        self.assertIn('How to read a verification report', page)
        self.assertIn('Troubleshoot an offline build', page)

    @patch('build_package.offline.load', return_value=None)
    def test_current_selection_only(self, load):
        row = dict(id='a'*32, packages='', arduino='', status='Archived',
                   last='saved', coverage='Detected Python')
        def panel(revision, target='requirements.txt', ref='main'):
            row['build_selection'] = json.dumps(dict(revision=revision,targets=[['Python',target]]))
            return build_package.panel(row,'abc',ref,'main',Path('.'),'token',{'requirements.txt'})
        page = panel('abc')
        self.assertIn('id="offline-assistant"', page)
        self.assertIn('prepare_selected.py --trust-source --offline', page)
        self.assertNotIn('--trust-source', panel('old'))
        self.assertNotIn('--trust-source', panel('abc', 'old/requirements.txt'))
        self.assertNotIn('rv-assistant', panel('abc', ref='dev'))
        row['status']='Syncing'
        self.assertNotIn('rv-a-build', panel('abc'))
