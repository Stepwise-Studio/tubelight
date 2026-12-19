-- Old clients omit both fields and can still send identical messages intentionally.
alter table public.messages
  add column client_id text,
  add column request_hash text;
create unique index messages_client_id on public.messages (owner_id, thread_id, client_id)
  where client_id is not null;
