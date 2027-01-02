<img src="rv.svg" width="96" height="96" alt="RV">

# Repository Vault

Keep public Git projects on your N.O.M.A.D. server. When the internet goes down, you can still read documentation, browse saved code, clone a repository over your local network and download the release files you saved.

**[Install through Supply Depot](QUICKSTART.md#first-installation)** · **[Update an existing Vault](QUICKSTART.md#update-an-existing-vault)** · [Troubleshooting](INSTALL.md#troubleshooting)

Already running Project N.O.M.A.D.? Start with the installation link above. You can use the same drive. If you still need N.O.M.A.D., follow its [official setup guide](https://github.com/Crosstalk-Solutions/project-nomad#readme).

**Docker preview 0.19.0 · Linux AMD64 · Independent community project**

This is a testing release for a trusted private network. There is no stable channel or official catalog endorsement. This checkout includes the application source, Dockerfile and tests for **0.19.0-preview**. [Build from source](#development-and-feedback) or use the published image below.

| Choose your installation | What to use |
|---|---|
| Get new previews when you pull an update | `ghcr.io/sefaal/repository-vault:preview` |
| Keep this version until you choose another | `ghcr.io/sefaal/repository-vault:0.19.0-preview` |
| Separate drive, custom storage or standalone Compose | [Advanced installation](INSTALL.md). Compose builds this checkout locally. |

[First archive](#save-your-first-repository) · [Downloads](#choose-a-download) · [Offline builds](#prepare-an-offline-build) · [AI and search](#search-and-ai) · [Backups](#storage-backups-and-removal)

## Save your first repository

1. Follow the [setup steps in order](QUICKSTART.md#first-installation). Prepare the private folder, map it to `/data`, and verify the HTTPS certificate against the fingerprint in the container logs. Sign in as `admin` with the setup code and choose a new password. Bookmark `https://SERVER-IP:8600` using your server address and chosen port.
2. Under **Add a public repository**, paste a project URL such as `https://github.com/octocat/Hello-World`. Vault accepts public HTTPS repositories on GitHub, GitLab and Codeberg. Use the project page, without a file path, credentials or query string. An organization page alone will not work.
3. Leave **Automatic updates** off for a one-time download. For projects with large GitHub releases, clear **Download GitHub releases on sync** if you only need source and dependencies. Select **Add repository**.
4. Wait for **Last successful sync**. Open the project name and look for **Files**, **Commits**, **Releases** and **Offline builds**. Switch branches or tags to inspect a specific version.

![Add a public repository with a 24-hour interval, automatic updates off and both release options enabled](docs/images/add.png)

*Screenshots use sample projects and disposable data. Your projects and counts will differ.*

Git progress measures one stage. After it reaches 100%, Vault can still be checking dependencies, saving releases or indexing files. Keep the page visible for live updates or choose **Refresh status**.

## Read the repository card

![Grouped repositories with one organization expanded, update counts and orange arrows](docs/images/compact.png)

### Compact repository list and knowledge uploads

Click a repository name to browse it. Use the orange arrow to expand its settings, build information and actions. Progress stays visible when collapsed. Filter the current results by name or status and sort by name, size or latest sync. Use Search for README and file content.

Vault groups adjacent documentation and FAQ sections from the same source, aiming for about 2,800 bytes per passage. Vault combines short passages from the same topic into files targeting 64 KiB. NOMAD splits the files again for search. Long lines, code and tables can exceed that target. Vault trims padding in simple Markdown tables and repeats column headings on long tables. Original archives and AI notes stay unchanged.

After upgrading, grouped topics may show new files awaiting approval. Check the preview before sending. Existing NOMAD copies stay in place and may duplicate search results. Keep the old files for comparison and use [Manage NOMAD files](#manage-nomad-files) to retire superseded copies. Files awaiting confirmation can still be processing. Wait for indexing to finish before checking for missing uploads. Answer quality depends on the model and the passages NOMAD retrieves.

### Adding several repositories

Submit each public URL once. With JavaScript enabled the field clears immediately so you can paste the next URL. Wait for confirmation before leaving the page. Queued repositories show their position, which can change when jobs finish or priorities change. Distinct repositories download one at a time. Approved NOMAD uploads can continue during a Git download. If a submission cannot be confirmed, refresh and check the list before retrying.

Shared storage estimates can lag by 15 seconds. Write checks still use current disk usage. Repeated authenticated requests reuse a successful password check for up to 60 seconds in memory. Requests still require credentials.

### Browse by repository owner

With JavaScript enabled, two or more repositories under the same account or organization share an orange dropdown. Expand the owner to see its projects, then use a project's arrow for settings or its name to browse files. Single repositories stay directly accessible. Matching names on different hosts and separate GitLab subgroup paths stay separate.

The group shows counts for updates, work in progress and items needing attention. Filtering opens matching groups and clearing the filter restores the previous view. Size sorting uses the combined size of matching projects. Latest sync uses the most recent matching project. Grouping does not change schedules or storage.

Add confirmations and duplicate notices clear after eight seconds. Errors clear after fifteen seconds. Pending requests stay visible. Changes in capitalization, a trailing slash or a .git suffix do not create a second archive.

### Background activity

Vault reads small text files in batches when indexing a repository. During automatic release continuations the worker remembers checksum results for unchanged files. A fresh sync, manual retry or restart clears that reuse. File replacements and metadata changes trigger a new check. Idle AI status checks slow to every 30 seconds on the dashboard and 15 seconds on the knowledge review page. Activity restores faster checks.

### Expanded repository details

The earlier card below illustrates the information behind the orange arrow.

![A saved project with local indexing enabled, a successful Git sync and an offline dependency scan still pending](docs/images/library.png)

In this example **Up to date** refers to Git. **Ready** means local search is available. **Scan needed** means the project still needs a dependency check. All three can be true at once.

- **Check for updates** compares remote references without fetching project contents. **Check all for updates** includes projects outside your search results. **Update now** requests a fresh sync.
- Expand the orange arrow beside the schedule, select **Automatic updates**, choose 1–720 hours and **Save schedule**. The suggestion uses [90 days of archived commit activity](LIBRARY.md#choosing-an-update-interval). Scheduled checks skip unchanged Git archives. Turning the schedule off leaves work already underway alone.
- A queued job waits behind earlier work. If a check fails, look at the last successful sync before relying on the saved copy. Repository schedules are separate from [updating the Vault application](QUICKSTART.md#update-an-existing-vault).

## Choose a download

| Your goal | Choose | What to keep |
|---|---|---|
| Edit code and pull later changes | Open the project and choose **Clone** | A working Git copy of current branches and tags. Vault is read-only. |
| Recover Git history, including older snapshots | **Download recovery ZIP** | The Git bundle, checksum manifest and [restore instructions](RESTORE.md). |
| Use a prebuilt program or firmware | **Releases** | The exact file for your device, platform and version, plus any installation tools. |
| Compile or customize code | **Offline builds** | The source package, cached dependencies, build guide and any prepared toolchains. |
| Use a supported npm cache separately | **npm package ZIP** when available | The package archive, matching source revision and compatible Node.js and npm. |

**For a secure clone**, use the built-in [Clone Assistant](CLONING.md). Verify the fingerprint, download the public certificate and create a read-only token for 1, 7, 30 or 90 days. Copy the command for the receiving computer. At Git’s password prompt use the token. Give each person a separate token and revoke it when access ends. A token covers the repository’s history. Keep the administrator password private.

**For a companion application**, the optional [read-only API](READER.md) needs a separate reader token and explicit sharing on each repository. The shared token grants access to committed files across all snapshots of every shared project.

Vault archives Git history and selected supporting files. Issues, Git LFS payloads, submodule repositories and every upstream release are outside that guarantee. Save any required external material separately.

## Manage release files

In **Releases**, search saved files by name or version. Under **Release settings**, choose whether to download on sync and whether to keep two versions per family. Both start enabled for new repositories. Disabling downloads leaves saved files in place. You can still request a manual download.

Vault checks the first six GitHub release results for eligible stable releases with archived tags and SHA-256 checksums. Each pass can download up to 128 MiB. Larger individual files are unsupported. If a batch pauses, check storage and the reported reason before choosing **Resume releases**. Rechecking libraries is a separate action.

Cleanup removes an older version only after both newer versions in its family pass the required checks. Allow space for the replacements. Save older files you need elsewhere before updating. This rule applies only to release assets. A verified checksum confirms file integrity. Check device compatibility separately.

## Prepare an offline build

Expand a saved repository and choose **How to test offline** in the
**Offline readiness** panel. The badge summarizes saved evidence. You still
need to test the project on a separate computer before relying on it.
See the [readiness guide](docs/REPOSITORY_READINESS.md) for each state.

In this source checkout, choose **Open offline build assistant** under **Offline readiness**.
The [assistant](docs/OFFLINE_BUILD_ASSISTANT.md) helps you choose between using a release,
preserving source and preparing a build. Try the [offline sample page](docs/ASSISTANT_PREVIEW.md)
without connecting to a server. Published images may differ from this checkout.

Skip this step if a saved release already meets your needs. Vault never compiles archived code on the N.O.M.A.D. server.

1. Open **Offline builds**. Review detected build files, missing inputs and cached packages. Use **Check dependencies** or **Recheck libraries** when offered. Vault can cache supported npm lockfile packages, Arduino libraries, PyPI archives pinned in `uv.lock` and checksummed Rust crates. External Git libraries, SDKs, system packages, compilers and indirect dependencies may still need internet access.
2. Expand **Choose offline builds** when available. Search for projects or targets, tick the ones you want and select **Save build choices**. **Select visible** adds current matches. **Clear all** also clears hidden choices. Save again after changing revisions. Fewer choices reduce preparation work, though shared files can keep the ZIP large.

![Three detected build options with only tools/requirements.txt selected and saved for this revision](docs/images/builds.png)

3. Choose **Download offline build package**. On a separate development computer, [verify the ZIP before extracting it](docs/VERIFY.md) with the optional offline checker. If the check passes, extract the package into a fresh folder. You can also verify an extracted folder. Review the guide, source and scripts. Only run trusted code. The first preparation may require Python 3, Docker, internet access and several GB per target.
4. Follow the package guide for your project. Supported helpers cover selected PlatformIO, Go, Python, npm and Rust projects. Test again with networking disabled. Keep the prepared folder, toolchains, output and any flashing tools.
5. Under **View offline test results**, open the resulting `report.json` in your browser. Vault compares the revision locally without uploading the report. A pass covers only the target and environment tested.

| Build status | Next step |
|---|---|
| Scan needed | Run the dependency check. |
| Source only | Identify the project’s build instructions and tools manually. |
| Incomplete | Inspect the missing items and retry supported downloads. Some may be specific to other platforms. |
| Preparation required | Prepare and test the selected project on your development computer. |

Review [build warnings](docs/OFFLINE_BUILD_WARNINGS.md) for missing manifests, unsupported folder names and nested Go modules. The ZIP’s `inventory.json` includes warnings for all detected projects, even those you did not select.

Zero outstanding Arduino ZIPs covers matched libraries only. A complete release download says nothing about whether the source compiles offline.

## Search and AI

You can use the archive without an AI model. Choose the level of sharing you need.

| Feature | Where to enable it | What it does |
|---|---|---|
| Basic search | Library search box | Searches saved URLs and README text locally. |
| File search | Repository card → **NOMAD AI indexing for knowledge base** → **Index files locally** | Saves automatically and refreshes on sync. Searches up to 4,000 paths and selected excerpts locally. |
| Categories and summaries | **Settings → Generate categories and summaries** | Sends up to 6,000 README characters per project, including existing projects, to the configured AI provider. |
| AI notes | **Review for NOMAD → Enhance knowledge documents with AI** | Uses the model chosen for that repository. Sends selected text in sections before manual review and on future syncs. Release inventories use saved filenames and tags. |
| Knowledge Base | **Reviewed → Send to NOMAD** | Shares the approved topic with NOMAD for indexing and retrieval in chat. |

For the last three options, [configure the NOMAD connection](QUICKSTART.md#connect-vault-to-nomad). The global summary model and per-repository notes model can differ. Use **Refresh models** to check for newly installed models. Standard excerpts work without AI notes.

### Sending topics to the NOMAD Knowledge Base

1. Enable local file search and wait for **Ready**. Open **Review for NOMAD** using a Vault address your readers can reach. Review the destination and expand **Review document** to check the text, source links and any AI notes for sensitive or inaccurate material.
2. Choose documentation, FAQs, configuration and build targets, dependencies, saved releases or project structure as available. Tick **Reviewed** and choose **Send to NOMAD** once for each topic you want to share. NOMAD may download an embedding model.
3. Vault bundles passages by topic and sends them one at a time. You can close the page. Collection names such as `rv - project-aaaaaa - docs` include a short local repository ID to distinguish similar names.

![Vault has submitted the documentation file and NOMAD indexing is still in progress](docs/images/progress.png)

**100% submitted** means NOMAD accepted every file for that topic. Indexing may still be running. A separate current-file percentage appears when NOMAD reports matching indexing activity. AI notes count completed sections. Check final indexing in **NOMAD → Knowledge Base** before asking questions.

- **Cancel indexing** stops remaining Vault submissions for that topic. An upload already underway may finish. Other topics and previously accepted files are unaffected.
- **Resume AI notes** keeps completed AI work. **Regenerate AI notes** starts one topic over. **Regenerate all AI notes** starts the repository over. [See the recovery steps](QUICKSTART.md#regenerate-ai-notes).
- Changed documents require fresh approval. Vault skips unchanged files previously accepted at that destination. Older copies can retain their earlier revision or collection name. Check NOMAD before retrying an unconfirmed upload. Manage obsolete copies before deleting the local repository. Deleting the repository removes the receipts needed to verify ownership.
- The [AI indicator](QUICKSTART.md#ai-status) shows processing, indexing, cooldown or connectivity issues. Vault pauses briefly between successful topics and waits longer after failures. It cannot see every other application using the model.
- During uploads, if NOMAD is indexing, Vault checks again after 2 seconds, then 3, then 5, then every 10 seconds while indexing continues. This reduces waiting between small files. NOMAD controls the speed of indexing itself.

### Verify technical answers

In 0.19.0, Vault puts source excerpts before labelled AI notes for documentation, FAQs and build targets. Where recognized, complete Markdown table rows repeat the section number or short title, column labels, units and a nearby warning. Vault leaves ambiguous blank cells unfilled. It cannot guarantee a particular passage will reach your chat model.

After updating, open **Review for NOMAD**. Review and send changed topics, starting with FAQs. Completed notes can be reused. Wait for new files to be indexed and active, then deactivate superseded files before testing. No global reset is needed.

Compare the answer with **Review document** and the archived source. Ask for an exact identifier, input setting, expected output, units and warnings in one question. NOMAD's [chat citations](https://github.com/Crosstalk-Solutions/project-nomad/blob/f0786a0fa5daf3f3fd6a8e9ee6d49f2bed0a836f/admin/app/utils/rag_prompt.ts) identify sources but omit the actual text sent to the model. Always check hardware settings against the original documentation before use.

### Manage NOMAD files

**Upgrading to 0.19.0** requires no reset. Wait for pending submissions to finish before updating. Reopen **Review for NOMAD** to see the new bundles. Your archived source and completed AI notes are reused. Review and send changed topics again. Earlier approvals do not apply to changed content.

1. Start with one topic. Wait for its new files to be indexed and active. Let Vault finish syncs, AI notes and submissions and let NOMAD finish indexing.
2. Use **Review for NOMAD → Manage NOMAD files for this repository**. Choose the topic and **Deactivate superseded files**. This keeps current files active and skips topics with incomplete replacements.
3. Select **Preview changes**. Check the repository, destination, count and filenames. Tick the confirmation box and apply. Keep the page open. The progress bar counts files acknowledged by NOMAD and shows how many remain. If the connection drops, check NOMAD before previewing again. Search visibility changes for all NOMAD users.
4. Test in a new chat. To reverse an old file's deactivation, enable it in NOMAD. When satisfied, use **Delete inactive superseded files** with the same topic and preview again. This permanently deletes those uploads from NOMAD.

Choose **Entire repository** to cover all its topics. **Deactivate all matching files** also hides current uploads. **Reactivate current files** restores just the current selection. **Permanently delete all inactive files** includes intentionally disabled current uploads. You must review and send those again to restore them.

Vault checks exact local upload receipts, the repository ID, filename, collection, upload path and indexed state. Unmatched, renamed, duplicate and unverifiable files are skipped. Handle those in NOMAD. Avoid simultaneous edits in NOMAD. The operations run one file at a time and can partially complete. If interrupted, verify the result in NOMAD and preview again. This requires a compatible NOMAD file management API and a trusted connection.

### Refresh configuration evidence in 0.17.0

Keep your existing Knowledge Base. For a repository with local indexing enabled, choose **Update now** and wait for indexing and any optional AI notes to finish. Open **Review for NOMAD → Configuration and build targets**. Check the target names, source links and interface hints, then approve and send the changed topic. Vault reuses unchanged submissions. You can leave other topics alone.

For a clean comparison, wait for the new files to be indexed and active in NOMAD. Disable only superseded copies you can identify in that topic. Keep shared or unchanged files active. Try a new chat and ask which target supports a specific interface, requesting an exact target name and evidence. Check the answer against the linked source before using it.

Vault lists selected INI, CFG and TOML section names. For PlatformIO-style environments it groups related names and adds recognizable terms such as Bluetooth Low Energy for BLE. A name is a hint. Vault separately lists selected interface flags declared directly in `build_flags`, omitting assignment values. It does not resolve inherited settings, execute builds or establish hardware compatibility. Review documents for sensitive information before sharing.

**Answer quality varies** with the chosen model, context window and passages NOMAD retrieves. Try asking for an exact identifier, release filename or section heading and a quote. Verify the answer against the archived source, especially for safety instructions. See [example questions](QUICKSTART.md#ask-about-saved-versions).


### Recover incomplete notes or missing files

1. Open **Review for NOMAD**. If a topic stops partway through generating AI notes, choose **Resume AI notes** on its card. Completed sections stay saved. Regeneration starts over.
2. Leave the page visible. Vault checks NOMAD about every 30 seconds. **Submitted** counts accepted uploads. **Indexed in NOMAD** counts matching filenames for this revision that NOMAD reports as indexed, including inactive files. Only active files are available to chat. Older copies can make a collection total differ.
3. Expand **Check individual files**. Wait for processing jobs. For a failed or inactive file, check Knowledge Base directly. If status is unavailable, verify the NOMAD connection. An empty response or a topic with no matching receipts cannot establish which files are missing.
4. Once submission finishes, Vault can offer **Retry missing files** after two checks find the same files absent. Check the list in NOMAD before confirming, especially if you deliberately deleted anything. Vault checks again before queuing. If a file reappears, review the updated list. Retries are manual and never delete files in NOMAD.

![One of three submitted files missing after two NOMAD checks, with confirmation required before retry](docs/images/recovery.png)

## CPU and memory

In a test with several repository downloads, the v0.16.0-preview interface
stayed responsive on an AMD Athlon 3000G (3.5 GHz base clock, 2 physical
cores, 4 logical CPUs) with Docker limits of **0.5 CPU and 512 MiB**.
This is one tested configuration. Larger jobs may take longer when Docker
enforces the limit.

Set the limits in Supply Depot under **Resource Limits**. With Docker's
default scheduling period, 0.5 CPU allows all Vault threads together up to
50 ms of CPU time per 100 ms. Docker can spread that time across logical
CPUs. How much work fits in that time depends on the processor architecture,
clock speed and other workloads.

## Storage, backups and removal

In **Settings**, choose shared or dedicated storage and set a Vault limit, free-space reserve and warning threshold. Automatic mode calculates a budget when saved. These settings do not move files or partition the disk. Lowering a limit can pause writes. Check the mounted drive before increasing limits.

**Before updating**, stop only Vault and [back up the entire folder mapped to `/data`](QUICKSTART.md#back-up-before-updating) to protected separate storage. Preserve permissions. It contains credentials and private keys. A recovery ZIP excludes settings, release assets and dependency caches. [Rollback instructions](INSTALL.md#updates-backups-and-removal).

**Delete repo** asks for confirmation. It permanently removes the local archive, caches, releases, schedule, search entry and clone tokens. A confirmed deletion can wait behind another repository’s download. Wait for the selected project’s own work to finish. Upstream, independent clones, backups and NOMAD documents remain.

## Before you disconnect

- Restart Vault and confirm your login and projects persist. If setup reappears unexpectedly, stop and verify the original mount.
- Keep your LAN connected while testing without internet. Browse a saved file, try a clone, open a release and test any builds you need.
- Keep offline copies of Git, certificates, installation tools and verified backups. A remote AI provider also needs to remain reachable on the LAN.

## Development and feedback

The [offline build exporter](build_package.py) writes a root-level `SHA256SUMS` covering every other file in the ZIP. From a trusted Repository Vault checkout, use Python 3.10 or newer to check the ZIP without extracting it. Replace the example path with your download.

```sh
python3 -I -B scripts/verify_package.py "/path/to/package.zip"
```

The same command accepts the path to an extracted folder. See the [verification guide](docs/VERIFY.md) for exit codes, limits and JSON output.

Alternatively, after extraction, run `sha256sum -c SHA256SUMS` on Linux or `shasum -a 256 -c SHA256SUMS` on macOS from the package root. These checks verify consistency with the included manifest. They cannot establish who created the package. The [recovery ZIP](RESTORE.md) uses `manifest.json` for the Git bundle instead.

For local tests, use Python 3.12, Git and OpenSSL. No pip packages are required. Use a temporary filesystem with several GB free so the storage checks can run. The second command also needs a Linux Docker host and internet access for uncached image and package downloads.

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
