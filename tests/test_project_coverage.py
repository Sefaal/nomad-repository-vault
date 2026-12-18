import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build_package
import cargo_cache
import python_cache
from build_inventory import discover
from vault import git


class ProjectCoverage(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'repos'/'example'
        self.path.mkdir(parents=True)
        git(self.path,'init','-b','main')
        self.sha=hashlib.sha256(b'data').hexdigest()
        url='https://files.pythonhosted.org/packages/aa/bb/'+'c'*60+'/demo-1-py3-none-any.whl'
        self.uv=f'''[[package]]
source={{registry="https://pypi.org/simple"}}
wheels=[{{url="{url}",hash="sha256:{self.sha}",size=4}}]
'''
        self.cargo=f'''[[package]]
name="demo"
version="1.2.3"
source="{cargo_cache.REGISTRY}"
checksum="{self.sha}"
'''

    def tree(self,files):
        for name,data in files.items():
            file=self.path/name
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_text(data)
        git(self.path,'add','.')
        git(self.path,'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','fixture')
        return git(self.path,'rev-parse','HEAD').strip()

    def test_multi_project_export(self):
        oid=self.tree({'api/uv.lock':self.uv,'cli/uv.lock':self.uv,'other/uv.lock':'invalid',
                       'native/Cargo.lock':self.cargo,'util/Cargo.lock':self.cargo,
                       'java/build.gradle.kts':'','app/app.csproj':'','ui/package-lock.json':'{}'})
        def response(url):
            stream=io.BytesIO(b'data')
            stream.headers={'Content-Length':'4'}
            return stream
        def noop(*args):
            pass
        with patch('offline.request',side_effect=response) as request:
            for _ in range(2):
                self.assertIn('1 outstanding',python_cache.capture(self.path,oid,noop,noop))
                self.assertIn('1 crates saved',cargo_cache.capture(self.path,oid,noop,noop))
            self.assertEqual(request.call_count,2)
            out=io.BytesIO()
            build_package.export(self.path,oid,out,noop)
        with ZipFile(out) as z:
            self.assertIn('prepare_projects.py',z.namelist())
            self.assertIn(b'prepare_projects.py --all',z.read('BUILD-OFFLINE.txt'))
            self.assertEqual(z.read('cargo/demo-1.2.3.crate'),b'data')
            self.assertEqual(z.read('python/packages/demo-1-py3-none-any.whl'),b'data')
            locks=json.loads(z.read('python/inventory.json'))['locks']
            self.assertEqual([l['status'] for l in locks],['Scanned','Scanned','Skipped'])
            report=json.loads(z.read('inventory.json'))
            self.assertEqual(report['offline_build'],'untested')
            self.assertEqual(len(report['build_files']),8)
            self.assertIn(b'Review cargo/inventory.json',z.read('BUILD-OFFLINE.txt'))
            by_path={item['path']:item for item in report['build_files']}
            self.assertEqual(by_path['ui/package-lock.json']['handling'],'Preparation tool in ZIP')
            self.assertEqual(json.loads(z.read('python/inventory.json'))['items'][0]['lock_indices'],[0,1])

    def test_conflict(self):
        oid=self.tree({'uv.lock':self.uv,'a/uv.lock':self.uv.replace(self.sha,'0'*64)})
        with patch('offline.request') as req:
            self.assertIn('1 outstanding',python_cache.capture(self.path,oid,lambda n:None,lambda *a:None))
            req.assert_not_called()
        self.assertTrue(python_cache.inventory(self.path,oid)['conflicts'])

    def test_bound(self):
        oid=self.tree({f'{n}/Cargo.lock':self.cargo for n in range(65)})
        plan=cargo_cache.plan(self.path,oid)
        self.assertEqual(plan['omitted'],1)
        self.assertEqual(len(plan['items']),1)

    def test_systems(self):
        names=['lib/CMakeLists.txt','a/build.gradle.kts','a/pom.xml','ui/ui.fsproj',
               'api/requirements-dev.txt','go.mod','packages.lock.json','nested/package-lock.json']
        projects=list(discover(names))
        self.assertEqual([p['system'] for p in projects],
                         ['CMake','Gradle','Maven','.NET','pip','Go','NuGet','npm'])
        self.assertEqual(projects[-1]['handling'],'Preparation tool in ZIP')
