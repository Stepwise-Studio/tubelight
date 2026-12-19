import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("runner", Path(__file__).parents[1]/"runner/tubelight-runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
config = {"url": "https://example.invalid", "token": "secret"}


@pytest.mark.parametrize("status", [530, 502, None, 204, 403])
def test_poll(monkeypatch, capsys, status):
    now = 0
    starts = []

    def request(*args, **kwargs):
        starts.append(now)
        if status is None:
            raise TimeoutError
        return status, None

    monkeypatch.setattr(runner, "api", request)
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(runner.random, "uniform", lambda a, b: a)
    gate = runner.PollGate()
    for now in range(18000):
        if gate.ready(config):
            gate.request(config, {})
    raw = capsys.readouterr().out
    assert "secret" not in raw
    logs = [json.loads(line) for line in raw.splitlines()]
    assert len(logs) == len(starts)
    if status == 403:
        assert starts == [0]
        assert gate.ready(dict(config, token="new"))
    elif status == 204:
        assert starts == list(range(0, 18000, 2))
    else:
        assert starts[:7] == [0, 2, 6, 14, 30, 62, 362]
        assert len(starts) == 65
        assert logs[6]["probe"] and logs[6]["breaker"] == "open"
        now = gate.due
        status = 204
        gate.request(config, {})
        assert gate.failures == 0 and gate.due == now + 2


def test_one_loop_per_profile(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "CONF", tmp_path)
    entered = []

    def loop():
        entered.append(True)
        if len(entered) == 1:
            runner.run()

    monkeypatch.setattr(runner, "_run", loop)
    runner.run()
    assert len(entered) == 1
    runner.run()
    assert len(entered) == 2
