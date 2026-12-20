create table if not exists mem_episodes (
  id uuid primary key default gen_random_uuid(),
  owner uuid not null,
  source text not null,                 -- chat | call | note | import
  ref text not null default '',         -- thread id, call id
  speaker text not null default '',
  trust smallint not null,              -- 2 the user, 1 a teammate, 0 outside content
  text text not null,
  occurred_at timestamptz not null,
  hash text not null,
  extracted smallint not null default 0,  -- extractor VERSION that processed it; 0 waiting, -VERSION gave up
  attempts smallint not null default 0,
  created_at timestamptz not null default now(),
  unique (owner, hash)
);
create index if not exists mem_episodes_waiting on mem_episodes (owner, extracted, occurred_at);
create table if not exists mem_entities (
  id uuid primary key default gen_random_uuid(),
  owner uuid not null,
  kind text not null,                   -- user | person | org | project | place | thing
  name text not null,
  aliases text[] not null default '{}',
  profile text not null default '',
  profile_at timestamptz,
  touched_at timestamptz not null default now(),
  created_at timestamptz not null default now()
);
create index if not exists mem_entities_owner on mem_entities (owner);
create table if not exists mem_entity_ids (
  owner uuid not null,
  entity uuid not null references mem_entities(id) on delete cascade,
  type text not null,                   -- phone | email | handle
  value text not null,
  primary key (owner, type, value)
);
create table if not exists mem_facts (
  id uuid primary key default gen_random_uuid(),
  owner uuid not null,
  subject uuid not null references mem_entities(id) on delete cascade,
  kind text not null,                   -- trait | relation | event | commitment | preference
  text text not null,
  valid_from timestamptz,
  valid_to timestamptz,
  learned_at timestamptz not null default now(),
  confidence real not null default 0.8,
  trust smallint not null,
  due date,
  done boolean,
  sensitive boolean not null default false,
  status text not null default 'current',  -- current | tentative (unsure) | faded | closed (replaced) | retracted (wrong)
  embedding vector(384),
  tsv tsvector generated always as (to_tsvector('english', text)) stored
);
create index if not exists mem_facts_subject on mem_facts (owner, subject, status);
alter table mem_facts add column if not exists importance real;
alter table mem_facts add column if not exists salience real;  -- the gate's p when written
alter table mem_facts add column if not exists gate jsonb;      -- its inputs, so a restatement can recompute p
alter table mem_facts add column if not exists seen smallint not null default 1;  -- times stated
alter table mem_facts add column if not exists hits timestamptz[] not null default '{}';  -- restated or recalled on request
alter table mem_facts add column if not exists mentions uuid[] not null default '{}';  -- entities it names, subject included
create index if not exists mem_facts_tsv on mem_facts using gin (tsv);
create table if not exists mem_fact_sources (
  fact uuid not null references mem_facts(id) on delete cascade,
  episode uuid not null references mem_episodes(id) on delete cascade,
  quote text not null default '',
  role text not null default 'says',    -- says (supports it) | done | wrong (closed it)
  primary key (fact, episode)
);
-- what was said, searchable word by word: recall's fallback when no fact holds the answer (only the user's own words)
alter table mem_episodes add column if not exists tsv tsvector generated always as (to_tsvector('english', text)) stored;
create index if not exists mem_episodes_tsv on mem_episodes using gin (tsv);
