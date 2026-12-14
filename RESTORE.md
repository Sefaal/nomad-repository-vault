# Restore offline

Extract the ZIP into a new directory. From there, run these commands
with Git and Python 3.11 or later. Use a fresh destination each time.

```sh
python3 -c 'import hashlib,json,sys; sys.exit(0 if hashlib.file_digest(open("archive.bundle","rb"),"sha256").hexdigest()==json.load(open("manifest.json"))["sha256"] else "Checksum mismatch")' &&
git init --bare restored.git &&
git -C restored.git bundle verify ../archive.bundle &&
git -C restored.git fetch ../archive.bundle 'refs/*:refs/*' &&
git -C restored.git fsck --full &&
git -C restored.git for-each-ref --format='%(refname) %(objectname)'
```

Stop if a command fails. The checksum detects corruption. Only restore ZIPs
from a trusted source because someone could replace both files together.

The restored repository is a bare archive. An unborn HEAD notice is expected.
Latest branches are under refs/current/heads/ and tags under refs/current/tags/.
Older versions remain under refs/archive/<snapshot>/heads/ and tags/.
Compare the printed hashes with the manifest. To inspect a branch without
checking out or running its contents, substitute its name for main below.

```sh
git -C restored.git log -5 refs/current/heads/main
```
