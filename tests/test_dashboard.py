import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import zipfile

from vault import git, refs, sync


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        password = secrets.token_hex(16)
        self.auth = base64.b64encode(f"admin:{password}".encode()).decode()
        spec = importlib.util.spec_from_file_location("preview", Path(__file__).parents[1]/"app.py")
        self.app = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, VAULT_DATA=temp.name, VAULT_MIN_FREE_GB="1", VAULT_PASSWORD=password):
            spec.loader.exec_module(self.app)

    def request(self, path="/", authenticated=True, **fields):
        handler = self.app.Handler.__new__(self.app.Handler)
        handler.path = path
        body = urlencode(fields).encode()
        handler.headers = {"Content-Length": str(len(body))}
        if authenticated:
            handler.headers["Authorization"] = "Basic " + self.auth
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/1.1"
        handler.log_request = lambda *args: None
        if path in ("/", "/ai-status", "/ai-status.js"):
            handler.do_GET()
        else:
            handler.do_POST()
        headers, payload = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
        return int(headers.split()[1]), payload

    def test_indicator(self):
        self.assertNotIn(b'id="ai-state"', self.request()[1])
        self.app.AI_URL='http://192.168.0.3:8080'
        self.assertIn(b'id="ai-state"', self.request()[1])
        self.assertEqual(self.request('/ai-status', False)[0], 401)
        self.assertIn(b'displayAvailability', self.request('/ai-status.js')[1])
        with self.app.AI_GATE.lock:
            self.assertIn(b'"Checking"', self.request('/ai-status')[1])

    def test_controls(self):
        self.assertEqual(self.request(authenticated=False)[0], 401)
        for route in ("/export", "/sync", "/add"):
            self.assertEqual(self.request(route, False)[0], 401)
            self.assertEqual(self.request(route, csrf="invalid")[0], 403)
        self.assertEqual(self.request("/export", csrf=self.app.TOKEN, id="../")[0], 404)
        self.assertIn(b"Add a repository", self.request()[1])

    def test_tls_and_admission(self):
        with self.assertRaisesRegex(SystemExit, "HTTPS"):
            self.app.tls_context("0.0.0.0")
        self.app.BUDGET = self.app.Budget(self.root, 1, 0)
        self.assertIn(b"storage limit reached", self.request()[1])
        self.assertEqual(self.request("/add", csrf=self.app.TOKEN,
                                      url="https://github.com/example/project.git")[0], 507)

    def test_github_account_link(self):
        for suffix in ("", "/"):
            code, page = self.request("/add", csrf=self.app.TOKEN,
                                      url="https://github.com/MeshMapper" + suffix)
            self.assertEqual(code, 400)
            self.assertIn(b"missing the repository name", page)
            self.assertIn(b"Repositories tab", page)
            self.assertIn(b'action="/add"', page)
        with self.app.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM repos").fetchone()[0], 0)

    def test_second_repository_and_add_errors(self):
        def add(url, hours=24):
            return self.request("/add", csrf=self.app.TOKEN, url=url, hours=hours)
        first = "https://github.com/example/first"
        second = "https://github.com/example/second"
        self.assertEqual(add(first)[0], 303)
        self.assertEqual(add(" " + second + "/ ")[0], 303)
        self.assertEqual(add('https://github.com/Example/SECOND.git/')[0],409)
        with self.app.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM repos').fetchone()[0],2)
        code, page = add(second)
        self.assertEqual(code, 409)
        self.assertIn(b"already in your vault", page)
        for name in (b"example/first", b"example/second"):
            self.assertIn(name, page)
        for suffix in ("/tree/main", "?token=secret"):
            code, page = add(second + suffix)
            self.assertEqual(code, 400)
            self.assertIn(b"public HTTPS", page)
            self.assertNotIn(b"secret", page)
            self.assertIn(b'action="/add"', page)
        self.assertIn(b"whole number", add(first, "bad")[1])
        with self.app.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM repos").fetchone()[0], 2)

    def test_saved_readiness_and_actions(self):
        self.request("/add", csrf=self.app.TOKEN, url="https://github.com/example/demo", hours=24)
        with self.app.db() as db:
            db.execute("UPDATE repos SET status='Archived', job=NULL, automatic=0, last=?, coverage=?, deep_index=1, index_rev='rev'",
                       ("20261201T090000Z", "Rust · 2 crates saved · 1 outstanding · GitHub · 3 pending"))
        status, page = self.request()
        self.assertEqual(status, 200)
        self.assertIn(b'data-state="attention"', page)
        self.assertIn(b'Offline \xc2\xb7 Blocked', page)
        for marker in (b'class="rv-readiness-badge ', b'<h3>Offline readiness</h3>',
                       b'How to test offline', b'BUILD-OFFLINE.txt', b'Review for NOMAD',
                       b'action="/export"', b'action="/releases"', b'action="/schedule"'):
            self.assertEqual(page.count(marker), 1, marker)
        self.assertIn(b'Leave the Vault server connected', page)
        self.assertIn(b'View offline test results', page)

    def test_busy_and_unsaved_readiness(self):
        self.request("/add", csrf=self.app.TOKEN, url="https://github.com/example/demo", hours=24)
        for status, stamp, label in (("Syncing", "20261201T090000Z", "busy"), ("Failed", "", "unsaved")):
            with self.app.db() as db:
                db.execute("UPDATE repos SET status=?, last=?, automatic=0, coverage='Rust · GitHub · 3 pending'", (status, stamp))
            page = self.request()[1].decode()
            self.assertIn('class="rv-readiness-badge vr vr-'+label+'"', page)
            for control in ('action="/export"', 'action="/releases"', 'How to test offline'):
                self.assertNotIn(control, page)

    def test_offline_recovery(self):
        url = "https://github.com/example/project.git"
        token = self.app.TOKEN
        self.assertEqual(self.request("/add", csrf=token, url=url, hours=24)[0], 303)
        with self.app.db() as db:
            rid = db.execute("SELECT id FROM repos").fetchone()[0]
        def download():
            return self.request("/export", csrf=token, id=rid)
        self.assertEqual(download()[0], 409)
        source = self.root/"source"
        source.mkdir()
        git(source, "init", "-b", "main")
        git(source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-m", "one")
        git(source, "tag", "v1")
        archive = self.root/"repos"/rid
        stamp, _ = sync(archive, str(source), fixture=True)
        with self.assertRaises(subprocess.CalledProcessError):
            sync(archive, str(self.root/"offline"), fixture=True)
        with self.app.db() as db:
            db.execute("UPDATE repos SET last=?, status='Sync failed'", (stamp,))
        self.assertIn(b"Download recovery ZIP", self.request()[1])
        with self.app.LOCK:
            self.assertEqual(download()[0], 409)
        git(archive, "update-ref", "refs/staging/test", "refs/current/heads/main")
        with patch.object(self.app, "BUDGET", self.app.Budget(self.root, 1, 0)):
            self.assertEqual(download()[0], 507)
        status, body = download()
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as package:
            manifest = json.loads(package.read("manifest.json"))
            self.assertIn(b"git init", package.read("RESTORE.md"))
            bundle = Path(package.extract("archive.bundle", self.root))
        self.assertEqual(hashlib.sha256(bundle.read_bytes()).hexdigest(), manifest["sha256"])
        restored = self.root/"restored.git"
        restored.mkdir()
        git(restored, "init", "--bare")
        git(restored, "bundle", "verify", str(bundle))
        git(restored, "fetch", str(bundle), "refs/*:refs/*", local=True)
        git(restored, "fsck", "--full")
        self.assertEqual(refs(restored, "refs/"), manifest["current"] | manifest["refs"])
        self.assertEqual(manifest["refs"], refs(archive, "refs/archive/"))
        self.assertEqual(manifest["current"], refs(archive, "refs/current/"))

    def test_manual_checks_and_library(self):
        from jobs import changed, run_one
        from vault import git
        from library import browse
        import jobs
        app = self.app
        source = self.root/'source'
        source.mkdir()
        git(source,'init','-b','main')
        (source/'README.md').write_text('# Radio\n<script>danger</script>')
        (source/'requirements.txt').write_text('foo==1.2')
        def commit():
            git(source,'add','.')
            git(source,'-c','user.name=Test','-c','user.email=t@example.invalid','commit','-m','example')
        commit()
        def current():
            with app.db() as c:
                return c.execute('SELECT * FROM repos').fetchone()
        def tick():
            with patch.object(jobs,'sync',lambda p,u,check,report:sync(p,str(source),fixture=True,check=check,report=report)), \
                 patch.object(jobs,'changed',lambda p,u:changed(p,str(source),fixture=True)):
                run_one(app.db,self.root,app.BUDGET,app.LOCK)
        self.request('/add',csrf=app.TOKEN,url='https://github.com/example/example')
        tick()
        row = current()
        self.assertFalse(row['automatic'])
        fields = dict(csrf=app.TOKEN,id=row['id'])
        path = self.root/'repos'/row['id']
        before = refs(path,'refs/')
        self.assertIn(b'Automatic updates off',self.request()[1])
        with app.db() as c:
            self.assertEqual(len(jobs.search(c,'radi')),1)
            self.assertFalse(jobs.search(c,'missing'))
            c.execute('UPDATE repos SET due=0')
        content = browse(path,row,{},'https://vault')
        self.assertIn('https://vault/git/',content)
        self.assertIn('&lt;script&gt;',content)
        self.assertIn('requirements.txt',browse(path,row,dict(tab=['build']),'https://vault'))
        self.assertIn('foo==1.2',browse(path,row,dict(file=['requirements.txt']),'https://vault'))
        self.assertIn('example',browse(path,row,dict(tab=['history']),'https://vault'))
        (source/'README.md').write_text('replacement')
        commit()
        tick()
        self.assertEqual(before,refs(path,'refs/'))
        self.assertEqual(self.request('/check',**fields)[0],303)
        tick()
        self.assertEqual(current()['comparison'],'Update available')
        self.assertEqual(before,refs(path,'refs/'))
        self.assertEqual(self.request('/schedule',automatic='on',hours=2,**fields)[0],303)
        with app.db() as c:
            c.execute('UPDATE repos SET due=0')
        tick()
        self.assertEqual(current()['comparison'],'Up to date')
        self.assertNotEqual(before,refs(path,'refs/'))
        with app.db() as c:
            self.assertFalse(jobs.search(c,'radio'))
        self.request('/schedule',hours=2,**fields)
        self.assertFalse(current()['automatic'])

    def test_upgrade_disables_existing_schedule(self):
        import sqlite3
        from jobs import migrate
        with sqlite3.connect(':memory:') as c:
            c.execute('CREATE TABLE repos(id TEXT PRIMARY KEY,url TEXT UNIQUE,hours INTEGER,due REAL,status TEXT,last TEXT)')
            c.execute("INSERT INTO repos VALUES('a','https://github.com/owner/name',24,0,'Archived','stamp')")
            migrate(c)
            migrate(c)
            self.assertEqual(c.execute('SELECT automatic,job,last FROM repos').fetchone(),(0,None,'stamp'))

    def test_delete_local_only(self):
        rid='a'*32
        other='b'*32
        for key in (rid,other):
            path=self.root/'repos'/key
            path.mkdir(parents=True)
            (path/'asset').write_text('local')
            with self.app.db() as c:
                url='https://github.com/example/'+key
                c.execute("INSERT INTO repos(id,url,hours,due,status) VALUES(?,?,24,0,'Archived')",(key,url))
                c.execute('INSERT INTO library VALUES(?,?,?)',(key,url,'README'))
                c.execute('INSERT INTO clone_tokens VALUES(?,?,?,0)',(key,key,key))
        self.assertIn(b'class="danger"',self.request()[1])
        fields=dict(id=rid,csrf=self.app.TOKEN,confirm=rid)
        for change,status in [({'csrf':'bad'},403),({'confirm':''},400),({'confirm':other},400),
                              ({'id':'../outside','confirm':'../outside'},400)]:
            self.assertEqual(self.request('/delete',**(fields|change))[0],status)
        with self.app.db() as c:
            c.execute("UPDATE repos SET job='sync' WHERE id=?",(rid,))
        self.assertEqual(self.request('/delete',**fields)[0],409)
        archive=self.root/'repos'/rid
        archive.rename(archive.with_name('.deleting-'+rid))
        with self.app.db() as c:
            self.app.restore_interrupted_delete(c)
            c.execute('UPDATE repos SET job=NULL WHERE id=?',(rid,))
        self.assertTrue((archive/'asset').exists())
        self.assertEqual(self.request('/delete',**fields)[0],303)
        self.assertEqual(self.request('/delete',**fields)[0],404)
        self.assertFalse(archive.exists())
        self.assertTrue((path/'asset').exists())
        with self.app.db() as c:
            for table in ('repos','library','clone_tokens'):
                self.assertEqual([r[0] for r in c.execute('SELECT id FROM '+table)],[other])

    def test_delete_waits_for_other_download(self):
        from jobs import run_one,migrate
        rid='e'*32
        folder=self.root/'repos'/rid
        folder.mkdir(parents=True)
        with self.app.db() as c:
            c.execute("INSERT INTO repos(id,url,status,hours,due) VALUES(?,?,'Archived',24,1)",(rid,'https://github.com/example/remove'))
        with self.app.LOCK:
            self.assertEqual(self.request('/delete',id=rid,csrf=self.app.TOKEN,confirm=rid)[0],303)
            self.assertTrue(folder.exists())
            self.assertIn(b'delete repository',self.request()[1])
            self.assertEqual(self.request('/sync',id=rid,csrf=self.app.TOKEN)[0],409)
        with self.app.db() as c:
            migrate(c)
        run_one(self.app.db,self.root,self.app.BUDGET,self.app.LOCK)
        self.assertFalse(folder.exists())
        with self.app.db() as c:
            self.assertIsNone(c.execute('SELECT id FROM repos WHERE id=?',(rid,)).fetchone())
