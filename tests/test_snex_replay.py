import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path
from shutil import copytree

import pytest
from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.agents.filings import filing_evidence
from thesis_system.agents.orchestrator import _materialize_thesis
from thesis_system.replay import ReplayCase
from thesis_system.tui import ThesisApp, main

FIXTURE = REPO_ROOT / "tests/fixtures/replay/snex_2026_q4.json"


def test_snex_cli_replays_source_facts_and_unresolved_objections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copytree(REPO_ROOT / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["thesis", "--replay", str(FIXTURE)])

    def run_headless(app: ThesisApp) -> None:
        async def scenario() -> str:
            async with app.run_test(size=(160, 50)) as pilot:
                for command in (None, "confirm", "approve"):
                    if command:
                        app.query_one(Input).value = command
                    await pilot.press("enter")
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                (root,) = (app.settings.workspace / "theses").iterdir()
                manifest = json.loads((root / "manifest.json").read_bytes())
                for artifact in manifest["artifacts"]:
                    if artifact["kind"] != "evidence":
                        continue
                    row = json.loads((root / artifact["path"]).read_bytes())
                    citation = row.get("filing_citation")
                    if citation:
                        app.query_one(Input).value = f"excerpt {row['claim_id']} {row['id']}"
                        await pilot.press("enter")
                        await pilot.pause()
                        break
                else:
                    pytest.fail("The supplied filing quotation is missing")
                transcript = "\n".join(line.text for line in app.query_one(RichLog).lines)
                displayed = " ".join(transcript.split())
                assert f"{citation['accession']} | {citation['locator']}" in displayed
                assert citation["quoted_text"] in transcript
                return transcript

        transcript = asyncio.run(scenario())
        assert "Outcome: wait" in transcript and "placed: not_placed" in transcript
        assert "synthetic" in transcript

    monkeypatch.setattr(ThesisApp, "run", run_headless)
    main()

    workspace = tmp_path / ".replay-workspace"
    (journal,) = (workspace / "journal").glob("*.md")
    text = journal.read_text()
    assert "outcome: wait" in text and "placed: not_placed" in text
    ledger = text.partition("## Critic objections and decision ledger")[2]
    for issue in (
        "Institutional segment income",
        "Self-Directed/Retail segment income",
        "Insiders were net sellers",
        "shareholder investigation",
        "earnings event",
        "call IV carries a premium",
        "consensus",
    ):
        assert any(issue in line and "unresolved" in line for line in ledger.splitlines())
    for value in (
        "525.4 USD millions",
        "0.66 USD/share",
        "98.9 USD millions",
        "6.4 USD millions",
        "0000913760-26-000044",
        "0000913760-26-000049",
        "2026-11-30T15:00:00",
        "2026-12-02T01:01:31",
        "numeric_extract SHA-256",
        "https://www.sec.gov/Archives",
        "synthetic",
    ):
        assert value in text
    (report,) = (workspace / "snapshots/market").glob("*.validation.json")
    assert "option_open_interest_too_low" in report.read_text()


def test_retro_extract_honors_publication_cutoff_hash_and_period() -> None:
    case = ReplayCase.model_validate_json(FIXTURE.read_bytes())
    thesis = _materialize_thesis(case.raw_thesis, case.parsed, "fixture-parser")
    assert case.frozen_filings
    exhibit, annual = case.frozen_filings
    assert not filing_evidence([exhibit], thesis, exhibit.accepted_at - timedelta(seconds=1))
    rows = filing_evidence([exhibit, annual], thesis, exhibit.accepted_at)
    assert len(rows) == 3 and all(r.retrieved_at > case.observed_at for r in rows)
    assert all(r.filing_citation and r.filing_citation.accession == exhibit.accession for r in rows)
    assert not filing_evidence(
        [exhibit.model_copy(update={"sha256": "0" * 64})], thesis, case.observed_at
    )
    assert exhibit.body
    cells = json.loads(exhibit.body)
    assert {c["period_end"] for c in cells} == {"2025-09-30", "2026-09-30"}
    rows = filing_evidence([annual], thesis, case.observed_at)
    assert (
        len(rows) == 1 and rows[0].filing_citation and rows[0].filing_citation.origin == "recorded"
    )
