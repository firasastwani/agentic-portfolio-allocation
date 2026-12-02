import json
import os
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from tests.conftest import REPO_ROOT
from tests.test_quant_lifecycle import SOURCE, SUITE
from thesis_system.config import load_app_config
from thesis_system.quant.authoring import AuthoredArtifacts
from thesis_system.quant.construction import ConstructionContext, ConstructionRequest
from thesis_system.quant.generalization import enqueue_after_use, foundation_id, work_once
from thesis_system.quant.registry import entries
from thesis_system.quant.runtime import run_saved_tool
from thesis_system.quant.workflow import build_tool
from thesis_system.storage import Store


@pytest.mark.skipif(os.getenv("THESIS_TEST_DOCKER") != "1", reason="requires cached Docker image")
def test_worker_restarts_gates_refactor_and_reuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = load_app_config(REPO_ROOT / "config/app.toml").quant.sandbox
    db = tmp_path / "state.db"
    store = Store(db)
    root = tmp_path / "tools"
    refs = root / "reference_cases"
    refs.mkdir(parents=True)
    reference = json.dumps(
        {"cases": [{"payload": {"label": "control"}, "expected": {"label": "control"}}]}
    )
    (refs / "fixture_echo.json").write_text(reference)
    (root / "holdouts").mkdir()
    (root / "holdouts/fixture_echo.json").write_text(reference.replace("control", "private-probe"))
    fid = foundation_id("fixture_echo")
    calls = []

    def author(ctx: ConstructionContext, references: str) -> AuthoredArtifacts:
        assert "private-probe" not in references + ctx.model_dump_json()
        calls.append(ctx.request.tool_id)
        src = SOURCE.replace("fixture_echo", ctx.request.tool_id)
        if ctx.request.tier == "specialized":
            src = src.replace('tier = "general"', 'tier = "specialized"')
            if ctx.mode == "build":
                src = src.replace("not_applicable", "pending_generalization")
            else:
                assert ctx.predecessor
                (dep,) = ctx.dependencies.dependencies
                src = src.replace("version = 1", "version = 2").replace(
                    "not_applicable", "uses_general"
                )
                src = src.replace(
                    "dependencies = []",
                    f'dependencies = ["{fid}"]\n'
                    f'dependency_hashes = {{ {fid} = "{dep.entry.content_hash}" }}',
                )
                src = src.replace("def run", f"import quantdep_{fid}\ndef run").replace(
                    'return {"label": payload["label"]}', f"return quantdep_{fid}.run(payload)"
                )
                if calls.count("fixture_echo") == 2:
                    src = src.replace(".run(payload)", '.run({"label": "wrong"})')
        return AuthoredArtifacts(
            candidate_source=src, gate_suite_source=SUITE, reference_cases_json=references
        )

    initial = build_tool(
        ConstructionRequest(query="echo", tool_id="fixture_echo", tier="specialized"),
        author,
        sandbox,
        store,
        root=root,
    )
    assert run_saved_tool(initial, {"label": "used"}, sandbox, library_root=root / "library") == {
        "label": "used"
    }
    job = enqueue_after_use(store, initial, "echo")
    assert job is not None
    failed = work_once(store, sandbox, author, root=root)
    assert failed and failed.status == "failed" and failed.attempts == 1
    (refs / f"{fid}.json").write_text(reference)
    reopened = Store(db)
    rejected = work_once(reopened, sandbox, author, root=root)
    assert rejected and rejected.status == "failed" and rejected.attempts == 2
    assert next(e for e in entries(root / "library") if e.id == initial.id) == initial
    update = reopened.update_generalization

    def crash_at_completion(
        task_id: str, record: BaseModel, event: str, payload: dict[str, Any]
    ) -> None:
        if event == "generalization_completed":
            raise SystemExit("simulated worker termination")
        update(task_id, record, event, payload)

    monkeypatch.setattr(reopened, "update_generalization", crash_at_completion)
    with pytest.raises(SystemExit, match="simulated worker termination"):
        work_once(reopened, sandbox, author, root=root)
    reopened = Store(db)
    done = work_once(reopened, sandbox, author, root=root)
    assert done and done.status == "complete" and done.attempts == 3
    assert done.id == job.id and done.foundation_hash and done.refactor_hash
    assert enqueue_after_use(reopened, initial, "again") == done
    assert work_once(reopened, sandbox, author, root=root) is None
    assert calls == ["fixture_echo", fid, "fixture_echo", "fixture_echo"]
    saved = next(e for e in entries(root / "library") if e.id == "fixture_echo")
    assert saved.version == 2
    assert run_saved_tool(
        saved, {"label": "new"}, sandbox, library_root=root / "library", store=reopened
    ) == {"label": "new"}
    with pytest.raises(ValueError, match="unapproved"):
        run_saved_tool(
            saved, {}, sandbox, library_root=root / "library", store=Store(tmp_path / "other.db")
        )
    (root / "library/general" / f"{fid}.py").unlink()
    with pytest.raises(ValueError, match="unknown dependencies"):
        run_saved_tool(saved, {}, sandbox, library_root=root / "library", store=reopened)
