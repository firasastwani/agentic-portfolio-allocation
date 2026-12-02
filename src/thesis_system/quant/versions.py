import contextlib
import hashlib
import os
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile


def version_path(library: Path, digest: str) -> Path:
    """Resolve a content-addressed source strictly inside the library."""
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Invalid tool digest")
    path = library / "versions" / digest / "tool.py"
    if path.resolve() != library.resolve() / "versions" / digest / "tool.py":
        raise ValueError("Version path contains a symbolic link")
    return path


def retain_version(library: Path, digest: str, source: bytes) -> Path:
    if hashlib.sha256(source).hexdigest() != digest:
        raise ValueError("Tool source differs from its pinned hash")
    path = version_path(library, digest)
    path.parent.mkdir(parents=True, exist_ok=True)

    with NamedTemporaryFile(dir=path.parent) as temporary:
        temporary.write(source)
        temporary.flush()
        with contextlib.suppress(FileExistsError):
            os.link(temporary.name, path)
    if path.read_bytes() != source:
        raise ValueError("Immutable tool version differs from source")
    return path


def producer_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()
