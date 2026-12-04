"""Docker sandbox runner for all agent-written code (plan 7.7).

No network, no credentials, non-root, read-only root filesystem except a scratch volume,
read-only input files, and CPU/memory/wall-time limits. Output is JSON, schema-validated by
the host before use.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

DEFAULT_OUTPUT_LIMIT_BYTES = 1_000_000


class SandboxError(RuntimeError):
    """A candidate tool did not produce a safe, usable sandbox result."""


class SandboxConfigurationError(SandboxError):
    """The host attempted to start a sandbox without mandatory confinement settings."""


@dataclass(frozen=True)
class SandboxLimits:
    cpus: float
    memory_mb: int
    wall_time_s: int

    def __post_init__(self) -> None:
        if self.cpus <= 0 or self.memory_mb <= 0 or self.wall_time_s <= 0:
            raise ValueError("Sandbox CPU, memory, and wall-time limits must be positive")


def _validated_file(path: Path, *, label: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_file():
        raise SandboxConfigurationError(f"Sandbox {label} must be an existing regular file: {path}")
    return resolved


def _pinned_image(image: str) -> str:
    if "@sha256:" not in image:
        raise SandboxConfigurationError("Sandbox image must be pinned by immutable sha256 digest")
    return image


def run_in_sandbox(
    entrypoint: Path,
    input_files: list[Path],
    limits: SandboxLimits,
    *,
    image: str,
    output_limit_bytes: int = DEFAULT_OUTPUT_LIMIT_BYTES,
    dependencies: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    with TemporaryDirectory(prefix="quant-deps-") as directory:
        mounts = []
        for name, source in (dependencies or {}).items():
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
                raise SandboxConfigurationError("Invalid dependency identifier")
            file = Path(directory) / f"quantdep_{name}.py"
            file.write_bytes(source)
            mounts.extend(["--mount", f"type=bind,src={file},dst=/deps/{file.name},readonly"])
        return _run(
            entrypoint,
            input_files,
            limits,
            image=image,
            output_limit_bytes=output_limit_bytes,
            dependency_mounts=mounts,
        )


def _run(
    entrypoint: Path,
    input_files: list[Path],
    limits: SandboxLimits,
    *,
    image: str,
    output_limit_bytes: int,
    dependency_mounts: list[str],
) -> dict[str, Any]:
    """Run an agent-written Python entrypoint in a locked-down Docker container.

    ``input_files`` must already be sanitized, run-specific data or explicitly selected tool
    dependencies. They are individually mounted read-only and passed as positional paths under
    ``/inputs``. The entrypoint writes one JSON object to stdout; its filesystem writes disappear
    with the container. A mutable image tag is deliberately rejected rather than weakening a
    financial-code boundary.
    """
    tool = _validated_file(entrypoint, label="entrypoint")
    if tool.suffix != ".py":
        raise SandboxConfigurationError("Sandbox entrypoint must be a Python module")
    inputs = [_validated_file(path, label="input") for path in input_files]
    if len(set(inputs)) != len(inputs):
        raise SandboxConfigurationError("Sandbox input files must be unique")
    if output_limit_bytes <= 0:
        raise ValueError("Sandbox output limit must be positive")

    mounts = [
        "--mount",
        f"type=bind,src={tool},dst=/tool/{tool.name},readonly",
    ]
    input_arguments: list[str] = []
    for index, input_file in enumerate(inputs):
        destination = f"/inputs/{index:02d}-{input_file.name}"
        mounts.extend(["--mount", f"type=bind,src={input_file},dst={destination},readonly"])
        input_arguments.append(destination)

    # Capturing through a bounded temporary file prevents a malicious candidate from filling the
    # host process's stdout buffer. The container has no writable layer; /tmp and /scratch are the
    # only small, in-memory writable locations.
    wrapper = (
        'python /tool/"$0" "$@" > /tmp/result.json 2> /tmp/stderr; status=$?; '
        'if [ "$status" -ne 0 ]; then head -c 16384 /tmp/stderr >&2; exit "$status"; fi; '
        f'test "$(wc -c < /tmp/result.json)" -le {output_limit_bytes} || exit 70; '
        "cat /tmp/result.json"
    )
    command = [
        "docker",
        "run",
        "--pull=never",
        "--rm",
        "--network",
        "none",
        "--user",
        "65534:65534",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--read-only",
        "--pids-limit",
        "256",
        "--cpus",
        str(limits.cpus),
        "--memory",
        f"{limits.memory_mb}m",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,noexec,size=64m",
        "--tmpfs",
        "/scratch:rw,nosuid,nodev,noexec,size=64m",
        "--workdir",
        "/scratch",
        *mounts,
        *dependency_mounts,
        "--env",
        "PYTHONPATH=/deps",
        _pinned_image(image),
        "sh",
        "-c",
        wrapper,
        tool.name,
        *input_arguments,
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=limits.wall_time_s,
        )
    except FileNotFoundError as error:
        raise SandboxError("Docker is unavailable; quantitative tools cannot run") from error
    except subprocess.TimeoutExpired as error:
        raise SandboxError(f"Sandbox exceeded {limits.wall_time_s}s wall-time limit") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip()[:16_384]
        raise SandboxError(f"Sandbox exited with code {completed.returncode}: {detail}")
    try:
        output = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise SandboxError("Sandbox output must be one valid JSON object") from error
    if not isinstance(output, dict):
        raise SandboxError("Sandbox output must be a JSON object")
    return output
