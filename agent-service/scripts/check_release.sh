#!/usr/bin/env bash
# Linux developer check. Never use the configured application database.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${TL_TEST_LOCAL_MODEL:?Set TL_TEST_LOCAL_MODEL to an installed loopback model}"
for tool in docker pg_virtualenv uv; do command -v "$tool" >/dev/null; done
test -x .venv/bin/python
deps=$(mktemp -d)
db=""
cleanup() {
  if [[ -n "$db" ]]; then docker stop "$db" >/dev/null || true; fi
  rm -rf -- "$deps"
}
trap cleanup EXIT
uv pip install --python .venv/bin/python --target "$deps" --no-deps \
  langgraph-checkpoint-sqlite==3.0.3 aiosqlite==0.22.1 sqlite-vec==0.1.9
password=$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(20))')
db=$(docker run -d --rm -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 pgvector/pgvector:pg17)
for attempt in {1..60}; do
  if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
docker exec "$db" psql -v ON_ERROR_STOP=1 -U postgres -c 'CREATE EXTENSION vector'
port=$(docker port "$db" 5432/tcp)
export TL_TEST_PG="postgresql://postgres:$password@${port}/postgres"
export TL_TEST_BUDGET_DB=1 PYTHONPATH="$deps"
pg_virtualenv .venv/bin/python -m pytest -q -rs "$@"
