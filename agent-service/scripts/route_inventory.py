"""Run from agent-service with python -m scripts.route_inventory."""
from pathlib import Path

from fastapi.routing import APIWebSocketRoute

from app.main import app

TARGET = Path(__file__).resolve().parents[2] / "docs" / "ROUTES.md"


def inventory():
    rows = ["# Service routes", "", "Regenerate from the service directory with `python -m scripts.route_inventory`.",
            "See [the contract](CONTRACT.md) for behavior and the running server's `/openapi.json` for HTTP schemas.",
            "", "| Path | Methods |", "| --- | --- |"]
    paths = {path: sorted(m.upper() for m in methods) for path, methods in app.openapi()["paths"].items()}
    for route in app.routes:
        if isinstance(route, APIWebSocketRoute):
            paths.setdefault(route.path, []).append("WebSocket")
    return "\n".join(rows + [f"| `{p}` | {', '.join(paths[p])} |" for p in sorted(paths)]) + "\n"


if __name__ == "__main__":
    TARGET.write_text(inventory(), encoding="utf-8")
