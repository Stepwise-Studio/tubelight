-- Keyed sends commit their message, initial run, and receipt link together.
create or replace function public.create_message_run(
  p_owner_id uuid, p_thread_id text, p_client_id text, p_request_hash text, p_text text,
  p_mentions uuid[], p_reply_to uuid, p_meta jsonb, p_teammate_id uuid
) returns jsonb
language plpgsql security invoker set search_path = pg_catalog, public as $$
declare
  m public.messages%rowtype;
  r public.runs%rowtype;
  made boolean := false;
begin
  insert into public.messages (thread_id, owner_id, sender_type, text, mentions, reply_to, meta, client_id, request_hash)
  values (p_thread_id, p_owner_id, 'user', p_text, coalesce(p_mentions, '{}'), p_reply_to, coalesce(p_meta, '{}'), p_client_id, p_request_hash)
  on conflict (owner_id, thread_id, client_id) where client_id is not null do nothing
  returning * into m;
  if m.id is null then
    select * into m from public.messages
     where owner_id = p_owner_id and thread_id = p_thread_id and client_id = p_client_id for update;
  end if;
  if m.request_hash is distinct from p_request_hash then
    return jsonb_build_object('message', to_jsonb(m), 'run_id', m.run_id, 'created', false, 'conflict', true);
  end if;
  insert into public.runs (id, owner_id, thread_id, teammate_id, trigger, status)
  values (m.id, p_owner_id, p_thread_id, p_teammate_id, 'message', 'running')
  on conflict (id) do nothing returning * into r;
  made := r.id is not null;
  if not made then
    select * into r from public.runs where id = m.id and owner_id = p_owner_id and thread_id = p_thread_id;
    if r.id is null then raise exception 'run receipt collision'; end if;
  end if;
  update public.messages set run_id = r.id where id = m.id and run_id is distinct from r.id returning * into m;
  if m.id is null then select * into m from public.messages where id = r.id; end if;
  return jsonb_build_object('message', to_jsonb(m), 'run_id', r.id, 'created', made);
end $$;

revoke all on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    revoke all on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) from anon;
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    revoke all on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) from authenticated;
  end if;
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant execute on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) to service_role;
  end if;
  if exists (select 1 from pg_roles where rolname = 'tl_records') then
    grant execute on function public.create_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) to tl_records;
  end if;
end $$;
