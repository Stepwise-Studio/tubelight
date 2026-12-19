"""Offline CPU baseline. Run python -m evals.local_baseline on the same host before and after a change."""
import json
import platform
from statistics import median, quantiles
from time import perf_counter_ns, process_time_ns

from app import memgraph, results


def measure(fn):
    for _ in range(5):
        fn()
    samples = []
    start = process_time_ns()
    for _ in range(100):
        t = perf_counter_ns()
        fn()
        samples.append((perf_counter_ns() - t) / 1e6)
    return {"mean_cpu_ms": (process_time_ns() - start) / len(samples) / 1e6,
            "p50_ms": median(samples), "p95_ms": quantiles(samples, n=100, method="inclusive")[94]}


def main():
    episodes = [{str((i + k) % 500) for k in range(4)} for i in range(2000)]
    graph = memgraph.links(episodes)
    mail = [{"subject": str(i), "body": "sample " * 200} for i in range(100)]
    assert len(graph) == 500 and memgraph.spread(graph, {"0"})["0"] > 0
    assert 0 < len(results.fit(mail)) <= results.BUDGET
    print(json.dumps({"python": platform.python_version(), "machine": platform.machine(),
                      "build_links": measure(lambda: memgraph.links(episodes)),
                      "spread": measure(lambda: memgraph.spread(graph, {"0"})),
                      "fit_mail": measure(lambda: results.fit(mail))}, indent=2))


if __name__ == "__main__":
    main()
