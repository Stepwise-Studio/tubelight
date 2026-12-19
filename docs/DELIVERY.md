# Release readiness

Baseline at `00f89bc`. This is a source audit of the [roadmap](ROADMAP.md). New work needs its own acceptance results. The existing hosted installation and local preview demonstrate separate parts of the product. Neither establishes a portable release.

## Changes since the baseline

- [OAuth introspection](../agent-service/app/identity.py) is an optional backend validation path for an existing identity provider with explicit subject-to-owner mappings. Supabase remains the default. This does not provision an identity provider or replace Android login, recovery or the database ownership model.
- Android partitions queues and caches by the configured service URL, Supabase URL and owner. Old unscoped keys are preserved without replay. The next step is to persist the installation UUID from discovery during pairing, including detection of a new installation at the same URL.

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
| 2 · Desktop | Linux shell, local SQLite, managed files, backup and model selection. | Windows and macOS builds, signed packages, offline inference, agent feature parity and clean-machine upgrades. |
| 3 · Self-host | Docker Compose, private PostgREST socket, PostgreSQL, private files and OAuth introspection. | Real Keycloak login, device session revocation and recovery, populated migration, independent setup test. |
| 4 · Modules | Storage interface and separate workspace library. | Extract remaining capabilities with versioned contracts and verify a second consumer. |
| 5 · Models | Explicit provider fallback and model checks with fake transports. | End-to-end local and opted-in cloud tests, usage accounting and budget enforcement across processes. |
| 6 · Workspaces | Synthetic Git tests for bounded execution, cancellation, previews, receipts and patch export. | Integrate UI, isolate tools and network, recover on crash and test each supported platform. |

Standalone desktop stays on one device. Only shared servers support pairing. Android is a companion for this release.
