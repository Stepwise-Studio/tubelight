"""Standalone wheel check with a caller-owned record store and key."""
import asyncio
from cryptography.fernet import Fernet
from tubelight_secrets import API_VERSION, Credentials, Reference


class Local:
    def __init__(self):
        self.rows = {}

    async def read(self, ref):
        return self.rows.get(ref)

    async def put(self, ref, record):
        self.rows[ref] = record

    async def delete(self, ref):
        self.rows.pop(ref, None)

    async def listing(self, owner):
        return [row for ref, row in self.rows.items() if ref.owner == owner]


async def main():
    assert API_VERSION == 1
    records = Local()
    key = Fernet(Fernet.generate_key())
    store = Credentials(records, lambda create: key)
    ref = Reference("demo", "example.test")

    async def consumer():
        return await store.resolve(ref)

    for value in ("first-fixture", "rotated-fixture"):
        await store.rotate(ref, "demo-user", value)
        assert await consumer() == ("demo-user", value)
        assert value not in str(records.rows)
        assert "secret" not in (await store.sites(ref.owner))[0]
    assert await store.resolve(Reference("other", ref.site)) is None
    await store.forget(ref)
    assert await consumer() is None
    print("PASS isolated credential rotation, listing, owner separation and deletion")


if __name__ == "__main__":
    asyncio.run(main())
