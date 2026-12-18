import base64
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from packages import capture, package_zip
from vault import git, sync
from build_package import export


class Packages(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.archive = self.root/'archive'
        self.source = self.root/'src'
        self.source.mkdir()
        git(self.source,'init','-b','main')
        self.url = 'https://registry.npmjs.org/example/-/example-1.0.0.tgz'
        self.data = b'fixture contents'
        self.digest = base64.b64encode(hashlib.sha512(self.data).digest()).decode()

    def commit(self):
        item = dict(resolved=self.url,integrity='sha512-'+self.digest,version='1.0.0')
        lock = dict(lockfileVersion=3,packages={'':{},'node_modules/example':item})
        (self.source/'package-lock.json').write_text(json.dumps(lock))
        git(self.source,'add','.')
        git(self.source,'-c','user.name=Fixture','-c','user.email=test@example.invalid','commit','-m','lock')
        sync(self.archive,str(self.source),fixture=True)

    @patch('packages.http.client.HTTPSConnection')
    def test_capture(self, connect):
        self.commit()
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.read.side_effect = io.BytesIO(b'corruption').read
        check = lambda extra=0: None
        self.assertIn('incomplete',capture(self.archive,check))
        response.read.side_effect = io.BytesIO(self.data).read
        self.assertIn('1 packages cached',capture(self.archive,check))
        capture(self.archive,check)
        self.assertEqual(connect.call_count,2)
        package_zip(self.archive,self.root/'cache.zip',check)
        with zipfile.ZipFile(self.root/'cache.zip') as z:
            lock = json.loads(z.read('offline-package-lock.json'))
            entry = lock['packages']['node_modules/example']
            self.assertTrue(entry['resolved'].startswith('file:vault-packages/'))
            self.assertEqual(z.read(entry['resolved'][5:]),self.data)

        oid=git(self.source,'rev-parse','HEAD').strip()
        export(self.archive,oid,self.root/'build.zip',check)
        with zipfile.ZipFile(self.root/'build.zip') as package:
            self.assertEqual(package.read('npm/'+entry['resolved'][5:]),self.data)
            self.assertEqual(json.loads(package.read('npm/package-lock.json')),lock)
        next((self.archive/'vault-packages').glob('*.tgz')).write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            export(self.archive,oid,self.root/'bad.zip',check)

    @patch('packages.http.client.HTTPSConnection')
    def test_unknown_host(self,connect):
        self.url = self.url.replace('registry.npmjs.org','localhost')
        self.commit()
        self.assertIn('incomplete',capture(self.archive,lambda extra=0: None))
        connect.assert_not_called()
