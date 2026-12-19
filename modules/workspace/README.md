# Local workspace module

Standalone Python primitives for opening a local project with read-only access by default. No project scripts are discovered or run automatically.

```python
from workspace import Project

project = Project.open("/path/to/repo")
text = project.read_text("README.md")       # bounded, root-confined read

# Explicit opt-in. The source checkout must be a clean Git working tree.
print(project.environment())  # manifests and lockfiles only
grant = project.grant_execution("/path/to/task-worktrees", isolated=True)
tree = grant.create_worktree("task/example")
result = grant.run(tree, ["python", "-m", "pytest"], timeout=300).run()
reviewed = grant.diff(tree)
# Present reviewed to the user for approval before exporting.
patch = grant.export_diff(tree, "/tmp/review.patch", reviewed=reviewed)
preview = grant.start_preview(tree, ["npm", "run", "dev", "--", "--host", "127.0.0.1"])
receipts = grant.export_receipts("/tmp/workspace-receipts.json")
# Review patch/result, then clean up when appropriate:
grant.close()                                  # stop commands and previews, retain work
grant.cleanup(tree)                            # remove only a clean worktree, preserving its branch
```

Commands are argument arrays (no implicit shell), have a timeout and combined output cap, and run only in worktrees created by that grant. `Command.cancel()` stops the command process group. Worktrees branch from HEAD; dirty source checkouts are refused so local edits are preserved. Diff includes tracked edits and untracked, non-ignored files. Preview commands run only inside a granted worktree and are stopped by `Preview.stop()` or `grant.close()`. Receipts record UTC time, command arguments, working directory, exit status, timeout and cancellation; they do not capture command output.

Run contract tests with `python -m unittest -v` from this directory. Tests create and remove temporary synthetic Git projects only.

Use `isolated=True` for offline Linux builds. Bubblewrap exposes the task checkout for writes and system tools under /usr and library paths for reads. Home and temporary storage are ephemeral. The preview listens inside its private network namespace. External browser access requires a separate bridge. Missing isolation support fails closed. Git worktree management still runs on the host, so use trusted repositories. Omitting the isolation flag retains the original host permissions for trusted commands. Receipts identify the execution mode.

## Recovering after a crash

Use a stable task directory and save the checkout path returned by `create_worktree`. After restart, open the same source repository and call `project.grant_execution(task_directory).resume_worktree(checkout_path)` on a new grant. Keep that grant for diff review and cleanup. Recovery checks the Git worktree registration and repository identity. It never runs setup, resumes interrupted commands, or removes files. Receipts held only in memory are lost on a crash.

On POSIX hosts with waitid and WNOWAIT, a separate Python supervisor watches a pipe owned by the calling process. When the caller dies, the supervisor stops the command or preview process group, including ordinary child processes. Commands that detach from the group or failure of the supervisor itself require host-level containment. Unsupported platforms refuse execution. The crash test kills the owner and checks that both processes release their file locks while edits remain reviewable.

## Linux handoff test

Run `python3 -m unittest -v test_workspace.WorkspaceTests.test_offline_project_handoff` with Git and Bubblewrap installed and user namespaces available. The test builds a page, runs its tests, fetches the page over loopback inside the private network, checks an unavailable executable, cancels a live command and closes a second command with the preview. It reopens the retained edits and checks the exported patch against the original checkout. A skipped test does not establish support.

Closing a grant disables further launches, including commands acquired before closure. Review and cleanup remain available. Passing `reviewed` to `export_diff` rejects changes since review and writes the checked snapshot. This does not grant permission to publish changes.
