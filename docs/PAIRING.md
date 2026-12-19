# Shared-server device pairing

This router provides a short-lived, single-use pairing grant for the shared FastAPI server. It does **not** create or transfer an identity-provider credential: both the device issuing a code and the device redeeming it must already have a valid session from the configured identity provider. The authenticated owner is the same on both calls.

## API

- `POST /v1/pairing` — authenticated. Returns a cryptographically random code, pairing record ID and five-minute expiration. The raw code is returned once; only its SHA-256 digest is stored.
- `POST /v1/pairing/redeem` — authenticated. Body: `{ "code": "...", "device_id": "<uuid>", "device_name": "..." }`. Atomically consumes an unexpired, unrevoked code belonging to the authenticated owner and this server instance. A code cannot be redeemed twice or by a different owner/server. Invalid, expired, already used and wrong-owner codes all return the same 404 response.
- `DELETE /v1/pairing/{pairing_id}` — authenticated owner revokes the pairing record. This endpoint scopes by owner and server instance.

Apply `supabase/migrations/0007_device_pairings.sql` before enabling the router. Configure a stable, unique UUID in `TL_INSTANCE_ID` for every shared-server installation. Configure the existing `SUPABASE_DB_URL` and established auth mode as usual. The router never mints bearer tokens and does not use local-desktop storage or identity.

## Integration requirements

The shared server includes the router. Apply migration 0007 before configuring the instance UUID. Keep `Depends(current_user)` in place; do not expose create/redeem anonymously. The Android/client flow must authenticate with the same owner on both devices, generate a device UUID, call redeem, and retain the returned pairing ID for revocation. A successful pairing record does not yet revoke identity-provider sessions or grant new scopes; actual device-session revocation requires a provider/session integration and is not implemented here.

The PostgreSQL update is the atomic single-use gate. Expired rows may be periodically deleted after an audit/retention interval; never log raw codes or include them in analytics. Rate limiting and device-session revocation are deployment/client integration work before public exposure.
