-- Non-null only between accepting a keyed dispatch and persisting its graph input.
-- Older running rows remain ambiguous and must never be automatically replayed.
alter table public.runs add column if not exists dispatch_claim uuid;
