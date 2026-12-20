"""Generate a private configuration once. Keep it with the matching data backup."""
import base64
import getpass
import json
import os
from pathlib import Path
import secrets
import uuid


def generate(path, issuer, endpoint, client, secret, subject, public_client=""):
    owner = str(uuid.uuid4())
    values = {
        "TL_OWNER": owner, "TL_INSTANCE_ID": str(uuid.uuid4()),
        "TL_OAUTH_ISSUER": issuer, "TL_OAUTH_INTROSPECTION_URL": endpoint,
        "TL_OAUTH_CLIENT_ID": client, "TL_OAUTH_CLIENT_SECRET": secret,
        "TL_OAUTH_OWNERS": json.dumps({subject: owner}),
        "ATTACHMENT_LINK_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        **{key: secrets.token_hex(32) for key in (
            "TL_ADMIN_PASSWORD", "TL_RECORDS_PASSWORD", "TL_MEMORY_PASSWORD", "TL_LINK_SECRET")},
    }
    if public_client:
        if (public_client in (client, secret) or len(public_client) > 255
                or not public_client.isprintable() or any(c.isspace() for c in public_client)):
            raise ValueError("Use a separate public client ID")
        values["TL_OAUTH_PUBLIC_CLIENT_ID"] = public_client
    if not subject or not all(values.values()) or any(any(c in s for c in "'\r\n") for s in values.values()):
        raise ValueError("Use nonempty, single-line settings without single quotes")
    if not all(url.startswith("https://") for url in (issuer, endpoint)):
        raise ValueError("Use HTTPS for both provider URLs")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        for name, value in values.items():
            print(f"{name}='{value}'", file=out)


if __name__ == "__main__":
    generate(Path(__file__).with_name(".env"), input("Issuer URL: ").strip(),
             input("Introspection URL: ").strip(), input("Confidential client ID: ").strip(),
             getpass.getpass("Confidential client secret: "), input("Owner subject (sub): ").strip(),
             input("Android public client ID (optional): ").strip())
