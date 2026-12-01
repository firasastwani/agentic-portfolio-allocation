from pathlib import Path

import pytest

from thesis_system.quant.construction import ConstructionRequest, prepare_construction


def _tool(path: Path, tool_id: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'''"""[tool]
id = "{tool_id}"
version = 1
tier = "general"
quantity = "example"
inputs = []
outputs = []
assumptions = []
dependencies = []
foundation_status = "not_applicable"
scope = "example"
domain_behavior = "defined"
boundary_behavior = "reject"
known_limits = []
status = "unreviewed"
canonical = true
description = "example"
"""
'''
    )


def test_construction_packet_exposes_only_explicit_dependency_source(tmp_path: Path) -> None:
    library = tmp_path / "library"
    dependency = library / "general" / "base.py"
    _tool(dependency, "base")
    request = ConstructionRequest(
        query="example", tool_id="new_tool", tier="specialized", dependency_ids=["base"]
    )

    context = prepare_construction(request, library_root=library, scratch_root=tmp_path / "scratch")

    assert context.mode == "build"
    assert context.candidate_path.endswith("scratch/specialized/new_tool.py")
    assert [source.entry.id for source in context.dependencies.dependencies] == ["base"]


def test_construction_rejects_unselected_or_unsafe_dependencies(tmp_path: Path) -> None:
    library = tmp_path / "library"
    _tool(library / "general" / "base.py", "base")
    with pytest.raises(ValueError, match="Unknown"):
        prepare_construction(
            ConstructionRequest(
                query="x", tool_id="tool", tier="general", dependency_ids=["missing"]
            ),
            library_root=library,
            scratch_root=tmp_path / "scratch",
        )
    with pytest.raises(ValueError, match="snake_case"):
        prepare_construction(
            ConstructionRequest(query="x", tool_id="../escape", tier="general"),
            library_root=library,
            scratch_root=tmp_path / "scratch",
        )
