-- Older clients of create_message_run keep their original recovery semantics.
alter table public.runs add column if not exists dispatch_pending boolean not null default false;

create or replace function public.enqueue_message_run(
  p_owner_id uuid, p_thread_id text, p_client_id text, p_request_hash text, p_text text,
  p_mentions uuid[], p_reply_to uuid, p_meta jsonb, p_teammate_id uuid
) returns jsonb
language plpgsql security invoker set search_path = pg_catalog, public as $$
declare
  receipt jsonb;
begin
  receipt := public.create_message_run(p_owner_id, p_thread_id, p_client_id, p_request_hash,
                                       p_text, p_mentions, p_reply_to, p_meta, p_teammate_id);
  if (receipt->>'created')::boolean then
    update public.runs set dispatch_pending = true
      where id = (receipt->>'run_id')::uuid and owner_id = p_owner_id and thread_id = p_thread_id;
    if not found then raise exception 'missing dispatch receipt'; end if;
  end if;
  return receipt;
end $$;

revoke all on function public.enqueue_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) from public;
do $$
declare role_name text;
begin
  foreach role_name in array array['anon','authenticated','service_role','tl_records'] loop
    if exists (select from pg_roles where rolname = role_name) then
      execute format('%s on function public.enqueue_message_run(uuid,text,text,text,text,uuid[],uuid,jsonb,uuid) %s %I',
        case when role_name in ('anon','authenticated') then 'revoke all' else 'grant execute' end,
        case when role_name in ('anon','authenticated') then 'from' else 'to' end, role_name);
    end if;
  end loop;
end $$;
