"""Reconciliation of frozen source records, staged records and private attachments."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from setup import parse_owner_map

import psycopg
from psycopg import sql

from records import TABLES, columns, digest, verify_owners

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent-service"))
from tubelight_storage.transfer import inventory  # noqa: E402


def unique_entries(entries):
    result = dict(entries)
    if len(result) != len(entries):
        raise ValueError("Duplicate JSON key")
    return result


def check_mapping(raw, owners):
    if set(parse_owner_map(raw).values()) != owners:
        raise ValueError("Expected one identity per restored profile")


def check_objects(db, directory, manifest, owners):
    expected = json.loads(manifest.read_text(encoding="utf-8"), object_pairs_hook=unique_entries)
    actual = inventory(directory, owners)
    if actual != expected:
        raise ValueError("Attachment bytes differ from manifest")
    referenced = set()
    with db.cursor(name="attachment_references") as rows:
        rows.execute("""
            select a->>'path', a->'size' from public.messages m
            cross join lateral jsonb_array_elements(m.meta->'attachments') a
        """)
        for key, size in rows:
            if key not in actual:
                raise ValueError("Missing message attachment")
            if size is not None and (type(size) is not int or actual[key]["bytes"] != size):
                raise ValueError("Message attachment size mismatch")
            referenced.add(key)
    return {"objects": len(actual), "referenced": len(referenced),
            "outside_message_references": len(actual) - len(referenced)}


def audit(source, target, mapping, directory, manifest, *, issuer, activate=False, reviewed=None):
    with psycopg.connect(source) as src, psycopg.connect(target) as dst:
        for db in (src, dst):
            db.execute("set transaction isolation level repeatable read")
            if db is src or not activate:
                db.execute("set transaction read only")
            db.execute("set local search_path = pg_catalog, public, extensions, langgraph")
            db.execute("set local timezone = 'UTC'")
            db.execute("set local datestyle = 'ISO, YMD'")
            db.execute("set local row_security = off")
            db.execute("set local lock_timeout = '5s'")
        if dst.execute("select 1 from pg_namespace where nspname in ('auth','storage','realtime')").fetchone():
            raise ValueError("Expected a portable destination")
        if activate:
            dst.execute("lock table " + ", ".join(TABLES) + " in share mode")
        if not dst.execute("select 1 from tubelight.migrations where version=9").fetchone():
            raise ValueError("Missing portable bootstrap")
        if not issuer.startswith("https://"):
            raise ValueError("Missing HTTPS issuer")
        snapshot = hashlib.sha256(issuer.encode())
        for table in TABLES:
            source_digest = digest(src, table)
            if columns(src, table) != columns(dst, table) or source_digest != digest(dst, table):
                raise ValueError(f"Restored records differ in {table}")
            snapshot.update(source_digest)
        verify_owners(dst)
        owners = {str(row[0]) for row in dst.execute("select id from public.profiles")}
        check_mapping(mapping, owners)
        objects = check_objects(dst, directory, manifest, owners)
        excluded = {}
        for schema, name in src.execute("""
            select schemaname, tablename from pg_tables
            where schemaname in ('public','langgraph') order by 1,2
        """).fetchall():
            if f"{schema}.{name}" not in TABLES:
                query = sql.SQL("select count(*) from {}").format(sql.Identifier(schema, name))
                count = src.execute(query).fetchone()[0]
                if count:
                    excluded[f"{schema}.{name}"] = count
        pending = dst.execute("""
            select (select count(*) from public.runs where status in ('running','waiting_approval')),
                   (select count(*) from public.approvals where status='pending'),
                   (select count(*) from public.event_rules where enabled),
                   (select count(*) from public.runs where dispatch_pending),
                   (select count(*) from public.approvals where resume_action is not null)
        """).fetchone()
        report = {"verified_tables": len(TABLES), "mapped_profiles": len(owners), **objects,
                "excluded_source_tables": excluded, "unfinished_runs": pending[0],
                "pending_approvals": pending[1], "enabled_rules": pending[2],
                "queued_dispatches": pending[3], "queued_decisions": pending[4],
                "review_required": bool(excluded or any(pending) or objects["outside_message_references"])}

        # A review can acknowledge excluded data, never outstanding execution or failed checks.
        if report["review_required"] and not any(pending):
            snapshot.update(json.dumps(report, sort_keys=True).encode())
            snapshot.update(json.dumps(parse_owner_map(mapping), sort_keys=True).encode())
            snapshot.update(hashlib.sha256(manifest.read_bytes()).digest())
            report["review_id"] = snapshot.hexdigest()
        if reviewed is not None:
            if not activate or reviewed != report.get("review_id"):
                raise ValueError("Review does not match this restore")
            report["review_required"] = False
        if activate and not report["review_required"]:
            changed = dst.execute("""
                update tubelight.restore_state set state='verified', verified_owners=%s::jsonb, verified_issuer=%s
                where singleton and state='imported'
            """, (mapping, issuer))
            if changed.rowcount != 1:
                raise ValueError("No pending import to activate")
            report["activated"] = True
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attachments", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--activate", action="store_true", help="Release the startup hold after a clean audit")
    parser.add_argument("--reviewed", help="Acknowledge this audit's excluded tables and unreferenced objects")
    args = parser.parse_args()
    try:
        report = audit(os.environ["TL_SOURCE_DSN"], os.environ["TL_STAGING_DSN"],
                       os.environ["TL_OAUTH_OWNERS"], args.attachments, args.manifest,
                       issuer=os.environ["TL_OAUTH_ISSUER"], activate=args.activate,
                       reviewed=args.reviewed)
    except (psycopg.Error, OSError, ValueError, KeyError) as error:
        # Never dump provider identities, connection strings, private object names or row data.
        parser.exit(1, f"Restore verification failed ({type(error).__name__}). Keep staging offline.\n")
    print(json.dumps(report, sort_keys=True))
    if report["review_required"]:
        sys.exit(2)
