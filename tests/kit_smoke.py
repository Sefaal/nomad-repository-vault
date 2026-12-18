import tempfile,sys,json,zipfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import prepare_projects as kits
with tempfile.TemporaryDirectory() as d:
 root=Path(d)
 p=root/'source'/'tools'
 (p/'vendor').mkdir(parents=True)
 (root/'inventory.json').write_text(json.dumps(dict(revision='a'*40,build_files=[dict(path='tools/requirements.txt')])))
 (p/'requirements.txt').write_text('--no-index\n--find-links=vendor\nexampleapp==1.0\n')
 for n in ['exampleapp','exampledep']:
  with zipfile.ZipFile(p/'vendor'/f'{n}-1.0-py3-none-any.whl','w') as z:
   info=f'{n}-1.0.dist-info/'
   z.writestr(info+'METADATA',f'Metadata-Version: 2.1\nName: {n}\nVersion: 1.0\n'+('Requires-Dist: exampledep==1.0\n' if n=='exampleapp' else ''))
   z.writestr(info+'WHEEL','Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
   z.writestr(info+'RECORD','')
 for offline in (False,True):
  assert kits.run(root,offline,None)
 print('Verified both passes')
