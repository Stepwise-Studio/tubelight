"""Optional private execution worker. No Docker port or CDP endpoint is published."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import json
import time
import uuid

import httpx

from . import config


def enabled():
    return bool(config.env("TL_INSTABOX_MACHINE") and config.env("TL_INSTABOX_KEY"))


# Only agent runs may wait through a provider cooldown. HTTP requests fail promptly.
run_deadline = ContextVar("worker_run_deadline", default=None)
_wake = asyncio.Lock()
_retry_at = 0.0


@asynccontextmanager
async def run_timeout(seconds):
    async with asyncio.timeout(seconds) as timeout:
        token = run_deadline.set(timeout)
        try:
            yield
        finally:
            run_deadline.reset(token)


async def connect():
    import asyncssh

    global _retry_at
    machine = config.env("TL_INSTABOX_MACHINE")
    key = asyncssh.generate_private_key("ssh-ed25519")
    deadline = run_deadline.get()
    for attempt in range(4):
        async with _wake:
            if time.monotonic() >= _retry_at:
                headers = {"X-API-Key": config.env("TL_INSTABOX_KEY"), "Idempotency-Key": str(uuid.uuid4())}
                async with httpx.AsyncClient(timeout=75) as client:
                    result = await client.post(f"https://api.instabox.sh/v1/machines/{machine}/connections",
                                               headers=headers, json={"publicKey": key.export_public_key().decode().strip(),
                                                                      "ttlSeconds": 1200})
                if result.status_code not in (409, 429, 503):
                    result.raise_for_status()
                    info = result.json()
                    break
                delay = result.headers.get("retry-after", "")
                seconds = int(delay) if delay.isdecimal() else 60
                _retry_at = time.monotonic() + max(seconds, 10)
            wait = max(1, int(_retry_at - time.monotonic()) + 1)
        # Never replay a command. Only certificate issuance can be retried.
        if deadline is None or attempt == 3 or wait > 8200 or deadline.expired():
            raise LookupError(f"Execution worker unavailable. Retry after {wait} seconds.")
        deadline.reschedule(deadline.when() + wait)
        await asyncio.sleep(wait)
    if info["machineId"] != machine or info["hostTrust"]["type"] != "ca":
        raise LookupError("Unexpected worker identity.")
    return await asyncssh.connect(info["host"], info["port"], username=info["username"],
                                  client_keys=[(key, asyncssh.import_certificate(info["certificate"]))],
                                  known_hosts=([], [asyncssh.import_public_key(info["hostTrust"]["publicKey"])], []),
                                  agent_path=None, config=None, login_timeout=30, connect_timeout=35)


class Session:
    def __init__(self):
        self.conn = self.process = None
        self.lock = asyncio.Lock()

    async def call(self, op, **data):
        async with self.lock:
            try:
                if self.conn is None:
                    self.conn = await connect()
                async with asyncio.timeout(750):
                    if self.process is None:
                        self.process = await self.conn.create_process(
                            "cd /data/home/.tl-worker && exec .venv/bin/python -u -m app.worker")
                    self.process.stdin.write(json.dumps([op, data]) + "\n")
                    await self.process.stdin.drain()
                    line = await self.process.stdout.readline()
                    if not line:
                        raise LookupError("Worker disconnected. Check job state before retrying.")
                    reply = json.loads(line)
            except BaseException:
                self.disconnect()
                raise
            if "error" in reply:
                raise LookupError(reply["error"])
            return reply["value"]

    def disconnect(self):
        if self.conn:
            self.conn.close()
        self.process = self.conn = None

    async def close(self):
        try:
            if self.process:
                async with asyncio.timeout(40):
                    result = await self.call("close")
                    await self.process.wait_closed()
                    return result
        except Exception:
            return ""
        finally:
            self.disconnect()
        return ""


async def once(op, **data):
    session = Session()
    try:
        return await session.call(op, **data)
    finally:
        await session.close()
