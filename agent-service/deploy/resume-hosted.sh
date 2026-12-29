#!/bin/bash
# Run from the sandbox startup command after a reboot. A standby must stay offline.
set -euo pipefail
umask 077
cd "${TL_INSTALL_ROOT:-$HOME/tubelight}"
grep -qx 'BACKGROUND=1' hosted.env || { echo 'Standby, refusing promotion' >&2; exit 1; }
alive() {
  local pid
  [[ -s $1.pid ]] || return 1
  pid=$(cat "$1.pid")
  [[ $pid =~ ^[1-9][0-9]*$ ]] && kill -0 "$pid" 2>/dev/null &&
    grep -Fqa -- "$2" "/proc/$pid/cmdline"
}
ready() {
  .venv/bin/python - <<'PY'
import httpx
from dotenv import dotenv_values
with httpx.Client(base_url="http://127.0.0.1:8787", timeout=5) as client:
    health = client.get("/health").raise_for_status().json()
    identity = client.get("/v1/instance").raise_for_status().json()
    if not (health["ok"] and health["db"] and not health["memory_degraded"]
            and identity["instance_id"] == dotenv_values("hosted.env")["TL_INSTANCE_ID"]):
        raise SystemExit(1)
PY
}
if ! alive hosted app.main:app; then
  nohup bin/start-hosted >>hosted.log 2>&1 </dev/null &
  echo $! >hosted.pid
  for i in {1..30}; do
    kill -0 "$(cat hosted.pid)" || exit 1
    if ready 2>/dev/null; then break; fi
    sleep 1
  done
fi
ready
if ! alive tunnel cloudflared; then
  export SSL_CERT_FILE=$(.venv/bin/python -c 'import certifi; print(certifi.where())')
  bin/cloudflared tunnel --config "$PWD/tunnel.yml" ingress validate
  nohup bin/cloudflared tunnel --config "$PWD/tunnel.yml" --no-autoupdate --protocol http2 run >>tunnel.log 2>&1 </dev/null &
  echo $! >tunnel.pid
fi
alive hosted app.main:app && alive tunnel cloudflared
