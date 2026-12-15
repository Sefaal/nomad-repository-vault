# Repository Vault on N.O.M.A.D.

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

**Try the new features.** Open a repository → **Offline build** → **Check
dependencies** or **Recheck libraries**. Watch progress there. Expand **Saved
release files** when available to search for firmware.

### Back up before updating

With Vault stopped, copy the entire folder mapped to `/data` to a separate,
protected drive or NAS. Preserve permissions. Confirm the copy contains
`catalog.sqlite` and your `repos` folder. Keep a private record of your
image, storage path, port and settings. A repository ZIP alone cannot restore
your login or settings. If you have nowhere to save a full backup yet, restart
your current version and wait to update. See [Backup and rollback](INSTALL.md#updates-backups-and-removal).

### Update a fixed version

In **Manage → Edit**, change only **Docker Image** to
`ghcr.io/sefaal/repository-vault:0.7.0-preview`. Choose **Save & Recreate**.
Return to step 3 above.

## First installation

For a Linux AMD64 server using the standard N.O.M.A.D. storage folder and
standard Docker permissions. You can use your existing disk. No GitHub account,
source download, extra drive or AI setup is required. For a dedicated disk,
nonstandard permissions or Docker Compose, use the [full guide](INSTALL.md).

### 1. Prepare a private folder once

Use a trusted server terminal. Paste this block on the server. It checks for
at least 32 GB free, creates one new folder and gives the Vault process access.
It stops if the folder already exists.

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

### 2. Fill in Supply Depot

Use a protected N.O.M.A.D. admin session over HTTPS or an SSH tunnel.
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

Click **Install**. Keep this service on a trusted private network. Never
forward the port to the internet. The initial limits are 10 GB for Vault and
20 GB kept free. [Custom limits and firewall guidance](INSTALL.md#1-check-the-host).

### 3. Verify and sign in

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
5. Bookmark the HTTPS address. Try adding `https://github.com/octocat/Hello-World`.
   Restart just Vault and confirm the repository and login still work.
