"""Copy a frozen records snapshot to a fresh, offline portable staging database."""
import argparse
import hashlib
import json
import os
from uuid import UUID
from pathlib import Path

import psycopg
from psycopg import sql

TABLES = (
    "public.profiles", "public.teammates", "public.projects", "public.project_members",
    "public.threads", "public.runs", "public.messages", "public.approvals", "public.activity",
    "public.event_rules", "public.events", "langgraph.mem_episodes", "langgraph.mem_entities",
    "langgraph.mem_entity_ids", "langgraph.mem_facts", "langgraph.mem_fact_sources",
)


TRIGGERS = {
    "public.teammates": "teammate_dm_thread",
    "public.projects": "project_thread",
    "public.messages": "message_bump_thread",
    "public.approvals": "approval_handoff",
}


def columns(db, table):
    return db.execute("""
        select attname, format_type(atttypid, atttypmod) from pg_attribute
        where attrelid = %s::regclass and attnum > 0 and not attisdropped order by attnum
    """, (table,)).fetchall()


def source_relation(src, dst, table):
    """Only append known queue fields. A legacy record never implies permission to run."""
    actual, expected = columns(src, table), columns(dst, table)
    if actual == expected:
        return table
    defaults = {
        "public.runs": [
            ([("dispatch_pending", "boolean"), ("dispatch_claim", "uuid")],
             "false as dispatch_pending, null::uuid as dispatch_claim"),
            ([("dispatch_claim", "uuid")], "null::uuid as dispatch_claim"),
        ],
        "public.approvals": [
            ([("resume_action", "text")], "null::text as resume_action"),
        ],
    }
    for suffix, projection in defaults.get(table, []):
        if actual and actual + suffix == expected:
            return f"(select *, {projection} from {table})"
    raise ValueError(f"Schema mismatch in {table}")


def digest(db, table):
    # Sorting happens in PostgreSQL, which can spill to disk. Keep client memory bounded.
    fingerprint = hashlib.sha256()
    with db.cursor() as cursor, cursor.copy(
        f'copy (select to_jsonb(r)::text collate "C" from {table} r order by 1) to stdout'
    ) as rows:
        for block in rows:
            fingerprint.update(block)
    return fingerprint.digest()


def verify_owners(db):
    # A foreign key only proves that the related record exists.
    links = {"thread_id": "threads", "project_id": "projects", "teammate_id": "teammates",
             "run_id": "runs", "message_id": "messages", "rule_id": "event_rules"}
    for table in TABLES:
        if table.startswith("public."):
            for column, _ in columns(db, table):
                if column in links and db.execute(
                    f"select 1 from {table} c join public.{links[column]} p on c.{column}=p.id "
                    "where c.owner_id <> p.owner_id limit 1"
                ).fetchone():
                    raise ValueError(f"Cross-owner reference in {table}.{column}")
        elif table != "langgraph.mem_fact_sources":
            if db.execute(f"select 1 from {table} m left join public.profiles p on m.owner=p.id "
                          "where p.id is null limit 1").fetchone():
                raise ValueError(f"Unknown memory owner in {table}")
    if db.execute("""
        select 1 from langgraph.mem_facts f join langgraph.mem_entities e on e.id=f.subject where f.owner<>e.owner
        union all select 1 from langgraph.mem_entity_ids i join langgraph.mem_entities e on e.id=i.entity
          where i.owner<>e.owner
        union all select 1 from langgraph.mem_fact_sources s join langgraph.mem_facts f on f.id=s.fact
          join langgraph.mem_episodes e on e.id=s.episode where f.owner<>e.owner
        limit 1
    """).fetchone():
        raise ValueError("Cross-owner memory reference")
    if db.execute(r"""
        select 1 from public.messages m cross join lateral jsonb_array_elements(m.meta->'attachments') a
        where split_part(a->>'path', '/', 1) is distinct from m.owner_id::text
           or (a->>'path') !~ '^[^/]+/.+'
           or (a->>'path') ~ '(^|/)[.]{1,2}(/|$)|//|/$|[:\\]' limit 1
    """).fetchone():
        raise ValueError("Invalid attachment reference")


def excluded_tables(src):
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
    return excluded


def migrate(source, target, owner, *, free_bytes=None, inspect_only=False, commit=False, reviewed=None):
    if inspect_only and commit:
        raise ValueError("Inspection cannot commit records")
    with psycopg.connect(source) as src, psycopg.connect(target) as dst:
        src.execute("set transaction isolation level repeatable read, read only")
        for db in (src, dst):
            db.execute("set local search_path = pg_catalog, public, extensions, langgraph")
            db.execute("set local timezone = 'UTC'")
            db.execute("set local datestyle = 'ISO, YMD'")
            db.execute("set local row_security = off")
            db.execute("set local lock_timeout = '5s'")
        if not dst.execute("select exists(select from tubelight.migrations where version=9)").fetchone()[0]:
            raise ValueError("Bootstrap the portable database first")
        if dst.execute("select 1 from pg_namespace where nspname in ('auth','storage','realtime')").fetchone():
            raise ValueError("Refusing hosted destination")
        dst.execute("lock table " + ", ".join(TABLES) + " in access exclusive mode")
        if dst.execute("select id,display_name from public.profiles").fetchall() != [(owner, "Owner")]:
            raise ValueError("Expected only the matching bootstrap owner")
        if not src.execute("select 1 from public.profiles where id=%s", (owner,)).fetchone():
            raise ValueError("Owner missing from source")
        for schema, name in dst.execute("""
            select schemaname, tablename from pg_tables
            where schemaname in ('public','langgraph') and (schemaname,tablename) <> ('public','profiles')
        """).fetchall():
            table_id = sql.Identifier(schema, name)
            if dst.execute(sql.SQL("select 1 from {} limit 1").format(table_id)).fetchone():
                raise ValueError(f"Destination already contains records in {schema}.{name}")
        sources = {table: source_relation(src, dst, table) for table in TABLES}

        sizes = {table: src.execute("select pg_total_relation_size(%s::regclass)", (table,)).fetchone()[0]
                 for table in TABLES}
        # Budget for a second copy during sorts and WAL in addition to heap and indexes.
        required = 3 * sum(sizes.values()) + 64 * 1024**2
        # Legacy outcomes are evidence for an operator, never an instruction to replay.
        waiting = src.execute(f"""
            select count(*) from public.runs r where r.status='waiting_approval'
            and not exists (select 1 from {sources["public.approvals"]} a
                where a.run_id=r.id and a.owner_id=r.owner_id and a.thread_id=r.thread_id
                and (a.status='pending' or a.resume_action is not null))
        """).fetchone()[0]
        report = {"waiting_without_pending_decision": waiting,
                  "normalized_tables": [t for t in TABLES if sources[t] != t],
                  "relation_bytes": sizes, "required_free_bytes": required,
                  "excluded_source_tables": excluded_tables(src)}
        if inspect_only:
            dst.rollback()
            return report
        if type(free_bytes) is not int or free_bytes < required:
            raise ValueError(f"Insufficient staging capacity. Measure at least {required} free bytes on PGDATA.")
        if commit:
            if waiting:
                raise ValueError("Unresolved waiting runs require reconciliation before staging")
            excluded = report["excluded_source_tables"]
            if excluded or reviewed is not None:
                counts = reviewed.get("excluded_source_tables") if isinstance(reviewed, dict) else None
                if counts != excluded or any(type(n) is not int for n in counts.values()):
                    raise ValueError("Review excluded tables again with --inspect-only before staging")
        dst.execute("create temporary table imported_profiles (like public.profiles) on commit drop")
        for table in TABLES:
            # Preserve timestamps and existing thread IDs without disabling foreign keys.
            trigger = TRIGGERS.get(table)
            if trigger:
                dst.execute(f"alter table {table} disable trigger {trigger}")
            destination = "pg_temp.imported_profiles" if table == "public.profiles" else table
            with src.cursor() as reader, dst.cursor() as writer:
                with reader.copy(f"copy {sources[table]} to stdout") as rows, writer.copy(f"copy {destination} from stdin") as sink:
                    for block in rows:
                        sink.write(block)
            if table == "public.profiles":
                dst.execute("""
                    insert into public.profiles select * from pg_temp.imported_profiles
                    on conflict (id) do update set display_name=excluded.display_name,
                    webhook_token=excluded.webhook_token, created_at=excluded.created_at
                """)
            if trigger:
                dst.execute(f"alter table {table} enable trigger {trigger}")
        verify_owners(dst)
        for table in TABLES:
            if digest(src, sources[table]) != digest(dst, table):
                raise ValueError(f"Record verification failed in {table}")
        if dst.execute("""update tubelight.restore_state set state='imported'
                          where singleton and state in ('fresh','waiting')""").rowcount != 1:
            raise ValueError("Expected an unused restore target")
        if not commit:
            dst.rollback()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", type=UUID, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--commit-staging", action="store_true")
    mode.add_argument("--inspect-only", action="store_true")
    parser.add_argument("--free-kib", type=int, help="Current available KiB on the target PostgreSQL volume")
    parser.add_argument("--reviewed-inventory", help="Reviewed --inspect-only JSON")
    args = parser.parse_args()
    if args.reviewed_inventory and not args.commit_staging:
        parser.error("--reviewed-inventory requires --commit-staging")
    try:
        report = migrate(os.environ["TL_SOURCE_DSN"], os.environ["TL_STAGING_DSN"], args.owner,
                         free_bytes=args.free_kib * 1024 if args.free_kib is not None else None,
                         inspect_only=args.inspect_only, commit=args.commit_staging,
                         reviewed=json.loads(Path(args.reviewed_inventory).read_text()) if args.reviewed_inventory else None)
        if args.inspect_only:
            print(json.dumps(report, sort_keys=True))
            raise SystemExit(0)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    except psycopg.Error as error:
        # PostgreSQL diagnostics may contain private row contents.
        parser.exit(1, f"Migration failed ({error.sqlstate or type(error).__name__}). Inspect staging before retry.\n")
    print("Verified", len(TABLES), "tables.", "Staging committed." if args.commit_staging else "Rolled back.")
