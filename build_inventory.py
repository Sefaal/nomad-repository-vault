"""Static build discovery. Nothing in the archive is executed."""
import re
import subprocess
import tomllib
from prepare_projects import RECIPES, supported_project_path

MANIFESTS = {
    'package.json':'Node.js', 'package-lock.json':'npm', 'yarn.lock':'Yarn',
    'pnpm-lock.yaml':'pnpm', 'requirements.txt':'pip', 'pyproject.toml':'Python',
    'poetry.lock':'Poetry', 'uv.lock':'uv', 'Cargo.toml':'Rust', 'Cargo.lock':'Rust',
    'go.mod':'Go', 'go.sum':'Go', 'pom.xml':'Maven', 'build.gradle':'Gradle',
    'build.gradle.kts':'Gradle', 'gradle.lockfile':'Gradle', 'packages.lock.json':'NuGet',
    'Directory.Packages.props':'NuGet', 'packages.config':'NuGet',
    'CMakeLists.txt':'CMake', 'Makefile':'Make', 'platformio.ini':'PlatformIO',
    'Dockerfile':'Container build', '.gitmodules':'Git submodules',
    'conanfile.txt':'Conan','conanfile.py':'Conan','vcpkg.json':'vcpkg',
    'Pipfile.lock':'Pipenv','go.work':'Go workspace','setup.py':'Python',
}
LOCKS=('Cargo.lock','uv.lock')
ROOT_CACHE=('package-lock.json','platformio.ini')


def system(filename):
    base=filename.rsplit('/',1)[-1]
    if base.lower().endswith(('.csproj','.fsproj','.vbproj','.sln','.slnx')):
        return '.NET'
    if re.fullmatch(r'requirements[-.][\w.-]+\.txt',base):
        return 'pip'
    return MANIFESTS.get(base)


def discover(names):
    root_platform='platformio.ini' in names
    for name in names:
        kind=system(name)
        if not kind:
            continue
        base=name.rsplit('/',1)[-1]
        mode='Review manually'
        if base in LOCKS or name in ROOT_CACHE:
            mode='Dependency scan supported'
        elif name=='go.mod' or base in ('requirements.txt','package-lock.json'):
            mode='Preparation tool in ZIP'
        elif base=='platformio.ini' and root_platform:
            mode='Included in root scan scope'
        yield dict(path=name,system=kind,handling=mode)


def build_warnings(names):
    """Advisory checks on committed names only, independent of saved choices."""
    paths=set(names)
    warnings=[]
    for path in sorted(p for p in paths if p.rsplit('/',1)[-1] in RECIPES or p.endswith('/go.mod')):
        folder,slash,base=path.rpartition('/')
        if base=='go.mod':
            warnings.append(dict(path=path,code='nested-go-module',
                                 message='The Go helper targets the root module. Check this nested module separately.'))
            continue
        if not supported_project_path(path):
            warnings.append(dict(path=path,code='unsupported-project-path',
                                 message='The preparation helper cannot use this folder name. Prepare it manually.'))
        if base=='package-lock.json' and folder+slash+'package.json' not in paths:
            warnings.append(dict(path=path,code='missing-package-json',
                                 message='No package.json beside this lockfile. Check the npm project root before running npm ci.'))
        if base=='Cargo.lock' and folder+slash+'Cargo.toml' not in paths:
            warnings.append(dict(path=path,code='missing-cargo-manifest',
                                 message='No Cargo.toml beside this lockfile. Check the Cargo workspace root.'))
    return warnings


def collect(path,oid,git,basename,parse,limit,tree=None):
    # Only read regular committed blobs. Avoid Git pathspec interpretation.
    entries=[]
    if tree is None:
        tree=git(path,'ls-tree','-rz',oid).split('\0')
    for line in tree:
        meta,_,name=line.partition('\t')
        if name.rsplit('/',1)[-1]==basename:
            entries.append((name,meta.split()))
    if not entries:
        return None
    entries.sort(key=lambda pair:(pair[0].count('/'),pair[0]))
    merged={}
    conflicts=set()
    skipped=0
    reports=[]
    remaining=8*1024*1024
    for name,(mode,kind,blob) in entries[:64]:
        record=dict(path=name,status='Skipped')
        reports.append(record)
        if mode not in ('100644','100755') or kind!='blob':
            record['reason']='Not a regular file'
            skipped+=1
            continue
        try:
            size=int(git(path,'cat-file','-s',blob))
            if size>min(remaining,2*1024*1024):
                record['reason']='Scan size limit'
                skipped+=1
                continue
            remaining-=size
            lock=tomllib.loads(git(path,'cat-file','blob',blob))
            if not isinstance(lock['package'],list):
                raise ValueError
            data=parse(lock,oid)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError,subprocess.SubprocessError):
            record['reason']='Invalid or unreadable lockfile'
            skipped+=1
            continue
        record.update(status='Scanned',skipped=data['skipped'])
        skipped+=data['skipped']
        for item in data['items']:
            key=item['filename'].casefold()
            previous=merged.get(key)
            if previous:
                previous['lock_indices'].append(len(reports)-1)
                if previous['sha256']!=item['sha256'] or previous.get('size')!=item.get('size'):
                    conflicts.add(key)
                continue
            if len(merged)>=limit:
                record['skipped']+=1
                skipped+=1
                continue
            item['lock_indices']=[len(reports)-1]
            merged[key]=item
    omitted=len(entries)-len(reports)
    return dict(commit=oid,items=[v for k,v in merged.items() if k not in conflicts],
                skipped=skipped+omitted+len(conflicts),locks=reports,omitted=omitted,
                conflicts=sorted(conflicts))
