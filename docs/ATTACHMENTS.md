# Private attachments

Existing installations keep the private Supabase `attachments` bucket. For a new file-backed installation, mount a dedicated, empty directory and set `ATTACHMENTS_DIR` to its absolute path inside the service. Only the service account should be able to read or write the mount. Use a filesystem that supports hard links. Keep the directory separate from user-editable workspaces and Vault. An unavailable mount fails closed. The service never copies to another provider on error.

The configured store applies to all attachment keys. Switching stores does not move existing objects. Before switching, stop writers, copy objects with their original owner-prefixed paths, verify counts and hashes against the source, and upgrade all clients. Keep the original store for rollback. Include attachment bytes and the matching message and profile records in backups. This feature changes storage for attachments and profile pictures only. Vault, authentication and metadata still have independent configuration.

## HTTP contract

- `POST /v1/attachments?name=...` accepts the file as a raw request body, capped at 25 MiB, with its MIME type in `Content-Type`. The authenticated account determines the owner. The server returns `path`, `name`, `mime` and `size`.
- `POST /v1/attachments/link` accepts JSON with `path` and optional `download` filename. It returns a ten-minute URL. Send the account bearer token only to the authenticated API calls. A native viewer can use the returned URL directly, including range requests. Directory links use a relative `/v1/attachments/content/…` path. Supabase links use the storage origin.
- The Android client falls back to direct Supabase Storage only for an old server's missing-route response. A failed upload, ownership check or unavailable object never triggers that fallback.

## Link handling

Treat each temporary URL as private. The service redacts attachment URLs in its Uvicorn access logger. Exclude these paths from proxy access logs, analytics and tracing too. Serve over HTTPS. Mounted-directory links use an ephemeral Fernet key by default and expire when the process restarts. For multiple workers supply the same dedicated `ATTACHMENT_LINK_KEY` from a secret manager, generated with Python's `cryptography.fernet.Fernet.generate_key()`. Rotating it invalidates existing links without affecting stored bytes. The key protects link contents only. Use encrypted storage for at-rest protection.

For an external integration that must fetch a mounted file, set `ATTACHMENT_PUBLIC_ORIGIN` to the service's reachable HTTPS origin. Leave this unset for LAN-only use. External fetch integrations then fail explicitly. Normal Android file viewing needs no public origin.

Run `.venv/bin/python -m pytest -q tests/test_blobs.py` from `agent-service` and `node --test tests/attachments.test.cjs` from `app`. They use a disposable directory, mock storage and synthetic users.
