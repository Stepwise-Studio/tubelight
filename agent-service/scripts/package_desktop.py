# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyinstaller==6.22.3", "fastapi==0.141.1", "httpx==0.28.1", "pydantic==2.13.5", "uvicorn==0.54.0"]
# ///
"""Build on each target OS. This is a local preview, not a signed release."""
import hashlib
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = f"Tubelight-Local-{platform.system()}-{platform.machine()}"
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        cmd = [sys.executable, "-m", "PyInstaller", "--name", "Tubelight", "--onedir",
               "--distpath", str(stage / "dist"), "--workpath", str(stage / "work"),
               "--specpath", tmp, "--log-level", "WARN", "--noupx"]
        for relative in ("local_runtime/web", "app/faces", "app/fonts"):
            cmd.extend(["--add-data", f"{root / relative}:{relative}"])
        subprocess.run([*cmd, str(root / "desktop.py")], check=True, cwd=root)
        bundle = stage / "dist" / "Tubelight"
        shutil.copy(root.parent / "LICENSE", bundle / "LICENSE")
        shutil.copy(root.parent / "docs/LOCAL.md", bundle / "LOCAL.md")
        fmt = "zip" if sys.platform == "win32" else "gztar"
        archive = Path(shutil.make_archive(str(output / name), fmt, bundle.parent, bundle.name))
        with archive.open('rb') as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        Path(str(archive) + ".sha256").write_text(f"{digest}  {archive.name}\n")
        print(archive)


if __name__ == "__main__":
    main()
