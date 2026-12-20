# Tubelight agent service

FastAPI + LangGraph backend that runs Tubelight teammates. The API, realtime and approval
contract lives in [`../docs/CONTRACT.md`](../docs/CONTRACT.md).

## Setup

```bash
cd agent-service
python3 -m pip install --user --break-system-packages uv   # once; Ubuntu's python3 has no ensurepip
~/.local/bin/uv venv .venv --python /usr/bin/python3
~/.local/bin/uv pip install -p .venv -r requirements.txt
cp .env.example .env   # then fill it in
```

The first memory write or search downloads the local embedding model
(fastembed `BAAI/bge-small-en-v1.5`, 384 dims, ~70 MB). Memory search then makes no API requests. On CPUs without
SSE4.2 (NumPy won't load), set `EMBEDDINGS=cloudflare` to embed with Workers AI instead.

## Run

When `SUPABASE_DB_URL` is set, checkpoint storage must initialize before the service starts. If startup fails, restore database connectivity and verify migrations before restarting. If the live checkpoint probe fails, HTTP writes return 503 and scheduled and memory workers skip new cycles until recovery. Reads remain available where possible. Leave the URL empty only for disposable development sessions with both `TL_DEV_VOLATILE=1` and `BACKGROUND=0`. In that mode, checkpoints and store data disappear on restart.

```bash
.venv/bin/uvicorn app.main:app --port 8787
curl localhost:8787/health   # {ok, llm, db, docker, composio, push}
```

Everything optional degrades instead of failing:

| Missing | Effect |
|---|---|
| `SUPABASE_DB_URL` | startup refused unless explicitly configured for disposable development |
| `COMPOSIO_API_KEY` | `composio:false`; `/connections` lists the 4 toolkits as `unavailable`; no connector tools |
| Docker | `docker:false`; developer/tester get no sandbox tools and their prompt says so |

With `SUPABASE_DB_URL` set (the `tubelight_langgraph` role, which can only use schema `langgraph` and
`extensions`), the service creates the LangGraph tables on startup in schema `langgraph` (search_path
`langgraph, public, extensions` is set per pooled connection; startup refuses to run if the schema is
missing, so tables never land in `public`) and logs where they landed. To double check:

```sql
select table_schema, table_name from information_schema.tables
where table_name in ('checkpoints', 'checkpoint_writes', 'store', 'store_vectors');
```

Use the session pooler (port 5432). The transaction pooler (6543) is detected and prepared statements are disabled.

## Sandbox (developer / tester)

```bash
docker build -t tubelight-sandbox agent-service/sandbox
```

One container per teammate per run (1 CPU, 1 GB, pids limit, 10-minute wall timeout, network on),
running as your uid with a single bind mount: `~/.tubelight/workspaces/<run_id>` at `/workspace`
(the project's `repo_url` is cloned there). Tools: `run_shell`, `read_file`, `write_file`, and `git_push`
(needs approval; uses `GITHUB_TOKEN` if set). `git push` inside `run_shell` is blocked. When the run
ends the `git diff` is stored in `activity` and the workdir is deleted (it survives approval pauses).

## Push

Expo push via `https://exp.host/--/api/v2/push/send` to the tokens in `push_tokens`; no server keys.
Tokens reported `DeviceNotRegistered` are deleted.

## Memory

The memory design, with its maths and citations, is in [`../docs/memory-v3.html`](../docs/memory-v3.html).

| File | What it does |
|---|---|
| `app/mem.py` | Episodes, entities, facts, profiles; extraction (one call per quiet conversation, a second look for what you tell your memory), the salience gate, recall and the map's data |
| `app/memgraph.py` | The maths: ACT-R strength, PPMI links, Personalized PageRank, ranking (`python -m app.memgraph` checks it) |
| `app/mind.py` | The Memory teammate: its persona, curiosity queue and tools |
| `evals/memory.py` | Question answering over dated chats, calls and emails (v1 vs v2) |
| `evals/gate.py` | What gets stored vs what should be; fits the gate's weights and reports calibration |

The worker extracts quiet conversations every 30 s under a Postgres advisory lock, so only one process extracts.
`python -m app.mem backfill <owner>` queues a user's chat history. Raising `mem.VERSION` re-reads history.

## Connectors (Composio)

Composio Platform sessions, `user_id` = Supabase user id. Teammates get the session meta tools
(search, schemas, multi-execute) scoped to their `allowed_toolkits`: direct tools are too big for a free
model's context (GitHub alone is ~870 tools). Approval classification looks at each app tool slug inside
`COMPOSIO_MULTI_EXECUTE_TOOL`. Connecting happens in the app (`POST /connections/{toolkit}` returns a
Composio Connect Link); in-chat connection management and Composio's remote sandbox are disabled.

## Tests

```bash
.venv/bin/pytest
```

Tests use a scripted fake chat model, an in-memory fake of the Supabase REST helpers and the
in-memory checkpointer/store. They make no network requests.

## Layout

```
app/config.py      env
app/auth.py        Supabase JWT check (cached 5 min)
app/db.py          PostgREST + realtime broadcast + activity helper
app/llm.py         providers (OpenRouter, Groq, Gemini, Mistral), fallback chain, model list, human errors
app/memory.py      checkpointer + store (Postgres or in-memory), fastembed embeddings
app/tools.py       tool classification (read/draft/act), memory/handoff/sandbox/spawn_helper tools
app/connectors.py  Composio (optional)
app/sandbox.py     Docker sandbox (optional)
app/graph.py       the LangGraph graph: router, teammates, approval gate, tools, compaction
app/runs.py        run lifecycle: background tasks, per-thread lock, cancel, resume
app/events.py      webhooks, rule matching, rate limits, cron scheduler
app/push.py        Expo push
teammates/*.md     default teammate templates (served at GET /templates)
```

## Models

Model ids are `<provider>:<model>` (`openrouter`, `groq`, `gemini`, `mistral`; all through their
OpenAI-compatible endpoints). A bare id is an OpenRouter id. Each call falls back through `LLM_FALLBACKS`
(LangChain `with_fallbacks`) on 429s, 5xx, timeouts and provider errors, skipping providers without a key and
models that are not known free. With `LLM_FALLBACKS` empty, only the selected model is used.
Cloudflare Workers AI can consume account neurons, so it is only added when explicitly named in `LLM_FALLBACKS`
(or selected as the primary model).

`DEFAULT_MODEL=openrouter:nvidia/nemotron-3-super-120b-a12b:free` was verified to stream and call tools
correctly through LangChain and this graph. OpenRouter's free tier allows 50 free-model requests per day;
a 429 posts "Daily free model limit reached. It resets at 00:00 UTC." in the thread instead of crashing.
Groq, Gemini and Mistral are wired but untested (no keys yet).

## Reliability rollout

Apply [migration 0006](../supabase/migrations/0006_message_retries.sql) before updating the service, then update clients. Older clients continue to work but lack retry protection. Leave the additive columns in place if rolling back. A repeated client ID within one owner's thread returns the original message and run. A changed payload returns HTTP 409. A process crash between creating the run and launching it can still require explicit recovery.

Use one background owner per database. It holds a PostgreSQL session lock. If the normal database URL uses a transaction pooler, set `BACKGROUND_DB_URL` to a direct or session-mode connection to the same database. A second owner refuses startup. Set `BACKGROUND=0` only for an auxiliary instance without scheduling or recovery. Restart the owner after session loss. Do not overlap old releases lacking the guard with the new worker.

Reply bundles persist in the LangGraph store where available. Startup recovers pending replies and checks the latest preferences before sending. Push is best effort. A crash after delivery but before deletion can repeat a notification, and transport failures can still lose a push. Chat history remains authoritative.

Groq requests reserve an estimated 8,000-token rolling minute budget per model by default. Set `LLM_TPM_GROQ` to match your plan. Other providers accept `LLM_TPM_<PROVIDER>` and `LLM_RPM_<PROVIDER>`. Zero disables the corresponding cap. Reservations are per process and estimate request bytes plus 1,000 reply tokens, so actual provider metering may differ.

Reply checking favors availability. The activity feed records full, partial, skipped (under 1,500 tool characters), or unavailable coverage. An unavailable checker permits the reply after at most 20 seconds of checking. This is not a verification guarantee.
