"""Docker sandbox runner for all agent-written code (plan 7.6).

No network, no credentials, non-root, read-only root filesystem except a scratch volume,
read-only input files, and CPU/memory/wall-time limits. Output is JSON, schema-validated by
the host before use.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SandboxLimits:
    cpus: float
    memory_mb: int
    wall_time_s: int


def run_in_sandbox(
    entrypoint: Path, input_files: list[Path], limits: SandboxLimits
) -> dict[str, Any]:
    raise NotImplementedError("phase 0/2")
