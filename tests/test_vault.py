import tempfile, unittest, pathlib, subprocess
from vault import sync, refs, git, export_bundle, validate_url
class VaultTests(unittest.TestCase):
 def test_history_and_failure_and_bundle(self):
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d); source=root/'source'; source.mkdir(); archive=root/'archive'
   def run(*args): return subprocess.check_output(['git','-C',str(source),*args],text=True).strip()
   run('init','-b','main'); run('config','user.email','test@example.invalid'); run('config','user.name','Test'); run('commit','--allow-empty','-m','first'); old=run('rev-parse','HEAD'); run('branch','extra'); run('tag','v1')
   sync(archive,str(source),fixture=True); run('checkout','--orphan','replacement'); run('commit','--allow-empty','-m','replacement'); run('branch','-D','main'); run('branch','-D','extra'); run('tag','-d','v1'); sync(archive,str(source),fixture=True)
   self.assertIn(old,refs(archive,'refs/archive/').values()); self.assertNotIn('refs/current/heads/extra',refs(archive,'refs/current/')); before=refs(archive,'refs/current/')
   with self.assertRaises(subprocess.CalledProcessError): sync(archive,str(root/'missing'),fixture=True)
   self.assertEqual(before,refs(archive,'refs/current/')); git(archive,'gc','--prune=now'); git(archive,'cat-file','-e',old)
   bundle=root/'backup.bundle'; export_bundle(archive,bundle); restored=root/'restored'; restored.mkdir(); git(restored,'init','--bare'); git(restored,'fetch',str(bundle),'+refs/*:refs/*',local=True); self.assertEqual(refs(archive,'refs/archive/'),refs(restored,'refs/archive/'))
 def test_urls(self):
  self.assertEqual(validate_url('https://github.com/owner/repo.git'),'https://github.com/owner/repo.git')
  for url in ['file:///tmp/a','https://127.0.0.1/a/b','https://github.com@evil.com/a/b','https://github.com/a/../b','https://github.com/a/b?x=1']:
   with self.assertRaises(ValueError): validate_url(url)
if __name__=='__main__': unittest.main()
