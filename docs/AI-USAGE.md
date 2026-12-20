# AI-assisted development usage

This repository's roadmap is larger than a single model session. Work in focused PRs with one acceptance target per change. Keep a compact progress log in the roadmap or PR description so work resumes from evidence instead of repeating discovery.

## Model and effort
- Use the low-cost available model for repo navigation, questions, mechanical edits, documentation, and deterministic checks.
- Use the normal coding model at low effort for straightforward implementation.
- Raise effort only for a concrete cross-module decision, unresolved test failure, security-sensitive review, or difficult root-cause analysis. Reassess after each bounded step.
- A task being long does not by itself require a stronger model. A stronger model does not guarantee lower total usage.

## Keep work bounded
- Start with the relevant issue, files and acceptance checks. Avoid loading the full repository when a focused path is enough.
- Run focused checks while iterating. Run broad suites at merge gates or after shared infrastructure changes.
- Delegate only independent work with a clear file boundary and acceptance result. Avoid duplicate reviewers and concurrent edits to the same code.
- If a run is interrupted, record the latest commit, tests, remaining steps and current blockers. Resume from that state.
- Treat plan limits as product-managed quotas. Model, effort and prompt choices can affect consumption, but cannot guarantee a particular number of sessions or extend the subscription's limits.
