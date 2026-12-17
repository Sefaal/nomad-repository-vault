<img src="rv.svg" width="96" height="96" alt="RV">

# Repository Vault

Save public Git repositories on your N.O.M.A.D. server so you can browse
and clone them when the internet is down.

## Already running N.O.M.A.D.?

**[Install Repository Vault through Supply Depot](QUICKSTART.md#first-installation)**

You’ll prepare a folder on your server, add Vault as a custom app, then
verify the secure connection and sign in. You can use your existing disk.

If you haven’t installed N.O.M.A.D. yet, start with the
[Project N.O.M.A.D. installation guide](https://github.com/Crosstalk-Solutions/project-nomad#readme).

Already have **Repository Vault** installed? [Update Vault](QUICKSTART.md#update-an-existing-vault).

## About this preview

**Source 0.5.0 · Docker preview 0.14.4 · Linux AMD64 · Independent community project.**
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

## Docker preview 0.14.4

[Regenerate AI notes](QUICKSTART.md#regenerate-ai-notes) for a topic or repository, retry unfinished sections, and check progress. Existing users must opt in to full sections. Orange arrows highlight expandable sections and dropdowns.

This is a testing release. There is no stable release yet. The quickstart
uses the rolling preview. Choose the [fixed version](QUICKSTART.md#update-a-fixed-version)
if you want to control when you change versions.

- With NOMAD configured, see [AI status](QUICKSTART.md#ai-status) at the bottom left and the running version at the bottom right.
- **Send to NOMAD** queues approved documents even when AI is busy. You can cancel waiting submissions. Progress updates in place and completed sections survive interruptions.
- [Ask about saved versions](QUICKSTART.md#ask-about-saved-versions). Each release record includes the project, exact filename and tag. Complete rows in supported Markdown tables repeat their column labels.
- [Optional AI notes](QUICKSTART.md#optional-ai-notes) use a model you select per repository. Standard extraction works offline. Review and send controls stay above each scrollable document.
- Choose which topics to share with NOMAD. Vault separates guides, FAQs, build configurations, dependencies, saved releases and folder structure when available.
- Search filenames and documentation locally. [Review a document for NOMAD](QUICKSTART.md#try-file-search-and-nomad) before sharing it with the assistant.
- Open **Releases** for prebuilt files. Choose whether to download on sync and keep two versions per release family.
- Under **Offline build**, choose individual targets or projects, then save before downloading. Prepare trusted code on a separate computer. The first preparation may require internet access. Review your choices after a source update.

Choose **Clone** to work with Git, **Download recovery ZIP** to back up Git
history, or **Offline build** to take source and cached dependencies to a
separate computer. Review BUILD-OFFLINE.txt before running any preparation
tools. A verified release download alone cannot establish offline build readiness.

The rolling image includes in-page dependency progress and searchable
release downloads. Rechecking libraries is separate from checking releases. The first six GitHub release results are checked
for stable releases with archived tags and SHA-256 digests. Each pass allows
up to 128 MiB of new release files. Batches resume automatically. If paused, check the reason and choose **Resume releases**.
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
### Sending topics to the NOMAD Knowledge Base

Review one topic and select **Send to NOMAD** once. Vault sends smaller files one at a time under a lowercase collection such as `rv - project-abcdef - faq`. The short ID distinguishes repositories with the same name. Markdown questions and headings guide the split. Long sections can span multiple files. AI notes are separate from source excerpts.
Existing files keep their previous collection. Vault skips previously accepted files. Review any unfinished topics again after upgrading from the longer collection names.

The counter tracks files accepted by NOMAD. Check indexing in NOMAD before testing questions. Vault skips unchanged files already submitted to that destination, so those files retain their original revision. Cancel stops waiting files. After an interruption, review again and check NOMAD for an unconfirmed file before retrying. Old copies stay in NOMAD until you manage them there. After upgrading, review and send a topic again to use the new format.

The progress bar shows the percentage of files accepted by NOMAD. A separate current-file percentage appears when NOMAD reports active processing for a matching file. Check final indexing in Knowledge Base. **Cancel indexing** stops the remaining Vault submissions for that topic. A file already in flight can finish. Other topics and existing files are unaffected.

No larger context window or new model is required. AI notes and answer quality vary with the model, its context window and the passages NOMAD retrieves. Check exact identifiers, quotes and safety warnings against the archived source.

Preview 0.14.4 tracks submitted files separately from AI sections. Vault works through one topic at a time, with a two-second break between successful topics. Each section or file can proceed as soon as NOMAD is ready. Repeated errors trigger longer waits. Indexing or an unavailable model can extend the wait.
