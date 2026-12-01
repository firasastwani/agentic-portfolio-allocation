"""Typed boundary for an agent-authored candidate and its gate artifacts."""

import json
from pathlib import Path

from pydantic import BaseModel, Field

from thesis_system.quant.construction import ConstructionContext


class AuthoredArtifacts(BaseModel):
    """The only writable payload accepted from a quant authoring model turn."""

    candidate_source: str = Field(min_length=1, max_length=200_000)
    gate_suite_source: str = Field(min_length=1, max_length=200_000)
    reference_cases_json: str = Field(min_length=2, max_length=200_000)


class MaterializedArtifacts(BaseModel):
    candidate_path: str
    suite_path: str
    reference_cases_path: str


def materialize_artifacts(
    context: ConstructionContext, artifacts: AuthoredArtifacts
) -> MaterializedArtifacts:
    """Write a bounded author response to the pre-approved scratch candidate location only."""
    try:
        references = json.loads(artifacts.reference_cases_json)
    except json.JSONDecodeError as error:
        raise ValueError("Reference cases must be valid JSON") from error
    if not isinstance(references, dict):
        raise ValueError("Reference cases must be a JSON object")
    candidate = Path(context.candidate_path)
    if candidate.suffix != ".py":
        raise ValueError("Construction candidate must be a Python path")
    suite = candidate.with_name(f"{candidate.stem}_gate.py")
    reference_cases = candidate.with_name(f"{candidate.stem}_reference_cases.json")
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(artifacts.candidate_source)
    suite.write_text(artifacts.gate_suite_source)
    reference_cases.write_text(json.dumps(references, sort_keys=True) + "\n")
    return MaterializedArtifacts(
        candidate_path=str(candidate),
        suite_path=str(suite),
        reference_cases_path=str(reference_cases),
    )
