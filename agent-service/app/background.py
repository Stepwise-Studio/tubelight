"""One background worker owner per database, held on a dedicated Postgres session."""
import asyncio
import logging
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg.conninfo import conninfo_to_dict

log = logging.getLogger(__name__)
_LOCK = 0x545542454C495447  # stable across processes and deployments


async def _watch(conn, workers):
    try:
        while True:
            await asyncio.sleep(5)
            async with asyncio.timeout(5):
                cursor = await conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
                    "AND pid = pg_backend_pid() AND classid = %s AND objid = %s AND objsubid = 1 AND granted)",
                    (_LOCK >> 32, _LOCK & 0xffffffff),
                )
                if not (await cursor.fetchone())[0]:
                    raise RuntimeError("Background lock was released")
    except Exception:
        log.critical("Lost background database session. Stopping workers. Restart the service to reacquire.")
        for task in workers:
            task.cancel()
        from . import push
        await push.shutdown()


@asynccontextmanager
async def ownership(dsn: str, workers: list):
    """Release only after the caller has stopped and drained all workers."""
    if not dsn:  # disposable in-memory development
        yield
        return
    if "6543" in conninfo_to_dict(dsn).get("port", "").split(","):
        raise RuntimeError("Background ownership requires a direct or session-mode Postgres connection (5432)")
    async with await AsyncConnection.connect(dsn, autocommit=True, connect_timeout=10) as conn:
        cursor = await conn.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK,))
        if not (await cursor.fetchone())[0]:
            raise RuntimeError("Another server owns background work. Use BACKGROUND=0 for a secondary server.")
        monitor = asyncio.create_task(_watch(conn, workers))
        try:
            yield
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            if not conn.closed:
                # Release explicitly before a session pooler can reuse this backend.
                async with asyncio.timeout(5):
                    await conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))
