"""Owner-scoped credential references. Only trusted adapters should resolve them."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Protocol

from cryptography.fernet import Fernet


API_VERSION = 1


@dataclass(frozen=True)
class Reference:
    owner: str
    site: str

    def __post_init__(self):
        if not self.owner.strip() or not self.site.strip():
            raise ValueError("Both owner and site are required")


class Records(Protocol):
    async def read(self, ref: Reference) -> dict | None: ...
    async def put(self, ref: Reference, record: dict) -> None: ...
    async def delete(self, ref: Reference) -> None: ...
    async def listing(self, owner: str) -> list[dict]: ...


class Credentials:
    def __init__(self, records: Records, cipher: Callable[[bool], Fernet],
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.records = records
        self.cipher = cipher
        self.now = now

    async def rotate(self, ref: Reference, username: str, secret: str) -> None:
        sealed = self.cipher(True).encrypt(secret.encode()).decode()
        await self.records.put(ref, {"site": ref.site, "username": username, "secret": sealed,
                                     "saved_at": self.now().isoformat(), "used_at": ""})

    async def resolve(self, ref: Reference) -> tuple[str, str] | None:
        row = await self.records.read(ref)
        if row is None:
            return None
        # Never write a snapshot back after a read. Rotation or deletion can race decryption.
        value = self.cipher(False).decrypt(row["secret"].encode()).decode()
        return row["username"], value

    async def sites(self, owner: str) -> list[dict]:
        fields = ("site", "username", "saved_at", "used_at")
        return sorted(({key: row.get(key, "") for key in fields}
                       for row in await self.records.listing(owner)), key=lambda item: item["site"])

    async def forget(self, ref: Reference) -> None:
        await self.records.delete(ref)
