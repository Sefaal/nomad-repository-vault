"""Prepare reviewed dependency kits on a separate computer. Never run by Vault."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

# Use fixed recipes. Project filenames never become shell commands.
RECIPES = {
    'requirements.txt': (
        'python:3.12-slim',
        'python -m pip download --only-binary=:all: -d /tmp/wheels -r requirements.txt',
        'python -m venv /tmp/check && /tmp/check/bin/python -m pip install --no-index '
        '--find-links=/tmp/wheels --only-binary=:all: -r requirements.txt && /tmp/check/bin/python -m pip check',
        'Python dependency installation'),
    'package-lock.json': (
        'node:22-bookworm',
        'npm ci --ignore-scripts --no-audit --no-fund && rm -rf node_modules',
        'npm ci --offline --no-audit --no-fund && npm run build',
        'npm build script'),
    'Cargo.lock': (
        'rust:1-bookworm',
        'cargo fetch --locked',
        'cargo build --workspace --all-targets --frozen -j 2',
        'Cargo workspace build'),
}


def recipe(name):
    image,warm,_,_=RECIPES[name]
    return f"""FROM {image}
RUN useradd -m vaultbuilder
ENV HOME=/home/vaultbuilder CARGO_HOME=/home/vaultbuilder/.cargo PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /home/vaultbuilder/source
COPY --chown=vaultbuilder:vaultbuilder . .
RUN chown vaultbuilder:vaultbuilder .
USER vaultbuilder
ARG PROJECT
WORKDIR /home/vaultbuilder/source/${{PROJECT}}
RUN {warm}
"""


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def docker(*args,**kwargs):
    return subprocess.run(['docker',*args],check=True,**kwargs)


def write(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,indent=2))
    tmp.replace(path)


def supported_project_path(project):
    parts=project.split('/')
    return parts[-1] in RECIPES and all(
        re.fullmatch('[a-zA-Z0-9_.+-]+',part) and part not in ('.','..')
        for part in parts[:-1])


def verify(root,project,revision,offline):
    name=project.split('/')[-1]
    folder=project.split('/')[:-1]
    if not supported_project_path(project):
        raise ValueError('Unsupported directory name')
    kit=root/'kits'/hashlib.sha256(project.encode()).hexdigest()
    kit.mkdir(parents=True,exist_ok=True)
    meta=kit/'image.json'
    archive=kit/'tools.tar'
    if not offline:
        if meta.exists() or archive.exists():
            raise FileExistsError('Use --offline or a fresh extraction')
        with tempfile.TemporaryDirectory(dir=kit) as tmp:
            iid=Path(tmp)/'id'
            docker('build','--iidfile',str(iid),'--build-arg','PROJECT='+('/'.join(folder) or '.'),
                   '-f','-',str(root/'source'),input=recipe(name).encode())
            image=iid.read_text().strip()
            if not re.fullmatch('sha256:[0-9a-f]{64}',image):
                raise ValueError('Invalid image ID')
            docker('save','-o',str(archive),image)
            write(meta,dict(image=image,revision=revision,project=project,sha256=digest(archive)))
    info=json.loads(meta.read_text())
    image=info['image']
    if (info['project']!=project or info['revision']!=revision or
        not re.fullmatch('sha256:[0-9a-f]{64}',image) or digest(archive)!=info['sha256']):
        raise ValueError('Kit integrity or revision mismatch')
    if offline:
        docker('load','-i',str(archive))
    platform=docker('image','inspect','--format','{{.Os}}/{{.Architecture}}',image,
                    capture_output=True,text=True).stdout.strip()
    docker('run','--rm','--network=none','--pull=never','--cap-drop=ALL',
           '--security-opt=no-new-privileges','--pids-limit=256',image,
           'sh','-ec',RECIPES[name][2])
    return dict(status='Passed',image=image,platform=platform,archive_sha256=info['sha256'])


def run(root,offline,selected,saved=False):
    inventory=json.loads((root/'inventory.json').read_text())
    revision=inventory['revision']
    files=[f['path'] for f in inventory['build_files'] if f['path'].split('/')[-1] in RECIPES]
    if saved:
        wanted=[path for kind,path in inventory['selected_builds'] if kind in ('Python','npm','Rust')]
        if not set(wanted).issubset(files):
            raise ValueError('Selection no longer matches the project list')
        files=wanted
    if selected:
        if selected not in files:
            raise ValueError('Select a supported manifest from inventory.json')
        files=[selected]
    if not files:
        raise ValueError('No supported projects')
    output=Path(tempfile.mkdtemp(prefix='verification-',dir=root))/'report.json'
    print(f'Results in {output}',flush=True)
    results={f:dict(status='Pending',check=RECIPES[f.split('/')[-1]][3]) for f in files}
    report=dict(revision=revision,mode='reload' if offline else 'prepare',projects=results)
    write(output,report)
    for project,result in results.items():
        print(f'Checking {project!r}',flush=True)
        try:
            result.update(verify(root,project,revision,offline))
        except (OSError,ValueError,KeyError,TypeError,subprocess.CalledProcessError) as exc:
            result.update(status='Failed',error=type(exc).__name__)
            print(f'Check failed for {project!r}: {exc}',flush=True)
        write(output,report)
    return all(result['status']=='Passed' for result in results.values())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--project',help='Exact manifest path from inventory.json')
    group.add_argument('--selected',action='store_true',help='Only saved project choices')
    group.add_argument('--all',action='store_true',help='Process every supported project sequentially')
    parser.add_argument('--offline',action='store_true',help='Reload and check existing kits')
    parser.add_argument('--trust-source',required=True,action='store_true')
    options=parser.parse_args()
    if not run(Path(__file__).resolve().parent,options.offline,options.project,options.selected):
        raise SystemExit(1)
