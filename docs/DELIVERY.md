# Release readiness

Follow the [core-first delivery order](ROADMAP.md#delivery-order). The table below tracks historical phase IDs. Distribution is the final step. The next priority is model access.

Baseline at `00f89bc`. This is a source audit of the [roadmap](ROADMAP.md). New work needs its own acceptance results. The existing hosted installation and local preview demonstrate separate parts of the product. Neither establishes a portable release.

## Priority 1 progress — core acceptance complete

PR #61 merged into work/integration at 8db1319. On December 30, 2026 the
local core suite, PostgreSQL recovery and budget tests, Keycloak and migration
drills, 26 companion tests and TypeScript checks passed. The subsequent
chat timeout fix was verified on Altare through Ivy and Rex on Android.
Native browser return and account switching remain companion checks (#33).
Full release acceptance remains open (#16).

- [x] Verify keyed dispatch, cancellation, interrupted delivery and storage outage recovery in isolated tests (#46, #48).
- [x] Exercise Keycloak login, refresh, logout, individual session revocation and single-use recovery codes in a disposable installation.
- [x] Check schema compatibility and inventory excluded public and langgraph tables before record transfer. Require a staging volume measurement and check attachment capacity separately (#49).
- [x] Run portable project writes and private file transfers without hosted Supabase. Two Keycloak owners could retrieve their own same-name files and could not request links for each other’s files or delete a foreign project.
- [x] Refuse HTTP writes during checkpoint loss and resume after recovery. Verify the failed write left no record. Skip scheduler and memory cycles during outages. Require explicit volatile development mode (#50).
- [x] Verify two authenticated Vault owners with same-name files, denied foreign deletion, separate listings and byte-for-byte recovery (#52).
- [x] Rehearse a stopped portable database and data volume backup, fresh-container restore on independent volumes and rollback. Reject live backup and altered settings. Verify a pending approval, waiting run, checkpoint row, memory entity, original signed links and one scheduler lock on each active installation. Back up the restored volumes again.
- [x] Test Vault metadata failure, lost commit response, cancellation after commit and marker cleanup failure. Startup reconciles confirmed writes and preserves ambiguous bytes for [manual review](RECOVERY.md#interrupted-vault-publication).
- [x] Restore a synthetic saved password through the application’s own encrypted store and verify the other owner cannot retrieve it. Recheck after rollback.
- [x] Recreate the test identity provider from a stopped database, authenticate with the next unused code, reject replay, revoke the old pairing and redeem a replacement. The two-stage test passed locally (#54).
- [x] Separate source and target CI runners passed recovery on #56 at 73396ae.
- [x] Revoke and replace a synthetic push registration after restoring the provider. Verify isolation between owners (#57).
- [x] Exercise the fresh setup CLI in isolation, verify private settings and API-only Firebase configuration, and complete the disposable Keycloak recovery drill.
- [x] Verified APK v2 signature on the installed Android companion and one tagged silent FCM notification on CPH2805 using the hosted registration. This does not cover portable re-enrollment.
- [x] An independent agent installed a fresh archive from the README using standalone Compose v2. Migrations, health, unauthenticated rejection and stable installation ID after restart passed. The setup used a placeholder issuer. The separate authenticated rehearsal below used real Keycloak.
- [x] A temporary signed Android WebView probe on CPH2805 ran the companion's generated v1 client. It discovered hosted, switched to the restored portable instance, read the session and workspace, registered and checked the device, removed registration and rediscovered the original instance. A USB test bridge supplied the PKCE session and substituted the existing FCM token. Android recorded the distinct portable notification in the installed signed companion. The probe was uninstalled. This verifies the client contract and delivery, not the production app's native server picker or browser redirect.
- [x] Import and audit supported historical runs and approvals with missing queue columns. Detect stalled waiting runs without issuing new decisions (#55).
- [x] Rehearsed hosted migrations 0009–0012 with rollback, then committed them. Verified the approval trigger and RPC permissions, zero queued historical actions and HTTP 200 for both dispatch projections from Altare. This is a schema upgrade on the existing hosted database.
- [x] Moved the hosted API and worker to Altare with the existing database. Checked file hashes, public health, unauthorized session rejection, authenticated Android reads and a single scheduler lock with home stopped. Hosted FCM delivery passed. Home is a manual fallback. A reboot drill and portable migration remain separate.
- [x] Reject unreviewed or changed exclusion counts and unresolved waiting runs before staging. Verified rollback and reviewed import on a synthetic hosted fixture (#59).
- [x] Restore a frozen synthetic PostgreSQL dump into a third isolated cluster, verify allowlisted and excluded rows, and preserve the source during staging. Companion tests separately simulate a same-owner server switch and rollback with offline queues.
- [x] Restored a consistent hosted application snapshot into disposable PostgreSQL. Checked all 16 supported tables including 751 messages and 28 objects (six referenced by messages). Retained the excluded checkpoint, store, migration and push rows in the temporary source for review. Disabled schedules and cancelled one rejected orphan only on the isolated copy. Verified activation, Keycloak PKCE, workspace, message history and the Android switch above. Compared hashes of separately restored hosted files and private settings, exercised the encryption key offline and sent via Firebase. Destroyed the temporary copies.
- [x] Altare served the public API with one scheduler lock and home stopped. The on-demand InstaBox smoke test verified non-root Node execution, workspace reopen, restricted network access and allowed and denied Chromium navigation.

The hosted database stayed online. This rehearsal used a fixed database snapshot
and rechecked object versions, with a separate file copy. It did not migrate
production off Supabase, restore a production identity provider or simulate an
atomic shutdown of all external services. For a real move follow
[the recovery procedure](RECOVERY.md) and capture a fresh quiesced backup.

## Closure audit and Priority 2

The updated delivery order separates core acceptance from original phase exits.
The Android two-installation test (#33) and independent migration from release
artifacts (#16) remain open. The signed probe and independent source install
do not satisfy those release checks.

| Closed issues | Verification |
| --- | --- |
| #1–4 | Partial profiles, storage startup failures, approval races and keyed message retries |
| #5–8 | Browser provenance, competing PostgreSQL sessions, timed-out and skipped reply checks and shared token budgets |
| #10 | PostgreSQL push recovery and suppression on unknown preferences |
| #37, #39, #41, #43 | Attachment transfer, staging rollback, identity reconciliation and blocked startup before verification |
| #45 | Dispatch recovery, group input checkpoints, stale claims and cancellation |

Reopened #15 pending device verification of working and approval feedback.
The earlier fixture covered attachments and gestures.

## Priority 2 runtime verification — complete

Altare passed public health and unauthorized session checks with one scheduler lock after deployment. The runtime drills used disposable stores. A physical phone was unavailable during this rollout.

| Scenario | Local evidence |
| --- | --- |
| Direct and group chat | Keyed retry, concurrent sends, group routing, interrupted stream retry, checkpoint recovery and cancellation before execution |
| Tool approvals | Competing answers, expiry races, persisted answer recovery and refusal to replay an uncertain privileged action |
| Memory | PostgreSQL with pgvector, replacement of a fact, recall after reopening the pool, owner isolation, evidence and profile preservation |
| Scheduled and app automations | Malformed rule isolation, duplicate deliveries, keyword and app scope checks, changed rules and cancellation |
| Restart boundaries | Reconnected PostgreSQL checkpoints after event creation, run insertion, claim, claim release and lost routing receipt. Each case produced one run and one reply. |

Run `bash agent-service/scripts/check_core.sh` with the service environment active.
PostgREST integration checks submit five simultaneous copies of one occurrence.
The graph tests use scripted models and simulated external actions. The tests
do not send mail or make purchases.

Only newly marked schedule and app events qualify for recovery. The startup
owner checks the last 15 minutes and rejects changed or disabled rules.
Schedule slots and signed webhook delivery IDs are scoped to the rule and
owner. Webhooks without a stable delivery ID cannot be deduplicated across
requests. If execution may have reached a tool, inspect its external receipt
before retrying manually. Never infer failure from a missing response.

The restart matrix passed 100 cases across five interruption points, two
automation sources and one through ten redeliveries. Each produced one
run and one reply. This verifies fixture delivery, not third-party effects.

## Priority 3 — model access acceptance complete

- The full backend run passed 377 tests. All 150 conditional cases passed
  separately with PostgreSQL, pgvector, SQLite dependencies and a temporary
  loopback Ollama smollm2:135m installation. The offline test verified
  inference, restart, duplicate receipt handling and backup recovery.
- Mock transports covered provider rejection, rotated credentials, expired
  pricing, model capability restrictions, throttling and fallback boundaries.
  History remained readable with all providers disabled.
- Independent PostgreSQL pools verified rolling caps and single-use usage
  receipts. JSON and SSE tests covered malformed data and interrupted streams.
  The SDK streaming test verified a final 13-token report locally and on Altare.
- One direct OpenRouter smoke returned the requested tool arguments at
  reported zero cost. No live call was made to the other providers.
  Subscription login remains disabled. See [provider policy](PROVIDERS.md).
- Altare deployed the tested runtime and verified the receipt column, public
  health, unauthenticated session rejection and a single scheduler lock.
  Hosted limits are 30 requests per provider per minute and 60000 tokens per
  model per minute for Gemini, OpenRouter and Cloudflare. Groq retains 8000.
  These are application limits, not provider billing guarantees.

## Priority 4 — in progress

[Secrets](../modules/secrets/README.md) and [automation scheduling](../modules/automation/README.md)
each passed a clean wheel installation and an independent consumer outside
the checkout. The service uses both. Saved login rotation invalidates the
fill grant, disabled logins preserve stored data, and reading an older value
cannot overwrite a replacement. The portable recovery drill restored a
synthetic credential. Schedule receipts preserve their previous identity.
The combined runtime check passed 135 tests against disposable PostgreSQL.

The automation package covers schedule evaluation and occurrence identity.
Its trigger adapters, leases and retries are still service-owned. Secrets
uses injected storage and a key provider. Native platform key stores remain
open. Neither wheel has been published. Continue with the remaining
[module contracts](ROADMAP.md#4-extract-independently-consumable-modules).

## Priority 1 verification

Run `bash agent-service/scripts/check_core.sh` from the repository root with the
service virtual environment activated, Docker Compose and OpenSSL installed.
CI runs this same command. A failed check keeps the priority open.

| Requirement | Evidence |
|---|---|
| Durable dispatch and interruption | Concurrent keyed sends produce one run. A disposable PostgREST role loses message access during startup. Recovery stops, then drains both runs after access returns with a one-row page size. Separate PostgreSQL saver connections exercise checkpoint and answer recovery with a scripted model. |
| Owner boundaries | The API rejects foreign thread access. Migration rejects cross-owner references and verifies profile mappings. |
| Authentication and recovery | A disposable Keycloak installation exercises PKCE, refresh, revocation of one session while another stays active, logout and single-use recovery codes. |
| Database migration and rollback | The restore drill compares two owners and detects corruption. Portable migration checks rollback, committed import, attachment integrity and startup refusal before verification. |

These checks use isolated fixtures. They do not authorize production cutover or
prove Android browser handoff. On a storage outage during startup, restore access
and restart the background owner. Do not manually clear pending claims.

## Changes since the baseline

- [OAuth introspection](../agent-service/app/identity.py) is an optional backend validation path for an existing identity provider with explicit subject-to-owner mappings. Supabase remains the default. This does not provision an identity provider or replace Android login, recovery or the database ownership model.
- Android partitions queues and caches by the configured service URL, Supabase URL and owner. Old unscoped keys are preserved without replay. Selected servers also pin the installation UUID. On cold start the client verifies discovery before sending a session. The service checks the pin on each API request. Interrupted chat snapshots preserve newer events in the client tests.

## Runtime recovery

Apply hosted migration 0012 or portable migration 9 before deploying this runtime.
Drain active turns and resolve outstanding approvals before upgrading. Older
checkpoints have no run ID and cannot safely resume. A keyed message interrupted
during dispatch can restart within 15 minutes. Once its graph input is stored,
the runtime releases the claim before routing. Only the matching run can resume
that checkpoint. If a published reply is missing from the checkpoint, recovery
stops with an error to avoid sending it twice. In-flight actions with an uncertain outcome still require
manual reconciliation. The restart check reconnects the PostgreSQL checkpoint
store with a scripted model before and after claim release and after an answer
is saved. It also checks worker lock handoff. The separate PostgREST exercise tests claim races.

## Identity and infrastructure

| Service | Baseline evidence | Target and acceptance |
| --- | --- | --- |
| Hosted login | [Android](../app/src/lib/supabase.ts) uses Supabase sessions. [FastAPI](../agent-service/app/auth.py) calls Supabase Auth and caches positive results for 300 seconds. | Put an established identity implementation behind a Tubelight interface. No replacement vendor was selected at this baseline. Prove first-owner registration, device revocation, recovery, expiry and sign-out across two devices. Make the revocation delay explicit. |
| Local identity | [Launcher](../agent-service/local_runtime/__main__.py) creates a per-launch secret on loopback. | Keep single-user offline use account-free. Keep remote access disabled until explicitly paired. Verify restart isolation and OS credential storage. |
| Ownership and records | [Initial schema](../supabase/migrations/0001_init.sql) references auth.users, auth.uid(), triggers and row policies. [Database client](../agent-service/app/db.py) calls PostgREST. | Preserve owner IDs, map external identities to local owners and test cross-owner denial before switching repositories to PostgreSQL. Changing the database URL alone cannot migrate accounts. |
| Events and files | [Workspace](../app/src/lib/workspace.tsx) subscribes to Supabase changes. [Attachments](../agent-service/app/files.py) use Supabase Storage. | Test cursor replay and snapshot recovery. Verify file ownership, signed downloads, byte hashes and cleanup across mounted storage and legacy imports. |
| Background work and notifications | [Ownership](../agent-service/app/background.py) uses a PostgreSQL session lock. [Push](../agent-service/app/push.py) uses external delivery services. | Keep one background owner, test loss and recovery, and support foreground updates without cloud credentials. Verify optional push on a real signed Android build. |

## Release gates

The seven phases have different sizes. One has met the exit checks listed in the roadmap. Six remain open. Passing a phase gate does not establish release readiness.

| Phase | Evidence so far | Remaining acceptance work |
| --- | --- | --- |
| 0 · Reliability | Database outage and recovery, concurrent approvals, duplicate sends, competing workers, synthetic restore. Migration 0008 adds atomic message and run creation for keyed sends. Migration 0010 durably records decisions for restart recovery; focused tests cover recovery and prevent replay of privileged approvals. | Keyed messages now retain a recoverable dispatch claim until the input checkpoint is durable. Legacy checkpoints without a run ID require explicit retry. Complete resource baselines and the remaining end-to-end failure cases. |
| 1 · API | Single-request workspace snapshot with previews, thread history and extra thread lifecycle, profile read/edit/webhook rotation, approvals, receipts, attachments, discovery, scoped mobile storage and project create/edit/delete/member operations use owner-scoped routes. | Two signed-in servers on the same Android build, physical network interruption, incompatible-version handling on device and remaining direct Supabase calls for provider metadata, realtime, rules and other screens. Reconnect event ordering passed in the client tests. |
| 2 · Desktop | Linux shell, local SQLite, managed files, backup and model selection. | Signed packages, agent feature parity and clean-machine upgrades. All three preview builds passed on 39be4f0. A Linux runtime test exercised loopback Qwen 2.5 0.5B, restart and restore. Packaged offline use still needs verification on each OS. |
| 3 · Self-host | Docker Compose, private PostgREST socket, PostgreSQL, private files and OAuth introspection. The [staging importer](../deploy/portable/records.py) verified 26 rows in 16 tables with dry-run rollback and rejection of schema drift, cross-owner links and populated targets. The [read-only restore audit](../deploy/portable/verify_restore.py) reconciled four attachments, two mapped owners and pending work. Portable bootstrap initializes memory tables before workers start. The portable container refused an unverified import. [Activation](../deploy/portable/README.md#release-the-restore-hold) requires a new audit and binds startup to the verified owner mapping. A real Keycloak check passed public PKCE sign-in, stable workspace identity, refresh, logout, independent session revocation and one-time backup codes across fresh sessions. | The companion now selects OIDC for discovered servers and restores owner-bound sessions. Verify Android browser handoff, lost-device recovery, production import and independent setup. Portable servers refresh on foreground pending live event replay. Hosted push and photo settings remain disabled there. The protocol check does not establish Android UI login. |
| 4 · Modules | Storage v1 wheel used by hosted blobs and local files. Orbit tasks v1 installed and tested independently of the desktop. Separate workspace library. | Extract remaining capabilities with versioned contracts and verify independent consumers. |
| 5 · Models | [Provider policy v1](PROVIDERS.md), fallback tests, loopback inference and shared PostgreSQL provider reservations. | Repeat capped live smoke before release. Keep estimates when the provider omits usage. Verify provider invoices separately. |
| 6 · Workspaces | Synthetic Git tests for bounded execution, cancellation, previews, receipts and patch export. | Linux passed the isolated build, test, HTTP preview, cancellation, crash recovery and reviewed export journey. Integrate the UI, bridge isolated previews and verify other supported platforms. |

Standalone desktop stays on one device. Only shared servers support pairing. Android is a companion for this release.

## Repeat the Linux integration tests

With the service virtual environment, Docker, pg_virtualenv, uv and a locally installed model, run the following from the repository root.

```sh
TL_TEST_LOCAL_MODEL=qwen2.5:0.5b agent-service/scripts/check_release.sh
```

The default inference endpoint is http://127.0.0.1:11434/v1. Override it with TL_TEST_LOCAL_MODEL_URL for another loopback port. The script provisions disposable databases for pgvector and shared budgets, installs the SQLite checkpoint dependencies in a temporary directory and removes its fixtures on exit. Build the browser image for browser coverage. Check the pytest skip report before counting a release gate as passed. Run the [Keycloak check](../deploy/portable/README.md) separately.

## Companion session checks

Run `python3 app/scripts/check_companion.py` with one unlocked USB device and a signed-in
`studio.stepwise.tubelight.isolatedcheck` build. The script cold-starts only the isolated
app twice and checks Inbox → Vault → Inbox each time. It reads accessibility labels
in memory. It does not check file contents, prove network freshness or sign the user out.

For portable sessions, run the Keycloak rehearsal in [the setup guide](../deploy/portable/README.md).
The API signals invalid credentials with a bearer challenge. Only the matching current
session is cleared. A delayed response from an older session, an unrelated 401 or an
identity provider outage must not invalidate a newer login. Run the companion tests
with `cd app && node --test tests/*.test.cjs`. Browser return and device recovery
still require a phone connected to an OIDC installation.
