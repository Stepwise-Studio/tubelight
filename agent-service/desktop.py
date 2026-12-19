# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi==0.141.1", "httpx==0.28.1", "pydantic==2.13.5", "uvicorn==0.54.0"]
# ///
"""Launch with uv run agent-service/desktop.py from a source checkout."""
from local_runtime.__main__ import main

if __name__ == "__main__":
    main()
