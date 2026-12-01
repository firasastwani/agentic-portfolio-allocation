import json
from pathlib import Path

import pytest

from thesis_system.quant.registry import (
    ToolEntry,
    build_context_packet,
    context_packet,
    entries,
    plan_specialization,
    rebuild_index,
    search,
)


def _entry(
    tool_id: str,
    *,
    tier: str = "general",
    canonical: bool = False,
    status: str = "unreviewed",
) -> ToolEntry:
    return ToolEntry(
        id=tool_id,
        version=1,
        content_hash="hash",
        tier=tier,
        quantity="example_quantity",
        inputs=["spot"],
        outputs=["value"],
        assumptions=[],
        dependencies=[],
        foundation_status="not_applicable" if tier == "general" else "pending_generalization",
        scope="example",
        domain_behavior="defined for positive spot",
        boundary_behavior="rejects non-positive spot",
        known_limits=[],
        status=status,
        canonical=canonical,
        description="example",
        module_path=f"quant_tools/library/{tier}/{tool_id}.py",
    )


def test_context_packet_is_metadata_only_and_excludes_demoted_tools() -> None:
    packet = context_packet(
        "price a call",
        [
            _entry("specialized", tier="specialized", canonical=True),
            _entry("demoted", status="demoted"),
            _entry("general", canonical=True),
        ],
    )

    assert packet.query == "price a call"
    assert [entry.id for entry in packet.entries] == ["general", "specialized"]
    assert all("source" not in entry.model_fields_set for entry in packet.entries)


def _write_tool(
    path: Path,
    *,
    tool_id: str,
    tier: str,
    description: str,
    scope: str,
    dependencies: list[str] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    foundation_status = (
        "not_applicable"
        if tier == "general"
        else "uses_general"
        if dependencies
        else "pending_generalization"
    )
    path.write_text(
        f'''"""[tool]
id = "{tool_id}"
version = 1
tier = "{tier}"
quantity = "option_price"
inputs = ["spot"]
outputs = ["value"]
assumptions = ["European exercise"]
dependencies = {json.dumps(dependencies or [])}
foundation_status = "{foundation_status}"
scope = "{scope}"
domain_behavior = "positive spot"
boundary_behavior = "reject non-positive spot"
known_limits = []
status = "unreviewed"
canonical = true
description = "{description}"
"""

def source_is_never_prompt_context() -> None:
    raise RuntimeError("this must never be loaded by registry search")
'''
    )


def test_registry_reads_docstring_metadata_and_generates_index_without_importing_tools(
    tmp_path: Path,
) -> None:
    library = tmp_path / "library"
    _write_tool(
        library / "general" / "european_price.py",
        tool_id="european_price",
        tier="general",
        description="European option price primitive",
        scope="general pricing",
    )
    _write_tool(
        library / "specialized" / "earnings_spread.py",
        tool_id="earnings_spread",
        tier="specialized",
        description="Earnings option spread scenario",
        scope="earnings spread analysis",
        dependencies=["european_price"],
    )

    loaded = entries(library)
    matching = search("option", library_root=library)
    index = tmp_path / "INDEX.md"
    rebuild_index(library_root=library, index_path=index)

    assert {entry.id for entry in loaded} == {"european_price", "earnings_spread"}
    assert [entry.id for entry in matching] == ["european_price", "earnings_spread"]
    assert "source_is_never_prompt_context" not in index.read_text()
    assert "quant_tools/library/general/european_price.py" in index.read_text()


def test_build_context_exposes_only_selected_verified_dependency_source(tmp_path: Path) -> None:
    library = tmp_path / "library"
    general_path = library / "general" / "european_price.py"
    _write_tool(
        general_path,
        tool_id="european_price",
        tier="general",
        description="European option price primitive",
        scope="general pricing",
    )
    _write_tool(
        library / "specialized" / "earnings_spread.py",
        tool_id="earnings_spread",
        tier="specialized",
        description="Earnings option spread scenario",
        scope="earnings spread analysis",
        dependencies=["european_price"],
    )
    selected = search("general pricing", library_root=library)

    packet = build_context_packet("build a specialized composition", selected, library_root=library)

    assert [source.entry.id for source in packet.dependencies] == ["european_price"]
    assert "source_is_never_prompt_context" in packet.dependencies[0].source

    general_path.write_text(general_path.read_text() + "\n# tampered\n")
    with pytest.raises(ValueError, match="content hash"):
        build_context_packet("repair", selected, library_root=library)


def test_specialization_requires_a_general_foundation(tmp_path: Path) -> None:
    library = tmp_path / "library"
    assert (
        plan_specialization("volatility surface", library_root=library).action
        == "specialize_then_generalize"
    )

    _write_tool(
        library / "general" / "volatility_surface.py",
        tool_id="volatility_surface",
        tier="general",
        description="Volatility surface primitive",
        scope="volatility surface",
    )
    plan = plan_specialization("volatility surface", library_root=library)

    assert plan.action == "reuse_general"
    assert [entry.id for entry in plan.general_candidates] == ["volatility_surface"]
