import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import prepare_go
import python_cache


class LanguageCache(unittest.TestCase):
    def test_uv(self):
        data=b'wheel fixture'
        sha=hashlib.sha256(data).hexdigest()
        name='demo-1.0-py3-none-any.whl'
        url='https://files.pythonhosted.org/packages/aa/bb/'+'c'*60+'/'+name
        lock=f'''[[package]]
source={{registry="https://pypi.org/simple"}}
wheels=[
 {{url="{url}",hash="sha256:{sha}",size={len(data)}}},
 {{url="https://other.invalid/demo.whl",hash="sha256:{sha}",size=4}}
]
'''
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'repos'/'fixture'
            path.mkdir(parents=True)
            with patch('python_cache.git',side_effect=['100644 blob abc\tuv.lock\0','500',lock]*4),patch('offline.request',return_value=io.BytesIO(data)) as req:
                for i in range(2):
                    result=python_cache.capture(path,'abc',lambda n:None,lambda *a:None)
                    self.assertIn('1 files saved · 1 outstanding',result)
                req.assert_called_once_with(url)
                with ZipFile(io.BytesIO(),'w') as z:
                    python_cache.export(path,'abc',z,lambda n:None)
                    self.assertEqual(z.read('python/packages/'+name),data)
                (Path(tmp)/'python-cache'/sha).write_bytes(b'broken')
                with ZipFile(io.BytesIO(),'w') as z,self.assertRaises(ValueError):
                    python_cache.export(path,'abc',z,lambda n:None)

    def test_go_offline(self):
        with tempfile.TemporaryDirectory() as tmp,patch('prepare_go.subprocess.run') as run:
            root=Path(tmp)
            (root/'go-image.txt').write_text('sha256:'+'a'*64)
            (root/'go-tools.tar').write_bytes(b'image')
            (root/'go-tools.sha256').write_text(hashlib.sha256(b'image').hexdigest())
            prepare_go.run(root,True)
            self.assertIn('--network=none',run.call_args.args[0])
            self.assertIn('--pull=never',run.call_args.args[0])
            (root/'go-tools.tar').write_bytes(b'broken')
            with self.assertRaises(ValueError):
                prepare_go.run(root,True)
            self.assertEqual(run.call_count,2)

    def test_priority(self):
        names=['app-1-cp310-cp310-win32.whl','app-1.tar.gz',
               'app-1-cp312-cp312-macosx_11_0_arm64.whl',
               'app-1-cp312-cp312-manylinux_2_17_x86_64.whl','app-1-py3-none-any.whl']
        self.assertEqual(sorted(names,key=lambda n:python_cache.priority(dict(filename=n,size=10))),names[::-1])
