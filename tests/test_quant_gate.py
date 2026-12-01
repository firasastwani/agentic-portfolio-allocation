import json
from pathlib import Path
from typing import Any

from thesis_system.quant.gate import CHECKS, run_gate
from thesis_system.quant.sandbox import SandboxLimits

IMAGE = "python:3.13-slim@sha256:" + "a" * 64


def _tool(path: Path, *, import_line: str = "") -> None:
    path.write_text(
        f'''"""[tool]
id = "candidate"
version = 1
tier = "general"
quantity = "example"
inputs = ["x"]
outputs = ["y"]
status = "unreviewed"
canonical = true
"""
{import_line}
def calculate(x: float) -> float:
    return x
'''
    )


def _files(tmp_path: Path) -> tuple[Path, Path, Path]:
    tool = tmp_path / "candidate.py"
    _tool(tool)
    suite = tmp_path / "gate_suite.py"
    suite.write_text("print('{}')\n")
    references = tmp_path / "reference_cases.json"
    references.write_text(json.dumps({"cases": [{"payload": {"x": 7}, "expected": {"y": 7}}]}))
    return tool, suite, references


def _evidence(*, property_tests: bool = True) -> dict[str, Any]:
    return {
        "checks": {
            "reference_cases": True,
            "property_tests": property_tests,
            "external_cross_check": True,
            "canonical_agreement": True,
            "mutation_and_coverage": True,
        },
        "summary": "all required quantitative checks ran",
    }


def test_gate_validates_complete_repeated_sandbox_evidence(
    tmp_path: Path, monkeypatch: Any
) -> None:
    tool, suite, references = _files(tmp_path)
    calls: list[list[Path]] = []

    def fake_run(entrypoint: Path, inputs: list[Path], *args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(inputs)
        if entrypoint.name == "tool_runner.py":
            assert inputs[0] == tool and json.loads(inputs[1].read_text()) == {"x": 7}
            return {"y": 7}
        assert entrypoint == suite
        return _evidence()

    monkeypatch.setattr("thesis_system.quant.gate.run_in_sandbox", fake_run)
    result = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))

    assert result.ok
    assert set(result.passed) == set(CHECKS)
    assert result.evidence_hash is not None
    assert len(calls) == 4


def test_empty_independent_reference_suite_fails_before_execution(tmp_path: Path) -> None:
    tool, suite, references = _files(tmp_path)
    references.write_text('{"cases":[]}')
    result = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))
    assert not result.ok


def test_gate_fails_closed_for_static_and_incomplete_suite_evidence(
    tmp_path: Path, monkeypatch: Any
) -> None:
    tool, suite, references = _files(tmp_path)
    _tool(tool, import_line="import os")
    static = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))
    assert not static.ok
    assert static.passed["static_checks"] is False

    _tool(tool)
    monkeypatch.setattr(
        "thesis_system.quant.gate.run_in_sandbox",
        lambda *args, **kwargs: _evidence(property_tests=False),
    )
    incomplete = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))
    assert not incomplete.ok
    assert incomplete.passed["property_tests"] is False


def test_gate_fails_non_deterministic_suite(tmp_path: Path, monkeypatch: Any) -> None:
    tool, suite, references = _files(tmp_path)
    reports = [_evidence(), {**_evidence(), "summary": "different run"}]

    def fake_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return reports.pop(0)

    monkeypatch.setattr("thesis_system.quant.gate.run_in_sandbox", fake_run)
    result = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))

    assert result.passed["determinism"] is False
    assert not result.ok
