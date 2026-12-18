"""Synthetic-only recovery exercise. No app imports, env files, host mounts or published ports."""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "pgvector/pgvector:pg17"
OWNERS = [str(uuid.UUID(int=i)) for i in (1, 2)]
BOOT = """
create role authenticated;
create schema extensions;
create schema auth;
create table auth.users(id uuid primary key, email text, raw_user_meta_data jsonb);
create function auth.uid() returns uuid language sql stable as
$$ select current_setting('drill.owner',true)::uuid $$;
create schema realtime;
create table realtime.messages(id int);
create function realtime.topic() returns text language sql as $$ select ''::text $$;
create publication supabase_realtime;
create schema storage;
create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint);
create table storage.objects(bucket_id text,name text);
create function storage.foldername(text) returns text[] language sql as $$ select string_to_array($1,'/') $$;
"""
SEED = """
set search_path=langgraph,public,extensions;
grant usage on schema auth to authenticated;
grant select on public.messages to authenticated;
insert into teammates(owner_id,name,handle,role,system_prompt,model)
select id,'Alex','alex','test','test','fixture' from auth.users;
insert into messages(owner_id,thread_id,sender_type,text,meta)
select owner_id,id,'user','hello '||owner_id,jsonb_build_object('attachments',
  jsonb_build_array(jsonb_build_object('path',owner_id||'/same.txt'))) from threads;
insert into runs(owner_id,thread_id,status) select owner_id,id,'waiting_approval' from threads;
insert into approvals(owner_id,thread_id,run_id,tool_name,title)
select owner_id,thread_id,id,'fixture','Pending' from runs;
insert into event_rules(owner_id,name,event_type,teammate_id,match)
select owner_id,'Daily','schedule',id,'{"cron":"0 9 * * *","tz":"UTC"}' from teammates;
insert into mem_entities(owner,kind,name) select id,'person','Alex' from auth.users;
insert into mem_episodes(owner,source,trust,text,occurred_at,hash)
select id,'chat',2,'Moved from Rome to Paris',now(),'sample' from auth.users;
insert into mem_facts(owner,subject,kind,text,trust,status,embedding)
select owner,id,'event',city,2,state,array_fill(n::real,array[384])::vector from mem_entities
cross join (values ('Rome','closed',2),('Paris','current',1)) v(city,state,n);
insert into mem_fact_sources(fact,episode,quote)
select f.id,e.id,f.text from mem_facts f join mem_episodes e on f.owner=e.owner;
create table drill_files(owner uuid, path text primary key, sha256 text);
"""


def docker(*args, data=None):
    return subprocess.run(["docker", *args], input=data, stdout=subprocess.PIPE, check=True, timeout=90).stdout


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    container = docker("run", "-d", "--rm", "--network", "none", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                       IMAGE, "-c", "wal_level=logical").decode().strip()

    def run(*args, data=None):
        return docker("exec", "-i", container, *args, data=data)

    def sql(db, query):
        return run("psql", "-XqAt", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-d", db,
                   data=query.encode()).decode().strip()

    def manifest(db, files):
        tables = sql(db, """select format('%I.%I',schemaname,tablename) from pg_tables
            where schemaname in ('public','langgraph','auth','storage') order by 1""").splitlines()
        rows = {}
        for table in tables:
            body = sql(db, f"select to_jsonb(t)::text from {table} t order by 1")
            rows[table] = [len(body.splitlines()), digest(body.encode())]
        for owner in OWNERS:
            visible = sql(db, f"set role authenticated; set drill.owner='{owner}'; select text from messages")
            if visible != f"hello {owner}":
                raise ValueError("owner isolation failed")
            recall = sql(db, f"""set search_path=langgraph,public,extensions;
                select text from mem_facts where owner='{owner}'
                order by embedding <-> array_fill(1::real,array[384])::vector limit 1""")
            if recall != "Paris":
                raise ValueError("vector recall failed")
        actual = {p.relative_to(files).as_posix(): digest(p.read_bytes()) for p in files.rglob('*') if p.is_file()}
        expected = dict(line.split('|') for line in sql(db, "select path,sha256 from langgraph.drill_files").splitlines())
        if actual != expected or len(actual) != 4:
            raise ValueError("file manifest mismatch")
        return {"tables": rows, "files": actual}

    try:
        for _ in range(60):
            if run("sh", "-c", "pg_isready -U postgres -h 127.0.0.1 || true").endswith(b"accepting connections\n"):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("scratch postgres failed to start")
        for db in ("source", "restored"):
            run("createdb", "-U", "postgres", db)
        sql("source", BOOT)
        for migration in sorted((ROOT / 'supabase/migrations').glob('*.sql')):
            sql("source", migration.read_text())
        tree = ast.parse((ROOT / "agent-service/app/mem.py").read_text())
        schema = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and getattr(n.targets[0], 'id', '') == "SCHEMA")
        sql("source", "set search_path=langgraph,public,extensions;" + schema)
        for owner in OWNERS:
            sql("source", f"insert into auth.users values ('{owner}','fixture@example.invalid','{{}}')")
        sql("source", SEED)
        with tempfile.TemporaryDirectory(prefix="tl-drill-") as tmp:
            root = Path(tmp)
            source, target = root / "source", root / "restored"
            for owner in OWNERS:
                for kind in ("vault", "attachments"):
                    rel = f"{kind}/{owner}/same.txt"
                    file = source / rel
                    file.parent.mkdir(parents=True)
                    file.write_text(f"{kind} for {owner}")
                    sql("source", f"insert into langgraph.drill_files values ('{owner}','{rel}','{digest(file.read_bytes())}')")
            before = manifest("source", source)
            backup = run("pg_dump", "-U", "postgres", "-Fc", "source")
            archive = shutil.make_archive(str(root / "objects"), "tar", source)
            run("pg_restore", "-U", "postgres", "-e", "-d", "restored", data=backup)
            shutil.unpack_archive(archive, target)
            if before != manifest("restored", target):
                raise ValueError("restored database or file content differs")
            next(target.rglob("*.txt")).write_text("corrupt")
            try:
                manifest("restored", target)
            except ValueError as error:
                if str(error) != "file manifest mismatch":
                    raise
            else:
                raise ValueError("corruption was not detected")
            print(json.dumps({"owners": len(OWNERS), "tables": len(before["tables"]), "files": len(before["files"]),
                              "restore": "matched", "corruption": "detected"}))
    finally:
        docker("rm", "-f", container)


if __name__ == "__main__":
    main()
