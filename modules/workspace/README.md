# Local workspace module

Standalone Python primitives for opening a local project with read-only access by default. No project scripts are discovered or run automatically.

```python
from workspace import Project

project = Project.open("/path/to/repo")
text = project.read_text("README.md")       # bounded, root-confined read

# Explicit opt-in. The source checkout must be a clean Git working tree.
grant = project.grant_execution("/path/to/task-worktrees")
tree = grant.create_worktree("task/example")
result = grant.run(tree, ["python", "-m", "pytest"], timeout=300).run()
patch = grant.export_diff(tree, "/tmp/review.patch")
preview = grant.start_preview(tree, ["npm", "run", "dev", "--", "--host", "127.0.0.1"])
receipts = grant.export_receipts("/tmp/workspace-receipts.json")
# Review patch/result, then clean up when appropriate:
grant.close()                                  # stop previews and retain work
grant.cleanup(tree)                            # remove only a clean worktree, preserving its branch
```

Commands are argument arrays (no implicit shell), have a timeout and combined output cap, and run only in worktrees created by that grant. `Command.cancel()` stops the command process group. Worktrees branch from HEAD; dirty source checkouts are refused so local edits are preserved. Diff includes tracked edits and untracked, non-ignored files. Preview commands run only inside a granted worktree and are stopped by `Preview.stop()` or `grant.close()`. Receipts record UTC time, command arguments, working directory, exit status, timeout and cancellation; they do not capture command output.

Run contract tests with `python -m unittest -v` from this directory. Tests create and remove temporary synthetic Git projects only.

This is an initial local library, not a UI or OS security boundary. Explicit command execution runs with the current user's host permissions. Network, device access and setup scripts need additional host policies. Shutdown cleanup is provided for normal shutdown; crash recovery, sandboxing, devcontainers and preview readiness/URL discovery are outside this module.
