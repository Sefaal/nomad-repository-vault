# Using the offline library

For the Docker preview, see [offline builds](README.md#prepare-an-offline-build), [release downloads](README.md#manage-release-files) and [local indexing](README.md#search-and-ai). The npm details below describe the original source version.

**Add repository** queues one initial download. Automatic updates start off,
including when migrating older entries. To enable them for a particular
repository, expand the schedule, select Automatic updates, set 1–720 hours
and save. Disabling the schedule leaves an active job or manual request alone.
Refresh the list after a job finishes.

- **Check for updates** compares advertised Git refs with the last archive.
  It contacts the source without downloading its files. A changed branch,
  deleted tag or force-push counts. The timestamp indicates when Vault last
  observed the state. A failed check leaves the archive usable.
- **Check all for updates** queues checks for all available repositories, including entries
  outside the search results. **Update now** takes a fresh snapshot. Scheduled
  checks skip unchanged repositories.
- Search is offline SQLite full-text prefix matching on URLs and up to 65,536
  characters of a root README. Files larger than 256 KiB are skipped. Existing
  entries are indexed one at a time in the background. There is no cloud
  processing, model download or AI dependency.
- Open a name to browse the current files, switch branches or tags, view
  50 recent commits or inspect common build manifests. Previews are escaped
  text with basic README headings. No embedded HTML, scripts or network assets.
- Use the [Clone Assistant](CLONING.md) for read-only tokens. For administrator access, expand **Clone from this Vault** and copy the command into a trusted client
  with Git installed. Confirm the HTTPS hostname and certificate. Use admin
  and the Vault password at the prompt, never in the URL. Clones include
  current branches and tags. Vault checks out main, then master, then the
  first branch by name when available. Switch branches if needed. The read-only
  Git endpoint does not accept pushes. For older snapshots use **Download recovery ZIP**
  and RESTORE.md. Never share administrator credentials with other users.

## What can I compile offline?

The **Offline builds** tab inventories common build files across the selected
tree. It cannot infer every compiler, OS library, SDK or runtime requirement.

For a root package-lock.json v2/v3 on the preferred branch, sync also attempts
to cache pinned tarballs directly from registry.npmjs.org over HTTPS. Include
that hostname in the deployment's outbound allowlist if desired. The registry
can see requests for individual packages. No scripts, installers or compilers
run in Vault. A cached dependency is untrusted even when its hash matches.

The preview accepts up to 500 distinct HTTPS tarballs with SHA-512 integrity
entries, 2 MiB lockfiles and 128 MiB new downloads per sync, with a 120-second
soft deadline. It skips redirects, custom registries, Git dependencies, local
links and unsupported locks. A dependency failure does not discard source
history. Verified files are reused on manual retry and consume the data budget.
There is no automatic cache eviction. Monitor space before exporting.

Use **npm package ZIP** separately from the Git backup, follow BUILD.txt
and match the indicated commit in a disposable source copy. The generated lock
uses relative file URLs. Compatible Node.js and npm must be provided separately.
No offline install or compilation is certified. Other ecosystems, earlier
commits, alternate branches and platform-specific toolchains need separate
capture and validation. Run untrusted builds only in a separate isolated
environment, never on the N.O.M.A.D. server.

## Live downloads
Keep the library open to follow a queued repository. Each bar measures its
current stage using Git object or npm package counts. A moving bar without
numbers means the stage has no known total. Saving, dependency capture and
indexing can continue after Git reaches 100%. The card refreshes on completion
or failure. Background tabs pause polling. Use Refresh status without JavaScript.

## Choosing an update interval

Vault counts UTC days with commits across archived branches over the last
90 days. Several commits on one day count once. This measures commit activity,
not GitHub pushes. It makes no extra network requests.

| Active days | Suggested interval |
| --- | --- |
| 85–90 | 12 hours |
| 30–84 | 24 hours |
| 8–29 | 3 days |
| 1–7 | 7 days |
| 0 | Manual only |

Applying an interval leaves automatic updates off if disabled. Enable them
separately if desired. Choosing manual only disables scheduled updates.
Suggestions can be unavailable for stale or incomplete history.
