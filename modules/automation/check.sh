#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/pkg"
cp ../../agent-service/tubelight_automation/{pyproject.toml,__init__.py} "$tmp/pkg/"
cp consumer.py "$tmp/"
cd "$tmp"
uv build --wheel pkg -o dist
uv venv venv
uv pip install --python venv/bin/python dist/*.whl
venv/bin/python -I consumer.py
