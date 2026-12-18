"""Integration test on an isolated CI runner with a fresh Docker daemon."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import prepare_go
import prepare_projects

def fixtures(language):
    if language=='npm':
        package=dict(name='fixture',version='1.0.0',dependencies={'is-number':'7.0.0'})
        dep=dict(version='7.0.0',resolved='https://registry.npmjs.org/is-number/-/is-number-7.0.0.tgz',
                 integrity='sha512-41Cifkg6e8TylSpdtTpeLVMqvSBEVzTttHvERD741+pnZ8ANv0004MRL43QKPDlK9cGvNp6NZWZUBlbGXYxxng==')
        return {'package.json':json.dumps(dict(package,scripts={'build':'node build.js'})),
                'build.js':"""const valid = require('is-number');
if (!valid('42') || valid('no')) throw Error('dependency check failed');
require('fs').writeFileSync('result.json', JSON.stringify({value:42}));
console.log('npm fixture built');""",
                'package-lock.json':json.dumps(dict(lockfileVersion=3,requires=True,
                     packages={'':package,'node_modules/is-number':dep}))}
    if language=='rust':
        return {'Cargo.toml':'''[package]
name="fixture"
version="1.0.0"
edition="2021"
[dependencies]
itoa="=1.0.15"
''','Cargo.lock':'''version = 4
[[package]]
name = "fixture"
version = "1.0.0"
dependencies = ["itoa"]
[[package]]
name = "itoa"
version = "1.0.15"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "4a5f13b858c8d314ee3e8f639011f7ccefe71f97f96e50151fb991f267928e2c"
''','src/main.rs':'fn main() { println!("{}", itoa::Buffer::new().format(42)); }'}
    if language=='go':
        return {'go.mod':'module example.org/fixture\n\ngo 1.23.0\n\nrequire github.com/google/uuid v1.6.0\n',
                'go.sum':'''github.com/google/uuid v1.6.0 h1:NIvaJDMOsjHA8n1jAhLSgzrAzy1Hgr+hNrb57e+94F0=
github.com/google/uuid v1.6.0/go.mod h1:TIyPZe4MgqvfeYDBFedMoGGpEw/LqOeaOT+nhxU+yHo=
''','main.go':'package main\nimport "github.com/google/uuid"\nfunc main(){ println(uuid.Nil.String()) }\n'}
    raise ValueError(language)


def test(language,root):
    project=root/'source'
    if language!='go':
        project=project/'nested'
    files=fixtures(language)
    for name,data in files.items():
        file=project/name
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text(data)
    paths=[dict(path='nested/'+name) for name in files if name in prepare_projects.RECIPES]
    (root/'inventory.json').write_text(json.dumps(dict(revision='a'*40,build_files=paths)))
    for offline in (False,True):
        if language=='go':
            prepare_go.run(root,offline)
            image=(root/'go-image.txt').read_text().strip()
        else:
            assert prepare_projects.run(root,offline,None)
            image=json.loads(next(root.glob('kits/*/image.json')).read_text())['image']
        if not offline:
            # Remove just this synthetic image so a cached copy cannot mask a bad archive.
            subprocess.run(['docker','image','rm',image],check=True)
            assert subprocess.run(['docker','image','inspect',image],capture_output=True).returncode!=0
            (root/'source').rename(root/'withheld')
    print(language,'passed initial offline build and archive-only recovery')


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        test(sys.argv[1],Path(tmp))
