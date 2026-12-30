#!/usr/bin/env bash
# Single foreground API for a Linux host without Docker or systemd.
set -euo pipefail
umask 077
cd "${TL_INSTALL_ROOT:-$HOME/tubelight}"
root=$PWD
cd release
exec "$root/.venv/bin/python" - "$root" <<'PY'
import os
import sys
from pathlib import Path
from dotenv import dotenv_values

root = Path(sys.argv[1])
settings = root / "hosted.env"
if not settings.is_file() or settings.is_symlink() or settings.stat().st_mode & 0o077:
    sys.exit("Expected private hosted.env (mode 0600)")
values = dotenv_values(settings, interpolate=False)
required = ("SUPABASE_DB_URL", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY",
            "TL_INSTANCE_ID", "BACKGROUND")
if any(not values.get(k) for k in required) or values["BACKGROUND"] not in ("0", "1"):
    sys.exit("Missing hosted database, identity or explicit worker role")
if values["BACKGROUND"] == "1":
    from cryptography.fernet import Fernet
    key_file = root / "data/secrets/passwords.key"
    if not key_file.is_file() or key_file.is_symlink() or key_file.stat().st_mode & 0o077:
        sys.exit("Restore the original password key before promotion")
    try:
        Fernet(key_file.read_bytes().strip())
    except ValueError:
        sys.exit("Invalid password key")
os.environ.update({k: v for k, v in values.items() if v is not None})
os.environ.update(PYTHON_DOTENV_DISABLED="1", WORKSPACES_DIR=str(root / "data/workspaces"),
                  VAULT_DIR=str(root / "data/vault"), TL_DEV_VOLATILE="0")
if values["BACKGROUND"] == "1":
    # A working checkpoint connection does not establish public schema readiness.
    import httpx
    key = values["SUPABASE_SERVICE_ROLE_KEY"]
    with httpx.Client(base_url=values["SUPABASE_URL"].rstrip("/") + "/rest/v1/",
                      headers={"apikey": key, "Authorization": "Bearer " + key},
                      timeout=10, follow_redirects=False) as client:
        for table, columns in (("runs", "dispatch_pending,dispatch_claim"),
                               ("approvals", "resume_action")):
            response = client.get(table, params={"select": columns, "limit": 0})
            if response.status_code != 200 or response.json() != []:
                sys.exit(f"Cannot verify {table} dispatch schema. Check migrations and API access.")
os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "app.main:app",
                          "--host", "127.0.0.1", "--port", "8787", "--workers", "1"])
PY
