# Repository Vault

## Already using Vault?

After a full backup, go to **Supply Depot → Repository Vault → Manage →
Update (pull latest)** for the `:preview` image. Keep your existing storage
folder. Open your usual HTTPS bookmark and check your saved repositories.

- If you haven’t backed up yet, please see [Back up before updating](QUICKSTART.md#back-up-before-updating).
- If your image ends in a version number, please see [Update a fixed version](QUICKSTART.md#update-a-fixed-version).
- If you haven’t installed Vault yet, please see [First installation](QUICKSTART.md#first-installation).

## What is Repository Vault?

Keep a local library of public Git repositories for use when the internet is down.
Archive a project while connected, browse its files and history in a browser,
then clone it from your own server over HTTPS. A second computer on the same
network needs Git and access to Vault. It does not need a GitHub account.

**Source 0.5.0 · Docker preview 0.7.0 · Linux AMD64 · Independent community project.**
Designed for Project N.O.M.A.D. Supply Depot as a custom app. Docker Compose
also works without N.O.M.A.D. This preview has no official catalog endorsement.

[Advanced installation](INSTALL.md) · [Clone securely](CLONING.md) · [Library and offline builds](LIBRARY.md) · [Restore a ZIP](RESTORE.md) · [Companion API](READER.md)

## What you can do

- Add individual public repositories from GitHub, GitLab and Codeberg. Follow
  download progress, check for changes manually or opt into scheduled updates.
  Vault suggests an interval based on archived commit dates.
- Search repository names and READMEs locally. Browse files, branches, tags,
  recent commits and common build manifests without contacting the host.
- Clone the current branches and tags with a revocable, expiring read-only
  token. Keep the administrator password on the server operator's side.
- Preserve earlier snapshots across upstream rewrites. Export a recovery ZIP
  containing a Git bundle, checksum manifest and restoration instructions.
- Set a storage budget and free-space reserve on a shared or dedicated disk.
  AI summaries, reader API access and automatic updates are optional.

## What to prepare before going offline

The first download and upstream updates need internet access. Archive the
projects you want, then test a clone with internet access disconnected while
keeping your LAN up. Keep an offline copy of Git and any needed build tools.

Vault archives advertised Git history. It does not mirror issues, all hosted
release downloads, Git LFS payloads, submodule repositories or every build
dependency. The Docker preview caches selected npm, Arduino, Python and Rust packages. A successful sync does
not guarantee an offline build. Treat downloaded code as untrusted.

Keep Vault on a trusted private network. A single administrator controls the
library. Read-only tokens grant access to a whole repository, including its
history. Back up the data folder separately. An archive on the same disk is
not a backup of the server.

## Docker preview 0.7.0

The rolling image includes in-page dependency progress and searchable
release downloads. For existing projects, open **Offline build** and recheck
dependencies while online. The first five GitHub release results are checked
for stable releases with archived tags and SHA-256 digests. Each pass allows
up to 128 MiB of new release files. Recheck to continue pending downloads.
A checksum alone cannot establish hardware compatibility.

The Docker image includes newer features than the 0.5.0 source here.
Use the image for this preview. Back up the full data folder before updating.
A local catalog checkpoint before schema changes cannot recover a failed disk.

## Development and feedback

Use Python 3.12, Git, OpenSSL and a Linux Docker host. No pip packages are
required. From the source directory run the following with disposable storage.

```sh
python3 -m unittest discover -s tests -v
bash scripts/package.sh
```

The packaging script builds a local image, tests startup, restart and Git
access in isolated containers, and writes a compressed image and checksum
under dist/. It never publishes an image.

For a bug report include your version, platform, reproduction steps, expected
result and redacted error text. Remove passwords, tokens, local paths, host
addresses and identifiers. Never attach the data folder or an environment
dump. Report suspected vulnerabilities privately to the maintainer.
