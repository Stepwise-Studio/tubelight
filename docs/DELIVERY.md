# Release readiness

Baseline at `00f89bc`. This is a source audit of the [roadmap](ROADMAP.md). New work needs its own acceptance results. The existing hosted installation and local preview demonstrate separate parts of the product. Neither establishes a portable release.

## Changes since the baseline

- [OAuth introspection](../agent-service/app/identity.py) is an optional backend validation path for an existing identity provider with explicit subject-to-owner mappings. Supabase remains the default. This does not provision an identity provider or replace Android login, recovery or the database ownership model.
- Android partitions queues and caches by the configured service URL, Supabase URL and owner. Old unscoped keys are preserved without replay. Selected servers also pin the installation UUID. On cold start the client verifies discovery before sending a session. The service checks the pin on each API request. Interrupted chat snapshots preserve newer events in the client tests.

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
| 0 · Reliability | Database outage and recovery, concurrent approvals, duplicate sends, competing workers, synthetic restore. Migration 0008 adds atomic message and run creation for keyed sends. | Verify crash recovery between committing a run and dispatching it. Complete approval-to-job transactions and resource baselines. |
| 1 · API | Workspace, thread history, approvals, receipts, attachments, discovery and scoped mobile storage. | Two independent signed-in servers on one Android build, interrupted stream catch-up, complete SDK and remaining direct Supabase calls. |
| 2 · Desktop | Linux shell, local SQLite, managed files, backup and model selection. | Signed packages, agent feature parity and clean-machine upgrades. All three preview builds passed on 39be4f0. A Linux runtime test exercised loopback Qwen 2.5 0.5B, restart and restore. Packaged offline use still needs verification on each OS. |
| 3 · Self-host | Docker Compose, private PostgREST socket, PostgreSQL, private files and OAuth introspection. | Keycloak TLS introspection and independent revocation passed with two sessions. Android PKCE login, account recovery, populated migration and independent setup remain. |
| 4 · Modules | Storage v1 wheel used by hosted blobs and local files. Separate workspace library. | Extract remaining capabilities with versioned contracts and verify independent consumers. |
| 5 · Models | Fallback tests, loopback inference and shared PostgreSQL provider reservations. | Opted-in hosted tests and reconciliation of estimated token reservations with billed usage. |
| 6 · Workspaces | Synthetic Git tests for bounded execution, cancellation, previews, receipts and patch export. | Linux crash recovery and offline Bubblewrap previews passed. Integrate the UI, bridge isolated previews and verify other supported platforms. |

Standalone desktop stays on one device. Only shared servers support pairing. Android is a companion for this release.

## Repeat the Linux integration tests

With the service virtual environment, Docker, pg_virtualenv, uv and a locally installed model, run the following from the repository root.

```sh
TL_TEST_LOCAL_MODEL=qwen2.5:0.5b agent-service/scripts/check_release.sh
```

The default inference endpoint is http://127.0.0.1:11434/v1. Override it with TL_TEST_LOCAL_MODEL_URL for another loopback port. The script provisions disposable databases for pgvector and shared budgets, installs the SQLite checkpoint dependencies in a temporary directory and removes its fixtures on exit. Build the browser image for browser coverage. Check the pytest skip report before counting a release gate as passed. Run the [Keycloak check](../deploy/portable/README.md) separately.
