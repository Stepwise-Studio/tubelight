"""Portable container entry point. Check restore state before importing the runtime."""
import os
import sys

import psycopg


def permitted(dsn, owners, issuer):
    with psycopg.connect(dsn, connect_timeout=5) as db:
        row = db.execute("""
            select state, verified_owners = %s::jsonb and verified_issuer = %s
            from tubelight.restore_state where singleton
        """, (owners, issuer)).fetchone()
        return bool(row and (row[0] == "fresh" or (row[0] == "verified" and row[1])))


def main():
    try:
        allowed = permitted(os.environ["SUPABASE_DB_URL"], os.environ["TL_OAUTH_OWNERS"],
                            os.environ["TL_OAUTH_ISSUER"])
    except (KeyError, psycopg.Error):
        sys.exit("Cannot verify portable restore state. Check database connectivity and bootstrap.")
    if not allowed:
        sys.exit("Portable restore incomplete or owner mapping changed. Run verify_restore.py before startup.")
    os.execvp("uvicorn", ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"])


if __name__ == "__main__":
    main()
