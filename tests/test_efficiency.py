import base64
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import jobs
import knowledge
import preferences
import storage
import test_knowledge


class Efficiency(unittest.TestCase):
    setUp=test_knowledge.Knowledge.setUp
    request=test_knowledge.Knowledge.request
    fixture=test_knowledge.Knowledge.fixture

    @patch("knowledge.BUNDLE_BYTES", 1)  # Exercise the multi-file queue with small fixtures.
    def test_burst_while_sending_and_syncing(self):
        a=self.app
        rid,path,rev=self.fixture()
        with a.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(a.db,rid,path,'heads/main',rev,None)
        origin='https://vault.test'
        dest='https://nomad.test'
        with a.db() as c:
            c.execute("UPDATE repos SET last='20260101T000000Z', hours=24")
            c.execute("UPDATE evidence SET excerpt=? WHERE path='guide.md'",
                      ('\n'.join(f'## Chapter {i}\n'+'x'*1600 for i in range(30)),))
            packets=[]
            _,digest=knowledge.document(c,rid,origin,packets=packets)
            self.assertEqual(len(packets),30)
            c.execute('INSERT INTO outbox VALUES(?,?,?,?,?)',(rid,'guides',digest,origin,dest))
        release,uploading,downloading=Event(),Event(),Event()
        def upload(*args):
            uploading.set()
            self.assertTrue(release.wait(15))
            return 'Submitted'
        def sync(*args,**kwargs):
            downloading.set()
            self.assertTrue(release.wait(15))
            return None,0
        def add(i):
            return self.request('/add',csrf=a.TOKEN,url=f'https://github.com/example/repo-{i}')[0]
        with patch('coordination.check',return_value=''), patch('knowledge.upload',side_effect=upload) as send, \
                patch('jobs.sync',side_effect=sync) as fetch, ThreadPoolExecutor(6) as pool:
            ai=pool.submit(a.run_topic,lambda:knowledge.dispatch(a.db,self.root,dest,a.AI_GATE))
            try:
                self.assertTrue(uploading.wait(5))
                self.assertEqual(add(0),303)
                job=pool.submit(jobs.run_one,a.db,self.root,a.BUDGET,a.LOCK)
                self.assertTrue(downloading.wait(5))
                codes=list(pool.map(add,list(range(1,11))*2))
                self.assertCountEqual(codes,[303]*10+[409]*10)
                self.assertIn(b'#10 in line',self.request()[1])
            finally:
                release.set()
            ai.result()
            job.result()
            for _ in range(10):
                jobs.run_one(a.db,self.root,a.BUDGET,a.LOCK)
            self.assertEqual(len({call.args[1] for call in fetch.call_args_list}),11)
            self.assertEqual(fetch.call_count,11)
            self.assertEqual(send.call_count,30)
            self.assertEqual(len({call.args[2] for call in send.call_args_list}),30)
            with a.db() as c:
                self.assertFalse(jobs.waiting(c))
                self.assertEqual(c.execute('SELECT count(*) FROM outbox').fetchone()[0],0)

    def test_auth_expiry_and_rotation(self):
        settings=self.app.SETTINGS
        password=secrets.token_bytes(24)
        settings.values['credential']=preferences.verifier(password)
        header='Basic '+base64.b64encode(b'admin:'+password).decode()
        with patch('preferences.verifier',wraps=preferences.verifier) as verify:
            self.assertTrue(settings.authorized(header))
            self.assertTrue(settings.authorized(header))
            self.assertEqual(verify.call_count,1)
            self.assertFalse(settings.authorized('Basic '+base64.b64encode(b'admin:'+password+b'x').decode()))
            with patch('preferences.time.monotonic',return_value=settings._verified[0]+1):
                self.assertTrue(settings.authorized(header))
            self.assertEqual(verify.call_count,3)
            settings.values['credential']=preferences.verifier(secrets.token_bytes(24))
            self.assertFalse(settings.authorized(header))

    def test_display_cache_never_authorizes_writes(self):
        folder=self.root/'arduino-cache'
        folder.mkdir()
        self.app.shared_estimate()
        (folder/'item').write_bytes(b'x'*8192)
        self.assertEqual(self.app.shared_estimate(),0)
        self.assertGreaterEqual(storage.usage(folder),8192)
        with self.assertRaises(storage.StorageFull):
            storage.Budget(folder,4096,0).check()

    def test_targeted_digest(self):
        a=self.app
        rid,path,rev=self.fixture()
        with a.db() as c:
            knowledge.configure(c,rid,True)
        knowledge.scan(a.db,rid,path,'heads/main',rev,None)
        with a.db() as c:
            args=(c,rid,'https://vault.test',path)
            expected=list(knowledge.documents(*args))
            self.assertTrue(expected)
            with patch('knowledge.assets',side_effect=AssertionError):
                for topic,body,digest in expected:
                    self.assertEqual(knowledge.document(*args,topic=topic),(body,digest))

    def test_batch_boundaries(self):
        from vault import git, small_blobs
        import subprocess
        _,path,_=self.fixture()
        requests=[]
        for n in range(20):
            file=path/f'{n}.md'
            file.write_bytes(b'Z'*(131073 if n==0 else n))
            requests.append((file.name,git(path,'hash-object','-w',file.name).strip()))
        with patch('subprocess.run',wraps=subprocess.run) as call:
            result=dict(small_blobs(path,requests+[('duplicate.md',requests[-1][1])]))
            self.assertEqual(call.call_count,4)
        self.assertEqual(result['0.md'],b'')
        self.assertEqual(result['duplicate.md'],b'Z'*19)
        self.assertEqual(result['16.md'],b'Z'*16)

    def test_continuation_hashes(self):
        import hashlib
        import offline
        import release_files
        file=self.root/'asset'
        file.write_bytes(b'good')
        checks={}
        item=dict(size=4,sha256=hashlib.sha256(b'good').hexdigest())
        with patch('offline.verified',wraps=offline.verified) as verify:
            for _ in range(3):
                self.assertTrue(release_files.verified_for_pass(file,item,checks))
            self.assertEqual(verify.call_count,1)
            replacement=self.root/'new'
            replacement.write_bytes(b'evil')
            replacement.replace(file)
            self.assertFalse(release_files.verified_for_pass(file,item,checks))
            self.assertEqual(verify.call_count,2)
            file.unlink()
            self.assertFalse(release_files.verified_for_pass(file,item,checks))
