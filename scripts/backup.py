"""Create a verified, private archive of a stopped Vault. Python 3.11+."""
import argparse
import hashlib
import os
from pathlib import Path
import tarfile
import tempfile


def require_mount(mount,output):
    mount=mount.resolve(strict=True)
    if mount==Path('/') or not output.parent.resolve(strict=True).is_relative_to(mount):
        raise ValueError('Choose a folder on the requested backup mount')
    devices=Path('/proc/self/mountinfo').read_text().splitlines()
    if not any(line.split()[4].replace(r'\040',' ')==str(mount) for line in devices):
        raise ValueError('Backup destination is not mounted')


def backup(root, output):
    root=root.resolve(strict=True)
    output=output.absolute()
    if output.resolve().is_relative_to(root) or output.exists():
        raise ValueError('Choose a new archive outside the data directory')
    if not (root/'catalog.sqlite').is_file():
        raise ValueError('Missing catalog.sqlite')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        file=Path(tmp)/'backup.tar'
        hashes={}
        with tarfile.open(file,'w',dereference=True) as tar:
            for path in root.rglob('*'):
                if path.is_symlink() or not (path.is_file() or path.is_dir()):
                    raise ValueError('Unexpected link or special file')
                name=path.relative_to(root).as_posix()
                tar.add(path,arcname=name,recursive=False)
                if path.is_file():
                    with path.open('rb') as src:
                        hashes[name]=hashlib.file_digest(src,'sha256').digest()
        with tarfile.open(file,'r') as tar:
            for member in tar:
                if member.isfile():
                    with tar.extractfile(member) as src:
                        if hashlib.file_digest(src,'sha256').digest()!=hashes.pop(member.name):
                            raise ValueError('Archive mismatch')
        if hashes:
            raise ValueError('Missing files')
        file.chmod(0o600)
        with file.open('rb') as src:
            digest=hashlib.file_digest(src,'sha256').hexdigest()
        os.link(file,output)
        print(digest+'  '+output.name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data',type=Path)
    parser.add_argument('destination',type=Path)
    parser.add_argument('--vault-stopped',required=True,action='store_true',
                        help='Confirm the Vault container is stopped')
    parser.add_argument('--mount',required=True,type=Path,help='Exact Linux mount point of the backup drive or NAS')
    args=parser.parse_args()
    require_mount(args.mount,args.destination)
    backup(args.data,args.destination)
