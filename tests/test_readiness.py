import io
import hashlib
import tempfile
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import cargo_cache
import prepare
import offline


class Readiness(unittest.TestCase):
    def test_crates(self):
        payload=b'fixture'
        digest=hashlib.sha256(payload).hexdigest()
        lock=f'''[[package]]
name="demo"
version="1.2.3"
source="{cargo_cache.REGISTRY}"
checksum="{digest}"
[[package]]
source="git+https://example.invalid"
name="other"
version="1.0.0"
'''
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'repos'/'demo'
            path.mkdir(parents=True)
            response=io.BytesIO(payload)
            response.headers={'Content-Length':str(len(payload))}
            with patch('cargo_cache.git',side_effect=['100644 blob abc\tCargo.lock\0','1000',lock]*2),patch('offline.request',return_value=response) as request:
                result=cargo_cache.capture(path,'a',lambda n:None,lambda *x:None)
                self.assertIn('1 crates saved · 1 outstanding',result)
                request.assert_called_once_with('https://static.crates.io/crates/demo/demo-1.2.3.crate')
                with ZipFile(path/'test.zip','w') as z:
                    cargo_cache.export(path,'a',z,lambda n:None)
                    self.assertEqual(z.read('cargo/demo-1.2.3.crate'),payload)

    def test_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'targets.txt').write_text('board_usb\nboard_ble\nboard_usb\n')
            self.assertEqual(prepare.targets(root,[],True),['board_usb','board_ble'])
            for name in ('--flag','evil;command','../../bad','bad\nRUN pwd'):
                with self.assertRaises(ValueError):
                    prepare.targets(root,[name],False)

    def test_outputs(self):
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode='w') as tar:
            for name in ('./firmware.bin','../escape.bin','object.o','sub/other.bin'):
                entry=tarfile.TarInfo(name)
                entry.size=2
                tar.addfile(entry,io.BytesIO(b'ok'))
        stream.seek(0)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(prepare.firmware(stream,Path(tmp)),{'firmware.bin':hashlib.sha256(b'ok').hexdigest()})

    def test_inventory(self):
        data=b'lib_deps =\n  file://lib/demo\n  https://github.com/a/one#1\n  https://github.com/a/two#2\n  https://secret@example.invalid/x\n'
        specs=list(offline.declarations(data,{'lib/demo'}))
        self.assertEqual(specs[0],'In source · demo')
        self.assertEqual(len(set(specs)),4)
        self.assertNotIn('secret',str(specs))

    def test_readiness_is_independent_of_releases(self):
        from progress import readiness
        row=dict(coverage='Detected PlatformIO · GitHub · 1440 release files verified · 0 pending · 0 unsupported',
                 arduino='41 ZIPs saved · 0 ZIPs outstanding · 13 external',packages=None)
        self.assertEqual(readiness(row)[0],'Preparation required')
        self.assertIn('library list',readiness(row)[1])
        row.update(arduino=None,coverage='No recognized build manifest · GitHub · 1 pending')
        self.assertEqual(readiness(row)[0],'Source only')
        row.update(coverage='Detected Rust · Rust · 20 crates saved · 10 outstanding')
        self.assertEqual(readiness(row)[0],'Incomplete')
        row.update(coverage='Detected Rust · Rust · 20 crates saved · 0 outstanding')
        self.assertEqual(readiness(row)[0],'Preparation required')
        row.update(packages='npm incomplete · storage limit')
        self.assertIn('space',readiness(row)[1])
        row.update(packages=None,coverage=None)
        self.assertEqual(readiness(row)[0],'Scan needed')

    def test_platform_archive_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'toolchains.sha256').write_text(hashlib.sha256(b'kit').hexdigest()+'  toolchains.tar\n')
            (root/'toolchains.tar').write_bytes(b'kit')
            prepare.check_archive(root)
            (root/'toolchains.tar').write_bytes(b'bad')
            with self.assertRaises(ValueError):
                prepare.check_archive(root)
