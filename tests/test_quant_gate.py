import json
from pathlib import Path
from typing import Any

import pytest

from thesis_system.quant.gate import CHECKS, ReferenceCase, run_gate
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


def test_numeric_tolerance_preserves_structure_and_discrete_fields() -> None:
    case = ReferenceCase.model_validate(
        {
            "payload": {},
            "expected": {"price": 100.0, "quantity": 1},
            "tolerances": {"price": {"absolute": 0.001, "relative": 0.0001}},
        }
    )
    assert case.matches({"price": 100.009, "quantity": 1})
    for bad in (
        {"price": 100.02, "quantity": 1},
        {"price": 100, "quantity": True},
        {"price": "100", "quantity": 1},
        {"price": 100},
        {"price": float("inf"), "quantity": 1},
        {"price": 100, "quantity": 1, "tolerances": {}},
    ):
        assert not case.matches(dict(bad))


def test_different_repeat_inside_tolerance_fails(tmp_path: Path, monkeypatch: Any) -> None:
    tool, suite, references = _files(tmp_path)
    references.write_text(
        json.dumps(
            {
                "cases": [
                    {"payload": {}, "expected": {"y": 7}, "tolerances": {"y": {"absolute": 0.01}}}
                ]
            }
        )
    )
    reports = iter([_evidence(), _evidence(), {"y": 7.0}, {"y": 7.001}])
    monkeypatch.setattr("thesis_system.quant.gate.run_in_sandbox", lambda *a, **kw: next(reports))
    result = run_gate(tool, suite, references, image=IMAGE, limits=SandboxLimits(1, 128, 5))
    assert not result.ok and "changed on repeat" in result.log


@pytest.mark.parametrize("fault", ["delta_sign", "extra_day"])
def test_pricing_holdout_rejects_seeded_numerical_faults(
    tmp_path: Path, monkeypatch: Any, fault: str
) -> None:
    tool, suite, _ = _files(tmp_path)
    root = Path(__file__).resolve().parents[1] / "quant_tools"
    public = root / "reference_cases/black_scholes_greeks.json"
    held = root / "holdouts/black_scholes_greeks.json"
    cases = [json.loads(path.read_text())["cases"][0] for path in (public, held)]

    def runner(entrypoint: Path, inputs: list[Path], *args: Any, **kwargs: Any) -> dict[str, Any]:
        if entrypoint == suite:
            assert inputs == [tool, public]
            return _evidence()
        payload = json.loads(inputs[1].read_text())
        case = next(c for c in cases if c["payload"] == payload)
        output = dict(case["expected"])
        if case == cases[1]:
            if fault == "delta_sign":
                output["delta"] *= -1
            else:
                # One extra day of time value using the local annual theta.
                output["price"] -= output["theta"] / 365
        return output

    monkeypatch.setattr("thesis_system.quant.gate.run_in_sandbox", runner)
    result = run_gate(
        tool, suite, public, holdout_path=held, image=IMAGE, limits=SandboxLimits(1, 128, 5)
    )
    assert not result.ok and "reference output mismatch" in result.log
