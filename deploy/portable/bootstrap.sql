\set ON_ERROR_STOP on
\getenv records_password TL_RECORDS_PASSWORD
\getenv memory_password TL_MEMORY_PASSWORD
\getenv owner TL_OWNER
begin;
select pg_advisory_xact_lock(102844196);
create schema if not exists tubelight;
create table if not exists tubelight.migrations (version int primary key, applied_at timestamptz default now());
select not exists(select from tubelight.migrations where version=1) as first_install \gset
\if :first_install
create role tl_records nologin;
create role tl_gateway login noinherit password :'records_password';
grant tl_records to tl_gateway;
create role tl_memory login password :'memory_password';
\ir 001.sql
insert into public.profiles(id, display_name) values (:'owner', 'Owner');
insert into tubelight.migrations(version) values(1);
\endif
select not exists(select from tubelight.migrations where version=2) as needs_pairing \gset
\if :needs_pairing
\ir 002.sql
insert into tubelight.migrations(version) values(2);
\endif
select not exists(select from tubelight.migrations where version=3) as needs_atomic_messages \gset
\if :needs_atomic_messages
\ir 003.sql
insert into tubelight.migrations(version) values(3);
\endif
select not exists(select from tubelight.migrations where version=4) as needs_dispatch \gset
\if :needs_dispatch
\ir 004.sql
insert into tubelight.migrations(version) values(4);
\endif
select not exists(select from tubelight.migrations where version=5) as needs_handoff \gset
\if :needs_handoff
\ir 005.sql
insert into tubelight.migrations(version) values(5);
\endif
select not exists(select from tubelight.migrations where version=6) as needs_project \gset
\if :needs_project
\ir 006.sql
insert into tubelight.migrations(version) values(6);
\endif
select not exists(select from tubelight.migrations where version=7) as needs_memory \gset
\if :needs_memory
set local role tl_memory;
set local search_path=langgraph,public,extensions;
\ir 007.sql
reset role;
reset search_path;
insert into tubelight.migrations(version) values(7);
\endif
select not exists(select from tubelight.migrations where version=8) as needs_restore_state \gset
\if :needs_restore_state
\set pending 0
\getenv pending TL_RESTORE_PENDING
create table tubelight.restore_state (
  singleton boolean primary key default true check (singleton),
  state text not null check (state in ('fresh','waiting','imported','verified')),
  verified_issuer text,
  verified_owners jsonb,
  check ((state='verified') = (verified_issuer is not null)),
  check ((state='verified') = (verified_owners is not null))
);
insert into tubelight.restore_state(state)
values (case when :'pending'::boolean then 'waiting' else 'fresh' end);
grant usage on schema tubelight to tl_memory;
grant select on tubelight.restore_state to tl_memory;
insert into tubelight.migrations(version) values(8);
\endif
select not exists(select from tubelight.migrations where version=9) as needs_dispatch_checkpoint \gset
\if :needs_dispatch_checkpoint
\ir 009.sql
insert into tubelight.migrations(version) values(9);
\endif
select exists(select from public.profiles where id=:'owner') as known_owner \gset
\if :known_owner
commit;
\else
rollback;
\echo 'Configured owner missing. Restore the original configuration.'
select 1/0;
\endif
