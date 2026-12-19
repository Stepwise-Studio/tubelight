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
