from unittest.mock import AsyncMock, Mock

from cryptography.fernet import Fernet

from tubelight_secrets import API_VERSION, Credentials, Reference


async def test_stable_reference_and_read_only_resolution():
    records = AsyncMock()
    box = Fernet(Fernet.generate_key())
    store = Credentials(records, lambda create: box)
    ref = Reference("one", "demo.test")
    assert API_VERSION == 1
    for value in ("fixture-old", "fixture-new"):
        await store.rotate(ref, "demo", value)
        row = records.put.await_args.args[1]
        assert value not in str(row)
        records.read.return_value = row
        records.listing.return_value = [{**row, "private": "hidden"}]
        assert await store.resolve(ref) == ("demo", value)
        assert set((await store.sites("one"))[0]) == {"site", "username", "saved_at", "used_at"}
    assert records.put.await_count == 2


async def test_disable_preserves_data_and_blocks_capture(api, env, tmp_path, monkeypatch):
    from app import browser, passwords
    from tests.conftest import OWNER
    monkeypatch.setattr(passwords, "KEY", tmp_path / "key")
    monkeypatch.setattr(passwords, "_fernet", [])
    await passwords.save(OWNER, "a.test", "user", "old")
    passwords.allow(OWNER, "a.test")
    await passwords.save(OWNER, "a.test", "user", "new")
    assert not passwords.allowed(OWNER, "a.test")
    assert await passwords.get("other", "a.test") is None
    monkeypatch.setenv("TL_SAVED_LOGINS", "0")
    tab = Mock(captured={"secret": "old"}, cdp=AsyncMock())
    await browser._capture(tab)
    assert not tab.captured
    tab.cdp.assert_not_called()
    hint = browser.text({"login": True, "snapshot": 1, "elements": [], "title": "", "url": "https://a.test"})
    assert "browser_fill_login" not in hint and "browser_signin" in hint
    assert (await api.delete("/browser/passwords/a.test")).status_code == 404
    assert await passwords.get(OWNER, "a.test") is None
    assert not await passwords.sites(OWNER)
    monkeypatch.setenv("TL_SAVED_LOGINS", "1")
    assert await passwords.get(OWNER, "a.test") == ("user", "new")
    assert (await passwords.sites(OWNER))[0]["used_at"]
