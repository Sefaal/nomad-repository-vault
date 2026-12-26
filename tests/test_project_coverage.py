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

    def test_build_preflight_is_directory_specific(self):
        from build_inventory import build_warnings
        names=['Cargo.toml','Cargo.lock','apps/Cargo.lock','api/package.json',
               'ui/package-lock.json','ui/tools/package.json','api/package-lock.json',
               'my project/requirements.txt','go.mod','lib/go.mod','requirements-dev.txt']
        result=build_warnings(iter(reversed(names)))
        self.assertEqual([(w['path'],w['code']) for w in result],[
            ('apps/Cargo.lock','missing-cargo-manifest'),
            ('lib/go.mod','nested-go-module'),
            ('my project/requirements.txt','unsupported-project-path'),
            ('ui/package-lock.json','missing-package-json')])
        self.assertEqual(result,build_warnings(names+names))
        self.assertEqual(build_warnings(['ui/package.json','ui/package-lock.json',
                                        'Cargo.toml','Cargo.lock','go.mod','a+b/requirements.txt']),[])

    def test_build_preflight_export(self):
        oid=self.tree({'ui/package-lock.json':'{}','my project/requirements.txt':'',
                       'src/Cargo.lock':'','src/Cargo.toml':''})
        out=io.BytesIO()
        with patch('offline.request',side_effect=AssertionError('unexpected network')):
            build_package.export(self.path,oid,out,lambda *args:None)
        with ZipFile(out) as z:
            report=json.loads(z.read('inventory.json'))
            self.assertEqual(report['offline_build'],'untested')
            self.assertEqual([w['code'] for w in report['build_warnings']],
                             ['unsupported-project-path','missing-package-json'])
            self.assertIn(b'build_warnings',z.read('BUILD-OFFLINE.txt'))
            self.assertIn(hashlib.sha256(z.read('inventory.json')).hexdigest().encode(),z.read('SHA256SUMS'))

    def test_build_preflight_html_is_escaped_and_bounded(self):
        from build_inventory import build_warnings
        from library import warning_panel
        self.assertEqual(warning_panel([]),'')
        warnings=build_warnings(['<danger>/package-lock.json']+[f'ui{i}/Cargo.lock' for i in range(30)])
        panel=warning_panel(warnings)
        self.assertIn('&lt;danger&gt;',panel)
        self.assertNotIn('<danger>',panel)
        self.assertIn('inventory.json',panel)
        self.assertLessEqual(panel.count('<li>'),20)

    def test_saved_selection_export(self):
        import build_selection
        oid=self.tree({'api/requirements.txt':'requests==1.0.0\n','ui/package-lock.json':'{}'})
        names=set(git(self.path,'ls-tree','-rz','--name-only',oid).split('\0'))
        options=build_selection.choices(names,None)
        self.assertEqual(options,[('Python','api/requirements.txt'),('npm','ui/package-lock.json')])
        selection=json.loads(build_selection.save(self.path,oid,
                         dict(revision=[oid],catalog=[build_selection.signature(options)],pick=['0'])))
        out=io.BytesIO()
        with patch('offline.request',side_effect=AssertionError('unexpected network')):
            build_package.export(self.path,oid,out,lambda *args:None,selection=selection)
        with ZipFile(out) as z:
            report=json.loads(z.read('inventory.json'))
            self.assertEqual(report['selected_builds'],[['Python','api/requirements.txt']])
            self.assertEqual([(w['path'],w['code']) for w in report['build_warnings']],
                             [('ui/package-lock.json','missing-package-json')])
            self.assertEqual(report['offline_build'],'untested')
            self.assertIn('prepare_selected.py',z.namelist())
            guide=z.read('BUILD-OFFLINE.txt')
            self.assertIn('Python · api/requirements.txt'.encode(),guide)
            self.assertNotIn(b'ui/package-lock.json',guide)
        stale=dict(selection)
        stale['revision']='0'*40
        with self.assertRaises(ValueError):
            build_package.export(self.path,oid,io.BytesIO(),lambda *args:None,selection=stale)

    def test_selection_matches_supported_paths(self):
        from prepare_projects import RECIPES, supported_project_path
        from build_selection import choices
        from build_inventory import build_warnings
        rows=[('requirements.txt','Python',False),
              ('nested/requirements.txt','Python',False),
              ('a+b-c/requirements.txt','Python',False),
              ('my folder/requirements.txt',None,True),
              ('ünïcode/requirements.txt',None,True),
              ('requirements-dev.txt',None,False)]
        names=[path for path,_,_ in rows]
        selected=choices(names,None)
        flagged={w['path'] for w in build_warnings(names)
                 if w['code']=='unsupported-project-path'}
        for path,system,unsupported in rows:
            recipe=path.rsplit('/',1)[-1] in RECIPES
            if recipe:
                self.assertEqual(supported_project_path(path),system is not None,path)
                self.assertEqual((system,path) in selected,system is not None,path)
                self.assertEqual(path in flagged,unsupported,path)
            else:
                self.assertNotIn(path,{p for _,p in selected},path)
                self.assertNotIn(path,flagged,path)
