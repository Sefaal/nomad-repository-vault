# Install Repository Vault

Already running **N.O.M.A.D.**? Follow the [Supply Depot quick start](QUICKSTART.md#first-installation).

If Repository Vault is already installed, skip setup and [update Vault](QUICKSTART.md#update-an-existing-vault).

The detailed instructions below cover custom storage, source builds and Compose.

Choose one deployment method. Supply Depot manages the container for you.
Docker Compose is an alternative if you maintain Docker yourself. Never point
two running containers at the same data directory.

## 1. Check the host

Use a Linux AMD64 server with Docker and an available TCP port. The examples
use 8600 on the host and 8080 inside the container. Start with 512 MB RAM and
one CPU for small archives. Large repositories may require more resources.

Use a protected admin session such as HTTPS or an SSH tunnel for Supply Depot.
Limit Vault access to trusted devices with Docker-aware firewall rules. Do
not forward this port to the internet. Prevent outbound access to internal
and link-local services, allowing only required destinations. Vault needs
DNS and HTTPS to the selected Git hosts and the package hosts needed by your projects. These may include registry.npmjs.org,
downloads.arduino.cc, files.pythonhosted.org and static.crates.io. GitHub release
downloads use api.github.com, github.com and release-assets.githubusercontent.com.
The optional AI integration needs access to the configured N.O.M.A.D. host.

## 2. Prepare persistent storage

A second drive is optional. Use a new, empty folder reserved for Vault. These
commands run on the server, not on your laptop. They assume standard Docker
UID mapping. With rootless Docker, map the container user to its host UID first.

**Shared disk** — set a folder under the standard N.O.M.A.D. storage root.
Change it if your installation uses a different root.

```sh
VAULT_HOST_DATA=/opt/project-nomad/storage/repository-vault
```

**Dedicated disk** — first mount the disk persistently using your operating
system. Set the path below to a new folder on that mount. Check the parent
with findmnt and df before continuing. Confirm the source is the expected
disk. Ensure Docker waits for the disk at boot. Do not format an existing disk.

```sh
VAULT_HOST_DATA=/path/to/mounted-disk/repository-vault
```

**For either choice**, use the same terminal session. Verify the parent is
correct and the new folder does not already exist. Existing installations
should skip creation and follow the upgrade section.

```sh
findmnt -T "$(dirname "$VAULT_HOST_DATA")"
df -h "$(dirname "$VAULT_HOST_DATA")"
```

If the parent exists on the intended drive, create the new leaf directory.

```sh
sudo mkdir -m 700 "$VAULT_HOST_DATA" &&
sudo chown 10001:10001 "$VAULT_HOST_DATA" &&
sudo ls -ldn "$VAULT_HOST_DATA"
```

Expect owner and group 10001 and permissions drwx------. The app writes its
catalog, archives, settings and private TLS key here. Mount only this folder.
Never mount a whole drive, a Docker socket or other applications' data.

## 3. Choose an image

**Published preview.** Enter `ghcr.io/sefaal/repository-vault:preview` in
Supply Depot to follow approved preview updates. The numbered tag
`ghcr.io/sefaal/repository-vault:0.17.1-preview` keeps this version until you change it. No registry login is required for these images.

**Build from source.** For 0.5.0 with Clone Assistant, download this source
tree to the server. From the directory containing Dockerfile, run the following
on the Docker daemon used by N.O.M.A.D.

```sh
sudo docker build -t localhost/repository-vault:0.5.0-preview .
sudo docker image inspect localhost/repository-vault:0.5.0-preview --format '{{.Architecture}} {{.Config.User}}'
```

Expect amd64 and vault. Use the local image name above if Supply Depot supports
local images. If it requires a registry pull, use Compose below. Building needs
access to the Python base image and Debian packages. For an offline server,
build on a connected AMD64 machine, transfer a trusted docker save archive,
check its SHA-256 against a separately trusted value and use docker load.

## 4. Supply Depot installation

Open **Supply Depot → Add Custom App**. Labels vary by N.O.M.A.D. version.

| Field | Enter |
|---|---|
| Docker Image | The image chosen in step 3 |
| Display Name | Repository Vault |
| Category | Custom |
| Container port → Host port | 8080 → 8600 or another unused allowed port |
| Host path → Container path | The full folder path from step 2 → /data |
| Memory and CPU | 512 MB and 1 CPU to start. Docker enforces this limit. Set it in Supply Depot under Resource Limits. Smaller installations can try 0.5 CPU, which may slow concurrent jobs. |

Choose **Add Variable** for each setting. Enter a single KEY=value per row.
Replace all placeholders locally. Never paste your actual values into issues.

| Variable | Value |
|---|---|
| VAULT_SETUP_CODE | A new private 32-character random alphanumeric code from a password manager |
| VAULT_TLS_IP | The server's stable LAN IPv4 address, without a protocol or port |
| VAULT_MAX_STORAGE_GB | Positive integer budget, default 10 |
| VAULT_MIN_FREE_GB | Positive integer free-space reserve, default 20 |

Leave other variables unset initially. Choose a budget smaller than the free
space minus the reserve and leave extra room for syncs and exports. The
budget is an application check and can overshoot. Use filesystem quotas if
you need a hard limit. No storage is partitioned or preallocated.

If Supply Depot warns about a path outside its managed root, verify the image,
folder and dedicated mount before accepting that specific warning. Resolve
port conflicts or other errors separately. Click **Install**. Continue at step 5.

## Alternative to step 4 — Docker Compose

Use the source directory from step 3, Docker Compose v2 and a new private
.env file. Use the same account for all Docker commands. Keep secrets out
of command history. Create the file only if it does not exist.

```sh
(umask 077 && set -C && : > .env)
```

Edit .env in a local editor and supply your own values.

```dotenv
VAULT_HOST_DATA=<absolute-folder-from-step-2>
VAULT_SETUP_CODE=<random-setup-code>
VAULT_TLS_IP=127.0.0.1
VAULT_MAX_STORAGE_GB=10
VAULT_MIN_FREE_GB=20
```

Run `docker compose up -d --build` and `docker compose ps`. The included
Compose file listens only on the server's loopback interface. On another
computer use a trusted SSH connection and leave this tunnel open.

```sh
ssh -N -L 8600:127.0.0.1:8600 USER@SERVER
```

Replace USER and SERVER. Use https://127.0.0.1:8600 on that computer.
Use `docker compose logs repository-vault` on the server to check startup.

## 5. Verify HTTPS and set the administrator password

1. In a trusted server session, find **Vault certificate SHA-256** in the
   container logs. In Supply Depot look under **Manage → Logs**.
2. Open `https://SERVER-IP:8600` using your chosen host port. A generated
   certificate is self-signed. Inspect the server certificate and compare
   its SHA-256 fingerprint with the trusted log, ignoring colons and case.
   Stop if it differs. Trust the verified certificate for this site according
   to your browser's instructions. Never disable certificate verification.
   If your browser cannot inspect it, ask the server administrator to provide
   a trusted certificate before signing in.
3. Use **Manage → Set custom URL** if available to make Open use that HTTPS
   address. A plain HTTP URL will fail.
4. Sign in as **admin** with the setup code. Set a different unique password
   of 16–128 printable ASCII characters. Save it in a password manager.
   Authenticate again with the new password if prompted.
5. Select Shared or Dedicated and confirm the limits. Automatic recalculates
   an allowance when saved. These controls never move data or mount disks.
   Leave automatic updates, sharing and AI off while testing.
6. Once setup is complete, remove VAULT_SETUP_CODE at the next container
   recreation while keeping the same data folder. Keep the administrator
   password separate. The generated certificate lasts one year. Plan renewal
   before it expires or the server address changes.

## 6. Verify your installation

Add a small public HTTPS Git repository using its project home URL, for example
`https://github.com/octocat/Hello-World`. An account page or link to a file
will not work. Wait for the first successful sync, open a file and try
[cloning](CLONING.md). Restart just Vault and verify the same login and archive
remain. To test offline use, keep the local network up and repeat the clone
without external internet in a new directory.

## Updates, backups and removal

Stop Vault and back up the entire mounted folder with permissions intact to
a separate protected location before updates. It contains authentication
data and a private key. Record your image version and mount settings
privately. A repository recovery ZIP cannot restore server settings.

- **Rolling preview** — use Manage → Update (pull latest) when an approved
  release is available. Verify your login and an existing repository afterward.
- **Fixed image** — change the image in Manage → Edit, retain the same mount
  and choose Save & Recreate. A pull of the same numbered tag stays on that version.
- **Compose** — obtain the reviewed new source and run `docker compose up -d --build`.
- **Rollback** — stop the new version and restore the matching backup into a
  separate empty folder. Start the previous image with that restored folder.
  Never assume an older version can read a migrated database.
- **Removal** — stop and remove the app only. Preserve the host folder and
  backup unless you intend to erase the archives. Avoid data deletion options.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Container exits | Verify the /data mount, directory permissions, setup code and free space. Read the startup log. |
| Setup appears again | Stop and check the host disk and folder before entering new credentials. |
| Open fails | Use HTTPS and the host port. Verify the certificate and custom launch URL. |
| Archive fails | Confirm the repository is public, the server has outbound DNS and HTTPS, and free space exceeds the reserve. |
| Clone fails | Follow the [clone troubleshooting steps](CLONING.md). |

Optional AI summaries send README extracts to the configured N.O.M.A.D. provider.
Only enable this after reviewing privacy and network requirements. Please
use [the NOMAD connection instructions](QUICKSTART.md#connect-vault-to-nomad) on a
trusted network. HTTP connections are unencrypted. Remote models may receive
archive content. Read the [companion API guide](READER.md) before enabling sharing.
