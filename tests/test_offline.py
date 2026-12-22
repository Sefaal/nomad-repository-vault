import gzip
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build_package
import offline
from vault import git, sync
import test_dashboard
from jobs import run_one


class OfflineBuild(unittest.TestCase):
    request = test_dashboard.DashboardTests.request

    def setUp(self):
        test_dashboard.DashboardTests.setUp(self)
        self.request('/add',csrf=self.app.TOKEN,url='https://github.com/example/project')
        with self.app.db() as c:
            self.rid=c.execute('SELECT id FROM repos').fetchone()[0]
        self.src=self.root/'src'
        self.src.mkdir()
        git(self.src,'init','-b','main')
        self.path=self.root/'repos'/self.rid
        (self.src/'platformio.ini').write_text('[env:a]\nlib_deps =\n  user/Lib @ ^1.2.3\n  Wire\n  https://private.invalid/x\n')
        (self.src/'demo.bin').write_bytes(b'\x00\xff')
        git(self.src,'add','.')
        git(self.src,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','sample')
        self.oid=git(self.src,'rev-parse','HEAD').strip()
        self.payload=b'library bytes'
        self.entry=dict(name='Lib',version='1.3.0',size=len(self.payload),
                        url=offline.PREFIX+'user/Lib-1.3.0.zip',
                        checksum='SHA-256:'+hashlib.sha256(self.payload).hexdigest())

    def response(self,url):
        if url==offline.INDEX:
            return io.BytesIO(gzip.compress(json.dumps({'libraries':[self.entry]}).encode()))
        self.assertEqual(url,self.entry['url'])
        return io.BytesIO(self.payload)

    def tick(self):
        with patch('jobs.sync',lambda p,u,check,report:sync(p,str(self.src),fixture=True,check=check,report=report)),patch('offline.request',side_effect=self.response):
            run_one(self.app.db,self.root,self.app.BUDGET,self.app.LOCK)

    def export(self,oid):
        return self.request('/build-package',csrf=self.app.TOKEN,id=self.rid,revision=oid)

    def test_verify_downloaded_build_package(self):
        self.tick()
        status,archive=self.export(self.oid)
        self.assertEqual(status,200)
        dest=self.root/'fresh extraction'
        with ZipFile(io.BytesIO(archive)) as z:
            z.extractall(dest)
            count=len(z.namelist())-1
        tool=Path(__file__).resolve().parents[1]/'scripts'/'verify_package.py'
        def verify(code):
            result=subprocess.run([sys.executable,'-I','-B',str(tool),str(dest),'--json'],
                                  capture_output=True,timeout=15)
            self.assertEqual(result.returncode,code,result.stdout+result.stderr)
            return json.loads(result.stdout)
        clean=verify(0)
        self.assertEqual(clean['status'],'clean')
        self.assertEqual(clean['summary']['passed'],count)
        (dest/'source'/'demo.bin').write_bytes(b'changed')
        self.assertEqual(verify(1)['findings'][0]['path'],'source/demo.bin')

    def test_sync_export_and_repair(self):
        self.tick()
        plan=offline.load(self.path,self.oid)
        with self.app.db() as db:
            row=db.execute('SELECT * FROM repos WHERE id=?',(self.rid,)).fetchone()
        page=build_package.panel(row,self.oid,'main','main',self.path,'csrf')
        self.assertIn('BUILD-OFFLINE.txt',page)
        self.assertNotIn('datalist',page)
        self.assertNotIn('--trust-source',page)
        self.assertIn('1 ZIPs saved',offline.summary(plan))
        self.assertNotIn('private.invalid',str(plan))
        self.assertEqual(self.export('0'*40)[0],409)
        self.assertEqual(self.request('/build-package',csrf='bad',id=self.rid,revision=self.oid)[0],403)
        status,archive=self.export(self.oid)
        self.assertEqual(status,200)
        with ZipFile(io.BytesIO(archive)) as z:
            self.assertEqual(z.read('source/demo.bin'),b'\x00\xff')
            self.assertEqual(z.read('targets.txt'),b'a\n')
            self.assertIn('prepare.py',z.namelist())
            self.assertEqual(z.read('dependencies/Lib-1.3.0.zip'),self.payload)
            for line in z.read('SHA256SUMS').decode().splitlines():
                digest,name=line.split('  ',1)
                self.assertEqual(hashlib.sha256(z.read(name)).hexdigest(),digest)
        next(offline.cache_dir(self.path).iterdir()).write_bytes(b'corrupt')
        self.assertEqual(self.export(self.oid)[0],409)
        self.assertEqual(self.request('/dependencies',csrf=self.app.TOKEN,id=self.rid)[0],303)
        self.tick()
        self.assertEqual(self.export(self.oid)[0],200)

    def test_failed_index_keeps_source(self):
        self.tick()
        with patch('offline.request',side_effect=OSError):
            self.assertEqual(self.request('/dependencies',csrf=self.app.TOKEN,id=self.rid)[0],303)
            run_one(self.app.db,self.root,self.app.BUDGET,self.app.LOCK)
        self.assertEqual(self.export(self.oid)[0],200)

    def test_auto_limits_and_checksum(self):
        self.entry['size']=17*offline.MIB
        self.tick()
        self.assertIn('Large library',str(offline.load(self.path,self.oid)))
        self.entry['size']=len(self.payload)
        self.entry['checksum']='SHA-256:'+'f'*64
        self.request('/dependencies',csrf=self.app.TOKEN,id=self.rid)
        self.tick()
        self.assertIn('checksum failed',str(offline.load(self.path,self.oid)))
        self.assertFalse(list(offline.cache_dir(self.path).iterdir()))

    def test_no_remote_injection(self):
        self.entry['url']='https://other.invalid/user/Lib-1.3.0.zip'
        self.tick()
        self.assertIn('No Arduino match',str(offline.load(self.path,self.oid)))
        for name in ('../bad','C:/bad','name\\file','.git/config','test/COM1.txt'):
            with self.assertRaises(ValueError):
                build_package.safe(name)

    def test_matching(self):
        self.assertTrue(offline.accepts((1,1,0),'^',(1,3,0)))
        self.assertFalse(offline.accepts((0,1,0),'^',(0,2,0)))
        self.assertFalse(offline.accepts((1,1,0),'~',(1,2,0)))
        self.assertFalse(offline.accepts((1,1,0),'',(1,1,1)))

    def test_release_and_build_status_are_separate(self):
        from progress import coverage_html
        self.assertEqual(list(offline.declarations(b'lib_deps = vendor/library')),['Unversioned · vendor/library'])
        value='Detected PlatformIO · GitHub · 1440 release files verified · 0 pending · 0 unsupported'
        self.assertIn('class="ok"',coverage_html(value))
        self.assertIn('class="warn"',coverage_html(value.replace('0 pending','1 pending')))

    def test_selection_round_trip(self):
        import build_selection
        import library
        self.tick()
        with self.app.db() as c:
            row=c.execute('SELECT * FROM repos WHERE id=?',(self.rid,)).fetchone()
        plan=offline.load(self.path,self.oid)
        plan['targets']=['a','b','c']
        (self.path/'offline.json').write_text(json.dumps(plan))
        options=build_selection.choices({'platformio.ini'},plan)
        fields=dict(csrf=self.app.TOKEN,id=self.rid,revision=self.oid,catalog=build_selection.signature(options))
        page=library.browse(self.path,row,{'tab':['build']},'https://example.org',csrf=self.app.TOKEN)
        self.assertIn('3 detected',page)
        self.assertNotIn('Save release settings',page)
        releases=library.browse(self.path,row,{'tab':['releases']},'https://example.org',csrf=self.app.TOKEN)
        self.assertIn('Save release settings',releases)
        self.assertNotIn('Choose offline builds',releases)
        for bad in ({'pick':'-1'},{'pick':'3'},{'catalog':'stale'},{'revision':'f'*40}):
            self.assertEqual(self.request('/build-choices',**(fields|bad))[0],409)
        self.assertEqual(self.request('/build-choices',pick='1',**fields)[0],303)
        with ZipFile(io.BytesIO(self.export(self.oid)[1])) as z:
            self.assertEqual(z.read('targets.txt'),b'b\n')
            self.assertEqual(json.loads(z.read('inventory.json'))['selected_builds'],[['PlatformIO','b']])
            self.assertIn('prepare_selected.py',z.namelist())
        self.assertEqual(self.request('/build-choices',**fields)[0],303)
        with ZipFile(io.BytesIO(self.export(self.oid)[1])) as z:
            self.assertNotIn('prepare_selected.py',z.namelist())
            self.assertEqual(json.loads(z.read('inventory.json'))['selected_builds'],[])

    def test_release_switches(self):
        self.tick()
        fields=dict(csrf=self.app.TOKEN,id=self.rid)
        with self.app.db() as c:
            c.execute("UPDATE repos SET job='release:02',status='Queued'")
        self.assertEqual(self.request('/release-settings',**fields)[0],303)
        with self.app.db() as c:
            row=c.execute('SELECT * FROM repos').fetchone()
            self.assertIsNone(row['job'])
            self.assertFalse(row['release_auto'])
            self.assertFalse(row['retain_two'])
        self.assertEqual(self.request('/sync',**fields)[0],303)
        with patch('jobs.release_files.capture_batch') as check:
            self.tick()
            check.assert_not_called()
            self.request('/dependencies',**fields)
            self.tick()
            check.assert_not_called()
            check.return_value=('GitHub · 0 pending',False)
            self.request('/releases',**fields)
            self.tick()
            check.assert_called_once()
        self.assertTrue(offline.load(self.path,self.oid))
