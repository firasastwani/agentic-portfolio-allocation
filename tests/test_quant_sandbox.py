from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from thesis_system.quant.sandbox import (
    SandboxConfigurationError,
    SandboxError,
    SandboxLimits,
    run_in_sandbox,
)

IMAGE = "python:3.13-slim@sha256:" + "a" * 64


def _files(tmp_path: Path) -> tuple[Path, Path]:
    tool = tmp_path / "candidate.py"
    tool.write_text("print('{}')\n")
    input_file = tmp_path / "snapshot.json"
    input_file.write_text("{}\n")
    return tool, input_file


def test_sandbox_command_has_required_isolation_and_json_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, input_file = _files(tmp_path)
    captured: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> CompletedProcess[str]:
        captured["command"] = command
        captured["kwargs"] = kwargs
        return CompletedProcess(command, 0, '{"answer": 42}', "")

    monkeypatch.setattr("thesis_system.quant.sandbox.subprocess.run", fake_run)
    result = run_in_sandbox(tool, [input_file], SandboxLimits(1, 256, 5), image=IMAGE)

    command = captured["command"]
    assert result == {"answer": 42}
    assert command[command.index("--network") : command.index("--network") + 2] == [
        "--network",
        "none",
    ]
    assert "--read-only" in command
    assert command[command.index("--user") : command.index("--user") + 2] == [
        "--user",
        "65534:65534",
    ]
    assert "--cap-drop" in command and command[command.index("--cap-drop") + 1] == "ALL"
    assert "no-new-privileges:true" in command
    assert command.count("--mount") == 2
    assert captured["kwargs"]["timeout"] == 5


def test_sandbox_rejects_mutable_image_and_non_object_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, _ = _files(tmp_path)
    with pytest.raises(SandboxConfigurationError, match="sha256"):
        run_in_sandbox(tool, [], SandboxLimits(1, 256, 5), image="python:3.13-slim")

    monkeypatch.setattr(
        "thesis_system.quant.sandbox.subprocess.run",
        lambda *args, **kwargs: CompletedProcess(args[0], 0, "[]", ""),
    )
    with pytest.raises(SandboxError, match="JSON object"):
        run_in_sandbox(tool, [], SandboxLimits(1, 256, 5), image=IMAGE)


def test_sandbox_rejects_invalid_limits_and_fails_closed_on_docker_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, _ = _files(tmp_path)
    with pytest.raises(ValueError, match="positive"):
        SandboxLimits(0, 256, 5)

    def docker_missing(*args: Any, **kwargs: Any) -> CompletedProcess[str]:
        raise FileNotFoundError

    monkeypatch.setattr("thesis_system.quant.sandbox.subprocess.run", docker_missing)
    with pytest.raises(SandboxError, match="Docker"):
        run_in_sandbox(tool, [], SandboxLimits(1, 256, 5), image=IMAGE)
