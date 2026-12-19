# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["pyinstaller==6.22.3", "fastapi==0.141.1", "httpx==0.28.1", "pydantic==2.13.5", "uvicorn==0.54.0"]
# ///
"""Create an unsigned, relocatable desktop preview archive from a portable shell build."""
import hashlib
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent
service = root.parent / "agent-service"


def main():
    windows = sys.platform == "win32"
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    shell = Path(sys.argv[2]).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        bundle = stage / "Tubelight"
        command = [sys.executable, "-m", "PyInstaller", "--name", "runtime", "--onedir",
                   "--distpath", str(bundle), "--workpath", str(stage / "work"),
                   "--specpath", tmp, "--log-level", "WARN", "--noupx", "--paths", str(service)]
        for relative in ("local_runtime/web", "app/faces", "app/fonts"):
            command.extend(["--add-data", f"{service / relative}:{relative}"])
        subprocess.run([*command, str(root / "sidecar.py")], check=True, cwd=stage)
        shutil.copy2(shell, bundle / ("Tubelight.exe" if windows else "Tubelight"))
        shutil.copy2(root.parent / "LICENSE", bundle)
        shutil.copy2(root / "README.md", bundle)
        name = f"Tubelight-Desktop-{platform.system()}-{platform.machine()}"
        archive = Path(shutil.make_archive(str(output / name), "zip" if windows else "gztar", stage, bundle.name))
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        Path(str(archive) + ".sha256").write_text(f"{digest}  {archive.name}\n")
        print(archive)


if __name__ == "__main__":
    main()
