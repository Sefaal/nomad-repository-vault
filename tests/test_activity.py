import time
import unittest
from unittest.mock import patch

import test_dashboard
from activity import DAY, branch_days, suggestion
from vault import git, sync


class ActivityTests(unittest.TestCase):
    setUp = test_dashboard.DashboardTests.setUp
    request = test_dashboard.DashboardTests.request

    def test_interval_boundaries(self):
        now = time.time()
        today = int(now)//DAY
        for days,hours in [(0,0),(1,168),(7,168),(8,72),(29,72),(30,24),(82,24),(85,12),(90,12)]:
            dates = ','.join(str(today-i) for i in range(days))
            row = dict(last='stamp',checked=now,activity=dates)
            self.assertEqual(suggestion(row),(hours,days))
        row['checked'] = now-91*DAY
        self.assertIsNone(suggestion(row))

    def test_branch_filter_and_duplicate_dates(self):
        source = self.root/'source'
        source.mkdir()
        git(source,'init','-b','main')
        def commit(age):
            stamp = str(int(time.time())-age*DAY)+' +0000'
            with patch.dict('os.environ', GIT_COMMITTER_DATE=stamp):
                # Vault deliberately strips GIT_* from child processes.
                import subprocess
                subprocess.run(['git','-C',str(source),'-c','user.name=test','-c',
                                'user.email=test@example.invalid','commit','--quiet',
                                '--allow-empty','-m','fixture'],check=True)
        commit(100)
        commit(4)
        commit(4)
        git(source,'branch','feature/nested')
        commit(2)
        git(source,'update-ref','refs/pull/1/head','HEAD')
        git(source,'update-ref','refs/heads/main','HEAD~1')
        git(source,'checkout','-q','feature/nested')
        commit(1)
        archive = self.root/'archive'
        sync(archive,str(source),fixture=True)
        today = int(time.time())//DAY
        self.assertEqual(branch_days(archive),f'{today-4},{today-1}')

    def test_apply_never_opts_in(self):
        app = self.app
        self.request('/add',csrf=app.TOKEN,url='https://github.com/owner/project')
        with app.db() as db:
            db.execute("UPDATE repos SET last='20261214T000000Z',job=NULL,status='Archived',activity=?,checked=?",
                       (str(int(time.time())//DAY),time.time()))
            rid = db.execute('SELECT id FROM repos').fetchone()[0]
        self.assertIn(b'Suggested',self.request()[1])
        fields = dict(id=rid,csrf=app.TOKEN)
        self.assertEqual(self.request('/recommend',**fields,hours=12)[0],409)
        self.assertEqual(self.request('/recommend',id=rid,csrf='bad',hours=168)[0],403)
        self.assertEqual(self.request('/recommend',**fields,hours=168)[0],303)
        with app.db() as db:
            self.assertEqual(tuple(db.execute('SELECT hours,automatic,job FROM repos').fetchone()),(168,0,None))
            db.execute("UPDATE repos SET automatic=1,activity=''")
        self.assertEqual(self.request('/recommend',**fields,hours=0)[0],303)
        with app.db() as db:
            self.assertEqual(tuple(db.execute('SELECT hours,automatic FROM repos').fetchone()),(168,0))
