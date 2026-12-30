"""Private rolling dispatch ledger. No prompts, credentials or user identifiers."""


async def setup(conn):
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(84320, 1)")
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS langgraph.llm_reservations ("
            "provider text NOT NULL, model text NOT NULL, cost bigint NOT NULL CHECK (cost > 0), "
            "charged_at timestamptz NOT NULL DEFAULT statement_timestamp())")
        await conn.execute("ALTER TABLE langgraph.llm_reservations ADD COLUMN IF NOT EXISTS receipt uuid")
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS llm_reservations_window "
            "ON langgraph.llm_reservations (provider, charged_at)")


async def reserve(pool, provider, model, cost, rpm, tpm, receipt=None):
    """Serialize only one provider, using database time and a fresh snapshot after locking."""
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(84321, hashtext(%s))", (provider,))
        await conn.execute(
            "DELETE FROM langgraph.llm_reservations WHERE provider = %s "
            "AND charged_at <= statement_timestamp() - interval '60 seconds'", (provider,))
        result = await conn.execute(
            "SELECT count(*) AS requests, coalesce(sum(cost) FILTER (WHERE model = %s), 0) AS tokens "
            "FROM langgraph.llm_reservations WHERE provider = %s", (model, provider))
        row = await result.fetchone()
        if (rpm and row["requests"] >= rpm) or (tpm and row["tokens"] + cost > tpm):
            return False
        await conn.execute(
            "INSERT INTO langgraph.llm_reservations (provider, model, cost, receipt) VALUES (%s, %s, %s, %s)",
            (provider, model, cost, receipt))
        return True


async def reconcile(pool, provider, model, receipt, total):
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(84321, hashtext(%s))", (provider,))
        await conn.execute(
            "UPDATE langgraph.llm_reservations SET cost = %s, receipt = NULL "
            "WHERE provider = %s AND model = %s AND receipt = %s", (total, provider, model, receipt))
