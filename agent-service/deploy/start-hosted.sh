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
if values["BACKGROUND"] == "1" and not (root / "data/secrets/passwords.key").is_file():
    sys.exit("Restore the original password key before promotion")
os.environ.update({k: v for k, v in values.items() if v is not None})
os.environ.update(PYTHON_DOTENV_DISABLED="1", WORKSPACES_DIR=str(root / "data/workspaces"),
                  VAULT_DIR=str(root / "data/vault"), TL_DEV_VOLATILE="0")
os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "app.main:app",
                          "--host", "127.0.0.1", "--port", "8787", "--workers", "1"])
PY
