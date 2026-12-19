# Tubelight Storage v1

The installable [Python package](../../agent-service/tubelight_storage) lives in the server build context so a checkout, container and bundled desktop runtime use the same code. It requires Python 3.10+ and has no runtime dependencies. From the repository root run `pip install ./agent-service/tubelight_storage`.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from tubelight_storage import API_VERSION, object_path, publish, read_verified

assert API_VERSION == 1
with TemporaryDirectory() as root:
    path = object_path(Path(root), "example")
    digest = publish(path, b"hello")
    assert read_verified(path, 5, digest) == b"hello"
```

Use a trusted, application-owned directory on a filesystem supporting hard links. The caller authorizes the key and creates parent directories. Resolve an object path before use. The path check rejects traversal and existing symlinks. It assumes no other actor can replace directory entries between validation and use. The module does not supply tenant authorization or encryption.

Publication uses a flushed temporary file and an atomic hard link. Existing destinations raise `FileExistsError`. Desktop migration passes `replay=True` to accept an identical prior object after interruption. Size or SHA-256 mismatch raises `ValueError`. An I/O error after linking may leave a complete destination. Verify it before retrying. POSIX publication syncs the containing directory and its parent.

[Hosted attachments](../../agent-service/app/blobs.py) own mount checks, owner scope and signed links. [Desktop Vault](../../agent-service/local_runtime/file_store.py) owns UUID validation, SQLite metadata and snapshot migration. [Contract tests](../../agent-service/tests/test_storage_contract.py) exercise both.
