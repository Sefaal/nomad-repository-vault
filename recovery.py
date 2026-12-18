"""Local catalog checkpoint before a schema upgrade."""
from pathlib import Path
import os
import sqlite3
import tempfile
from contextlib import closing

SCHEMA = 5


def checkpoint(db, root):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version > SCHEMA:
        raise SystemExit('Newer catalog detected. Use a matching Vault version.')
    if version == SCHEMA or not db.execute("SELECT 1 FROM sqlite_master WHERE name='repos'").fetchone():
        return
    folder = root/'checkpoints'
    folder.mkdir(mode=0o700,exist_ok=True)
    dest = folder/f'before-schema-{SCHEMA}.sqlite'
    if dest.exists():
        # A previous interruption may have left a good pre-migration copy.
        with closing(sqlite3.connect(dest.as_uri()+'?mode=ro',uri=True)) as old:
            if old.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or not old.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='repos'").fetchone():
                raise SystemExit('Invalid existing catalog checkpoint. Review backup before upgrading.')
        return
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        file=Path(tmp)/'catalog.sqlite'
        with closing(sqlite3.connect(file)) as copy:
            db.backup(copy)
            if copy.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                raise SystemExit('Catalog checkpoint failed integrity check')
        file.chmod(0o600)
        os.link(file,dest)
        fd=os.open(folder,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
