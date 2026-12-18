"""Opt-in PlatformIO build on a development computer. Never invoked by Vault."""
import argparse
import hashlib
import re
import subprocess
import tempfile
import json
import tarfile
import uuid
from pathlib import Path

PLATFORM = 'linux/amd64'
RECIPE = """FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential unzip && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir platformio==6.1.18 && useradd -m builder
ENV HOME=/home/builder PLATFORMIO_SETTING_ENABLE_TELEMETRY=no PLATFORMIO_SETTING_CHECK_PLATFORMIO_INTERVAL=0 PLATFORMIO_SETTING_CHECK_PLATFORMS_INTERVAL=0 PLATFORMIO_SETTING_CHECK_LIBRARIES_INTERVAL=0
WORKDIR /home/builder/project
COPY --chown=builder:builder . .
RUN chown builder:builder .
USER builder
CMD ["pio","run","-j","2"]
"""
LIMIT = 64*1024*1024


def docker(*args, **kwargs):
    return subprocess.run(['docker',*args],check=True,**kwargs)


def targets(root, names, all_targets):
    if all_targets and names:
        raise ValueError('Choose --all or individual target names')
    if all_targets:
        names=(root/'targets.txt').read_text().splitlines()
    if not names or len(names)>2048 or any(not re.fullmatch(
            '[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}',name) for name in names):
        raise ValueError('Supply valid PlatformIO targets or recheck libraries in Vault')
    return list(dict.fromkeys(names))


def warm(root, names, tmp):
    # Each target gets its own libdeps folder. Platform packages share one Core.
    recipe = RECIPE
    for start in range(0,len(names),20):
        group=' '.join(names[start:start+20])
        recipe += (f'RUN for t in {group}; do echo "Preparing $t"; '
                   'pio run -j 2 -e "$t" || echo "Retry offline $t"; '
                   'rm -rf .pio/build || exit 1; done\n')
    iid=tmp/'id'
    docker('build','--platform',PLATFORM,'--progress=plain','--iidfile',str(iid),
           '-f','-',str(root/'source'),input=recipe.encode())
    image=iid.read_text().strip()
    if not re.fullmatch('sha256:[a-f0-9]{64}',image):
        raise ValueError('Invalid image identifier')
    archive=tmp/'toolchains.tar'
    docker('save','-o',str(archive),image)
    digest=hashlib.sha256()
    with archive.open('rb') as stream:
        while chunk:=stream.read(1024*1024):
            digest.update(chunk)
    (root/'toolchains.sha256').write_text(digest.hexdigest()+'  toolchains.tar\n')
    archive.rename(root/'toolchains.tar')
    (root/'image.txt').write_text(image)
    return image


def firmware(stream, folder):
    files={}
    with tarfile.open(fileobj=stream,mode='r|') as tar:
        for entry in tar:
            name=entry.name.removeprefix('./')
            if not entry.isfile() or not re.fullmatch(
                    r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}\.(bin|hex|uf2|dfu|zip)',name):
                continue
            if not entry.size:
                continue
            if entry.size>LIMIT or len(files)>=32:
                raise ValueError('Unexpected firmware size or count')
            contents=tar.extractfile(entry).read()
            with (folder/name).open('xb') as out:
                out.write(contents)
            files[name]=hashlib.sha256(contents).hexdigest()
    return files


def rebuild(image, target, folder):
    container='vault-build-'+uuid.uuid4().hex
    # Some platforms provide additional packaging targets.
    command=('pio run -j 2 -e "$1" || exit 1; '
             'dir=".pio/build/$1"; '
             'targets=$(pio run -e "$1" --list-targets) || exit 1; '
             'if echo "$targets" | grep -qw mergebin; then '
             'pio run -j 2 -e "$1" -t mergebin && test -s "$dir/firmware-merged.bin"; '
             'elif echo "$targets" | grep -qw create_uf2; then '
             'pio run -j 2 -e "$1" -t create_uf2 && test -s "$dir/firmware.uf2"; fi')
    docker('create','--name',container,'--network','none','--platform',PLATFORM,
           '--cap-drop=ALL','--security-opt=no-new-privileges',image,
           'sh','-c',command,'build',target,stdout=subprocess.DEVNULL)
    try:
        docker('start','-a',container)
        status=docker('inspect','-f','{{.State.ExitCode}}',container,stdout=subprocess.PIPE)
        if status.stdout.strip()!=b'0':
            raise ValueError('Build failed')
        with subprocess.Popen(['docker','cp',container+':/home/builder/project/.pio/build/'+target+'/.','-'],
                              stdout=subprocess.PIPE) as copy:
            try:
                files=firmware(copy.stdout,folder)
                while copy.stdout.read(1024*1024):
                    pass
            finally:
                copy.stdout.close()
            if copy.wait():
                raise ValueError('Could not collect build outputs')
        return files
    finally:
        docker('rm','-f',container,stdout=subprocess.DEVNULL)


def check_archive(root):
    expected=(root/'toolchains.sha256').read_text().strip()
    digest=hashlib.sha256()
    with (root/'toolchains.tar').open('rb') as stream:
        while chunk:=stream.read(1024*1024):
            digest.update(chunk)
    if expected!=digest.hexdigest()+'  toolchains.tar':
        raise ValueError('Toolchain archive checksum mismatch')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets',nargs='*')
    parser.add_argument('--all',action='store_true',help='Prepare every environment in targets.txt')
    parser.add_argument('--offline',action='store_true',help='Use the saved image without downloading')
    parser.add_argument('--trust-source',action='store_true',required=True,
                        help='Allow reviewed project scripts to run inside Docker')
    options=parser.parse_args()
    root=Path(__file__).resolve().parent
    names=targets(root,options.targets,options.all)
    inventory=root/'inventory.json'
    revision=json.loads(inventory.read_text())['revision'] if inventory.exists() else None
    binding=root/'toolchains.json'
    if options.offline:
        image=(root/'image.txt').read_text().strip()
        if not re.fullmatch('sha256:[a-f0-9]{64}',image):
            raise ValueError('Invalid image identifier')
        check_archive(root)
        if not binding.is_file() or json.loads(binding.read_text())!=dict(image=image,revision=revision):
            raise ValueError('Toolchain revision or image mismatch. Use the original preparation folder.')
        docker('load','-i',str(root/'toolchains.tar'))
        docker('image','inspect',image,stdout=subprocess.DEVNULL)
    else:
        if (root/'toolchains.tar').exists():
            raise FileExistsError('Use --offline to reuse this kit or extract into a new folder')
        print(f'Preparing {len(names)} targets online. Allow plenty of Docker and disk space.',flush=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            image=warm(root,names,Path(tmp))
        binding.write_text(json.dumps(dict(image=image,revision=revision)))
    output=Path(tempfile.mkdtemp(prefix='firmware-',dir=root))
    print(f'Offline results in {output}',flush=True)
    report={name:dict(status='Pending',revision=revision,platform=PLATFORM,image=image,
                      mode='reload' if options.offline else 'prepare') for name in names}
    (output/'report.json').write_text(json.dumps(report,indent=2))
    for n,name in enumerate(names,1):
        print(f'[{n}/{len(names)}] Offline rebuild of {name}',flush=True)
        try:
            with tempfile.TemporaryDirectory(dir=output) as tmp:
                folder=Path(tmp)/'files'
                folder.mkdir()
                files=rebuild(image,name,folder)
                if files:
                    folder.rename(output/name)
                report[name].update(status='Offline build passed' if files else 'Built without firmware files',
                                    sha256=files)
        except (OSError,ValueError,tarfile.TarError,subprocess.CalledProcessError) as error:
            print(f'{name} — preparation failed. {error}')
            report[name].update(status='Failed',error=type(error).__name__)
        (output/'report.json').write_text(json.dumps(report,indent=2))
    passed=sum(bool(r.get('sha256')) for r in report.values())
    print(f'{passed}/{len(names)} offline builds produced candidate files. Check report.json and board instructions.')
    if passed!=len(names):
        raise SystemExit(1)


if __name__=='__main__':
    main()
