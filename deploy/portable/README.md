# Portable server preview

This profile is for testing on a separate machine or disposable installation. The current Android sign-in flow still uses Supabase. Use the standalone desktop profile for private single-device use.

## Prerequisites

Install Docker Compose v2 and Python 3. Configure an OAuth provider that supports HTTPS introspection with client password authentication. The API checks active bearer tokens, exact issuer, audience (default `tubelight`), expiry, subject and the `tubelight` scope. Supply a confidential client for introspection. Only the configured owner subject maps to the initial profile. Never use email as the subject mapping.

From this directory run:

```sh
python3 setup.py
docker compose up --build -d
docker compose ps
curl -fsS http://127.0.0.1:8787/v1/instance
curl -fsS http://127.0.0.1:8787/health
```

Setup writes a private .env once. Preserve it alongside the database and data volumes in protected backups. The installation UUID and owner UUID must survive upgrades. Regenerating credentials against an existing installation will break access. The migration job initializes an empty database and checks the configured owner on subsequent starts. PostgREST accepts requests on an internal Unix socket. Only the API binds a host port, on loopback. For a shared installation configure HTTPS termination and set TL_PUBLIC_URL. Keep the database and socket private.

The default profile has no model key. Set OPENROUTER_API_KEY explicitly before using cloud inference. Set TL_TIMEZONE to an IANA zone for the installation. External attachment transfers require ATTACHMENT_PUBLIC_ORIGIN pointing to the reachable HTTPS service. Browser control, Docker execution and mobile push are outside this preview.

## Stopping

Run `docker compose down` to stop the services and retain volumes. Never use volume deletion as an upgrade procedure. Importing existing hosted data, turnkey owner provisioning, mobile OAuth login and resumable realtime delivery remain release gates.
