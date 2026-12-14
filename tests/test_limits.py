import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from storage import Budget, StorageFull, setting
from vault import git, refs, sync


class Limits(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_configuration(self):
        for value in ('0','721','-1','1.5',''):
            with patch.dict(os.environ, VAULT_SYNC_INTERVAL_HOURS=value):
                with self.assertRaises(SystemExit):
                    setting('VAULT_SYNC_INTERVAL_HOURS',24,720)
        with patch('storage.tempfile.TemporaryFile',side_effect=PermissionError):
            with self.assertRaisesRegex(SystemExit,'writable'):
                Budget.configured(self.root)

    def test_reserve_and_budget(self):
        with patch('storage.shutil.disk_usage') as disk:
            disk.return_value.free = 100
            budget = Budget(self.root,1000,80)
            budget.check(19)
            with self.assertRaisesRegex(StorageFull,'reserve'):
                budget.check(20)
            (self.root/'archive').write_bytes(b'x'*1000)
            with self.assertRaisesRegex(StorageFull,'limit'):
                budget.check()

    def test_rejected_fetch_keeps_last_snapshot(self):
        source = self.root/'src'
        source.mkdir()
        git(source,'init','-b','main')
        def commit():
            git(source,'-c','user.name=Test','-c','user.email=test@example.invalid',
                'commit','-am','fixture')
        (source/'file').write_text('one')
        git(source,'add','file')
        commit()
        archive = self.root/'data'/'archive'
        sync(archive,str(source),fixture=True)
        before = refs(archive,'refs/')
        (source/'file').write_bytes(os.urandom(300000))
        commit()
        budget = Budget(archive.parent,200000,0)
        budget.check()
        with self.assertRaises(StorageFull):
            sync(archive,str(source),fixture=True,check=budget.check)
        self.assertEqual(before,refs(archive,'refs/'))
        budget.check()
        sync(archive,str(source),fixture=True)
        self.assertEqual(refs(archive,'refs/current/')['refs/current/heads/main'],
                         git(source,'rev-parse','HEAD').strip())
        git(archive,'fsck','--full')
