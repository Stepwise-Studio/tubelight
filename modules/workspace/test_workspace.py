import os
from pathlib import Path
import subprocess
import tempfile
import sys
import threading
import time
import unittest

from workspace import Project, WorkspaceError

class WorkspaceTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux" and Path("/usr/bin/bwrap").exists(), "needs bubblewrap")
    def test_offline_project_handoff(self):
        from concurrent.futures import ThreadPoolExecutor
        tasks = Path(self.tmp.name) / "tasks"
        patch = Path(self.tmp.name) / "review.patch"
        preview_script = """
from http.server import HTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.request import urlopen
server = HTTPServer(('127.0.0.1', 0), SimpleHTTPRequestHandler)
Thread(target=server.serve_forever, daemon=True).start()
with urlopen(f'http://127.0.0.1:{server.server_port}/index.html', timeout=2) as response:
    assert response.status == 200
    print(response.read().decode(), flush=True)
import time
time.sleep(60)
"""
        with ThreadPoolExecutor(max_workers=1) as workers:
            with self.project.grant_execution(tasks, isolated=True) as grant:
                tree = grant.create_worktree("acceptance")
                (tree/"build.py").write_text(
                    "from pathlib import Path\nPath('index.html').write_text('<b>' + Path('hello.txt').read_text().strip() + '</b>')\n")
                (tree/"test_build.py").write_text(
                    "from pathlib import Path\nimport unittest\nclass Page(unittest.TestCase):\n"
                    "    def test_html(self): self.assertEqual(Path('index.html').read_text(), '<b>hello</b>')\n")
                for args in (["python3", "build.py"], ["python3", "-B", "-m", "unittest", "test_build"]):
                    result = grant.run(tree, args).run()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.receipt["execution"], "offline")
                missing = grant.run(tree, ["no-such-tool-tubelight"]).run()
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("no-such-tool-tubelight", missing.stderr)
                preview = grant.start_preview(tree, ["python3", "-c", preview_script])
                deadline = time.monotonic() + 5
                while "<b>hello</b>" not in preview.logs()[0] and time.monotonic() < deadline:
                    time.sleep(.025)
                self.assertIn("<b>hello</b>", preview.logs()[0])
                self.assertTrue(preview.running)
                for marker in ("cancel", "shutdown"):
                    cmd = grant.run(tree, ["python3", "-c",
                        f"import time; open('{marker}', 'w').close(); time.sleep(60)"], timeout=10)
                    done = workers.submit(cmd.run)
                    deadline = time.monotonic() + 3
                    while not (tree/marker).exists() and time.monotonic() < deadline:
                        time.sleep(.025)
                    self.assertTrue((tree/marker).exists())
                    (tree/marker).unlink()
                    if marker == "cancel":
                        cmd.cancel()
                        self.assertTrue(done.result(timeout=3).receipt["cancelled"])
                        self.assertTrue(preview.running)
                pending = grant.run(tree, ["true"])
            self.assertTrue(done.result(timeout=3).cancelled)
            self.assertFalse(preview.running)
            with self.assertRaises(WorkspaceError):
                pending.run()
        old = grant.diff(tree)
        (tree/"hello.txt").write_text("retained edit\n")
        with self.assertRaises(WorkspaceError):
            grant.export_diff(tree, patch, reviewed=old)
        self.assertFalse(patch.exists())
        with self.project.grant_execution(tasks, isolated=True) as reopened:
            reopened.resume_worktree(tree)
            reviewed = reopened.diff(tree)
            self.assertIn("+retained edit", reviewed)
            reopened.export_diff(tree, patch, reviewed=reviewed)
            self.assertEqual(patch.read_text(), reviewed)
            subprocess.run(["git", "apply", "--check", str(patch)], cwd=self.root, check=True)
            self.assertEqual(self.project.read_text("hello.txt"), "hello\n")
            with self.assertRaises(WorkspaceError):
                reopened.cleanup(tree)
            reopened.cleanup(tree, discard_changes=True)

    @unittest.skipUnless(sys.platform == "linux" and Path("/usr/bin/bwrap").exists(), "needs bubblewrap")
    def test_isolated_build_and_preview(self):
        from unittest.mock import patch
        with self.project.grant_execution(Path(self.tmp.name)/"jobs", isolated=True) as grant:
            tree = grant.create_worktree("offline-build")
            script = """
import os, socket, pathlib
assert 'TL_SECRET' not in os.environ
assert not pathlib.Path(%r).exists()
assert not pathlib.Path('/var/run/docker.sock').exists()
assert set(name for _,name in socket.if_nameindex()) <= {'lo'}
pathlib.Path('hello.txt').write_text('offline build')
""" % str(self.root)
            with patch.dict(os.environ, TL_SECRET="test"):
                result = grant.run(tree, ["python3", "-c", script]).run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("offline build", grant.diff(tree))
            self.assertEqual(self.project.read_text("hello.txt"), "hello\n")
            with grant.start_preview(tree, ["python3", "-u", "-m", "http.server", "0", "--bind", "127.0.0.1"]) as preview:
                for _ in range(100):
                    if "Serving HTTP" in preview.logs()[0]: break
                    time.sleep(.02)
                self.assertIn("Serving HTTP", preview.logs()[0])
            self.assertFalse(preview.running)
            with patch("workspace.sys.platform", "unsupported"):
                with self.assertRaises(WorkspaceError):
                    grant.run(tree, ["true"]).run()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)/"source"; self.root.mkdir()
        subprocess.run(["git","init","-q",str(self.root)],check=True)
        subprocess.run(["git","-C",str(self.root),"config","user.email","fixture@example.test"],check=True)
        subprocess.run(["git","-C",str(self.root),"config","user.name","Fixture"],check=True)
        (self.root/"hello.txt").write_text("hello\n")
        subprocess.run(["git","-C",str(self.root),"add","."],check=True)
        subprocess.run(["git","-C",str(self.root),"commit","-qm","fixture"],check=True)
        self.project=Project.open(self.root)
    def tearDown(self): self.tmp.cleanup()
    def test_environment_is_read_only(self):
        (self.root / "package.json").write_text("invalid JSON")
        (self.root / "pnpm-lock.yaml").touch()
        (self.root / "Cargo.toml").symlink_to("hello.txt")
        (self.root / ".devcontainer").symlink_to(self.root)
        (self.root / "devcontainer.json").touch()
        self.assertEqual(self.project.environment(), {"node": ["package.json", "pnpm-lock.yaml"]})

    def test_readonly_and_escape(self):
        self.assertFalse(self.project.writable)
        self.assertEqual("hello\n",self.project.read_text("hello.txt"))
        with self.assertRaises(WorkspaceError): self.project.read_text("../outside")
        self.assertEqual("hello\n",(self.root/"hello.txt").read_text())
    def test_worktree_command_diff_export_cleanup(self):
        grant=self.project.grant_execution(Path(self.tmp.name)/"tasks")
        tree=grant.create_worktree("fixture-task")
        result=grant.run(tree,["python3","-c","from pathlib import Path; Path('hello.txt').write_text('changed\\n')"]).run()
        self.assertEqual(0,result.returncode)
        self.assertIn("changed",grant.diff(tree))
        output=grant.export_diff(tree,Path(self.tmp.name)/"review.patch")
        self.assertIn("changed",output.read_text())
        self.assertEqual("hello\n",(self.root/"hello.txt").read_text())
        with self.assertRaises(WorkspaceError):
            grant.cleanup(tree)
        grant.cleanup(tree, discard_changes=True)
    def test_bounded_output_timeout_and_cancel(self):
        grant=self.project.grant_execution(Path(self.tmp.name)/"tasks")
        tree=grant.create_worktree("bounded-task")
        result=grant.run(tree,["python3","-c","print('x'*10000)"],output_limit=200).run()
        self.assertTrue(result.truncated); self.assertLessEqual(len(result.stdout)+len(result.stderr),200)
        result=grant.run(tree,["python3","-c","import time; time.sleep(5)"],timeout=.1).run()
        self.assertTrue(result.timed_out)
        cmd=grant.run(tree,["python3","-c","import time; time.sleep(5)"])
        box=[]; worker=threading.Thread(target=lambda:box.append(cmd.run())); worker.start(); time.sleep(.1); cmd.cancel(); worker.join(3)
        self.assertFalse(worker.is_alive()); self.assertTrue(box[0].cancelled)
        grant.cleanup(tree)
    @unittest.skipUnless(os.name == "posix" and hasattr(os, "WNOWAIT"), "POSIX supervisor")
    def test_owner_crash_stops_processes_and_preserves_edits(self):
        import fcntl
        tasks = Path(self.tmp.name) / "tasks"
        child = """
import fcntl, time, sys
f = open(sys.argv[1], 'w')
fcntl.flock(f, fcntl.LOCK_EX)
f.write('unsaved')
f.flush()
time.sleep(30)
"""
        owner = """
from workspace import Project
import sys
grant = Project.open(sys.argv[1]).grant_execution(sys.argv[2])
tree = grant.create_worktree('crash-task')
cmd = [sys.executable, '-c', sys.argv[3]]
grant.start_preview(tree, cmd + ['preview'])
grant.run(tree, cmd + ['command']).run()
"""
        with subprocess.Popen([sys.executable, "-c", owner, str(self.root), str(tasks), child],
                              cwd=Path(__file__).parent) as proc:
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    files = list(tasks.glob("task-*/checkout/[pc]*"))
                    if len(files) == 2 and all(f.read_text() == 'unsaved' for f in files):
                        break
                    time.sleep(.025)
                else:
                    self.fail("processes did not start")
            finally:
                proc.kill()
        for path in files:
            with path.open() as handle:
                deadline = time.monotonic() + 3
                while True:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            self.fail("orphaned workspace process")
                        time.sleep(.025)
        grant = self.project.grant_execution(tasks)
        tree = grant.resume_worktree(files[0].parent)
        self.assertIn('unsaved', grant.diff(tree))
        with self.assertRaises(WorkspaceError):
            grant.cleanup(tree)
        with self.assertRaises(WorkspaceError):
            grant.run(tree, ["no-such-tool-tubelight"]).run()
        fake = tasks / "task-fake" / "checkout"
        fake.mkdir(parents=True)
        with self.assertRaises(WorkspaceError):
            grant.resume_worktree(fake)
        grant.cleanup(tree, discard_changes=True)

    def test_dirty_source_refuses_grant(self):
        (self.root/"hello.txt").write_text("local edit")
        with self.assertRaises(WorkspaceError): self.project.grant_execution(Path(self.tmp.name)/"tasks")
    def test_untracked_preview_receipts_and_shutdown(self):
        grant=self.project.grant_execution(Path(self.tmp.name)/"tasks")
        tree=grant.create_worktree("preview-task")
        (tree/"new.txt").write_text("new content\n")
        self.assertIn("new content",grant.diff(tree))
        res=grant.run(tree,["python3","-c","pass"]).run()
        self.assertIsNotNone(res.receipt)
        preview=grant.start_preview(tree,["python3","-u","-c","import time; print('ready'); time.sleep(30)"])
        deadline=time.monotonic()+2
        while "ready" not in preview.logs()[0] and time.monotonic()<deadline: time.sleep(.02)
        self.assertTrue(preview.running)
        self.assertIn("ready",preview.logs()[0])
        receipt_file=grant.export_receipts(Path(self.tmp.name)/"receipts.json")
        self.assertIn('"command"',receipt_file.read_text())
        grant.close()
        self.assertFalse(preview.running)
        self.assertEqual((tree / "new.txt").read_text(), "new content\n")
        grant.cleanup(tree, discard_changes=True)
        self.assertFalse(tree.exists())
        self.assertFalse(grant._worktrees)

if __name__=="__main__": unittest.main()
