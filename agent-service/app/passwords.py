"""Saved sign-ins for Tubelight's browser: so a teammate can sign the user back in when a site logs them out, without
the password ever reaching a model, a chat, a log or memory.

- Saved only by the user: they sign in themselves on the Sign in screen (or Take over in the live view), and the app
  asks "Save it to Tubelight?". The browser kept what they typed in that tab's memory for 10 minutes (`captured`).
- Kept encrypted (Fernet) in the store; the key is a file on the server's own disk, never in the database, so a copy
  of the database alone reads nothing.
- Filled by the server straight into the page (browser.fill_login), only when the tab is on that very site; the
  teammate gets "signed in" or what went wrong. Each fill asks the user first (an approval card), once per site for
  GRANT_S; runs they set up to work alone (automations, follow-ups) don't ask, like browsing itself.
"""
from datetime import UTC, datetime
import os
import time
from tubelight_secrets import Credentials, Reference

from cryptography.fernet import Fernet

from . import config

KEY = config.WORKSPACES.parent / "secrets" / "passwords.key"
GRANT_S = 20 * 60
_fernet: list[Fernet] = []
_ok: dict[tuple[str, str], float] = {}  # (owner, site) -> until: a fill they approved covers the next steps of that sign-in


def _f(create: bool) -> Fernet:
    if not _fernet:
        if create and not KEY.exists():
            KEY.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        _fernet.append(Fernet(KEY.read_bytes().strip()))
    return _fernet[0]


def enabled() -> bool:
    return config.env("TL_SAVED_LOGINS", "1") == "1"


class _Records:
    async def read(self, ref):
        from . import memory
        item = await memory.store.aget(("passwords", ref.owner), ref.site)
        if not item:
            return None
        self.version = item.value["saved_at"]
        return item.value

    async def put(self, ref, record):
        from . import memory
        await memory.store.aput(("passwords", ref.owner), ref.site, record, index=False)

    async def listing(self, owner):
        from . import memory
        rows = await memory.store.asearch(("passwords", owner), limit=500)
        uses = {i.key: i.value for i in await memory.store.asearch(("password_use", owner), limit=500)}
        return [{**item.value, "used_at": uses[item.key]["used_at"]}
                if item.key in uses and uses[item.key]["saved_at"] == item.value["saved_at"]
                else item.value for item in rows]

    async def delete(self, ref):
        from . import memory
        await memory.store.adelete(("passwords", ref.owner), ref.site)
        await memory.store.adelete(("password_use", ref.owner), ref.site)


_credentials = Credentials(_Records(), _f)


async def save(owner_id: str, site: str, username: str, secret: str) -> None:
    if not enabled():
        raise PermissionError("Saved logins are disabled")
    await _credentials.rotate(Reference(owner_id, site), username, secret)
    _ok.pop((owner_id, site), None)


async def sites(owner_id: str) -> list[dict]:
    return await _credentials.sites(owner_id) if enabled() else []


async def get(owner_id: str, site: str) -> tuple[str, str] | None:
    from . import memory
    if not enabled():
        return None
    records = _Records()
    value = await Credentials(records, _f).resolve(Reference(owner_id, site))
    if value:
        await memory.store.aput(("password_use", owner_id), site, {
            "saved_at": records.version, "used_at": datetime.now(UTC).isoformat()}, index=False)
    return value


async def forget(owner_id: str, site: str) -> None:
    if not enabled():
        raise PermissionError("Saved logins are disabled")
    await _credentials.forget(Reference(owner_id, site))
    _ok.pop((owner_id, site), None)


def allow(owner_id: str, site: str) -> None:
    _ok[(owner_id, site)] = time.time() + GRANT_S


def allowed(owner_id: str, site: str) -> bool:
    return _ok.get((owner_id, site), 0) > time.time()
