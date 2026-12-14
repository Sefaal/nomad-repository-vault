import json
import os
import secrets
from unittest.mock import patch
from urllib.parse import urlencode

import assistant_jobs
import reader
import test_dashboard
from jobs import index
from preferences import Settings
from vault import git, sync
from library import browse


import unittest


class Candidate(unittest.TestCase):
    setUp = test_dashboard.DashboardTests.setUp
    request = test_dashboard.DashboardTests.request

    def fixture(self):
        self.request('/add',csrf=self.app.TOKEN,url='https://github.com/example/test')
        with self.app.db() as db:
            row = db.execute('SELECT * FROM repos').fetchone()
        source = self.root/'src'
        source.mkdir()
        git(source,'init','-b','main')
        (source/'README.md').write_text('Offline maps')
        (source/'assets').mkdir()
        (source/'assets/test.dat').write_bytes(b'\x00\xff')
        (source/'link').symlink_to('README.md')
        git(source,'add','.')
        git(source,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','first')
        path = self.root/'repos'/row['id']
        stamp,_ = sync(path,str(source),fixture=True)
        with self.app.db() as db:
            db.execute("UPDATE repos SET last=?,job=NULL,status='Archived'",(stamp,))
        index(self.app.db,row,path)
        return row, stamp, path

    def test_settings_limits_and_persistence(self):
        app = self.app
        fields = dict(mode='dedicated',maximum=3,reserve=1,hours=8,warning=85,csrf=app.TOKEN)
        self.assertEqual(self.request('/settings',**fields)[0],303)
        self.assertEqual(Settings(app.db,app.SETTINGS.defaults,24).values['maximum'],3*10**9)
        self.assertIn(b'Dedicated storage',self.request()[1])
        self.assertEqual(self.request('/settings',**dict(fields,maximum=12))[0],400)
        self.assertEqual(self.request('/settings',**dict(fields,reserve=0))[0],400)
        self.assertEqual(self.request('/settings',**dict(fields,csrf='invalid'))[0],403)
        self.assertEqual(self.request('/settings',**dict(fields,mode='automatic'))[0],303)

    def test_ai_queue(self):
        row,stamp,path = self.fixture()
        app = self.app
        url = 'http://10.0.0.20:8080'
        with patch('assistant_jobs.call') as call, patch.object(app,'AI_URL',url):
            assistant_jobs.process(app.db,app.SETTINGS,url)
            call.assert_not_called()
            with patch.object(app,'AI_URL',url):
                self.assertEqual(self.request('/settings',csrf=app.TOKEN,mode='shared',
                    maximum=2,reserve=1,hours=24,warning=80,ai='on',model='small')[0],303)
            call.side_effect=OSError
            self.assertEqual(assistant_jobs.process(app.db,app.SETTINGS,url),30)
            self.assertIn(b'retry scheduled',self.request()[1])
            with app.db() as db:
                db.execute('UPDATE repos SET ai_retry=0')
            result=json.dumps(dict(summary='<script>Test</script>',category='Utilities'))
            call.side_effect=[[{'name':'small'}],{'message':{'content':result}}]
            with patch('assistant_jobs.time.monotonic',return_value=app.SETTINGS.catalog.checked+61):
                assistant_jobs.process(app.db,app.SETTINGS,url)
            self.assertIn(b'&lt;script&gt;',self.request()[1])
            index(app.db,row,path)
            assistant_jobs.process(app.db,app.SETTINGS,url)
            self.assertEqual(call.call_count,3)
        for bad in ('http://localhost:80','http://1.1.1.1:80','http://169.254.169.254:80','http://a@10.0.0.2:80'):
            with self.assertRaises(ValueError):
                assistant_jobs.endpoint(bad)

    def test_pinned_reader_and_search(self):
        row, stamp, path = self.fixture()
        self.assertIn('assets/test.dat',browse(path,row,{'tab':['find'],'q':['TEST.DAT']},'https://vault'))
        target='/api/v1/repos/'+row['id']
        def read(suffix=''):
            return reader.read(self.app.db,self.root,target+suffix)[1]
        with self.assertRaises(ValueError):
            read()
        token=secrets.token_hex(32)
        with patch.dict(os.environ,VAULT_READER_TOKEN=token):
            self.assertFalse(reader.authorized('Bearer wrong'))
            self.assertTrue(reader.authorized('Bearer '+token))
            self.assertFalse(self.app.SETTINGS.authorized('Bearer '+token))
            self.assertEqual(self.request('/share',id=row['id'],csrf=self.app.TOKEN,shared='on')[0],303)
            self.assertEqual(json.loads(read())['snapshot'],stamp)
            def file(name):
                return read('/file?'+urlencode(dict(snapshot=stamp,ref='heads/main',path=name)))
            self.assertEqual(file('assets/test.dat'),b'\x00\xff')
            for bad in ['link','../tls.key','assets','*','/etc/passwd']:
                with self.assertRaises(ValueError):
                    file(bad)
            self.request('/share',id=row['id'],csrf=self.app.TOKEN)
            with self.assertRaises(ValueError):
                file('README.md')

    def test_model_refresh(self):
        catalog = assistant_jobs.ModelCatalog()
        url = 'http://10.0.0.20:8080'
        with patch('assistant_jobs.time.monotonic') as clock, patch('assistant_jobs.call') as call:
            clock.return_value = 0
            call.return_value = [{'name':'llama3.1:8b'}, {'name':'embed','capabilities':['embedding']}]
            self.assertEqual(catalog.get(url)['names'],['llama3.1:8b'])
            clock.return_value = 899
            catalog.get(url)
            call.assert_called_once_with(url,'installed-models')
            clock.return_value = 900
            call.return_value = [{'name':'qwen','capabilities':['completion']},{'name':'qwen'}]
            self.assertEqual(catalog.get(url)['names'],['qwen'])
            clock.return_value = 910
            call.side_effect = OSError
            self.assertEqual(catalog.get(url,True),dict(names=['qwen'],offline=True,interval=60))
            clock.return_value = 970
            call.side_effect = None
            call.return_value = []
            self.assertEqual(catalog.get(url),dict(names=[],offline=False,interval=900))
