"""Docker integration with a simulated author and a nonfinancial identity contract."""

import json
import os
from pathlib import Path

import pytest

from tests.conftest import REPO_ROOT
from thesis_system.config import load_app_config
from thesis_system.quant.authoring import AuthoredArtifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.registry import entries
from thesis_system.quant.runtime import run_saved_tool
from thesis_system.quant.workflow import build_tool
from thesis_system.storage import Store

SOURCE = '''"""[tool]
id = "fixture_echo"
version = 1
tier = "general"
quantity = "fixture_echo"
inputs = ["label"]
outputs = ["label"]
assumptions = []
dependencies = []
foundation_status = "not_applicable"
scope = "synthetic lifecycle test"
domain_behavior = "preserve fixture labels"
boundary_behavior = "missing label raises KeyError"
known_limits = ["nonfinancial test fixture"]
status = "unreviewed"
canonical = true
description = "Echo fixture labels for integration verification"
"""
def run(payload):
    return {"label": payload["label"]}
'''

# A deliberately optimistic recorded suite isolates the independent host check in this fixture.
SUITE = """import json
print(json.dumps({"summary": "simulated author suite", "checks": {
    "reference_cases": True, "property_tests": True, "external_cross_check": True,
    "canonical_agreement": True, "mutation_and_coverage": True}}))
"""


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_real_docker_gate_rejects_fault_then_promotes_and_reuses(tmp_path: Path) -> None:
    sandbox = load_app_config(REPO_ROOT / "config/app.toml").quant.sandbox
    store = Store(tmp_path / "state.db")
    root = tmp_path / "quant_tools"
    refs = root / "reference_cases"
    refs.mkdir(parents=True)
    reference = {"cases": [{"payload": {"label": "control"}, "expected": {"label": "control"}}]}
    (refs / "fixture_echo.json").write_text(json.dumps(reference))
    req = ConstructionRequest(query="fixture echo", tool_id="fixture_echo", tier="general")
    attempts = []

    def author(context: ConstructionContext, references: str) -> AuthoredArtifacts:
        assert context.request == req and json.loads(references) == reference
        attempts.append(context.mode)
        source = SOURCE if len(attempts) > 1 else SOURCE.replace('payload["label"]', '"wrong"')
        return AuthoredArtifacts(
            candidate_source=source, gate_suite_source=SUITE, reference_cases_json=references
        )

    with pytest.raises(ValueError, match="gate failed"):
        build_tool(req, author, sandbox, store, root=root)
    assert entries(root / "library") == []
    saved = build_tool(req, author, sandbox, store, root=root)
    assert build_tool(req, author, sandbox, store, root=root) == saved
    assert len(attempts) == 2
    assert run_saved_tool(saved, {"label": "unseen"}, sandbox, library_root=root / "library") == {
        "label": "unseen"
    }
