"""Local project workspace primitives with read-only-by-default access."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread, RLock
from typing import BinaryIO, Sequence
from datetime import datetime, timezone
import json
import select
import sys
import os, signal, subprocess, tempfile, time

class WorkspaceError(RuntimeError): pass

@dataclass(frozen=True)
class Project:
    root: Path
    writable: bool = False
    @classmethod
    def open(cls, root):
        path = Path(root).expanduser().resolve(strict=True)
        if not path.is_dir(): raise WorkspaceError("project root must be a directory")
        return cls(path)
    def read_text(self, relative: str, *, max_bytes: int = 1_000_000) -> str:
        path = _inside(self.root, relative)
        if path.is_symlink() or not path.is_file(): raise WorkspaceError("file is missing or is a symlink")
        if path.stat().st_size > max_bytes: raise WorkspaceError("file exceeds read limit")
        return path.read_text(encoding="utf-8", errors="replace")
    def environment(self) -> dict:
        """Inspect filenames only. No imports, package managers or project hooks."""
        markers = {
            "node": ("package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock"),
            "python": ("pyproject.toml", "requirements.txt", "uv.lock", "poetry.lock"),
            "rust": ("Cargo.toml", "Cargo.lock"),
            "go": ("go.mod", "go.sum"),
            "jvm": ("build.gradle", "build.gradle.kts", "pom.xml", "gradlew"),
            "devcontainer": (".devcontainer.json", ".devcontainer/devcontainer.json"),
        }
        found = {}
        for kind, names in markers.items():
            for name in names:
                path = self.root / name
                if not path.parent.is_symlink() and not path.is_symlink() and path.is_file():
                    found.setdefault(kind, []).append(name)
        return found

    def grant_execution(self, worktree_parent=None, *, isolated=False) -> "ExecutionGrant":
        if _git(self.root, "rev-parse", "--is-inside-work-tree", check=False) != "true":
            raise WorkspaceError("execution requires a Git project")
        if _git(self.root, "status", "--porcelain", check=False):
            raise WorkspaceError("source checkout has uncommitted changes; preserve them before granting execution")
        base = Path(worktree_parent).resolve() if worktree_parent else Path(tempfile.mkdtemp(prefix="workspace-tasks-"))
        base.mkdir(parents=True, exist_ok=True)
        return ExecutionGrant(self, base, isolated=isolated)

@dataclass
class CommandResult:
    command: tuple[str, ...]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    receipt: dict | None = None

class Command:
    def __init__(self, argv: Sequence[str], cwd: Path, timeout: float, output_limit: int, grant=None):
        if not argv or any(not isinstance(x, str) or not x for x in argv): raise WorkspaceError("command must be a non-empty argument list")
        if timeout <= 0 or timeout > 3600 or output_limit < 1 or output_limit > 10_000_000: raise WorkspaceError("command limits out of range")
        self.argv, self.cwd, self.timeout, self.output_limit = tuple(argv), cwd, timeout, output_limit
        self.grant=grant
        self._cancel, self._proc = Event(), None
    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc and proc.poll() is None: _terminate(proc)
    def run(self) -> CommandResult:
        if self._cancel.is_set(): return CommandResult(self.argv, None, "", "", cancelled=True)
        if self.grant is None:
            return self._execute()
        with self.grant._lock:
            if self.grant._closed:
                raise WorkspaceError("execution grant closed")
            if self in self.grant._active:
                raise WorkspaceError("command already running")
            self.grant._active.add(self)
        try:
            return self._execute()
        finally:
            with self.grant._lock:
                self.grant._active.discard(self)

    def _execute(self):
        try:
            if self.grant:
                with self.grant._lock:
                    self._proc = proc = self.grant._launch(self.argv, self.cwd, subprocess.PIPE)
            else:
                self._proc = proc = _spawn(self.argv, self.cwd, subprocess.PIPE)
        except OSError as exc: raise WorkspaceError(f"could not start command: {exc}") from exc
        out=bytearray(); err=bytearray(); overflow=Event()
        def drain(stream: BinaryIO, dest: bytearray):
            while True:
                chunk=stream.read(8192)
                if not chunk: break
                remaining=self.output_limit-len(out)-len(err)
                if remaining>0: dest.extend(chunk[:remaining])
                if len(chunk)>remaining: overflow.set()
        threads=[Thread(target=drain,args=(proc.stdout,out),daemon=True),Thread(target=drain,args=(proc.stderr,err),daemon=True)]
        for t in threads: t.start()
        deadline=time.monotonic()+self.timeout; timed_out=False
        while proc.poll() is None:
            if self._cancel.is_set(): _terminate(proc); break
            if time.monotonic()>=deadline: timed_out=True; _terminate(proc); break
            time.sleep(.025)
        proc.wait()
        proc.stdin.close()
        for t in threads: t.join(timeout=2)
        proc.stdout.close(); proc.stderr.close()
        self._proc=None
        receipt=self.grant._receipt("command",self.cwd,self.argv,proc.returncode,timed_out,self._cancel.is_set()) if self.grant else None
        return CommandResult(self.argv,proc.returncode,out.decode(errors="replace"),err.decode(errors="replace"),timed_out,self._cancel.is_set(),overflow.is_set(),receipt)

class ExecutionGrant:
    def __init__(self, project: Project, parent: Path, *, isolated=False):
        self.isolated = isolated
        self._closed = False
        self._lock = RLock()
        self._active = set()
        self.project,self.parent,self._worktrees,self._previews,self.receipts=project,parent,set(),set(),[]
    def _launch(self, argv, cwd, stderr):
        with self._lock:
            if self._closed:
                raise WorkspaceError("execution grant closed")
            return self._spawn_checked(argv, cwd, stderr)

    def _spawn_checked(self, argv, cwd, stderr):
        if not self.isolated:
            return _spawn(argv, cwd, stderr)
        if sys.platform != "linux" or not Path("/usr/bin/bwrap").is_file():
            raise WorkspaceError("offline execution requires Linux and bubblewrap")
        if cwd.resolve(strict=True) != cwd or cwd not in self._worktrees:
            raise WorkspaceError("worktree changed before launch")
        # No host home, credentials, network, Docker socket or inherited environment.
        args = ["/usr/bin/bwrap", "--die-with-parent", "--unshare-all", "--cap-drop", "ALL",
                "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp",
                "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
        for path in ("/bin", "/lib", "/lib64"):
            if Path(path).exists():
                args.extend(["--ro-bind", path, path])
        args.extend(["--bind", str(cwd), "/work", "--chdir", "/work", "--", *argv])
        return _spawn(args, cwd, stderr)

    def resume_worktree(self, worktree) -> Path:
        """Explicitly re-grant a retained checkout under the same task directory."""
        path = Path(worktree).resolve(strict=True)
        if (path.parent.parent != self.parent or not path.parent.name.startswith("task-")
                or path.name != "checkout" or path == self.project.root):
            raise WorkspaceError("not a task checkout under this grant")
        records = _git(self.project.root, "worktree", "list", "--porcelain", "-z")
        header = "worktree " + str(path)
        if not any(record.split("\0", 1)[0] == header for record in records.split("\0\0")):
            raise WorkspaceError("checkout is not registered with this project")
        def common_dir(root):
            return Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        if common_dir(path) != common_dir(self.project.root) or not (path / ".git").is_file():
            raise WorkspaceError("checkout belongs to a different repository")
        self._worktrees.add(path)
        return path

    def create_worktree(self, branch: str) -> Path:
        if not branch or branch.startswith("-") or any(c in branch for c in ("\x00","\n","\r")): raise WorkspaceError("invalid branch name")
        path=Path(tempfile.mkdtemp(prefix="task-",dir=self.parent))/"checkout"; path.parent.rmdir()
        _git(self.project.root,"worktree","add","-b",branch,str(path),"HEAD")
        self._worktrees.add(path); return path
    def start_preview(self, worktree, argv: Sequence[str], *, output_limit=200_000) -> "Preview":
        cwd=Path(worktree).resolve(strict=True)
        if cwd not in self._worktrees: raise WorkspaceError("previews are restricted to granted worktrees")
        with self._lock:
            preview = Preview(self, cwd, argv, output_limit)
            preview.start()
            self._previews.add(preview)
            return preview
    def run(self, worktree, argv: Sequence[str], *, timeout=120, output_limit=1_000_000) -> Command:
        cwd=Path(worktree).resolve(strict=True)
        if cwd not in self._worktrees: raise WorkspaceError("commands are restricted to worktrees created by this grant")
        return Command(argv,cwd,timeout,output_limit,self)
    def diff(self, worktree, *, max_bytes=2_000_000) -> str:
        cwd=Path(worktree).resolve(strict=True)
        if cwd not in self._worktrees: raise WorkspaceError("unknown worktree")
        p=subprocess.run(["git","diff","--no-ext-diff","--binary","HEAD"],cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
        if p.returncode: raise WorkspaceError(p.stderr.decode(errors="replace"))
        chunks=[p.stdout]
        tracked=subprocess.run(["git","ls-files","--others","--exclude-standard","-z"],cwd=cwd,stdout=subprocess.PIPE,check=True).stdout
        for raw in tracked.split(b"\0"):
            if not raw: continue
            rel=os.fsdecode(raw); f=(cwd/rel)
            if f.is_symlink() or not f.is_file(): continue
            if f.stat().st_size>max_bytes: raise WorkspaceError("untracked file exceeds diff limit")
            d=subprocess.run(["git","diff","--no-index","--no-ext-diff","--binary","--","/dev/null",rel],cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
            if d.returncode not in (0,1): raise WorkspaceError(d.stderr.decode(errors="replace"))
            chunks.append(d.stdout)
            if sum(map(len,chunks))>max_bytes: raise WorkspaceError("diff exceeds export limit")
        if sum(map(len,chunks))>max_bytes: raise WorkspaceError("diff exceeds export limit")
        return b"".join(chunks).decode("utf-8",errors="replace")
    def export_diff(self, worktree, destination, *, reviewed=None) -> Path:
        patch = self.diff(worktree)
        if reviewed is not None and patch != reviewed:
            raise WorkspaceError("changes since review; inspect the updated diff before export")
        dest=Path(destination).expanduser().resolve(); dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(patch,encoding="utf-8"); return dest
    def cleanup(self, worktree, *, discard_changes=False):
        path=Path(worktree).resolve()
        if path not in self._worktrees: raise WorkspaceError("unknown worktree")
        if not discard_changes and _git(path, "status", "--porcelain", "--ignored"):
            raise WorkspaceError("Worktree contains changes. Review them before explicit removal.")
        args = ["worktree", "remove"]
        if discard_changes:
            args.append("--force")
        _git(self.project.root, *args, str(path))
        # Preserve the branch, including commits made in the worktree.
        self._worktrees.remove(path)

    def close(self):
        with self._lock:
            self._closed = True
            commands = tuple(self._active)
            previews = tuple(self._previews)
        for command in commands:
            command.cancel()
        for preview in previews:
            preview.stop()
        # A normal shutdown must never discard work or delete branches.
    def __enter__(self): return self
    def __exit__(self,*exc): self.close()
    def _receipt(self,kind,cwd,argv,returncode,timed_out,cancelled):
        item={"execution": "offline" if self.isolated else "host", "at":datetime.now(timezone.utc).isoformat(),"kind":kind,"cwd":str(cwd),"argv":list(argv),
              "returncode":returncode,"timed_out":timed_out,"cancelled":cancelled}
        self.receipts.append(item); return dict(item)
    def export_receipts(self,destination):
        dest=Path(destination).expanduser().resolve(); dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(json.dumps(self.receipts,indent=2)+"\n",encoding="utf-8"); return dest

class Preview:
    """Long-running local preview process; caller supplies the local server command."""
    def __init__(self,grant,cwd,argv,limit):
        if not argv or any(not isinstance(x,str) or not x for x in argv): raise WorkspaceError("preview command must be an argument list")
        if limit<1 or limit>2_000_000: raise WorkspaceError("preview output limit out of range")
        self.grant,self.cwd,self.argv,self.limit=grant,cwd,tuple(argv),limit
        self.proc=None; self.output=bytearray(); self.truncated=False
    def start(self):
        try: self.proc=self.grant._launch(self.argv, self.cwd, subprocess.STDOUT)
        except OSError as exc: raise WorkspaceError(f"could not start preview: {exc}") from exc
        def drain():
            while True:
                data=os.read(self.proc.stdout.fileno(),4096)
                if not data: break
                remaining=self.limit-len(self.output)
                if remaining>0: self.output.extend(data[:remaining])
                if len(data)>remaining: self.truncated=True
        self.reader=Thread(target=drain,daemon=True); self.reader.start()
        self.grant._receipt("preview-start",self.cwd,self.argv,None,False,False)
    def stop(self):
        if self.proc and self.proc.poll() is None: _terminate(self.proc)
        if self.proc: self.proc.wait(); self.proc.stdin.close()
        self.reader.join(timeout=2)
        self.proc.stdout.close()
        self.grant._receipt("preview-stop",self.cwd,self.argv,self.proc.returncode if self.proc else None,False,False)
        self.grant._previews.discard(self)
    def logs(self): return self.output.decode(errors="replace"),self.truncated
    @property
    def running(self): return bool(self.proc and self.proc.poll() is None)
    def __enter__(self): return self
    def __exit__(self,*exc): self.stop()

def _inside(root: Path, relative: str) -> Path:
    rel=Path(relative)
    if rel.is_absolute() or ".." in rel.parts: raise WorkspaceError("path must stay inside project")
    result=(root/rel).resolve(strict=False)
    if not result.is_relative_to(root): raise WorkspaceError("path escapes project root")
    return result

def _git(cwd: Path,*args: str,check=True) -> str:
    p=subprocess.run(["git",*args],cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=15)
    if check and p.returncode: raise WorkspaceError(p.stderr.strip() or "git command failed")
    return p.stdout.strip()

def _spawn(argv, cwd, stderr):
    # A private pipe makes loss of the owner observable even after SIGKILL.
    # Only the supervisor owns the child PID. Never signal a PID from disk.
    if os.name != "posix" or not hasattr(os, "waitid") or not hasattr(os, "WNOWAIT"):
        raise WorkspaceError("host execution needs POSIX process supervision")
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as status:
        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", str(Path(__file__).resolve()), str(write_fd), *argv],
                cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                start_new_session=True, pass_fds=(write_fd,),
            )
        finally:
            os.close(write_fd)
        message = status.read()
        if message != b"ok":
            with proc:
                proc.stdin.close()
            raise OSError(message.decode(errors="replace") or "supervisor failed")
        return proc


def _terminate(proc):
    # Closing the lease is also how cancellation and timeout request cleanup.
    proc.stdin.close()
    proc.wait(timeout=3)


def _supervise(status_fd, argv):
    with os.fdopen(status_fd, "wb", buffering=0) as status:
        try:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            status.write(str(exc).encode(errors="replace"))
            return 127
        try:
            status.write(b"ok")
        except BrokenPipeError:
            pass  # Owner died during startup. Its lease will also be closed.
    try:
        # Keep the leader unreaped until group cleanup so its ID cannot be reused.
        while not os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
            if select.select([0], [], [], 0.05)[0]:
                os.killpg(child.pid, signal.SIGTERM)
                time.sleep(0.15)
                break
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        code = child.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(_supervise(int(sys.argv[1]), sys.argv[2:]))
