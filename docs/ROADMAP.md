# Tubelight engineering roadmap

Active engineering plan. Everything below describes acceptance criteria for future releases unless explicitly identified as existing behavior. No migration or production change is implied by this document.

## What counts as a successful handoff

A new owner installs a published release on a clean machine, chooses an eligible model, starts a conversation, creates a task, stores a file, restarts, and finds all three intact. They can recover on another machine from a documented backup. A second device is optional. Nobody needs the maintainer's accounts, source checkout, signing credentials, or build tools.

Preserve existing conversations, approvals, memory provenance, attachments, automations and teammate configuration. Keep the current deployment usable throughout the transition. Treat the existing owner as the first migration customer.

## Architectural decisions

- Keep Python, FastAPI and LangGraph for the server, and Expo/React Native plus Kotlin for Android. Separate domain operations from HTTP handlers and provider SDKs incrementally. Start with a modular application and one supervised background owner.
- Keep PostgreSQL and pgvector for durable server state. Memory searches, ownership, checkpoints and job coordination benefit from a common transaction boundary. Avoid maintaining parallel server database engines until measured installation costs justify it.
- Move clients behind a versioned Tubelight protocol. Supabase currently supplies authentication, PostgREST, realtime, storage and ownership conventions. Replacing its connection string alone cannot remove those dependencies. Preserve it as a migration source while transferring responsibility one capability at a time.
- Prefer a desktop interface designed for a keyboard, mouse and resizable windows. Share protocol types, validation, state machines and design tokens with Android. Keep platform permissions, window management, notification delivery and accessibility in platform adapters.
- Separate the user interface, the always-on service and optional device execution. Closing a window must have predictable consequences for schedules. Device control stays off until explicitly paired and granted.

## Delivery order

Work through these priorities in order. The numbered phases below are stable reference IDs for issues and historical test reports. Their numeric order no longer determines what ships next.

1. **Core backend, database and authentication.** Verify durable command dispatch, recovery after interruption, ownership boundaries, login, session revocation, recovery and database migration.
2. **Agent runtime.** Exercise direct and group conversations, tool approvals, memory and automations through restart, retry and cancellation.
3. **Model access.** Check eligibility, credential storage, budgets, explicit fallback and behavior when no model is available.
4. **Independent modules.** Validate Vault, secrets, browser and computer control alongside the other module contracts below. Prove each package works outside Tubelight.
5. **Agent development environments.** Connect isolated workspaces, tools, previews, cancellation and reviewed changes to the agent workflow.
6. **Android and desktop functionality.** Complete shared-server companion flows and standalone desktop features using the same core contracts.
7. **End-to-end quality.** Exercise real devices and local installations, profile latency and resource use, and review accessibility and visual details. Resolve data loss, duplicate actions and major UX failures before release work.
8. **Distribution.** Only after the preceding gates pass, build, sign and validate installers, updates and rollback on Windows, macOS, Linux and Android.

Test each change as it lands. Keep the desktop packaging workflow manual during core work. Routine PRs run Linux core checks. Existing preview artifacts are evidence for individual checks only.

## Acceptance criteria by original phase ID

Each phase ends with a working vertical slice. Ship each change behind a reversible switch where behavior differs. Use a dedicated integration branch, focused PRs and a release tag per tested milestone. Keep the current main branch unchanged during exploration.

### 0. Establish the baseline and protect existing data

Depends on no other work. Start in [main.py](../agent-service/app/main.py), [memory.py](../agent-service/app/memory.py), [mem.py](../agent-service/app/mem.py), [outbox.ts](../app/src/lib/outbox.ts) and the [migrations](../supabase/migrations/).

1. Inventory public tables, LangGraph checkpoints and store namespaces, memory tables, attachment objects, Vault bytes and previews, configuration, encryption material and outstanding jobs. Document the owner and restore order for each. Classify generated caches separately.
2. Build a synthetic fixture with two owners, multiple devices, a pending approval, a scheduled task, revised memories and duplicate file names. Export it and restore into an empty installation. Compare IDs, row counts, object hashes, ownership and recall results.
3. Make unavailable durable storage a visible readiness failure. Prevent writes and background work until recovery. Keep volatile storage explicit and restricted to development. Preserve the previous profile when a model omits it.
4. Atomically transition pending approvals and claim background work. Persist a client-generated command ID across retries, enforce uniqueness per owner, and return the original receipt on replay. Store the resulting job in the same transaction. Reconcile uncertain external outcomes before retrying actions that cannot be deduplicated.
5. Record baseline latency, resource use and model calls using the benchmark protocol below. Capture known failures before changing behavior.

Exit when a database outage, concurrent decision, replayed message and two competing workers are covered by automated tests, and a restore has been demonstrated. Roll back code with additive schema changes intact. Keep writes paused if data integrity is uncertain.

### 1. Give clients one stable interface

Depends on phase 0 for mutating requests. Begin read-only contract work in parallel.

1. Map direct Supabase calls in [app/src/lib](../app/src/lib/) and screens to domain operations. Start with sign-in, thread history, send, streaming, approval and attachment download. Next migrate workspace management, files, tasks, preferences and device registration.
2. Publish a versioned API schema and generated TypeScript client. Define error codes, pagination, timeouts, command receipts, event IDs, cursors and compatibility rules. Separate transient typing or token updates from durable state changes. On an expired cursor, fetch a consistent snapshot and resume.
3. Support runtime server discovery, instance identity and version negotiation. Replace build-time deployment URLs with a setup screen and an optional expiring pairing code. Scope local caches and queued writes to the selected instance and account. Never replay an old installation's queued actions into a new one.
4. Keep the existing backend implementation behind the new API during client migration. Compare read responses against fixtures, switch one feature at a time, and keep a single authoritative write path.

Exit when one unmodified Android build can connect to two independent test installations sequentially, recover from interrupted streaming and reject incompatible versions with an actionable message. Roll back individual client features to the prior adapter while its schema remains supported.

### 2. Deliver a standalone desktop product

Depends on the phase 1 contract. Prototype the storage and packaging boundary during phase 0. **A desktop user must be able to run Tubelight without installing or operating a server, Docker, PostgreSQL, or a separate phone.** A hosted deployment cannot substitute for this milestone.

1. Prototype a React desktop shell using Tauri and the shared TypeScript SDK. Package the Python runtime and required assets as an application-managed local process. Use app-private IPC or an authenticated loopback transport with an ephemeral endpoint. The desktop owns process startup, crash recovery, upgrades and shutdown. Keep the standalone endpoint private to this device. Only a separate shared server supports pairing.
2. Use embedded SQLite and a managed local file directory for the standalone profile. Start with a persistence spike covering durable graph resume, memory time ranges, text and vector retrieval, task claims and schema upgrades. Measure exact vector scoring on realistic personal corpora before adding an extension. Isolate SQL dialects behind narrow repository interfaces. Test ranking parity and latency against PostgreSQL. If a required capability fails, resolve that gap before committing to a second storage implementation.
3. Ship a complete local slice covering first-run identity, chat, approvals, memory, Orbit and Vault. Store provider credentials in the OS credential store. Allow model-independent browsing and file access without a model. Explain what leaves the device for hosted inference. Offer an explicit background setting for reminders and scheduled work, and reconcile missed runs on wake without replaying stale actions.
4. At delivery step 8, build and sign native packages for Windows, macOS and Linux. Test paths with spaces, non-ASCII user names, file permissions, updates, uninstall with retained data and restore. Compare Tauri against an alternative shell if WebView differences, accessibility, runtime size or installer complexity block parity. Measure startup and idle cost with the Python process included.
5. Ship Android as a shared-server companion. Defer the standalone feasibility study. Test a local database, native scheduling, a limited tool loop and optional remote inference on physical devices under process death, battery restrictions, sleep and network loss. Publish a capability matrix and a go/no-go decision. Do not promise always-on behavior or embed a full desktop runtime before measuring it.

Exit when all three desktop platforms pass the handoff journey with hosted infrastructure absent. Test a second time with networking disabled and a configured local model. Retain the prior installer and pre-upgrade data snapshot. Restore them together if migration fails.

### 3. Make self-hosting optional and portable

Depends on phases 0–1. Develop in parallel with desktop once both profiles share contract fixtures. Local-to-hosted migration requires phase 2.

1. Provide an owner bootstrap flow, revocable device sessions, recovery codes and an established authentication implementation. Preserve owner IDs when importing accounts. Replace dependencies on Supabase auth triggers and ownership defaults with explicit ownership checks and isolation tests. Require reauthentication where credentials cannot be transferred.
2. Move [database access](../agent-service/app/db.py) to PostgreSQL repositories, and replace storage calls in [files.py](../agent-service/app/files.py) with a shared blob interface used by Vault and attachments. Default to a mounted data directory. Generate independent signing and encryption keys during setup. Include key recovery in the backup procedure.
3. Prepare pinned images and a Compose bundle with the service, PostgreSQL/pgvector, durable volumes, migration jobs and readiness checks. Keep browser, sandbox and connector services optional. Provide guided LAN pairing with authenticated transport and documented remote access over a user-managed private network or HTTPS endpoint. Avoid requiring public inbound access for the basic flow.
4. Add an offline export/import tool for legacy Supabase and standalone installations. Dry-run compatibility and free-space checks, quiesce writes, take a consistent snapshot, import into an empty target, verify the manifest and switch one client first. Keep the old installation read-only. Never run both schedulers during cutover. Initially support explicit migration between profiles, with no implicit bidirectional merge.
5. Define Android push modes. Provide foreground updates without a cloud account. Offer an opt-in relay or owner-managed compatible build for background delivery. Explain limitations when push is disabled. Never distribute publisher service credentials to self-hosters.

Exit when an independent tester completes setup from release artifacts and migrates a populated fixture without Supabase credentials on the destination. Before accepting new writes, rollback means reconnecting clients to the original installation. After new writes begin, export and reconcile the delta before switching back.

### 4. Extract independently consumable modules

Start interface design in phase 1. Extract modules while implementing phases 2–3. Publish packages only after a second consumer exercises their public API.

| Module | Owns | Independent acceptance example |
| --- | --- | --- |
| Gateway | Sessions, API versions, event delivery and command receipts | Replay a disconnected client against a fake service |
| Agent runtime | Routing, tools, approval pauses, budgets and resume | Run a scripted conversation with no network |
| Memory | Episodes, provenance, extraction, recall and correction | Ingest and query a synthetic journal without chat |
| Secrets | Credential references, rotation and platform stores | Rotate a test credential without changing a caller |
| Connectors | Provider adapters, grants and normalized actions | List an account's capabilities using a fake provider |
| Automation | Schedules, triggers, leases, retries and receipts | Advance a fake clock through a missed occurrence |
| Orbit | Tasks, reminders, alarms and calendar interfaces | Create and complete a task without inference |
| Vault | File metadata, blobs, previews and exports | Save and restore a file without an agent |
| Phone | Android permissions, command expiry and device events | Report an expired action with no execution |
| Voice | Audio sessions, transcription and tool handoff | Replay a recorded fixture with a mock provider |
| Browser | Isolated sessions, scoped actions and lifecycle | Exercise a local fixture without a real account |
| Computer | Device pairing, capability grants and execution adapters | Use a read-only folder grant without desktop control |
| Workspace | Project roots, environments, changes and previews | Open a project with command execution disabled |

Each package declares its public types, supported versions, optional dependencies, data ownership, migrations, errors, examples and contract tests. Inject storage, time, model access and event sinks. No import-time service startup or mandatory global environment. Keep one composition root per installation profile and prohibit circular dependencies. Validate each published artifact from a clean consumer outside the repository. Disabling a module must remove its advertised tools and preserve its data.

### 5. Model access and capability eligibility

Gate the first chat release on one working eligible provider. Expand independently of the client shells.

- Maintain a versioned provider matrix covering supported authentication, model discovery, context, tools, streaming, structured output, vision, audio, rate limits, data handling, costs and fallback policy. Distinguish what a model can do from what the user's account and this application are permitted to do.
- Support owner-provided API credentials and local endpoints. Treat Anthropic as API-only for this roadmap. For OpenAI, verify official support for this exact open-source application, the sign-in flow, plan, model and intended use before offering subscription-backed OAuth. Record the official source, review date and supported scopes. Until verified, leave that option disabled. Never import another application's session or assume a subscription pays for API calls.
- Require positive capability checks for tools, extraction and voice. Explain unavailable capabilities during setup. Keep provider changes, cloud fallback and paid usage opt-in. Apply concurrent request and token budgets across chat, follow-ups and automation. Surface throttling and incomplete grounding checks.
- Run deterministic provider contract tests on every change and opt-in real-provider smoke tests with a spending cap before each release. Include unavailable models, revoked access, quota exhaustion, malformed output and interrupted streams. Disabling a provider must leave stored content available.

### 6. Workspace and optional execution

Depends on phases 1, 4 and 5 for agent-driven execution. A read-only project viewer can ship earlier.

1. Distinguish a durable user-selected project from the ephemeral run directory in [sandbox.py](../agent-service/app/sandbox.py). Track project identity, selected roots, repository, revision, working tree, toolchain and environment. Keep existing [folder sync](../agent-service/app/sync.py) explicitly one-way. Never interpret a Vault replica as a writable checkout.
2. Offer a local folder first. Add isolated Git worktrees per task with branch selection, diff review, test receipts and explicit cleanup. Preserve uncommitted changes and keep the original checkout untouched. Separate approval for publishing changes.
3. Detect project toolchains and lockfiles. Show the proposed environment before running setup. Support optional devcontainers for reproducible environments and an explicit host mode. Keep command execution disabled on unsupported platforms. The current [runner](../agent-service/runner/tubelight-runner.py) assumes Linux-specific facilities.
4. Add cancellable terminal sessions, bounded output, local previews with lifecycle management, and cleanup on crash. Grant file access, commands, network, device control and external publication separately. Treat project-supplied setup scripts as executable code.
5. Offer external coding harnesses through optional adapters with their own eligibility, authentication and capability checks. Record approvals, costs, cancellation and results using the same receipts as native runs. No harness is required for core use.

Exit when an isolated sample project builds, runs tests, opens a preview, cancels a long command and exports a reviewed diff on each supported platform. Verify clean shutdown, retained unsaved edits and unavailable-tool behavior. Disable individual execution adapters independently of the desktop UI.

## Validation and release policy

### Benchmarks and rewrite decisions

The following are proposed release targets, not measured performance. Record the commit, OS, hardware, power mode, dependency locks, fixture version and provider configuration with raw results. Compare like-for-like release builds on a modest reference laptop and a physical Android device. Separate cold starts, warmed runs and provider latency.

| Journey | Measurement and initial gate |
| --- | --- |
| Clean setup | At least four of five first-time testers reach a reply unaided within ten minutes after downloading the release and obtaining model access. Report download and model setup separately. |
| Desktop startup | 20 cold launches per OS, p95 under five seconds to an interactive inbox, with no inference loaded |
| Local responsiveness | 100 sends and 100 thread opens against 10,000 synthetic messages. p95 under 200 ms to a durable local receipt and under 500 ms to first visible history |
| Memory | Compare retrieval quality and p95 at 1,000 and 50,000 facts. Track evidence validity, important facts retained, irrelevant facts stored and time per query. Report synthetic and consented real-world evaluations separately with sample counts. |
| Device resources | Record idle RSS, CPU, disk footprint and Android battery drain over a repeatable idle and active workload. Investigate regressions over 10% across three repeated runs. |
| Reliability | Zero duplicate fixture actions across 100 retry and crash scenarios. Restore every expected object and ownership relationship. Fail the release on lost acknowledged writes. |
| Inference | Track first token, final answer, retries, tool correctness, token usage and cost per successful task by provider and model. Hold prompts and fixtures constant. |

Run `cd agent-service && python -m evals.local_baseline` from the prepared environment for CPU microbenchmarks of graph construction, spreading activation and result fitting. These figures cannot establish end-to-end UX. Profile before changing languages. First eliminate unnecessary model calls, repeated serialization, unbounded queries and avoidable rendering. Consider Rust for a measured CPU or packaging bottleneck and Kotlin for measured Android platform or lifecycle gaps. Require a prototype with equivalent outputs and a material improvement to the failing user journey before accepting the ongoing cost of another implementation.

### Test and rollout sequence

1. Every PR runs Python tests, app type checking and lint, contract fixtures, module isolation tests and schema compatibility checks. Use a disposable pgvector database for integration tests. Run Docker browser tests serially per shared container namespace. Treat skipped required tests as missing evidence.
2. Nightly builds exercise replay, process death, interrupted imports, disk exhaustion, missing providers, timezone changes, competing workers and revoked device access. Use fakes for external side effects. Run consented live tests separately.
3. Release candidates install on clean Windows, macOS, Linux and Android systems. Test offline startup, upgrade from the previous supported release, backup restore, permission denial, pairing revocation and absence of optional modules. Record platform-specific exceptions.
4. Progress from synthetic fixtures to a disposable copy of the owner's installation, then opt-in testers, then a general release. Require a successful restore drill and no unresolved data-loss or unintended-action defects at each expansion. Publish known limitations, compatibility matrix, checksums, recovery steps and migration notes.
5. Stop rollout on duplicate actions, missing data, cross-owner access, unrecoverable upgrades or unexplained resource regressions. Disable the affected feature, pause workers, preserve diagnostics without private content and restore the last compatible data and binaries. Delay destructive schema cleanup until the documented rollback window closes.

## Existing issue mapping

These are planning assignments. Close each issue only after its reproduction and acceptance tests pass.

| Issue | Phase | Required demonstration |
| --- | --- | --- |
| [#1](https://github.com/Stepwise-Studio/tubelight/issues/1) | 0 | Partial model output preserves prior profiles and timestamps |
| [#2](https://github.com/Stepwise-Studio/tubelight/issues/2) | 0 | Configured database failure prevents volatile startup |
| [#3](https://github.com/Stepwise-Studio/tubelight/issues/3) | 0 | Competing decisions produce one winner and one resume |
| [#4](https://github.com/Stepwise-Studio/tubelight/issues/4) | 0–1 | Lost response and replay yield one message and one job |
| [#5](https://github.com/Stepwise-Studio/tubelight/issues/5) | 4 | Evidence quality and trust precedence tested on mixed sources |
| [#6](https://github.com/Stepwise-Studio/tubelight/issues/6) | 0–3 | Competing schedulers cannot both claim one occurrence |
| [#7](https://github.com/Stepwise-Studio/tubelight/issues/7) | 5 | Checker timeouts and short replies have explicit tested semantics |
| [#8](https://github.com/Stepwise-Studio/tubelight/issues/8) | 5 | Parallel requests obey a shared provider budget |
| [#9](https://github.com/Stepwise-Studio/tubelight/issues/9) | 2–4 | Expiry visible to the user and unrelated device settings preserved |
| [#10](https://github.com/Stepwise-Studio/tubelight/issues/10) | 3 | Restart recovers queued notifications and unknown preferences suppress delivery |
| [#11](https://github.com/Stepwise-Studio/tubelight/issues/11) | 6 | Documented execution boundaries and least-privilege review before enabling optional execution |
| [#12](https://github.com/Stepwise-Studio/tubelight/issues/12) | 1 onward | Published API and setup guide checked against release artifacts |
| [#13](https://github.com/Stepwise-Studio/tubelight/issues/13) | 0 onward | Visible degraded modes, bounded collections and soak-test results |
