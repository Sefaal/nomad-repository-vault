import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import recovery
import release_files
from scripts import backup
from vault import git, sync, refs


class Recovery(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.root=self.base/'data'
        self.root.mkdir()

    def test_checkpoint_and_restore(self):
        db=sqlite3.connect(self.root/'catalog.sqlite')
        db.execute('CREATE TABLE repos(id TEXT)')
        db.execute("INSERT INTO repos VALUES('project')")
        db.commit()
        recovery.checkpoint(db,self.root)
        db.execute('DELETE FROM repos')
        db.commit()
        recovery.checkpoint(db,self.root)
        db.close()
        src=self.base/'src'
        src.mkdir()
        git(src,'init','-b','main')
        git(src,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-m','test')
        repo=self.root/'repos/project'
        sync(repo,str(src),fixture=True)
        file=self.base/'backup.tar'
        backup.backup(self.root,file)
        with self.assertRaises(ValueError):
            backup.backup(self.root,file)
        restored=self.base/'restore'
        with tarfile.open(file) as tar:
            tar.extractall(restored,filter='data')
        copy=sqlite3.connect(restored/f'checkpoints/before-schema-{recovery.SCHEMA}.sqlite')
        self.assertEqual(copy.execute('SELECT id FROM repos').fetchone(),('project',))
        copy.close()
        git(restored/'repos/project','fsck','--full')
        self.assertEqual(refs(repo,'refs/archive/'),refs(restored/'repos/project','refs/archive/'))

    def test_absent_mount(self):
        with self.assertRaises(ValueError):
            backup.require_mount(self.base,self.base/'backup.tar')

    @patch('release_files.refs',return_value={'refs/current/tags/v1':'a'*40})
    def test_release(self,refs_mock):
        payload=b'fixture'
        url='https://github.com/example/project'
        asset=dict(name='board.bin',size=len(payload),digest='sha256:'+hashlib.sha256(payload).hexdigest(),
                   browser_download_url=url+'/releases/download/v1/board.bin')
        metadata=json.dumps([dict(tag_name='v1',draft=False,prerelease=False,assets=[
            asset,dict(asset,browser_download_url='https://other.invalid/file'),dict(asset,digest=None)])]).encode()
        def run(data):
            with patch('offline.request',return_value=io.BytesIO(metadata)), patch('release_files.download',return_value=io.BytesIO(data)):
                return release_files.capture(self.root,url,lambda n:None,lambda *x:None)
        self.assertIn('1 pending',run(b'corrupt'))
        self.assertIn('2 unsupported',run(payload))
        key,=release_files.read_index(self.root)
        file,name=release_files.get(self.root,key)
        self.assertEqual(file.read_bytes(),payload)
        self.assertEqual(name,'board.bin')
        file.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            release_files.get(self.root,key)

    def test_two_versions_per_family(self):
        repo='https://github.com/example/tools'
        folder=self.root/'release-files'
        def release(tag,content):
            asset=dict(name='file.zip',size=len(content),
                       digest='sha256:'+hashlib.sha256(content).hexdigest(),
                       browser_download_url=f'{repo}/releases/download/{tag}/file.zip')
            return dict(tag_name=tag,draft=False,prerelease=False,assets=[asset])
        def sync_releases(values,fail=False):
            data=json.dumps([release(t,b) for t,b in values.items()]).encode()
            def fetch(url):
                tag=url.split('/')[-2]
                return io.BytesIO(b'bad' if fail else values[tag])
            with patch('release_files.refs',return_value={'refs/current/tags/'+t:'x' for t in values}), \
                 patch('offline.request',return_value=io.BytesIO(data)), \
                 patch('release_files.download',side_effect=fetch):
                release_files.capture(self.root,repo,lambda n:None,lambda *a:None)
            return {item['tag'] for item in release_files.read_index(self.root).values()}
        base={'cli-v1.8':b'shared','cli-v1.9':b'second','server-v1':b'shared','v1':b'old','v2':b'two'}
        self.assertEqual(sync_releases(base),set(base))
        new={'cli-v1.10':b'third','cli-v1.9':b'second','v3':b'three','v2':b'two','v1':b'old'}
        self.assertEqual(sync_releases(new,True),set(base))
        self.assertEqual(sync_releases(new),{'cli-v1.9','cli-v1.10','server-v1','v2','v3'})
        self.assertFalse((folder/hashlib.sha256(b'old').hexdigest()).exists())
        self.assertEqual((folder/hashlib.sha256(b'shared').hexdigest()).read_bytes(),b'shared')
        self.assertEqual(sync_releases(new),{'cli-v1.9','cli-v1.10','server-v1','v2','v3'})

    def test_named_release_order_and_incomplete_replacement(self):
        releases={tag:dict(published_at=f'2026-01-0{day}T00:00:00Z')
                  for day,tag in enumerate(['zulu','bravo','alpha'],1)}
        index={'a':dict(tag='zulu',sha256='a'*64),'b':dict(tag='undated',sha256='b'*64)}
        keep,retire=release_files.select_tags(releases,index)
        self.assertEqual(keep,{'alpha','bravo'})
        self.assertFalse(release_files.prune(index,retire,{'alpha'}))
        self.assertEqual(release_files.prune(index,retire,keep),{'a'*64})
        self.assertIn('b',index)
