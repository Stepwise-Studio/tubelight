# Recovery inventory and synthetic restore drill

Run from the repository root with Python 3.11+ and Docker. The pgvector image must be available locally or downloadable. No project environment, account or live backend is needed.

```sh
docker pull pgvector/pgvector:pg17
python3 agent-service/scripts/restore_drill.py
```

A successful run prints JSON with two owners, four files, a matching restore and detected corruption. The table count evolves with migrations. Failure exits nonzero. The script creates a disposable network-isolated PostgreSQL container without host mounts or published ports. It uses an OS temporary directory for synthetic file bytes, then removes both resources on normal exit or a handled error. A forced termination may leave a container or temporary directory. Inspect the specific drill resources before manual cleanup.

## What was exercised

The drill applies the repository's SQL migrations with minimal substitutes for Supabase schemas and the authenticated role. It loads the memory DDL directly from the source without importing the service. Two owners each have a teammate, thread, message, waiting run, pending approval, scheduled rule, episode, entity, revised fact with evidence, and identically named but distinct Vault and attachment files.

A PostgreSQL custom-format dump is restored to an empty database on the same disposable cluster. File bytes are archived and extracted separately. Checks compare sorted row counts and SHA-256 digests for every table in the public, auth, storage and langgraph schemas. Both databases must pass owner-filtered message reads, a synthetic vector nearest-neighbor query and file hash validation. A deliberate restored-file corruption must fail validation.

**Scope limits.** The two databases share the cluster role and PostgreSQL version. The test uses a synthetic owner session setting, fixed vectors and a fixture file manifest. It does not prove real Supabase Auth, Storage, realtime, LangGraph checkpoint resume, production Vault metadata, encryption-key recovery, live model recall, provider reconnection, desktop storage migration, restore under concurrent writes or cross-version compatibility. It never connects to a user database. This is a release check, not a production backup utility.

## Inventory for a real deployment

Resolve effective paths from the running configuration. Store an inventory with release version, schema versions, object counts, encrypted backup location and recovery owner. Never put credentials or personal content in a support report.

| State | Authoritative source | Recovery requirement |
| --- | --- | --- |
| Accounts, ownership and access | Supabase Auth and public tables in [migrations](../supabase/migrations/) | Preserve user IDs, relationships, policies and role grants. Plan reauthentication where sessions cannot transfer. |
| Conversation, approvals and work | Public messages, runs, approvals, activity, events, event rules, projects and teammates | Match IDs, statuses and parent links. Reconcile pending side effects before allowing workers to resume. |
| Checkpoints, user settings and tasks | LangGraph schema, including checkpoint and store tables managed by [memory.py](../agent-service/app/memory.py) | Keep schema versions and all store namespaces together, including Vault metadata, preferences, automation state and file references. In-memory mode cannot supply a durable snapshot. |
| Memory and provenance | LangGraph memory tables managed by [mem.py](../agent-service/app/mem.py) | Preserve entities, aliases, episodes, facts, source links and embeddings with their model metadata. Verify current and historical facts. |
| Chat attachments | Private Supabase attachments bucket and message metadata | Export actual object bytes and paths separately from database metadata. Verify owner prefixes and hashes. |
| Vault | [vault.py](../agent-service/app/vault.py) reads VAULT_DIR or a sibling of WORKSPACES_DIR, defaulting to relative data/vault | Copy originals, thumbnails and document previews with corresponding metadata. Restore file ownership and verify viewer access. |
| Credentials and integrations | Deployment secret manager, provider configuration and the secrets/passwords.key file beside the configured workspaces directory | Back up necessary keys separately under encryption. Verify decryption offline. Reconnect or rotate external grants deliberately. |
| Browser and computer state | Browser profile directory beside workspaces, paired runners and source folders on each computer | Decide explicitly whether to retain sensitive browser profiles or require sign-in again. Preserve source folders independently. One-way sync is not a backup. |
| Device-local state | Each device's queued messages, offline lists, calendars and alarms | Drain queues where possible and document unsynced state. A server snapshot alone cannot recover it. |
| Temporary work | Per-run directories, browser screenshots, model caches and logs | Finish or quarantine active work before snapshot. Exclude regenerable caches and transient screenshots. Preserve any unique user edits separately. |

## Operator rehearsal before any real cutover

1. Use a disposable target and establish the approved recovery point, retention policy and tolerated downtime. Record source versions and confirm space for source, archive and restored copy.
2. Pause writers, schedules, sync, device dispatch and external callbacks. Drain or record in-flight work. Keep the source intact. Capture consistent database, object and key snapshots with a shared manifest. Encrypt backups and store keys separately.
3. Restore required roles, extensions and identity mappings first, followed by schema and rows, blobs, permissions and key material. Keep outbound tools and all workers disabled. Verify hashes, two-owner isolation, representative downloads, profile history, task counts and checkpoint resume.
4. Reconcile outstanding external actions against receipts. Run a read-only client smoke test. Enable a single scheduler only after confirming the old one remains stopped. Record elapsed restore time and any missing state.
5. On mismatch, keep both targets read-only. Before new writes, reconnect to the unchanged source and resume only its workers. After new writes, reconcile the delta before switching. Never let two schedulers replay the same work.

## Interrupted Vault publication

The service creates a private `<item-id>.pending` marker before moving the
upload into the owner directory. A lost write response triggers a lookup of
the same owner and item. An acknowledged write or confirmed record clears
the marker without issuing a second insert.

At startup the background owner checks remaining markers. A matching regular
file and metadata size clear a stale marker. A marker without either bytes or
metadata is removed. Any other mismatch is retained and counted in the log.
The check does not validate the contents of equal-size files.

For an unresolved item, stop writers and preserve the volume first. Compare
the owner, item ID, byte count and a trusted source hash with the matching
Vault store entry. If only bytes exist, the service cannot infer the intended
folder or sharing settings. Keep those bytes private until the owner confirms
the destination. If only metadata exists, restore the original bytes from the
matching backup. Never promote an unconfirmed file to the Vault root, where
it could become visible to agents. Restart the background owner and check
the unresolved count again.

## Hosted Linux cutover and manual fallback

The hosted launcher uses the existing Supabase database. It does not migrate the
installation to the portable database. Run one active installation at a time.
The standby's local files become stale as soon as the primary accepts writes.

- Keep the release, virtual environment, private hosted.env, data directory,
  tunnel.yml and tunnel credentials under the installation root. Install
  `deploy/start-hosted.sh` and `deploy/resume-hosted.sh` from agent-service as
  `bin/start-hosted` and `bin/resume-hosted`, alongside the cloudflared binary.
  Protect credentials and backups with owner-only access.
- After a sandbox reboot, confirm the other worker is stopped. Run
  `/root/tubelight/bin/resume-hosted` on the designated primary. It checks
  the stored instance ID and database health before launching the tunnel.
  Verify tunnel connectivity and the public health and session endpoints
  separately. A running process alone does not establish public reachability.
- For planned rollback, pause clients, drain active work and stop the cloud
  connector and API. Set BACKGROUND=0 on the retired node. Preserve both
  installations before transferring changes. Restore the latest Vault,
  workspaces, repos, faces and matching password key to the home data volume,
  preserving ownership. Compare file hashes. Keep the home browser profile
  local. If the primary is unavailable, reconcile unsynced files from a verified
  backup before enabling writes. Never start a second scheduler to test failover.
- Verify the standby release supports the current schema, then start the
  home container and check its loopback health, installation ID and scheduler
  lock. Point only the API hostname's proxied CNAME back at the original tunnel.
  Verify an authenticated client read and check for errors during propagation.
  Do not undo additive database migrations as part of a routing rollback.

### Optional InstaBox execution worker

Keep the API, scheduler, database and notification credentials on the primary
installation. Use a dedicated machine with Docker, Bash and uv. From
`agent-service/`, upload the following tree to `/data/home/.tl-worker/` over
the provider's authenticated SSH connection, preserving relative paths.

```text
app/{__init__,config,sandbox,browser,worker,instabox}.py
browser/Dockerfile
sandbox/Dockerfile
deploy/{instabox-setup.sh,squid.conf}
```

Run `bash deploy/instabox-setup.sh` there. It builds both images, checks the
internal networks and starts the shared egress proxy. Never publish Docker or
Chromium debugging ports. Set `TL_INSTABOX_MACHINE` (machine ID) and
`TL_INSTABOX_KEY` in the API's private environment only. Protect the key as
machine administration access. Run `python -m scripts.worker_check` in the
API environment before restarting the service. This explicitly wakes the VM
and checks Node isolation, workspace resume, proxy access and browser policy.
Normal health checks report configuration without waking the machine.

Worker data lives under `.tl-worker/data`. Profiles start fresh. Back up this
directory separately with the worker idle. An API backup alone cannot restore
those files. Agent runs can wait through provider cooldowns before dispatch.
That wait is process-local. Inspect interrupted jobs before retrying because
a lost connection does not prove the command failed. There is no automatic
replay or failover to the home machine. To revert, drain jobs, stop the primary,
reconcile files and restore the previous environment and release together.
Keep exactly one scheduler active.
