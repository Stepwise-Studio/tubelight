"""Exercise the same process boundary as the native launcher with an isolated database."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import httpx


class SidecarTest(unittest.TestCase):
    def test_restart(self):
        binary = os.getenv("TL_TEST_RUNTIME")
        command = [binary] if binary else [sys.executable, "-I", str(Path(__file__).with_name("sidecar.py"))]
        with tempfile.TemporaryDirectory(prefix="Tubelight test ü ") as root:
            previous = None
            for _ in range(2):
                with subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                    env={**os.environ, "TL_LOCAL_DB": str(Path(root) / "session.sqlite")},
                ) as process:
                    try:
                        base, token = process.stdout.readline().strip().split("#")
                        self.assertTrue(base.startswith("http://127.0.0.1:"))
                        self.assertEqual(len(token), 43)
                        with httpx.Client(base_url=base, trust_env=False) as client:
                            self.assertEqual(client.get("/").status_code, 200)
                            route = "/local/v1/teammates"
                            if previous:
                                client.headers["Authorization"] = "Bearer " + previous
                            self.assertEqual(client.get(route).status_code, 401)
                            client.headers["Authorization"] = "Bearer " + token
                            if not previous:
                                client.post(route, json={"name": "Ada"}).raise_for_status()
                            self.assertEqual([r["name"] for r in client.get(route).json()], ["Ada"])
                            previous = token
                    finally:
                        process.stdin.close()
                        try:
                            self.assertEqual(process.wait(timeout=6), 0)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            raise


if __name__ == "__main__":
    unittest.main()
