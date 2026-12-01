"""Testing gate a tool must pass before it is saved to either library tier (plan 7.6)."""

from pathlib import Path

from pydantic import BaseModel

CHECKS = (
    "reference_cases",
    "property_tests",
    "external_cross_check",
    "canonical_agreement",
    "mutation_and_coverage",
    "determinism",
    "static_checks",
)


class GateResult(BaseModel):
    tool_path: str
    passed: dict[str, bool]
    log: str

    @property
    def ok(self) -> bool:
        return set(self.passed) == set(CHECKS) and all(self.passed.values())


def run_gate(tool_path: Path) -> GateResult:
    raise NotImplementedError("phase 0/2")
