"""Run only saved checks, outside Vault, using the bundled helpers."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def run(root,offline):
    plan=json.loads((root/'inventory.json').read_text())
    selected=plan['selected_builds']
    if not selected:
        raise ValueError('No saved choices. Select targets in Vault and download again.')
    commands=[]
    if any(system=='PlatformIO' for system,_ in selected):
        commands.append(('prepare.py','--all'))  # targets.txt contains only selected environments
    if any(system=='Go' for system,_ in selected):
        commands.append(('prepare_go.py',))
    if any(system in ('Rust','Python','npm') for system,_ in selected):
        commands.append(('prepare_projects.py','--selected'))
    passed=True
    for command in commands:
        args=[sys.executable,'-I',*command,'--trust-source']
        if offline:
            args.append('--offline')
        if subprocess.run(args,cwd=root).returncode:
            passed=False
    return bool(commands) and passed


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trust-source',action='store_true',required=True)
    parser.add_argument('--offline',action='store_true')
    args=parser.parse_args()
    raise SystemExit(0 if run(Path(__file__).resolve().parent,args.offline) else 1)
