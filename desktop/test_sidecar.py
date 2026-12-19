"""Exercise the same process boundary as the native launcher with an isolated database."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import httpx


class LocalModel(BaseHTTPRequestHandler):
    """Deterministic loopback provider for packaged binaries on all CI runners."""

    def reply(self, data):
        payload = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_error(404)
        self.reply({"data": [{"id": "fixture"}]})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["model"] != "fixture" or self.headers.get("Authorization"):
            return self.send_error(400)
        self.server.calls.append(body["messages"][-1]["content"])
        self.reply({"choices": [{"message": {"content": "Received"}}]})


class SidecarTest(unittest.TestCase):
    def test_restart(self):
        provider = HTTPServer(("127.0.0.1", 0), LocalModel)
        provider.calls = []
        self.addCleanup(provider.server_close)
        Thread(target=provider.serve_forever, daemon=True).start()
        self.addCleanup(provider.shutdown)
        env = {k: v for k, v in os.environ.items() if not k.startswith("TL_LOCAL_")}
        env["TL_LOCAL_MODEL_URL"] = f"http://127.0.0.1:{provider.server_port}/v1"
        binary = os.getenv("TL_TEST_RUNTIME")
        command = [binary] if binary else [sys.executable, "-I", str(Path(__file__).with_name("sidecar.py"))]
        with tempfile.TemporaryDirectory(prefix="Tubelight test ü ") as root:
            previous = None
            for _ in range(2):
                with subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                    env={**env, "TL_LOCAL_DB": str(Path(root) / "session.sqlite")},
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
                                ada = client.post(route, json={"name": "Ada"}).raise_for_status().json()
                                client.post("/local/v1/model", json={"model": "fixture"}).raise_for_status()
                                thread = client.post("/local/v1/threads", json={
                                    "title": "Handoff", "teammate_ids": [ada["id"]],
                                }).raise_for_status().json()
                                path = "/local/v1/threads/" + thread["id"] + "/messages"
                                message = {"text": "Test message", "client_id": "handoff"}
                                receipt = client.post(path, json=message).raise_for_status().json()
                                self.assertEqual(receipt["provider_status"], "ok")
                                task = client.post("/local/v1/tasks", json={"text": "Check files"}).raise_for_status().json()
                                file = client.post("/local/v1/files", params={"name": "Olá.txt"},
                                                   content=b"offline").raise_for_status().json()
                            else:
                                self.assertEqual(client.get("/local/v1/status").json()["model"], "fixture")
                                self.assertEqual(client.post(path, json=message).json(), receipt)
                                self.assertEqual(provider.calls, ["Test message"])
                                self.assertEqual([m["text"] for m in client.get(path).json()],
                                                 ["Test message", "Received"])
                                self.assertEqual(client.get("/local/v1/tasks").json()[0]["id"], task["id"])
                                self.assertEqual(client.get("/local/v1/files/" + file["id"]).content, b"offline")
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
