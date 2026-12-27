"""Create and verify a disposable Vault export using trusted synthetic inputs."""
import json
from pathlib import Path
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import build_package
import vault
import verify_package


def export_fixture(root, files, targets):
    """Return verified source under a fresh private root."""
    root = Path(root)
    for name, content in files.items():
        if (not isinstance(content, bytes) or not name.isprintable()
                or "\\" in name or ":" in name
                or any(p.lower() in ("", ".", "..", ".git") for p in name.split("/"))):
            raise ValueError(f"Invalid fixture file: {name!r}")
    repo = root / "repo"
    repo.mkdir(mode=0o700)

    def git(*args):
        return vault.git(repo, "-c", "core.hooksPath=/dev/null", *args)

    git("init", "-b", "main")
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    git("add", ".")
    git("-c", "user.name=Vault Fixture", "-c", "user.email=fixture@localhost",
        "commit", "-m", "fixture snapshot")
    oid = git("rev-parse", "HEAD").strip()
    archive = root / "fixture-export.zip"
    build_package.export(repo, oid, archive, lambda *args: None,
                         selection=dict(revision=oid, targets=targets))
    if verify_package.verify_package(str(archive), lambda *args: None).exit_code:
        raise ValueError("Archive verification failed")
    source = root / "unpacked" / "source"
    source.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        inventory = json.loads(z.read("inventory.json"))
        if (inventory["revision"] != oid or inventory["selected_builds"] != list(map(list, targets))
                or inventory["offline_build"] != "untested" or inventory["build_warnings"] != []):
            raise ValueError(f"Unexpected inventory for {targets}: {inventory['build_warnings']}")
        members = sorted(n for n in z.namelist() if n.startswith("source/"))
        if members != sorted("source/" + n for n in files):
            raise ValueError("Unexpected source members")
        for name, expected in files.items():
            data = z.read("source/" + name)
            if data != expected:
                raise ValueError(f"Export changed {name}")
            dest = source / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    return source


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        export_fixture(root, {"requirements.txt": b"localmath==0.1\n"},
                       [("Python", "requirements.txt")])
        print("PASS")
