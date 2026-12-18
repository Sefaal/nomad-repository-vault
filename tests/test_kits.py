import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import prepare_projects as kits


class Kits(unittest.TestCase):
    def test_report_and_independent_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            projects=['a/requirements.txt','b/Cargo.lock','web/package-lock.json','pom.xml']
            (root/'inventory.json').write_text(json.dumps(dict(revision='abc',build_files=[dict(path=p) for p in projects])))
            with patch('prepare_projects.verify',side_effect=[ValueError(),dict(status='Passed'),dict(status='Passed')]) as check:
                self.assertFalse(kits.run(root,False,None))
                self.assertEqual(check.call_count,3)
            report=json.loads(next(root.glob('verification-*/report.json')).read_text())
            self.assertEqual(report['revision'],'abc')
            self.assertEqual(report['projects'][projects[0]]['status'],'Failed')
            self.assertEqual(report['projects'][projects[2]]['status'],'Passed')
            self.assertNotIn('pom.xml',report['projects'])

    def test_archive_validation(self):
        with tempfile.TemporaryDirectory() as tmp,patch('prepare_projects.docker') as docker:
            root=Path(tmp)
            def fake(*args,**kwargs):
                if args[0]=='build':
                    Path(args[2]).write_text('sha256:'+'a'*64)
                if args[0]=='save':
                    Path(args[2]).write_bytes(b'kit')
                if args[0]=='image':
                    return type('Result',(),{'stdout':'linux/arm64'})()
            docker.side_effect=fake
            for project in ['x/package-lock.json','y/Cargo.lock','z/requirements.txt']:
                result=kits.verify(root,project,'abc',False)
                self.assertEqual(result['platform'],'linux/arm64')
                kits.verify(root,project,'abc',True)
                self.assertIn('--network=none',docker.call_args.args)
                self.assertIn('--pull=never',docker.call_args.args)
                before=docker.call_count
                with self.assertRaises(ValueError):
                    kits.verify(root,project,'other',True)
                self.assertEqual(docker.call_count,before)
            for file in root.glob('kits/*/tools.tar'):
                file.write_bytes(b'bad')
            with self.assertRaises(ValueError):
                kits.verify(root,project,'abc',True)
            with self.assertRaises(ValueError):
                kits.verify(root,'../Cargo.lock','abc',False)
            self.assertEqual(docker.call_count,before)
