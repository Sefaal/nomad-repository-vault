# Repository Vault on N.O.M.A.D.

## First installation

Use this guide to add Vault to a running N.O.M.A.D. server.
If you haven’t installed N.O.M.A.D. yet, please see the
[official setup guide](https://github.com/Crosstalk-Solutions/project-nomad#readme) first.
If Vault is already installed, [skip to updates](#update-an-existing-vault).

**Choose your update channel.** Only testing releases are available.
Use the default `:preview` image below to receive new previews when you pull
an update. To stay on one build, enter `ghcr.io/sefaal/repository-vault:0.19.0-preview`
instead. If you need a stable release, wait until one is announced.

### 1. Check what you need

- A Linux AMD64 server with internet access, standard Docker permissions
  and the usual N.O.M.A.D. storage folder. For a separate drive or a custom
  setup, please see [Prepare persistent storage](INSTALL.md#2-prepare-persistent-storage).
- The server’s stable local IPv4 address and an unused port, usually `8600`.
  Keep Vault on a trusted private network. Never forward its port to the internet.
- A server login with administrator access and a secure way to open Supply
  Depot. If you normally use plain HTTP, see [Open Supply Depot securely](#open-supply-depot-securely)
  before entering any setup code.

You can use the same disk as N.O.M.A.D. The defaults allow Vault 10 GB and
keep 20 GB free. The quick start checks for 32 GB free to leave some extra room.
You don’t need a GitHub account or a source download.

### 2. Prepare a private folder once

Open a terminal on the server or connect to it over SSH. Paste this block
there. It creates a private folder and stops if the folder already exists.

```sh
(
  set -e
  base=/opt/project-nomad/storage
  folder="$base/repository-vault"
  test "$(uname -m)" = x86_64
  test -d "$base"
  test "$(df -B1 --output=avail "$base" | tail -1)" -ge 32000000000
  sudo mkdir -m 700 "$folder"
  sudo chown 10001:10001 "$folder"
  echo "Folder ready"
)
```

Continue only if you see **Folder ready**. Otherwise check [host and storage](INSTALL.md#1-check-the-host).
Keep existing folders intact.

### 3. Fill in Supply Depot

If you already open N.O.M.A.D. over trusted HTTPS, use your usual address.
If it starts with `http://`, follow [Open Supply Depot securely](#open-supply-depot-securely)
to set up an SSH tunnel before entering your setup code. Keep it open through step 5.

Choose **Supply Depot → Add Custom App**. Keep the defaults for other fields.

| Field | Enter |
|---|---|
| Docker Image | `ghcr.io/sefaal/repository-vault:preview` |
| Display Name | Repository Vault |
| Container port → Host port | `8080` → `8600` or another unused port from 8600 upwards |
| Host path → Container path | `/opt/project-nomad/storage/repository-vault` → `/data` |

Select **Add Variable** twice. Enter one line per field and replace the text
after each equals sign before installing.

- `VAULT_SETUP_CODE=` followed by 32 random letters and digits from your password manager.
- `VAULT_TLS_IP=` followed by your server's stable local IPv4 address, without a port.

Click **Install**. Wait for Vault to show **Running**.

### 4. Verify and sign in

1. In **Manage → Logs**, find **Vault certificate SHA-256**.
2. Open `https://SERVER-IP:8600` in your browser using your server address
   and chosen port. Use HTTPS even if the Open button starts with HTTP.
3. Before entering credentials, compare the browser certificate's SHA-256
   fingerprint with the log. Trust it for this site only if they match.
   If you cannot inspect the certificate, [pause here](INSTALL.md#5-verify-https-and-set-the-administrator-password).
4. Sign in as `admin` using the setup code. Set a different password of
   16–128 printable ASCII characters. Save it and choose **Shared** storage.
   Leave optional features off for now. Remove the setup variable at the
   next container recreation while keeping the same storage mount.

### 5. Test your first repository

Bookmark the HTTPS address. Try adding `https://github.com/octocat/Hello-World`.
Restart just Vault and confirm the repository and login still work.

**For everyday use,** open your verified Vault HTTPS bookmark on your local
network. You can close the SSH tunnel with Ctrl+C. Reopen it whenever you
need to manage the HTTP-only N.O.M.A.D. dashboard.

## Open Supply Depot securely

If you already use trusted HTTPS for N.O.M.A.D., use that address.
For the default HTTP dashboard on port 8080, you can use an SSH tunnel
if SSH is enabled. On your own computer, open Terminal or PowerShell.
Replace USER and SERVER-IP with your server login name and local address.

```sh
ssh -N -L 127.0.0.1:18080:127.0.0.1:8080 USER@SERVER-IP
```

Verify the server’s SSH fingerprint before accepting a new connection.
Sign in and leave the window open. A blank terminal is normal. Open
[the protected dashboard](http://127.0.0.1:18080) on the same computer.
The tunnel protects the dashboard. Use the server’s actual local address
for Vault’s certificate and HTTPS bookmark. Close the tunnel with Ctrl+C
when you finish. [Return to step 3](#3-fill-in-supply-depot).

## Update an existing Vault

If you haven’t installed Vault yet, please see [First installation](#first-installation).

1. **Back up Vault.** Stop only Repository Vault. If you haven’t backed up the
   full data folder yet, please see [Back up before updating](#back-up-before-updating).
2. **Update.** In **Supply Depot → Repository Vault → Manage**, choose
   **Update (pull latest)** if your image ends in `:preview`. Keep the same
   storage folder and port. If your image has a version number, please see
   [Update a fixed version](#update-a-fixed-version).
3. **Check your library.** Start Vault if needed. Open your usual HTTPS
   bookmark and sign in with your existing password. Open a saved repository.

If Vault asks you to set up a new account, **stop**. Check that the original
drive is mounted and the original folder still maps to `/data`. If the Open
button fails, please see [Troubleshooting](INSTALL.md#troubleshooting).

[Try file search and NOMAD](#try-file-search-and-nomad) or open **Releases** to find prebuilt files.

### Back up before updating

With Vault stopped, copy the entire folder mapped to `/data` to a separate,
protected drive or NAS. Preserve permissions. Confirm the copy contains
`catalog.sqlite` and your `repos` folder. Keep a private record of your
image, storage path, port and settings. A repository ZIP alone cannot restore
your login or settings. If you have nowhere to save a full backup yet, restart
your current version and wait to update. See [Backup and rollback](INSTALL.md#updates-backups-and-removal).

### Update a fixed version

In **Manage → Edit**, change only **Docker Image** to
`ghcr.io/sefaal/repository-vault:0.19.0-preview`. Choose **Save & Recreate**.
Return to step 3 above.

## Connect Vault to NOMAD

Skip this section for local search alone. For summaries, AI notes or Knowledge Base delivery, open [Supply Depot securely](#open-supply-depot-securely). During installation, choose **Add Variable** in step 3. For an existing installation, [back up first](#back-up-before-updating), then use **Manage → Edit** and preserve the existing volume, port and other settings.

Add `VAULT_NOMAD_URL=http://SERVER-IP:8080`. Replace SERVER-IP with the private IPv4 address of the NOMAD dashboard and use its actual port. Use the address reachable from the Vault container. Leave off paths such as `/api`. If NOMAD uses a remote model, still enter the dashboard address. NOMAD handles the connection to the model computer.

HTTP sends repository text unencrypted. Only use it on a trusted private network. The Docker preview also accepts HTTPS with a trusted certificate for the private IP and an explicit port. Save and recreate the container if editing. Verify the footer status and open **Settings → Refresh models**. Selecting a model for summaries is optional.

## Try file search and NOMAD

1. On a repository card, open **NOMAD AI indexing for knowledge base**. Check **Index files locally**. Changes save automatically. Already enabled? Vault rescans locally after upgrading. Refresh once queued work finishes.
2. Search Vault for words in a filename or document. Follow the matching file link. Local indexing works offline and updates on sync.
3. Optional browser step for NOMAD chat. Open Vault at the address other users can reach. Choose **Review for NOMAD**. Open the topic you want to share. Start with **Documentation and usage** for general questions, then try **FAQs and troubleshooting** or **Configuration and build targets**. Check the destination, links and text for secrets or misleading instructions. Only share trusted documents suitable for all knowledge-base users.
4. For an overview, see [Optional AI notes](#optional-ai-notes). Otherwise continue with the standard text.
5. After review, check **Reviewed** beside the topic heading and choose **Send to NOMAD**. Repeat only for other topics you need. NOMAD may download an embedding model. Check for completion in its Knowledge Base before asking a question with knowledge retrieval enabled. Verify answers against the archived files.

Sharing requires VAULT_NOMAD_URL. HTTP sends text unencrypted, so use a trusted network.
The scan covers up to 4,000 paths. Each document is limited to about 500 KiB. File counts and excerpt lengths are capped. Links follow the archived branch. Results can be incomplete.

Uploads create new files. Confirm the new topics are working before removing an earlier combined document in NOMAD. Turning indexing off clears local file matches. Remove obsolete copies in NOMAD, including after deleting a repository from Vault.

## Ask about saved versions

1. After updating, open **Review for NOMAD** on an indexed repository. Review and send **Saved release files**, including any numbered parts. Vault reads the existing local inventory. You can skip downloading files again.
2. For hardware questions, review and send **FAQs and troubleshooting** and **Documentation and usage** if available. Check any warnings against the original document.
3. Confirm processing in NOMAD’s Knowledge Base. Disable older copies of the same topics before testing in a new chat. Ask “Which versions are saved locally for this product and platform? List the exact release tags and filenames.”
4. Verify the answer under **Releases** in Vault. The highest saved numeric version is calculated separately for each tag family and filename pattern. Other tags are left unranked. Target references are exact name matches in the indexed branch. They do not establish device compatibility, installed versions or what is latest online.

## Optional AI notes

**Send to NOMAD** adds a reviewed document to the Vault queue. Close the page if you like. Vault waits for AI availability and sends one at a time. Cancel indexing stops the remaining files in that topic. Any file already sent may finish. Changed documents need fresh approval. Submitted means NOMAD accepted the upload. Check the Knowledge Base for indexing results. If an upload is unconfirmed, check that the file is missing before authorizing another attempt.

On **Review for NOMAD**, choose a chat model and check **Enhance knowledge documents with AI**. Changes save automatically for this repository. The global README summaries checkbox can stay off.

This is off by default. Enabling it sends all selected topic text in small sections (excluding saved release files) to your configured NOMAD AI provider before manual review, including on future syncs. Only enable it for material you trust the provider to process.

Progress updates automatically while the review page is visible. AI notes count completed sections. The submission bar counts files accepted by NOMAD. Compare the labeled AI overview with the original material below it. If the model is offline, standard text remains available and Vault retries automatically. You still choose which documents to upload.

Turning off enhancement clears local notes. Existing NOMAD uploads remain. See [Manage NOMAD files](README.md#manage-nomad-files) for bulk cleanup.

## AI status

When NOMAD is configured, the bottom-left indicator updates automatically while
the page is visible. Hover over the label for more detail.

| Status | Meaning |
|---|---|
| Checking | Vault is checking availability. |
| Online | NOMAD reported that AI is available. |
| Processing | Vault is using AI or sending a document. |
| Indexing | NOMAD is processing knowledge documents. |
| Cooldown | Vault pauses two seconds after a topic finishes. It checks availability between files. |
| Paused | A request failed. Vault is waiting before trying again. |
| Disconnected | NOMAD cannot reach the configured remote model server. |
| Unavailable | Vault could not verify readiness. Check NOMAD and its local models. |

The indicator tracks Vault activity and NOMAD indexing. It cannot measure GPU
load or see unrelated chat requests. Reviewed uploads still require a click.

### Regenerate AI notes

After upgrading from 0.12, previous notes stay available for unchanged topics.
Select a model in **Review for NOMAD** and enable **Enhance knowledge documents
with AI · full sections** to start fresh. This clears previous local notes and
sends all selected text, including future changes, to your configured AI provider.
Vault still limits which files and text it extracts. Large projects may take
many requests. Release inventories use local filenames and tags without AI.

Choose **Refresh status** for an immediate check of the model and generation
time. **Resume AI notes** keeps completed work. **Regenerate AI notes**
clears one topic. **Regenerate all AI notes** starts the entire repository over.
These actions leave archived files and NOMAD copies intact. Check the sources
before sending. A changed upload creates another copy. Check the new copy in
NOMAD before removing an older one.

For Knowledge Base uploads, see [Sending topics to NOMAD](README.md#sending-topics-to-the-nomad-knowledge-base). One approval queues the files in a topic.

[Recover missing files and resume AI notes](README.md#recover-incomplete-notes-or-missing-files)

### Signing in on iPhone

After setup, the browser displays the sign-in prompt. Open the verified HTTPS address directly in Safari. If Paste is unavailable, try Password AutoFill with a saved entry for the Vault address and username `admin`. Keep passwords out of URLs.
