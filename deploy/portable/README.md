# Portable server preview

This profile is for testing on a separate machine or disposable installation. The Android companion supports hosted sign-in and portable OAuth with a separate public client. Use the standalone desktop profile for private single-device use.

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

The default profile has no model key. Set OPENROUTER_API_KEY explicitly before using cloud inference. Set TL_TIMEZONE to an IANA zone for the installation. External attachment transfers require ATTACHMENT_PUBLIC_ORIGIN pointing to the reachable HTTPS service. Browser control and Docker execution are outside this preview.

### Optional mobile notifications

Upgrade the API before the companion. Portable push defaults off. To opt in, set
`TL_PORTABLE_PUSH=1` in Compose and build the companion with
`EXPO_PUBLIC_PORTABLE_PUSH=1`. Enable notifications in Profile. Delivery sends
device tokens and notification payloads to Expo or Firebase. Configure delivery
credentials separately on the destination. For direct Android delivery supply
`TL_FCM_SERVICE_ACCOUNT_B64` to Compose from a private secret store. Its value
is the base64-encoded Firebase service account JSON for the signed app’s project.
Base64 provides no secrecy. Keep it out of client builds and logs. If stored in
the installation .env, it also travels in the cold backup. After restore, turn notifications off
and back on while online to renew registration. The recovery test uses synthetic
tokens and verifies registration only.

## Stopping

Run `docker compose down` to stop the services and retain volumes. Never use volume deletion as an upgrade procedure. Importing existing hosted data, turnkey owner provisioning, signed-device validation and resumable realtime delivery remain release gates.

## Test Keycloak session revocation

From the repository root, with OpenSSL, Docker Compose v2 and the agent-service
Python environment installed, run

```sh
agent-service/.venv/bin/python deploy/portable/keycloak_check.py
```

The check creates a separate Compose project with temporary PostgreSQL storage,
a TLS certificate and a Keycloak realm. It signs the same fixture owner in twice,
loads the workspace with both tokens, logs out one session and requires an immediate
401 for that token while the other session still works. It also interrupts checkpoint
access, verifies that a rejected project write left no row, then retries after
recovery. Two owners upload distinct files with the same name and are denied
access to one another’s link creation endpoint for those files. Fresh installs
create a private attachment directory. Verified restores require the existing
directory and reject a missing or symlinked root. The check removes the project and
its volumes on exit. Docker may retain downloaded images and build cache.

The realm permits direct password grants only to automate the disposable test.
Do not import this realm into a deployment. The check also exercises a separate
public client through authorization code exchange, refresh and refresh-token
revocation. It does not drive the Android browser.

### Recovery codes

The test realm forces Keycloak’s recovery code form after the password so
automated checks cannot accidentally bypass it. The first sign-in enrolls the
owner and creates a project. Two fresh browser sessions then use consecutive
codes. The second session first tries the consumed code and must stay at the
challenge. Both successful logins must see the original owner, project and
project thread. Codes stay in the disposable test process and realm.

For a real installation, keep your normal second factor. Configure Keycloak
to offer recovery codes as an alternative to that factor and enroll the owner
before losing access. Keep the codes offline, separate from the device and
database backup. Test in a private browser while retaining an existing session.
After losing a device, revoke its sessions, replace the lost factor and generate
a fresh set of codes. These codes replace a missing second factor. A forgotten
password still requires the identity provider’s password reset procedure.

### Android setup

For Android, register a separate public client with standard flow enabled,
PKCE S256 required and the exact redirect URI `tubelight://oidc`. Allow the
`openid tubelight` scopes. Enter its ID at the Android prompt in setup.py.
Keep the confidential client secret on the server. The issuer and its discovery,
authorization, token and revocation endpoints must share an HTTPS origin.

On the phone choose **Use another server**, enter the HTTPS service address,
confirm the installation and choose **Sign in with your server**. Verify that
the expected workspace loads, reopen the app and sign out. Check the other
device still has access. Offline sign-out clears local credentials but cannot
guarantee remote revocation. Revoke the session in Keycloak if needed.

For a custom Keycloak realm, ensure the subject and audience protocol mappers
include their claims in introspection. The fixture explicitly adds both to the
default `tubelight` client scope. An active token without `sub` is rejected.

## Populated migration rehearsal

Run `agent-service/.venv/bin/python deploy/portable/migration_check.py` from the repository root with Docker and the service dependencies installed. The check creates disposable source and destination databases, imports synthetic rows inside a transaction, replays bootstrap, compares full rows, and transfers owner-scoped files between separate directories with digest verification. The destination must have no hosted auth, storage or realtime schemas.

This fixture uses a fixed table list and synthetic bytes. It does not accept user backups or connection strings. A production migration still needs a quiesced export, capacity checks, complete object inventory, identity mapping, rollback verification and an independent operator.

### Rehearse a records import

Use two isolated PostgreSQL databases. Restore a quiesced source snapshot to the
first and keep its credentials read-only. Bootstrap the second with the existing
owner UUID and all nine portable migrations, including the memory schema. Keep its
API and workers stopped. Use an empty disposable target with only the bootstrap
profile. Give the staging connection ownership of the tables so it can suspend
the four application triggers during import. Foreign keys stay enabled.

For a new staging installation, prepare a private JSON object mapping each
verified provider subject to its existing profile UUID. Review the assignments
independently. The verifier can check coverage but cannot detect two valid
subjects assigned to each other's profiles. Run the following in a separate
checkout without an existing deployment configuration.

```sh
cd deploy/portable
python3 setup.py --restore-map /private/owners.json
docker compose up -d db
docker compose run --rm migrate
```

Enter the bootstrap owner's subject when prompted. This creates a new installation
ID and credentials while preserving profile IDs. For disaster recovery of the
same installation, restore the matching protected configuration instead. Do not
start the full stack to initialize memory tables. Run the transfer commands from
a trusted environment with private database access.

Set `TL_SOURCE_DSN` and `TL_STAGING_DSN` through private environment settings,
preferably pointing to libpq service entries. Keep passwords out of command
history. Set `TL_OWNER` to the original profile UUID, not the OIDC subject.
Run from the repository root.

```sh
umask 077
inventory=$(mktemp)
agent-service/.venv/bin/python deploy/portable/records.py --owner "$TL_OWNER" --inspect-only > "$inventory"
cat "$inventory"
free_kib=$(cd deploy/portable && docker compose exec -T db df -Pk /var/lib/postgresql/data | awk 'NR==2 {print $4}')
agent-service/.venv/bin/python deploy/portable/records.py --owner "$TL_OWNER" --free-kib "$free_kib"
```

Inspection checks schemas and the empty target, then reports relation sizes and
nonempty public and langgraph tables outside the allowlist. Review those tables
before copying. The import requires a fresh measurement from the staging volume
for both dry run and commit. Repeat the measurement immediately before each.
The estimate budgets three times the source relation sizes including indexes
plus 64 MiB for overhead. It cannot reserve space or bound WAL growth. Check
separate WAL or temporary volumes independently. Attachment transfer checks its
own destination. If using a remote database, measure its actual PGDATA filesystem.

The default run streams a consistent read-only snapshot, compares the 16
supported tables by sorted row digests, then rolls back. For legacy layouts
inspection reports `normalized_tables`. Missing trailing `dispatch_pending` becomes
false and missing `dispatch_claim` and `resume_action` become null. No historical
action is queued. The same projection is used to audit the restored snapshot.
Investigate `waiting_without_pending_decision` before cutover. Compare each
waiting run with owner-scoped decisions and action receipts. Do not retry
external work just to clear a stalled run. Other schema differences,
unexpected owners in linked records, invalid attachment paths and a populated
destination abort the transfer. Allow disk space for PostgreSQL sorts and WAL.
Keep the export frozen. Record a disposition for each excluded table, including
where to recover its data or how to re-enroll devices. After reviewing the dry
run, repeat it with `--commit-staging --reviewed-inventory "$inventory"`.
Staging refuses unresolved waiting runs and requires matching reviewed table
names and row counts for nonempty exclusions. Counts cannot detect edits that
preserve row totals. The activation audit still requires its own review. For a retry, provision another empty staging database.

The allowlist in `records.py` covers core workspace, conversation, approval,
event and memory records. Inventory all other tables separately. Device
pairings, push tokens, checkpoints, auth identities, object bytes and secrets
are outside the transfer. Reconcile owner mappings, pending runs, automations
and every attachment before starting workers. Never point the staging command
at a live installation. Preserve the original installation for rollback.

### One-client migration rehearsal

1. Keep the original installation available for rollback. Pause writers, scheduled
   work and clients. Resolve pending actions against receipts before freezing.
   Store the database archive, object export and private configuration separately.
   Confirm an isolated restore can read excluded tables before importing records.
2. Record each excluded table’s disposition and owner. Inventory the issuer,
   OAuth client, signing keys, Vault encryption key, push and model credentials by
   reference only. Recover the matching keys from protected storage and check a
   known encrypted entry. A database dump alone cannot restore external secrets.
3. Complete the attachment and activation checks below. Use one signed test phone.
   Drain its old outbox before switching. Confirm the installation ID, sign in,
   compare the original profile, history and attachment bytes, and verify that
   another account cannot read them. Keep other clients and automation paused.
4. Register notifications and verify a harmless test arrives exactly once.
   Disable notifications and sign out while online. Stop the target before
   restoring the original address. Reconnect to the original installation,
   check history again and verify that no queued writes crossed installations.
   Reconcile any writes on the target before resuming service.

Record the release, installation IDs, operator, time and results in a private
change log. Keep tokens, keys and message contents out of that log.

### Transfer a frozen attachment export

Run from `agent-service` with Python 3.10 or newer. Stop writes first. Export the
entire attachments bucket to an ordinary directory with one subdirectory per
owner UUID. Export `select id from public.profiles order by id` as plain text,
one UUID per line without headers. Use the same snapshot for both exports.
Keep this list and the manifest private and outside the source directory.

Use an exclusively controlled destination parent on the target filesystem.
The final directory must be absent. Run as the account that will read the
objects. These example paths assume a private scratch directory.

```sh
python3 -m tubelight_storage.transfer inventory ./export ./objects.json --owners ./owners.txt
python3 -m tubelight_storage.transfer copy ./export ./objects.json --owners ./owners.txt --destination ./restored
python3 -m tubelight_storage.transfer verify ./restored ./objects.json --owners ./owners.txt
```

Compare the inventory with the original storage provider's object listing before
copying. A manifest made from an incomplete export cannot detect objects missing
before that export. Keep a trusted copy of the manifest. The copy command checks
available space against payload bytes, streams files into a private sibling
directory, verifies every size and SHA-256 digest and renames the directory on
success. Allow extra space for filesystem overhead. Links, unknown owners,
empty manifests and existing destinations fail closed. After a hard stop,
inspect any leftover `.tl-stage-*` directory and rerun with a fresh target.

Keep the original snapshot until the database and object references have been
reconciled and a restore has passed. This tool stages attachments only. It does
not switch a running service, import database rows or move Vault secrets.

### Verify the staged restore

With the same frozen source and staging DSNs, set `TL_OAUTH_ISSUER` to the exact
HTTPS issuer configured for the target. Set `TL_OAUTH_OWNERS` to the
reviewed JSON mapping actually configured for the target. From the repository
root run the read-only check against the staged files and trusted manifest.

```sh
agent-service/.venv/bin/python deploy/portable/verify_restore.py \
  --attachments /private/restored --manifest /private/objects.json
```

| Exit | Meaning |
| --- | --- |
| 0 | Supported records and objects match and no review items were detected. |
| 1 | Verification failed. Keep staging offline and inspect the inputs. |
| 2 | Integrity checks passed but manual review is required. Keep workers stopped. |

The JSON report counts pending approvals, unfinished runs, queued dispatches,
queued decisions and enabled rules. It lists populated source tables outside
the transfer in the public and langgraph schemas and counts objects absent
from message references. Those files may belong to other features. Preserve
them until reviewed. The verifier never launches workers, resolves approvals,
changes account assignments or removes files.

### Release the restore hold

New configurations made with `--restore-map` start on hold. Committing an
import also sets the hold in the same database transaction. The portable
container checks the database before launching the API or background workers.
Repeated bootstrap runs leave the hold intact. Existing installations upgrading
from versions before migration 8 default to fresh unless explicitly marked
with `TL_RESTORE_PENDING=1` before migration 8. For older unverified imports,
repeat the restore on a fresh staging database.

A successful read-only check leaves the hold intact. Resolve pending work on
the source installation and disable schedules before taking the frozen snapshot.
If the report shows unfinished runs, queued work, pending approvals or enabled
rules, take a new quiescent snapshot and repeat staging. Never discard pending
decisions just to clear the check.

If only excluded tables or files outside message references need review, inspect
their contents and preserve anything needed separately. The report supplies a
`review_id` tied to the transferred records, owner mapping, manifest and reported
counts. It does not hash the contents of excluded tables. Keep the source frozen.
Supply `--reviewed "$REVIEW_ID"` alongside `--activate` only after that review.
For a clean report, run the following without a review ID.

```sh
agent-service/.venv/bin/python deploy/portable/verify_restore.py \
  --attachments /private/restored --manifest /private/objects.json --activate
```

Activation repeats the checks and records the verified owner mapping in the
database. Use the actual attachment directory mounted by the API. Keep it
unchanged between verification and startup. Check that the report includes
`"activated": true` before starting Compose. A changed issuer or subject mapping blocks
startup. Verify provider login and retain the rollback snapshot. Fresh installs
without imported data need no activation.

## Cold backup and rollback for the portable installation

Use this for the standard Compose layout on the same CPU architecture with the
same release and pinned PostgreSQL image. For a hosted export use the records
migration above. The backup includes both named volumes and the private settings
file. PostgreSQL roles, checkpoints, pending work and memory travel with the
database. Vault, attachments and workspaces travel with the data volume.
External identity provider state, host configuration, external secret stores and
files mounted outside those volumes need separate backups.

**Treat the entire directory as a credential.** Use an encrypted local filesystem
with enough free space for the uncompressed volumes and a second restored copy.
The archive is plaintext. Keep the manifest digest separately in trusted storage.
Checksums detect corruption but cannot authenticate a replacement archive.
Only restore trusted backups. Never commit these files.

Run from this directory with Python 3.11 or later. Set PROJECT to the original
Compose project name from `docker compose ls`. Use the exact effective settings
file, including owner mappings and signing keys. Remove environment overrides.
Drain requests, pause external triggers, reconcile pending actions, prevent
automatic restarts and keep all writers stopped during the copy. Leave the
stopped containers available so the tool can identify their actual mounts.

```sh
export PROJECT=portable
export SNAPSHOT=/private/tubelight-snapshot
export RECOVERED=/private/tubelight-recovered
docker compose -p "$PROJECT" stop api records db
python3 cold_backup.py backup "$PROJECT" .env "$SNAPSHOT"
sha256sum "$SNAPSHOT/manifest.json"
```

Transfer the snapshot privately. Verify the trusted manifest digest before
restoring. Use a new output directory. The tool verifies each file before
creating new Docker volumes and compares extracted files with their archives.
It leaves the original volumes untouched. The generated override selects the
new external volumes. Keep using that override for the restored installation.

```sh
python3 cold_backup.py restore "$PROJECT" "$SNAPSHOT" "$RECOVERED"
docker compose -p "$PROJECT" --env-file "$RECOVERED/.env" -f compose.yaml \
  -f "$RECOVERED/restore.yaml" up -d --force-recreate --wait api
```

Keep the old host offline. The scheduler lock protects one database only.
Startup may resume queued work. Keep outbound integrations isolated during
validation. Sign in with one client, verify owner identity, pending approvals,
memory, Vault downloads and attachment bytes before admitting other clients.
Revoke old identity sessions and reauthenticate after a trust change. Remove
stale runner pairings and push registrations and enroll those devices again.
A physical backup preserves those records and restoring it can revive old grants.

To roll back before accepting new writes, stop the recovered stack, then start
the original project with its original settings and volumes. If either side
accepted new work, reconcile the differences before switching. Never use
`down -v` to switch installations.

```sh
docker compose -p "$PROJECT" --env-file "$RECOVERED/.env" -f compose.yaml \
  -f "$RECOVERED/restore.yaml" stop api records db
docker compose -p "$PROJECT" up -d --force-recreate --wait api
```


## Synthetic recovery across runners

The recovery-source and recovery-target CI jobs use separate hosted runners.
The first freezes a disposable database, files and the test realm after one
recovery code has been consumed. The second starts fresh containers, generates
a new TLS certificate, restores the test identity database, rejects the consumed
code, signs in with the next code and replaces the old pairing. It verifies the
original owner and project through the public mobile OAuth client.

The one-day artifact contains generated fixture credentials. It is disposable
test data and must never be used for an actual installation. These test modes
remove their Compose projects on exit. Never supply a real backup. Production
identity providers need their own supported database backup and recovery process.
The embedded H2 database used here belongs only to the temporary test realm.

### Model access

Use the private setup-generated .env file. Without a provider key the service
continues to serve stored conversations. The portable defaults use OpenRouter
for chat and extraction. For another deployment, configure both TL_CHAT_MODEL
and TL_EXTRACTION_MODEL with fully qualified IDs. Add only the corresponding
owner key (OPENROUTER_API_KEY, TL_GROQ_API_KEY, TL_GEMINI_API_KEY or
TL_MISTRAL_API_KEY). API keys may enable billing. Set spending limits at the
provider before using a metered account. Never include keys in an app build.

Unknown tool and JSON capabilities are blocked. TL_TOOL_MODELS and
TL_JSON_MODELS override the respective defaults with comma-separated IDs
verified by the operator. Voice requires Gemini credentials and a compatible
live deployment. TL_MODEL_FALLBACKS defaults to empty. Listing a fallback
permits sending it conversation data. TL_MODEL_RPM defaults to 10 per provider.
TL_MODEL_TPM defaults to 30000 for each OpenRouter model. Recreate the API
container after changing settings. See [provider policy](../../docs/PROVIDERS.md).
