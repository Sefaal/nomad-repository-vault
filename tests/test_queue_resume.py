import hashlib
import io
import json
import unittest
from unittest.mock import patch

import jobs
import release_files
import test_dashboard
from progress import snapshot
from vault import git


class QueueResume(unittest.TestCase):
    def setUp(self):
        test_dashboard.DashboardTests.setUp(self)
        self.repo='https://github.com/example/firmware'
        self.path=self.root/'repos'/'first'
        self.path.mkdir(parents=True)
        git(self.path,'init','--bare')
        with self.app.db() as db:
            db.executemany("""INSERT INTO repos(id,url,hours,due,status,last,job)
                VALUES(?,?,24,?,'Queued','snapshot',?)""",[
                    ('first',self.repo,123,'dependencies'),
                    ('second','https://github.com/example/other',456,'check')])

    def tick(self):
        jobs.run_one(self.app.db,self.root,self.app.BUDGET,self.app.LOCK)

    def row(self,name='first'):
        with self.app.db() as db:
            return db.execute('SELECT * FROM repos WHERE id=?',(name,)).fetchone()

    def test_yield_at_file_55(self):
        files={f'{self.repo}/releases/download/v1/{n}.bin':bytes([n]) for n in range(60)}
        assets=[dict(name=url.split('/')[-1],size=1,browser_download_url=url,
                     digest='sha256:'+hashlib.sha256(data).hexdigest()) for url,data in files.items()]
        metadata=json.dumps([dict(tag_name='v1',draft=False,prerelease=False,assets=assets)]).encode()
        with self.app.db() as db:
            db.execute("UPDATE repos SET job='sync' WHERE id='first'")
        with patch('jobs.sync',return_value=('new',1)),patch('jobs.tips',return_value={'heads/main':'HEAD'}),patch('jobs.git',return_value=''), \
             patch('jobs.index'),patch('jobs.capture',return_value=None) as npm, \
             patch('jobs.offline.capture',return_value=None),patch('jobs.cargo_cache.capture',return_value=''), \
             patch('jobs.python_cache.capture',return_value=''),patch('jobs.changed',return_value=False), \
             patch('release_files.refs',return_value={'refs/current/tags/v1':'abc'}), \
             patch('offline.request',side_effect=lambda url,timeout:io.BytesIO(metadata)), \
             patch('release_files.download',side_effect=lambda url:io.BytesIO(files[url])) as download, \
             patch('release_files.LIMIT',55):
            self.tick()
            self.assertEqual(len(release_files.read_index(self.path)),55)
            self.assertIn('5 pending',self.row()['coverage'])
            self.assertIn('resume',snapshot(self.row())['label'])
            with self.app.db() as db:
                jobs.migrate(db)
            self.tick()
            self.assertEqual(self.row('second')['status'],'Checked')
            self.assertEqual(download.call_count,55)
            self.tick()
            self.assertEqual(download.call_count,60)
            self.assertEqual(len(release_files.read_index(self.path)),60)
            self.assertEqual(npm.call_count,1)
            self.assertIn('0 pending',self.row()['coverage'])
            self.assertIsNone(self.row()['job'])
            self.assertGreater(self.row()['due'],123)

    def test_worker_failure_does_not_strand_busy_job(self):
        with patch('jobs.finish_job',side_effect=RuntimeError),self.assertRaises(RuntimeError):
            self.tick()
        self.assertIn('Interrupted',self.row()['status'])
        with patch('jobs.changed',return_value=False):
            self.tick()
        self.assertEqual(self.row('second')['status'],'Checked')

    def test_schedules_wait_while_worker_busy(self):
        with self.app.db() as db:
            db.execute("UPDATE repos SET automatic=1,job=NULL,status='Archived' WHERE id='second'")
            db.execute("""INSERT INTO repos(id,url,hours,due,status,last,automatic)
                VALUES('third','https://github.com/example/third',24,789,'Archived','snapshot',1)""")
            db.execute("UPDATE repos SET job='check' WHERE id='first'")
        order=[]
        def check(path,url):
            order.append(path.name)
            if path.name=='first':
                with self.app.db() as db:
                    self.assertEqual(jobs.waiting(db),{'second':1,'third':2})
                self.assertIn('scheduled update',snapshot(self.row('second'))['label'])
                raise OSError('simulated network failure')
            return False
        with patch('jobs.changed',side_effect=check):
            for _ in range(3):
                self.tick()
        self.assertEqual(order,['first','second','third'])
        self.assertIn('failed',self.row()['status'])
        self.assertEqual(self.row('second')['status'],'Checked')
        self.assertGreater(self.row('third')['due'],789)
        with self.app.db() as db:
            self.assertFalse(jobs.waiting(db))

    def test_resume_action_and_rate_limit(self):
        from urllib.error import HTTPError
        request=test_dashboard.DashboardTests.request
        fields=dict(id='first',csrf=self.app.TOKEN)
        with self.app.db() as db:
            db.execute("UPDATE repos SET job=NULL,status='Archived',coverage='Detected PlatformIO · GitHub · 998 pending'")
        self.assertEqual(request(self,'/releases',id='first',csrf='wrong')[0],403)
        self.assertEqual(request(self,'/releases',**fields)[0],303)
        self.assertEqual(request(self,'/releases',**fields)[0],409)
        with patch('jobs.sync') as sync,patch('jobs.capture') as npm,patch(
                'release_files.capture_batch',side_effect=HTTPError('',429,'limit',{},None)):
            self.tick()
            sync.assert_not_called()
            npm.assert_not_called()
        self.assertIn('rate limit',self.row()['coverage'])
        self.assertIsNone(self.row()['job'])

    def test_time_limit_after_one_file(self):
        assets=[dict(name=f'{n}.bin',size=1,digest='sha256:'+hashlib.sha256(bytes([n])).hexdigest(),
                     browser_download_url=f'{self.repo}/releases/download/v1/{n}.bin') for n in range(2)]
        metadata=json.dumps([dict(tag_name='v1',draft=False,prerelease=False,assets=assets)]).encode()
        with patch('release_files.refs',return_value={'refs/current/tags/v1':'a'}), \
             patch('offline.request',return_value=io.BytesIO(metadata)), \
             patch('release_files.download',return_value=io.BytesIO(bytes([0]))), \
             patch('release_files.TRANSFERS',1),patch('release_files.time.monotonic',side_effect=[0,119,119,125,126]):
            summary,resume=release_files.capture_batch(self.path,self.repo,lambda n:None,lambda *a:None)
        self.assertTrue(resume)
        self.assertIn('Scheduled batch break',summary)
        self.assertIn('1 pending',summary)

    def test_stalled_connection_yields_and_stops_retrying(self):
        with self.app.db() as db:
            db.execute("UPDATE repos SET job='release:01' WHERE id='first'")
        with patch('jobs.changed',return_value=False),patch('release_files.capture_batch',side_effect=TimeoutError) as capture:
            self.tick()
            self.assertEqual(self.row('second')['status'],'Checked')
            for _ in range(3):
                self.tick()
            self.assertEqual(capture.call_count,3)
            self.assertIsNone(self.row()['job'])
            self.assertIn('Connection interrupted',self.row()['coverage'])

    def test_parallel_pair_and_storage(self):
        from threading import Barrier
        from storage import Budget, StorageFull
        pair=Barrier(2,timeout=3)
        def download(url):
            pair.wait()
            return io.BytesIO(url[-1:].encode())
        assets=[dict(name=n,size=1,digest='sha256:'+hashlib.sha256(n.encode()).hexdigest(),
                     browser_download_url=f'{self.repo}/releases/download/v1/{n}') for n in 'abcd']
        metadata=json.dumps([dict(tag_name='v1',draft=False,prerelease=False,assets=assets)]).encode()
        with patch('release_files.refs',return_value={'refs/current/tags/v1':'a'}), patch(
                'offline.request',return_value=io.BytesIO(metadata)), patch(
                'release_files.download',side_effect=download), patch(
                'storage.usage',return_value=100) as scan:
            check=Budget(self.root,1000000,0).release_check()
            summary,_=release_files.capture_batch(self.path,self.repo,check,lambda *a:None)
            self.assertIn('4 release files verified',summary)
            scan.assert_called_once()
            with self.assertRaises(StorageFull):
                check(1000000)
            with patch('storage.shutil.disk_usage') as disk:
                disk.return_value.free=10
                with self.assertRaises(StorageFull):
                    check(10)

    def test_disable_during_batch(self):
        files={f'{self.repo}/releases/download/v1/{n}.bin':bytes([n]) for n in range(6)}
        assets=[dict(name=url.split('/')[-1],size=1,browser_download_url=url,
                     digest='sha256:'+hashlib.sha256(data).hexdigest()) for url,data in files.items()]
        metadata=json.dumps([dict(tag_name='v1',draft=False,prerelease=False,assets=assets)]).encode()
        with patch('release_files.refs',return_value={'refs/current/tags/v1':'abc'}), \
             patch('offline.request',return_value=io.BytesIO(metadata)), \
             patch('release_files.download',side_effect=lambda url:io.BytesIO(files[url])) as download:
            summary,resume=release_files.capture_batch(self.path,self.repo,lambda n:None,lambda *a:None,
                policy=lambda:(download.call_count==0,True))
        self.assertFalse(resume)
        self.assertEqual(download.call_count,2)
        self.assertIn('4 pending',summary)
        self.assertEqual(len(release_files.read_index(self.path)),2)
