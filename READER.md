# Read-only API v1 for a companion application

A companion application can use Vault as a read-only source. This preview
serves **files committed to Git**. GitHub release attachments, LFS content
and submodule contents are separate and are not supplied by this endpoint.
No build or flashing operation is performed.

1. Provide a dedicated random VAULT_READER_TOKEN of at least 32 ASCII characters
   through secure container configuration. Use a different value from all
   administrator credentials. Omitting the variable disables this API.
2. On a downloaded repository, expand **Read-only API**, check the sharing box
   and save. Copy the displayed path. The token is shared by readers and grants
   access to all snapshots of every repository explicitly shared.
3. Connect over verified HTTPS. Send `Authorization: Bearer <token>` as a header
   on each GET. Keep the token on the companion backend. Never include it in
   a URL, logs, client-side JavaScript or a Git remote.

## Select a snapshot

`GET /api/v1/repos/{id}` returns source, snapshot and refs (for example
`heads/main` or `tags/v1` mapped to Git object IDs). Save the snapshot and
chosen ref together. An optional `?snapshot=...` requests a prior snapshot.
No endpoint lists other repositories.

## Get a file from that snapshot

`GET /api/v1/repos/{id}/file?snapshot={snapshot}&ref=heads%2Fmain&path=assets%2Fexample.bin`

URL-encode each value. A successful response contains the original bytes
and an X-Content-SHA256 header. The 16 MiB limit applies per regular file.
Symlinks and directories are rejected. A digest from the same server only
checks the transfer. Verify independent publisher signatures, artifact type
and device compatibility before trusting any firmware. Do not follow a moving
branch automatically when selecting an artifact.

401 means credentials are unavailable or invalid. 404 covers missing or
unshared files and unsupported sizes. Retry a busy 503 later. Uncheck the
sharing box to revoke future requests for a repository. To revoke the token
globally replace or remove it and recreate the container. Clients should
retain a manual local-file option when Vault is unavailable.
