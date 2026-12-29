"""Opt-in synthetic end-to-end smoke test for a configured InstaBox worker."""
import asyncio
import os
from pathlib import Path
import tempfile
from uuid import uuid4


async def exercise():
    from app import browser, instabox, sandbox

    if not instabox.enabled():
        raise RuntimeError("Configure TL_INSTABOX_MACHINE and TL_INSTABOX_KEY")
    run, teammate, owner = (str(uuid4()) for _ in range(3))
    box = sandbox.Sandbox(run, teammate, None, owner)
    try:
        await box.write_file("nested/test.js", "console.log(42)")
        assert await box.read_file("nested/test.js") == "console.log(42)"
        assert "blocked" in await box.run_shell("git push")
        result = await box.run_shell("node nested/test.js && test $(id -u) != 0 && test ! -S /var/run/docker.sock")
        assert result.startswith("42") and "[exit code 0]" in result, result
        assert "[exit code 0]" in await box.run_shell("curl -fsS --max-time 15 https://example.org >/dev/null")
        await box.close()
        box = sandbox.Sandbox(run, teammate, None, owner)
        assert await box.read_file("nested/test.js") == "console.log(42)"
        print("PASS: isolated Node job, file round trip, proxy and workspace resume", flush=True)
    finally:
        await box.close()
        await sandbox.cleanup(run)
    assert not sandbox._marker(run).exists()
    try:
        tab = await browser._tab(owner)
        try:
            await browser.goto(tab, "https://example.org/")
        except PermissionError:
            pass
        else:
            raise RuntimeError("Unapproved navigation was allowed")
        browser.grant(owner, "example.org")
        result = await browser.look(owner, "https://example.org/")
        assert "Example Domain" in browser.text(result)
        print("PASS: remote Chromium navigated over private CDP", flush=True)
    finally:
        await browser.sign_out(owner)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ["WORKSPACES_DIR"] = str(Path(temp) / "workspaces")
        asyncio.run(exercise())
