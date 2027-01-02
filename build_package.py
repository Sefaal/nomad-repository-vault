"""Export a checked source tree plus cached inputs without checking out or running code."""
import hashlib
import json
import os
import re
import subprocess
import unicodedata
from html import escape
from zipfile import ZipFile

from pathlib import Path
from progress import readiness_html, coverage_html, render, scheduled_wait
import offline
import cargo_cache
from prepare_projects import RECIPES
from build_inventory import build_warnings, discover, LOCKS, ROOT_CACHE
import build_selection
from scripts.assistant_view import assistant_html
import python_cache
from vault import git


def panel(row, oid, ref, preferred, path, csrf, names=None):
    if ref != preferred:
        return f'<p>Packages cover the preferred branch. <a href="/repo/{row["id"]}?tab=build">Open {escape(preferred)}</a> for download options.</p>'
    plan = offline.load(path,oid)
    npm = row['packages'] or ''
    fields = f'<input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="id" value="{row["id"]}">'
    busy = scheduled_wait(row) or row['status'] in ('Syncing','Checking','Queued')
    rows = ''
    size = 0
    if plan:
        counted = set()
        for item in sorted(plan['items'], key=lambda x:x['status']=='Saved'):
            saved = item['status']=='Saved'
            if saved and item['sha256'] not in counted:
                counted.add(item['sha256'])
                size += item['size']
            labels={'Fetch with PlatformIO':'Git dependency · prepare with PlatformIO',
                    'No Arduino match':'No compatible Arduino ZIP · check PlatformIO',
                    'Check board framework':'May be included with the framework',
                    'Source directory present':'Included in source',
                    'Download limit':'Batch limit reached · retry missing downloads',
                    'Large library · retry manually':'Large library · retry missing downloads',
                    'Storage limit':'Check free space and the Vault storage limit',
                    'Download or checksum failed':'Retry and verify the registry checksum if it fails again',
                    'Needs review':'Review the original declaration in the build files'}
            status = labels.get(item['status'],item['status']) + (' · '+item['version'] if saved else '')
            if not saved and item.get('size'):
                status += f" · {item['size']/1048576:.1f} MiB"
            rows += f'<div class="line entry" style="display:flex"><b>{escape(item["spec"])}</b><span class="{"ok" if saved or item["status"]=="Source directory present" else "warn"}">{escape(status)}</span></div>'
    summary = ''
    if plan:
        summary = f"""<h3>{offline.summary(plan)}</h3>
        <p>{plan['configs']} PlatformIO configuration files · {size/1048576:.1f} MiB of library ZIPs</p>
        <p>ZIP counts cover matched Arduino downloads only. External libraries need separate
        preparation with PlatformIO. Entries span all configurations and may not apply to your build.
        See BUILD-OFFLINE.txt in the package for setup and offline testing.</p>
        {'<p class="warn">Scan limit reached. More declarations may exist.</p>' if plan['truncated'] else ''}
        <details id="libraries"><summary>Review libraries and missing items</summary>{rows or 'No direct library declarations found.'}</details>"""
    else:
        summary = '<p>Choose Check dependencies to scan this project.</p>'
    if names is None:
        names=set(git(path,'ls-tree','-rz','--name-only',oid).split('\0'))
    supported=[name for name in names if name in ROOT_CACHE or name.rsplit('/',1)[-1] in LOCKS]
    if not supported:
        summary = ('<p>Go preparation is available in the ZIP.</p>' if 'go.mod' in names else
                   '<p>Source only. No supported dependency cache found. Review the build files and prepare dependencies separately.</p>')
    elif not plan and 'platformio.ini' not in supported:
        summary = ''
    if any(name.rsplit('/',1)[-1] in RECIPES for name in names):
        if not supported:
            summary=''
        summary+='<p>The ZIP includes a preparation tool for supported projects. Follow BUILD-OFFLINE.txt on a separate computer to save tools and test with networking disabled.</p>'
    if row['arduino'] and 'incomplete' in row['arduino']:
        summary += '<p class="warn">Last check incomplete. Check storage and registry access, then retry.</p>'
    retry = 'Recheck libraries' if plan else 'Check dependencies' if supported else 'Rescan build files'
    if plan and any(i['status'] in ('Download limit','Large library · retry manually','Storage limit','Download or checksum failed') for i in plan['items']):
        retry = 'Retry missing downloads'
    recheck = f"""<form method="post" action="/dependencies">{fields}
    <button class="secondary" {'disabled' if busy else ''}>{retry}</button></form>"""
    guidance = 'Rechecking uses the internet. Allow up to 64 MiB of new Arduino ZIPs plus index traffic and up to 128 MiB each for npm, Rust and Python.' if supported else ''
    viewer = ''
    if 'platformio.ini' in names or any(name.rsplit('/',1)[-1] in RECIPES for name in names):
        viewer=f"""<details id="local-results"><summary>View offline test results</summary>
        <p>Choose a report.json from a recent firmware or verification folder.
        This page reads it locally without uploading it. Results are self-reported
        and apply only to the listed checks. They do not change the library status.</p>
        <label>Local report<input type="file" accept=".json" id="build-report" data-revision="{escape(oid)}"></label>
        <div role="status" id="report-result"></div></details>"""
    options=build_selection.choices(names,plan)
    _,selected,changed=build_selection.selection_state(row,oid,options)
    guide=assistant_html(row,names,plan,busy=busy,has_selection=bool(selected) and not changed)
    outcome = escape(row['status'] or '') if not busy else ''
    return f"""<p class="ok">Source saved · {escape(ref)} · {oid[:10]}</p>
    <div id="offline-assistant"><h3>Offline build assistant</h3>{guide}</div>
    <div id="checks" role="status">{render(row) or outcome}</div>
    <div class="actions">{recheck}</div><p>{guidance}</p>
    {coverage_html((row['coverage'] or '').split(' · GitHub · ')[0])}
    {readiness_html(row) if not busy else ''}
    <p>Release checks verify downloaded files only. Offline test results stay on your development computer.</p>
    {viewer}
    {build_selection.panel(row,oid,names,plan,fields,busy,options=options)}
    {summary}<p>{escape(npm)}</p>
    <p>The ZIP includes source, cached dependencies, checksums and <b>BUILD-OFFLINE.txt</b>.
    Read the guide and test on a separate computer before going offline. Only run code you trust.</p>
    <div class="actions"><form method="post" action="/build-package">{fields}
    <input type="hidden" name="revision" value="{oid}">
    <button {'disabled' if busy else ''}>Download offline build package</button></form>
    </div>"""


def safe(name):
    for part in name.split('/'):
        if (part in ('','.','..') or part.endswith((' ','.')) or
            re.search(r'[\x00-\x1f\\:<>?*"|]',part) or
            re.fullmatch(r'(?i)(?:\.git|con|prn|nul|aux|com[1-9]|lpt[1-9])(?:\..*)?',part)):
            raise ValueError('Unsafe source path')


def files(path,oid):
    result = []
    seen = set()
    for line in git(path,'ls-tree','-rlz',oid).split('\0'):
        if not line:
            continue
        meta,_,name = line.partition('\t')
        mode,kind,blob,size = meta.split()
        if kind!='blob' or mode not in ('100644','100755'):
            raise ValueError('Links and submodules require Git recovery')
        safe(name)
        key = unicodedata.normalize('NFC',name).casefold()
        if key in seen or len(result)>=25000:
            raise ValueError('Ambiguous or oversized tree')
        seen.add(key)
        result.append((name,blob,int(size),mode))
    return result


def add_source(z,path,entries):
    env = dict(PATH=os.environ['PATH'],GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null')
    with subprocess.Popen(['git','-C',str(path),'cat-file','--batch'],env=env,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        try:
            for name,blob,size,mode in entries:
                proc.stdin.write((blob+'\n').encode())
                proc.stdin.flush()
                if proc.stdout.readline()!=f'{blob} blob {size}\n'.encode():
                    raise ValueError
                with z.open('source/'+name,'w',force_zip64=True) as dest:
                    while size:
                        part=proc.stdout.read(min(size,128*1024))
                        if not part:
                            raise ValueError
                        dest.write(part)
                        size-=len(part)
                z.filelist[-1].external_attr=int(mode,8)<<16
                if proc.stdout.read(1)!=b'\n':
                    raise ValueError
            proc.stdin.close()
            if proc.wait(timeout=10):
                raise ValueError
        finally:
            if proc.poll() is None:
                proc.kill()


def export(path,oid,package,check,selection=None):
    entries=files(path,oid)
    plan=offline.load(path,oid)
    selected=(selection or {}).get('targets',[])
    paths={entry[0] for entry in entries}
    if selected:
        available=set(build_selection.choices(paths,plan))
        if selection.get('revision')!=oid or not all(tuple(pair) in available for pair in selected):
            raise ValueError('Review saved choices for this revision')
    libraries={}
    for i in (plan or {}).get('items',[]):
        if i['status']=='Saved':
            if not re.fullmatch('[0-9a-f]{64}',i['sha256']):
                raise ValueError
            f=offline.cache_dir(path)/i['sha256']
            if not offline.verified(f,i):
                raise ValueError('Invalid library')
            libraries[i['sha256']]=(f,i)
    marker=path/'vault-packages'/(oid+'.json')
    npm=json.loads(marker.read_text()) if marker.exists() else None
    tarballs=[]
    if npm:
        if npm['commit']!=oid:
            raise ValueError
        for name in npm['files']:
            if not re.fullmatch(r'[0-9a-f]{128}\.tgz',name):
                raise ValueError
            f=marker.parent/name
            with f.open('rb') as stream:
                if hashlib.file_digest(stream,'sha512').hexdigest()!=f.stem:
                    raise ValueError
            tarballs.append(f)
    check(sum(s+2*len(n.encode())+180 for n,_,s,_ in entries)+
          sum(f.stat().st_size for f in tarballs)+sum(i['size'] for _,i in libraries.values())+
          (marker.stat().st_size if npm else 0)+2*offline.MIB)
    guide = f"""OFFLINE BUILD PACKAGE · UNVERIFIED
Source revision {oid}

1. Extract into a new folder on an isolated development computer. Review source,
   build scripts and packages before use. Never run builds on the Vault host.
2. Check SHA256SUMS from the extracted folder with sha256sum -c SHA256SUMS
   on Linux or shasum -a 256 -c SHA256SUMS on macOS.
3. Read source/README and the project's instructions. Prepare the matching
   SDK, compiler, board platform and indirect dependencies while online.
   Git history, submodule contents and Git LFS payloads are not included.
4. Test your target without internet access before relying on this package.
"""
    platformio = any(name=='platformio.ini' for name,*_ in entries)
    roots={name for name,*_ in entries}
    projects=list(discover(sorted(roots)))
    guide += '''
See inventory.json for detected build files and how Vault handles each.
Read build_warnings in inventory.json before preparation. These filename
checks cover all projects, including unselected ones. An empty list does
not establish that dependencies are available or the build works offline.
Files marked for review may need other package managers or toolchains.
For nested projects use the matching folder under source/. Adjust relative
paths back to the package root. Shared caches cover several projects.
Check each ecosystem inventory for skipped lockfiles and missing downloads.
'''
    kits=any(name.rsplit('/',1)[-1] in RECIPES for name in roots)
    if kits:
        guide += """
Project checks on a separate, disposable development computer
Review the entire source, dependencies and helper before running. Preparation
uses network access. Never include secrets. Allow several GB per project.
Requires Python 3.11+ and Docker for Linux containers. From the extracted folder

python3 -I prepare_projects.py --all --trust-source

Or replace --all with --project followed by one exact requirements.txt,
package-lock.json or Cargo.lock path from inventory.json. Use a fresh folder
for a new preparation. Keep this entire folder private, including kits/.
To reload saved images and repeat without downloading, use

python3 -I prepare_projects.py --all --offline --trust-source

Read verification-*/report.json. Python 3.12 checks a wheel-only install and
pip check, not application behavior. Node 22 runs npm ci offline and the build
script. Rust 1 builds workspace targets with frozen dependencies and default
features. Each result covers only that check on the reported Linux architecture.
Project-specific SDKs, private inputs and excluded Docker context files can
cause failures. These checks do not export compiled binaries.
"""
    if any(name.rsplit('/',1)[-1]=='uv.lock' for name in roots):
        guide += """
Python
Review python/inventory.json. Missing files may include platform variants.
Use the appropriate Python interpreter and uv in a disposable environment.
From source/ try the following commands in a fresh virtual environment
uv export --offline --frozen --no-emit-project -o requirements-vault.txt
uv pip install --offline --no-index --require-hashes --find-links ../python/packages -r requirements-vault.txt
Run these commands
with an empty cache and networking disabled. Locked URLs, build dependencies
and non-PyPI sources may require additional preparation. Test before relying
on the archive. Never run untrusted installation scripts on the Vault host.
"""
    if 'go.mod' in roots:
        guide += """
Go
Review the source and prepare_go.py first. On a separate development machine
with Docker and Python 3.11+, run python3 -I prepare_go.py --trust-source
while connected. Keep go-tools.tar, go-tools.sha256 and go-image.txt privately.
Repeat with --offline to reload and test the saved image. The test covers
go build ./... on Linux using Go 1.25, without workspaces or custom build
tags. Other targets, tests and native libraries require separate checks.
"""
    if platformio:
        guide += """
Optional target preparation on a separate trusted development machine
Install Docker Desktop with Linux AMD64 support and Python 3.9+. Review
prepare.py, the project and its dependencies. Build scripts get internet
access during preparation. Never run this on the Vault server. Use a fresh
extraction without credentials. From this folder choose one or more targets
from targets.txt and replace TARGET with an exact environment name.

python3 -I prepare.py TARGET --trust-source

For all environments in targets.txt use python3 -I prepare.py --all --trust-source
Allow substantial space and time. This can take days. Keep toolchains.tar,
image.txt and toolchains.sha256 with the package. Verify the tar with
shasum -a 256 -c toolchains.sha256 before reuse. For an offline rebuild run
python3 -I prepare.py TARGET --offline --trust-source
Review firmware-*/report.json and use only the correct files for your board.
A compiled binary may require additional packaging, drivers or flashing software.
Keep the tar private. It contains source and the complete build environment.
A failed target is unverified. Check its output for missing tools or packages.
PlatformIO resolves its own dependencies online independently of Arduino ZIPs.
"""
    if plan:
        guide += """
PlatformIO
Find the environment for your board in source/platformio.ini and the referenced
configuration files. This list combines boards. Only use matching versions.
The Arduino ZIPs are candidates from Arduino Library Manager. Review each
archive before unpacking. In a disposable project copy, place each chosen
library under lib/<name>/ with its library.properties at that level. Remove
only the corresponding remote lib_deps entries in that copy. Keep other
requirements. PlatformIO Core and platform packages must be installed separately.
Review includes, version ranges and Git dependencies by hand.
"""
        if plan['truncated']:
            guide += 'Scan limit reached. Some entries were omitted.\n'
        for i in plan['items']:
            guide += f"\n{i['spec']} — {i['status']}"
            if i['status']=='Saved':
                guide += f" · {i['version']} · dependencies/{i['url'].rsplit('/',1)[1]}"
    if any(name.rsplit('/',1)[-1]=='Cargo.lock' for name in roots):
        guide += """
Rust
Review cargo/inventory.json for missing crates. On a disposable development
machine with the matching Cargo registry index already available, copy saved
.crate files into the corresponding Cargo home registry/cache/<index-id>/
directory. Test cargo build --locked --offline from source/. Prepare the Rust
toolchain, system libraries, Git sources and index separately while connected.
"""
    if npm:
        guide += """
npm
Copy npm/vault-packages and npm/package-lock.json into a disposable source
copy, replacing the lockfile there. With compatible Node.js and npm 9+ try
npm ci --offline --ignore-scripts in that copy. Build scripts are separate.
"""
    else:
        guide += '\nNo npm package cache is included.\n'
    if selected:
        guide='''SAVED BUILD CHOICES
Review selected_builds in inventory.json. Use a fresh extraction on a separate
development machine with Python 3.11+ and Docker. Keep any working kit until
the new one passes. Review code first. Preparation runs project code with
network access. Only for trusted projects, run

python3 -I prepare_selected.py --trust-source

Repeat from this folder with --offline to check saved tools without downloads.
This shortcut runs only saved checks. The individual helpers below are advanced
alternatives. A project may still require additional system libraries.
Selected targets
'''+''.join(f'{kind} · {name}\n' for kind,name in selected)+'\n'+guide
    with ZipFile(package,'w',allowZip64=True) as z:
        add_source(z,path,entries)
        cargo_cache.export(path,oid,z,check)
        python_cache.export(path,oid,z,check)
        if selected:
            z.write(Path(__file__).with_name('prepare_selected.py'),'prepare_selected.py')
        if kits:
            z.write(Path(__file__).with_name('prepare_projects.py'),'prepare_projects.py')
        if 'go.mod' in roots:
            z.write(Path(__file__).with_name('prepare_go.py'),'prepare_go.py')
        if platformio:
            z.write(Path(__file__).with_name('prepare.py'),'prepare.py')
            targets=[name for kind,name in selected if kind=='PlatformIO'] if selected else (plan or {}).get('targets',[])
            z.writestr('targets.txt','\n'.join(targets)+('\n' if targets else ''))
        added=set()
        for f,i in libraries.values():
            filename=i['url'].rsplit('/',1)[1]
            if not re.fullmatch(r'[a-zA-Z0-9_.+-]+\.zip',filename) or filename.lower() in added:
                raise ValueError
            added.add(filename.lower())
            z.write(f,'dependencies/'+filename)
        if npm:
            z.writestr('npm/package-lock.json',json.dumps(npm['lock']))
            for f in tarballs:
                z.write(f,'npm/vault-packages/'+f.name)
        z.writestr('BUILD-OFFLINE.txt',guide)
        z.writestr('inventory.json',json.dumps(dict(revision=oid,selected_builds=selected,arduino=plan,npm=bool(npm),build_files=projects,build_warnings=build_warnings(roots),offline_build="untested"),indent=2))
        sums=[]
        for name in z.namelist():
            with z.open(name) as stream:
                sums.append(hashlib.file_digest(stream,'sha256').hexdigest()+'  '+name+'\n')
        z.writestr('SHA256SUMS',''.join(sums))
    check()
