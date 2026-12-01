import json
from pathlib import Path

import pytest

from thesis_system.quant.authoring import AuthoredArtifacts, materialize_artifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.registry import ToolBuildContextPacket


def _context(tmp_path: Path) -> ConstructionContext:
    return ConstructionContext(
        request=ConstructionRequest(query="test", tool_id="example", tier="general"),
        candidate_path=str(tmp_path / "scratch" / "general" / "example.py"),
        dependencies=ToolBuildContextPacket(query="test", dependencies=[]),
        mode="build",
    )


def test_materialize_writes_only_expected_gate_artifacts(tmp_path: Path) -> None:
    result = materialize_artifacts(
        _context(tmp_path),
        AuthoredArtifacts(
            candidate_source="pass\n", gate_suite_source="pass\n", reference_cases_json="{}"
        ),
    )
    assert Path(result.candidate_path).read_text() == "pass\n"
    assert Path(result.suite_path).name == "example_gate.py"
    assert json.loads(Path(result.reference_cases_path).read_text()) == {}


def test_materialize_rejects_non_object_reference_cases(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="JSON object"):
        materialize_artifacts(
            _context(tmp_path),
            AuthoredArtifacts(
                candidate_source="pass", gate_suite_source="pass", reference_cases_json="[]"
            ),
        )
