"""Portable container entry point. Check restore state before importing the runtime."""
import os
import sys
from pathlib import Path

import psycopg


def permitted(dsn, owners, issuer, *, attachments=None):
    with psycopg.connect(dsn, connect_timeout=5) as db:
        row = db.execute("""
            select state, verified_owners = %s::jsonb and verified_issuer = %s
            from tubelight.restore_state where singleton
        """, (owners, issuer)).fetchone()
        if not row or not (row[0] == "fresh" or (row[0] == "verified" and row[1])):
            return False
        if attachments is not None:
            root = Path(attachments)
            if not root.is_absolute() or root.is_symlink():
                return False
            if row[0] == "fresh":
                root.mkdir(mode=0o700, exist_ok=True)
            if not root.is_dir() or not os.access(root, os.R_OK | os.W_OK | os.X_OK):
                return False
        return True


def main():
    try:
        allowed = permitted(os.environ["SUPABASE_DB_URL"], os.environ["TL_OAUTH_OWNERS"],
                            os.environ["TL_OAUTH_ISSUER"], attachments=os.environ["ATTACHMENTS_DIR"])
    except (KeyError, OSError, psycopg.Error):
        sys.exit("Cannot verify portable restore state. Check database connectivity, attachment volume and bootstrap.")
    if not allowed:
        sys.exit("Portable restore incomplete or owner mapping or attachment directory invalid. Run verify_restore.py before startup.")
    os.execvp("uvicorn", ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"])


if __name__ == "__main__":
    main()
