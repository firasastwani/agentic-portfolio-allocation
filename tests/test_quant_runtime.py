from pathlib import Path
from typing import Any

import pytest

from thesis_system.config import QuantSandboxConfig
from thesis_system.quant.registry import ToolEntry
from thesis_system.quant.runtime import run_saved_tool


def _entry(content_hash: str) -> ToolEntry:
    return ToolEntry(
        id="tool",
        version=1,
        content_hash=content_hash,
        tier="general",
        quantity="x",
        inputs=[],
        outputs=[],
        assumptions=[],
        dependencies=[],
        foundation_status="not_applicable",
        scope="x",
        domain_behavior="x",
        boundary_behavior="x",
        known_limits=[],
        status="unreviewed",
        canonical=True,
        description="x",
        module_path="quant_tools/library/general/tool.py",
    )


def test_saved_tool_is_hash_verified_then_dispatched_to_sandbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "library" / "general" / "tool.py"
    source.parent.mkdir(parents=True)
    source.write_text("def run(payload): return payload\n")
    import hashlib

    entry = _entry(hashlib.sha256(source.read_bytes()).hexdigest())
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        "thesis_system.quant.runtime.run_in_sandbox",
        lambda runner, inputs, limits, **kwargs: (
            captured.update({"runner": runner, "inputs": inputs}) or {"ok": True}
        ),
    )
    config = QuantSandboxConfig(image="python:3@sha256:" + "a" * 64)
    assert run_saved_tool(entry, {"x": 1}, config, library_root=tmp_path / "library") == {
        "ok": True
    }
    assert captured["inputs"][0] == tmp_path / "library/versions" / entry.content_hash / "tool.py"
    assert captured["inputs"][0].read_bytes() == source.read_bytes()


def test_saved_tool_rejects_hash_drift(tmp_path: Path) -> None:
    source = tmp_path / "library" / "general" / "tool.py"
    source.parent.mkdir(parents=True)
    source.write_text("changed")
    config = QuantSandboxConfig(image="python:3@sha256:" + "a" * 64)
    with pytest.raises(ValueError, match="content hash"):
        run_saved_tool(_entry("wrong"), {}, config, library_root=tmp_path / "library")
