"""Soft admission limits. Use a filesystem quota for a hard ceiling."""
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

GB = 10**9


class StorageFull(Exception):
    pass


def setting(name, default, maximum):
    raw = os.environ.get(name, str(default))
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 9 or not 1 <= int(raw) <= maximum:
        raise SystemExit(f"{name} must be an integer between 1 and {maximum}")
    return int(raw)


def usage(path):
    total = 0
    pending = [path]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                            continue
                        stat = entry.stat(follow_symlinks=False)
                        total += max(stat.st_size, stat.st_blocks * 512)
                    except FileNotFoundError:
                        continue
        except FileNotFoundError:
            if directory == path:
                raise
    return total


@dataclass(frozen=True)
class Budget:
    root: Path
    maximum: int
    reserve: int

    @classmethod
    def configured(cls, root):
        try:
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=root) as probe:
                probe.write(b"test")
                probe.flush()
        except OSError:
            raise SystemExit("Data mount must be writable by the vault user (Docker UID 10001)")
        return cls(root, setting("VAULT_MAX_STORAGE_GB", 10, 1000000)*GB,
                   setting("VAULT_MIN_FREE_GB", 20, 1000000)*GB)

    def check(self, extra=0):
        if usage(self.root) + extra >= self.maximum:
            raise StorageFull("Vault storage limit reached")
        if shutil.disk_usage(self.root).free <= self.reserve + extra:
            raise StorageFull("Insufficient free space above the server reserve")

    def release_check(self):
        """Single writer under the job lock. Charge pending bytes before dispatch."""
        used = None
        def reserve(extra):
            nonlocal used
            # Reconcile conservative charges for failed writes and filesystem overhead.
            if used is None or used + extra >= self.maximum:
                used = usage(self.root)
            if used + extra >= self.maximum:
                raise StorageFull("Vault storage limit reached")
            if shutil.disk_usage(self.root).free <= self.reserve + extra:
                raise StorageFull("Insufficient free space above the server reserve")
            used += extra
        return reserve
