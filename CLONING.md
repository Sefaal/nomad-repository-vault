# Clone a repository from Vault

Cloning creates a working Git copy on another computer. Download ZIP creates a
[recovery archive](RESTORE.md) that includes older snapshots. Neither action
changes the repository on the original Git host.

## Clone Assistant (0.5.0 preview)

Start with a successful archive. Use Git on a computer that can reach Vault
over your local network. Run `git --version` in Terminal or PowerShell.
On Windows install Git for Windows. No separate assistant app is needed.

### Administrator

1. Sign in over verified HTTPS. Open the repository and select **Clone**.
   Check the platform selection. The command uses the Vault address that is
   open in the browser. Use an address reachable by the receiving computer.
2. Confirm the displayed certificate fingerprint against the SHA-256 value
   in trusted container logs. Download the public certificate. Never copy
   the server's private key. Do not accept an unexpected change.
3. Choose a token lifetime of 1, 7, 30 or 90 days. Select **Create token**.
   Save it now in a password manager along with its short identifier and
   expiry. It cannot be retrieved later. **Test connection** checks whether
   Vault accepts the token on the Git endpoint from this browser.
4. Select **Copy clone command**. For another person, supply the verified
   command and public certificate, then share that person's unique token
   separately through a secure channel. Give them the trusted fingerprint
   independently. Keep your administrator password private.

### On the receiving computer

1. Verify the certificate with the administrator. Save the PEM file in
   Downloads under your home directory, with its original filename. If your
   Downloads folder is redirected, adjust that path in the command.
2. Review the command before running it. Confirm the HTTPS host, port and
   destination. Open Terminal on macOS or Linux, or PowerShell on Windows,
   in a folder where a new project directory can be created.
3. Paste the command. It checks the file hash, keeps a public certificate
   copy under .repository-vault in your home directory and sets Git options
   for this clone only. Subsequent clones from the same Vault can reuse it.
4. At Git's password prompt paste the **read-only token**. Hidden input is
   normal. The username in the command is vault. Do not paste a token into
   a shell command, Git URL, chat, screenshot or issue.
5. Enter the newly created project folder. Run the following commands.

```sh
git remote -v
git log -1 --oneline
git fsck --full
```

Check that origin points to the Vault and the latest commit matches the
expected branch. Git may display a push URL even though Vault refuses writes.
Use `git pull --ff-only` from a clean working copy to retrieve changes after
the administrator updates the archive. Git may prompt for the token again.

## Troubleshooting

- **No Clone button.** Check the version and open the repository over HTTPS.
  Earlier builds expose an administrator URL under Clone from this Vault.
  Only the administrator should use that option. Use the assistant build
  to provide credentials to other users.
- **Certificate mismatch.** Stop. Recheck the host and certificate with your
  administrator. If a saved copy is corrupt, move only the named PEM file
  out of .repository-vault and repeat with a verified download. Never turn
  off TLS verification.
- **Authentication failed.** Verify the token belongs to this repository,
  is still active and was entered at the password prompt. If necessary,
  revoke it and issue a new one. A token cannot sign in to the dashboard.
- **Destination exists.** Choose another parent directory. Preserve any
  existing work. For an existing clone use git pull from inside the folder.
- **Transfer interrupted.** Check server storage, memory and network access.
  Older versions before 0.4.4 could interrupt clones with many refs.
- **Lost token.** Open Clone → Manage active tokens and revoke it. Revocation
  prevents new requests. It cannot erase copies already downloaded.

Tokens are scoped to one repository's current Git branches, tags and their
reachable history. They do not grant push access, access to other repositories,
the reader API or the administrator dashboard. Use separate tokens per person.
