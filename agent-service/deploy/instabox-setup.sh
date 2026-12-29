#!/bin/bash
# Run on a dedicated InstaBox VM in the uploaded worker directory.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
uv venv --allow-existing --python 3.13 .venv
uv pip install docker python-dotenv httpx websockets
docker build -t tubelight-sandbox sandbox
docker build -t tubelight-browser browser
for net in tl-browser tl-sandbox; do
  docker network inspect "$net" >/dev/null 2>&1 || docker network create --internal "$net"
  test "$(docker network inspect -f '{{.Internal}}' "$net")" = true
done
docker network inspect tl-egress >/dev/null 2>&1 || docker network create tl-egress
if ! docker container inspect tl-egress-proxy >/dev/null 2>&1; then
  docker create --name tl-egress-proxy --restart unless-stopped --network tl-egress --memory 192m \
    -v "$PWD/deploy/squid.conf:/etc/squid/squid.conf:ro" ubuntu/squid:latest
  docker network connect tl-browser tl-egress-proxy
  docker network connect tl-sandbox tl-egress-proxy
fi
docker start tl-egress-proxy
mkdir -p data/{workspaces,browser}
