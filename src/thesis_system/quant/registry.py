"""Two-tier tool registry generated from saved-tool docstrings (plan section 7.5)."""

import ast
import hashlib
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ReviewStatus = Literal["unreviewed", "reviewed", "demoted"]
ToolTier = Literal["general", "specialized"]
FoundationAction = Literal["reuse_general", "specialize_then_generalize"]
FoundationStatus = Literal["not_applicable", "uses_general", "pending_generalization"]

_REPO_ROOT = Path(__file__).resolve().parents[3]
LIBRARY_ROOT = _REPO_ROOT / "quant_tools" / "library"
INDEX_PATH = _REPO_ROOT / "quant_tools" / "INDEX.md"


class ToolEntry(BaseModel):
    id: str
    version: int
    content_hash: str
    tier: ToolTier
    quantity: str  # e.g. "european_option_price", "implied_vol"
    inputs: list[str]
    outputs: list[str]
    assumptions: list[str]
    dependencies: list[str]
    dependency_hashes: dict[str, str] = Field(default_factory=dict)
    foundation_status: FoundationStatus
    scope: str
    domain_behavior: str
    boundary_behavior: str
    known_limits: list[str]
    status: ReviewStatus
    canonical: bool
    description: str
    module_path: str


class ToolContextPacket(BaseModel):
    """The only registry payload placed in the quant model's context.

    It intentionally contains selected metadata, never a library-wide index or tool source code.
    The host invokes saved tools in the sandbox by `module_path` after the model selects one.
    """

    query: str
    entries: list[ToolEntry] = Field(default_factory=list)


class ToolSource(BaseModel):
    """Verified source for one explicitly selected dependency during tool authoring only."""

    entry: ToolEntry
    source: str


class ToolBuildContextPacket(BaseModel):
    """Bounded direct-dependency source context for building or repairing a tool."""

    query: str
    dependencies: list[ToolSource]


class SpecializationFoundationPlan(BaseModel):
    """Programmatic routing decision before any specialized tool is authored."""

    query: str
    action: FoundationAction
    general_candidates: list[ToolEntry] = Field(default_factory=list)


def context_packet(query: str, entries: list[ToolEntry]) -> ToolContextPacket:
    """Build the smallest safe, metadata-only context for a registry search result.

    General primitives appear before specialized compositions. Demoted tools are never exposed.
    Callers should pass only tools that match the active quantity, signatures, assumptions, and
    scope; they must not use this helper to load the whole library "just in case".
    """
    selected = [entry for entry in entries if entry.status != "demoted"]
    selected.sort(key=lambda entry: (entry.tier != "general", not entry.canonical, entry.id))
    return ToolContextPacket(query=query, entries=selected)


def _tool_paths(library_root: Path) -> Iterable[tuple[ToolTier, Path]]:
    for tier in ("general", "specialized"):
        for path in sorted((library_root / tier).rglob("*.py")):
            if path.name != "__init__.py":
                yield tier, path


def _entry_from_module(tier: ToolTier, path: Path, library_root: Path) -> ToolEntry:
    try:
        source = path.read_text()
        docstring = ast.get_docstring(ast.parse(source))
    except (OSError, SyntaxError) as error:
        raise ValueError(f"Cannot read quant tool {path}: {error}") from error
    if not docstring:
        raise ValueError(f"Quant tool {path} needs a TOML metadata docstring")
    try:
        metadata = tomllib.loads(docstring)["tool"]
    except (KeyError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"Quant tool {path} has invalid TOML metadata docstring") from error
    if metadata.get("tier") != tier:
        raise ValueError(f"Quant tool {path} metadata tier must be {tier!r}")

    relative_to_library = path.relative_to(library_root)
    return ToolEntry.model_validate(
        {
            **metadata,
            "content_hash": hashlib.sha256(source.encode()).hexdigest(),
            "module_path": str(Path("quant_tools") / "library" / relative_to_library),
        }
    )


def _source_path(entry: ToolEntry, library_root: Path) -> Path:
    expected_prefix = Path("quant_tools") / "library" / entry.tier
    module_path = Path(entry.module_path)
    try:
        relative = module_path.relative_to(expected_prefix)
    except ValueError as error:
        raise ValueError(f"Tool {entry.id!r} has an invalid module path") from error
    path = (library_root / entry.tier / relative).resolve()
    try:
        path.relative_to((library_root / entry.tier).resolve())
    except ValueError as error:
        raise ValueError(f"Tool {entry.id!r} source escapes its tier directory") from error
    return path


def build_context_packet(
    query: str,
    dependencies: list[ToolEntry],
    *,
    library_root: Path = LIBRARY_ROOT,
    max_dependencies: int = 3,
    max_source_chars: int = 24_000,
) -> ToolBuildContextPacket:
    """Load source for a small, explicit dependency set during tool construction only.

    The host calls this only after registry search selected direct dependencies for a new or
    repairing tool. Dependencies are a validated base, not a limit on specialized methodology.
    The host rejects demoted tools, verifies the source hash against registry metadata, and
    enforces a bounded context budget. Normal analysis must use `context_packet()` instead.
    """
    if len(dependencies) > max_dependencies:
        raise ValueError(
            f"At most {max_dependencies} dependency sources may enter one build context"
        )
    if len({entry.id for entry in dependencies}) != len(dependencies):
        raise ValueError("Dependency sources must be unique")

    sources: list[ToolSource] = []
    used_chars = 0
    for entry in dependencies:
        if entry.status == "demoted":
            raise ValueError(f"Demoted tool {entry.id!r} cannot be used as a dependency")
        path = _source_path(entry, library_root)
        try:
            source = path.read_text()
        except OSError as error:
            raise ValueError(f"Cannot read dependency source for {entry.id!r}") from error
        content_hash = hashlib.sha256(source.encode()).hexdigest()
        if content_hash != entry.content_hash:
            raise ValueError(f"Dependency {entry.id!r} no longer matches its indexed content hash")
        used_chars += len(source)
        if used_chars > max_source_chars:
            raise ValueError("Selected dependency sources exceed the build-context budget")
        sources.append(ToolSource(entry=entry, source=source))
    return ToolBuildContextPacket(query=query, dependencies=sources)


def entries(library_root: Path = LIBRARY_ROOT) -> list[ToolEntry]:
    """Load metadata from saved tools without importing or executing their code."""
    loaded = [
        _entry_from_module(tier, path, library_root) for tier, path in _tool_paths(library_root)
    ]
    ids = [entry.id for entry in loaded]
    if len(ids) != len(set(ids)):
        raise ValueError("Quant tool IDs must be globally unique across both suites")
    by_id = {entry.id: entry for entry in loaded}
    for entry in loaded:
        unknown = set(entry.dependencies) - set(by_id)
        if unknown:
            raise ValueError(f"Tool {entry.id!r} has unknown dependencies: {sorted(unknown)}")
        general_dependencies = [
            dependency for dependency in entry.dependencies if by_id[dependency].tier == "general"
        ]
        if entry.tier == "general" and entry.foundation_status != "not_applicable":
            raise ValueError(
                f"General tool {entry.id!r} must have foundation_status='not_applicable'"
            )
        if (
            entry.tier == "specialized"
            and general_dependencies
            and entry.foundation_status != "uses_general"
        ):
            raise ValueError(
                f"Specialized tool {entry.id!r} with a general dependency must use it explicitly"
            )
        if (
            entry.tier == "specialized"
            and not general_dependencies
            and entry.foundation_status != "pending_generalization"
        ):
            raise ValueError(
                f"Specialized tool {entry.id!r} without a general dependency must be queued for "
                "generalization"
            )
    return loaded


def search(
    query: str,
    tier: ToolTier | None = None,
    *,
    library_root: Path = LIBRARY_ROOT,
) -> list[ToolEntry]:
    """Find saved tools by metadata, searching general tools before specialized ones.

    Query matching covers quantity, description, inputs, outputs, dependencies, assumptions, and
    scope. Results exclude demoted tools and are metadata only; callers must pass their selected
    subset through `context_packet()`, never every matching tool body or the entire library index.
    """
    terms = query.casefold().split()

    def matches(entry: ToolEntry) -> bool:
        if entry.status == "demoted" or (tier is not None and entry.tier != tier):
            return False
        searchable = " ".join(
            [
                entry.id,
                entry.quantity,
                entry.description,
                entry.scope,
                entry.domain_behavior,
                entry.boundary_behavior,
                *entry.inputs,
                *entry.outputs,
                *entry.assumptions,
                *entry.dependencies,
                *entry.known_limits,
            ]
        ).casefold()
        return all(term in searchable for term in terms)

    result = [entry for entry in entries(library_root) if matches(entry)]
    result.sort(key=lambda entry: (entry.tier != "general", not entry.canonical, entry.id))
    return result


def plan_specialization(
    query: str, *, library_root: Path = LIBRARY_ROOT
) -> SpecializationFoundationPlan:
    """Route specialization without blocking the initial request on generalization.

    A matching general tool is returned for selection and source access. If the general search is
    empty, the caller may build, gate, and use the specialized tool immediately, marked
    `pending_generalization`. After the initial result is persisted, the host queues development
    of a reusable general foundation and later refactors the specialized composition onto it.
    """
    general_candidates = search(query, tier="general", library_root=library_root)
    return SpecializationFoundationPlan(
        query=query,
        action="reuse_general" if general_candidates else "specialize_then_generalize",
        general_candidates=general_candidates,
    )


def rebuild_index(*, library_root: Path = LIBRARY_ROOT, index_path: Path = INDEX_PATH) -> None:
    """Regenerate INDEX.md from metadata docstrings without importing quant-tool source."""
    by_tier: dict[ToolTier, list[ToolEntry]] = {"general": [], "specialized": []}
    for entry in entries(library_root):
        by_tier[entry.tier].append(entry)

    lines = [
        "# Quant Tool Index",
        "",
        "Generated from saved-tool metadata docstrings. Do not edit by hand.",
        "",
        "The quant model searches this index first and receives only selected metadata.",
        "Tool source executes in the sandbox by module path and is never prompt context",
        "by default.",
    ]
    for tier in ("general", "specialized"):
        lines.extend(["", f"## {tier.title()} suite"])
        if not by_tier[tier]:
            lines.append("\n_No tools saved yet._")
            continue
        for entry in sorted(by_tier[tier], key=lambda item: item.id):
            lines.extend(
                [
                    f"\n### {entry.id}",
                    f"- Version: {entry.version}",
                    f"- Hash: `{entry.content_hash}`",
                    f"- Quantity: `{entry.quantity}`",
                    f"- Inputs: {', '.join(entry.inputs)}",
                    f"- Outputs: {', '.join(entry.outputs)}",
                    f"- Dependencies: {', '.join(entry.dependencies) or 'none'}",
                    f"- Scope: {entry.scope}",
                    f"- Status: {entry.status}; canonical: {entry.canonical}",
                    f"- Module: `{entry.module_path}`",
                    f"\n{entry.description}",
                ]
            )
    index_path.write_text("\n".join(lines) + "\n")
