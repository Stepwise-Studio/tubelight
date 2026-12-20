-- The existing decision row doubles as the durable resume queue. Do not
-- backfill historical decisions: they may already have executed externally.
alter table public.approvals add column if not exists resume_action text
  check (resume_action in ('approve','reject','answer','skip','connected','signed_in'));
create index if not exists approvals_awaiting_resume on public.approvals(decided_at)
  where resume_action is not null;

create or replace function public.approval_handoff() returns trigger
language plpgsql security invoker set search_path = pg_catalog, public as $$
begin
  if current_user in ('anon','authenticated') and
      (new.resume_action is not null or (tg_op = 'UPDATE' and old.resume_action is not null)) then
    raise exception 'approval handoff requires service credentials';
  end if;
  if tg_op = 'INSERT' then return new; end if;
  if new.resume_action is null and old.resume_action is null then return new; end if;
  if new.status = 'expired' then
    new.resume_action := null;
    return new;
  end if;
  perform 1 from public.runs where id = new.run_id and owner_id = new.owner_id
    and thread_id = new.thread_id and status in ('running','waiting_approval') for update;
  if not found then return null; end if;
  if old.resume_action is not null and new.resume_action is null then
    update public.runs set status='running' where id=new.run_id;
  elsif old.status='pending' and new.status in ('approved','rejected') then
    if new.resume_action='answer' then
      insert into public.messages(thread_id,owner_id,sender_type,text,run_id,meta)
        values (new.thread_id,new.owner_id,'user',btrim(new.answer),new.run_id,jsonb_build_object('answer_to',new.id));
    end if;
  elsif new.resume_action is distinct from old.resume_action then
    raise exception 'invalid approval transition';
  end if;
  if new.resume_action is not null and old.resume_action is not null and
     new.status is distinct from old.status then
    raise exception 'invalid queued status';
  end if;
  return new;
end $$;
drop trigger if exists approval_handoff on public.approvals;
create trigger approval_handoff before insert or update on public.approvals
  for each row execute function public.approval_handoff();
