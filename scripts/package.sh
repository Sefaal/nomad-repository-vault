#!/usr/bin/env bash
# Run in a clean checkout. Never log in, push or publish from this script.
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-dist}
mkdir -p "$out"
version=$(sed -n 's/^LABEL org.opencontainers.image.version="\([^"]*\)"$/\1/p' Dockerfile)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.-]+)?$ ]]
image="localhost/repository-vault:$version"
name="repository-vault-$version-linux-amd64.tar.gz"
python3 -m unittest discover -s tests -v
docker build --platform linux/amd64 -t "$image" .
id=$(docker image inspect --format '{{.Id}}' "$image")
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$id")" = linux/amd64
sh tests/docker-smoke.sh "$id"
tmp=$(mktemp -d "$out/.package.XXXXXX")
trap 'rm -f "$tmp/$name" "$tmp/$name.sha256"; rmdir "$tmp"' EXIT
docker save "$image" | gzip -n > "$tmp/$name"
python3 - "$tmp/$name" "$image" "$id" <<'PY'
import json, sys, tarfile, hashlib
archive, tag, image_id = sys.argv[1:]
with tarfile.open(archive, 'r:gz') as f:
    [entry] = json.load(f.extractfile("manifest.json"))
    if entry["RepoTags"] != [tag]:
        raise SystemExit("Unexpected image tag")
    config = f.extractfile(entry["Config"]).read()
    if "sha256:" + hashlib.sha256(config).hexdigest() != image_id:
        raise SystemExit("Image changed during packaging")
PY
(cd "$tmp" && sha256sum "$name" > "$name.sha256")
mv "$tmp/$name" "$tmp/$name.sha256" "$out/"
echo "Verified $image ($id)"
