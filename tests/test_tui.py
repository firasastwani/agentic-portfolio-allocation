import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.config import Settings
from thesis_system.replay import ReplayCase
from thesis_system.tui import ThesisApp


def test_unpriced_thesis_finishes_without_approval(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    app = ThesisApp(
        Settings(tmp_path / "ws", config / "risk.toml", config / "app.toml"),
        configure_market_data=False,
    )

    async def scenario() -> str:
        async with app.run_test() as pilot:

            async def submit(text: str) -> None:
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await submit("review")
            await submit("SNEX overreacted after earnings")
            await submit("approve")
            session = app._session
            await submit("Why did this wait?")
            assert app._session == session
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(scenario())
    assert "No position results." in transcript
    assert "Outcome: wait" in transcript
    assert "No ticket is awaiting review" in transcript and "approve or reject?" not in transcript
    assert "FOLLOW-UP CONTEXT" in transcript


def test_replay_claim_revision_market_gate_and_journal(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    fixture = REPO_ROOT / "tests/fixtures/replay/thin_chain.json"
    replay = ReplayCase.model_validate_json(fixture.read_bytes())
    workspace = tmp_path / "ws"
    app = ThesisApp(Settings(workspace, config / "risk.toml", config / "app.toml"), replay=replay)

    async def scenario() -> str:
        async with app.run_test() as pilot:

            async def submit(text: str) -> None:
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()

            await submit("unknown fixture text")
            await submit("confirm")
            assert not list((workspace / "journal").glob("*.md"))
            await submit("edit " + replay.raw_thesis)
            await submit("confirm")
            await submit("approve")
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(scenario())
    assert "Outcome: wait" in transcript
    assert "No ticket is awaiting review" in transcript and "approve or reject?" not in transcript
    (journal,) = (workspace / "journal").glob("*.md")
    body = journal.read_text()
    assert "fixture:earnings-q3" in body
    assert "placed: not_placed" in body
    assert "approved" not in body
    (report,) = (workspace / "snapshots/market").glob("*.validation.json")
    assert "option_open_interest_too_low" in report.read_text()


@pytest.mark.parametrize(
    ("scenario", "outcome"),
    [
        ("supported", "proceed"),
        ("inverse", "wait"),
        ("over_cap", "wait"),
        ("wrong_quote", "wait"),
        ("overlap", "wait"),
        ("contrary", "wait"),
        ("mixed", "proceed_modified"),
        ("multiple", "proceed_modified"),
        ("duplicate", "proceed_modified"),
        ("future_evidence", "wait"),
        ("old_portfolio", "wait"),
        ("future_portfolio", "wait"),
        ("too_small", "wait"),
    ],
)
def test_share_draft_and_planted_flaws(tmp_path: Path, scenario: str, outcome: str) -> None:
    config = REPO_ROOT / "config"
    fixture = REPO_ROOT / "tests/fixtures/replay/supported_shares.json"
    replay = ReplayCase.model_validate_json(fixture.read_bytes())
    assert replay.recorded_comparison
    if scenario == "inverse":
        replay.parsed.direction = "bearish"
    elif scenario == "over_cap":
        replay.recorded_comparison.quantity = 50
    elif scenario == "wrong_quote":
        replay.recorded_comparison.limit_price = 98
    elif scenario == "overlap":
        replay.portfolio.has_overlap = True
    elif scenario == "contrary":
        replay.evidence[0].item.direction = "contradicts"
    elif scenario == "future_evidence":
        replay.evidence[0].item.retrieved_at += timedelta(seconds=1)
    elif scenario in {"old_portfolio", "future_portfolio"}:
        replay.portfolio.retrieved_at += timedelta(
            seconds=-121 if scenario == "old_portfolio" else 1
        )
    elif scenario in {"mixed", "multiple", "too_small", "duplicate"}:
        for index in range(2 if scenario == "multiple" else 1):
            item = replay.evidence[0].model_copy(deep=True)
            item.item.direction = "contradicts"
            item.item.statement = f"Synthetic counterevidence {index}."
            replay.evidence.append(item)
            if scenario == "duplicate":
                replay.evidence.append(item.model_copy(update={"agent": "macro"}))
        if scenario == "too_small":
            replay.recorded_comparison.quantity = 1
    replay.parsed.claims[0].invalidate_if[0].observe_by = replay.observed_at.date()
    app = ThesisApp(Settings(tmp_path, config / "risk.toml", config / "app.toml"), replay=replay)

    async def review() -> str:
        async with app.run_test() as pilot:
            for text in (replay.raw_thesis, "confirm", "approve", "review due", "review due"):
                app.query_one(Input).value = text
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    transcript = asyncio.run(review())
    assert f"Outcome: {outcome}" in transcript.splitlines()
    assert "placed: not_placed" in transcript
    assert "No new review reminders." in transcript
    expected = int(outcome != "wait")
    assert len(list((tmp_path / "journal/reviews").glob("*.md"))) == expected
    with app.context.store._connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM audit_event WHERE kind='review_due'"
        ).fetchone() == (expected,)
    if outcome == "proceed":
        assert "Max loss: 151" in transcript
        assert "5 shares at limit 100" in transcript
    if scenario in {"mixed", "duplicate"}:
        assert "2 shares at limit 100" in transcript
        assert "Max loss: 61" in transcript
    if scenario == "multiple":
        assert "1 shares at limit 100" in transcript
        assert "Max loss: 31" in transcript


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "clock",
        "portfolio",
        "artifact",
        "policy",
        "missing",
        "demoted",
        "pin_tamper",
        "replacement",
        "fresh_quote",
        "research",
    ],
)
def test_offline_resume_at_ticket(
    tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    config = REPO_ROOT / "config"
    policy = tmp_path / "risk.toml"
    policy.write_bytes((config / "risk.toml").read_bytes())
    settings = Settings(tmp_path, policy, config / "app.toml")
    fixture = REPO_ROOT / "tests/fixtures/replay/supported_shares.json"
    case = ReplayCase.model_validate_json(fixture.read_bytes())

    async def session(app: ThesisApp, commands: list[str]) -> str:
        async with app.run_test() as pilot:
            for command in commands:
                app.query_one(Input).value = command
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    first = ThesisApp(settings, replay=case)
    from dataclasses import replace

    from pydantic import BaseModel

    from tests.test_quant_lifecycle import SOURCE
    from thesis_system.domain.quant import QuantResult
    from thesis_system.quant.registry import entries
    from thesis_system.storage import Store

    library = tmp_path / "library"
    module = library / "general/echo.py"
    if change in {"demoted", "pin_tamper", "replacement"}:
        module.parent.mkdir(parents=True)
        module.write_text(SOURCE)
        (entry,) = entries(library)
        first.context = replace(first.context, quant_library=library)
        first.context.store.audit(
            "tool_promoted",
            dict(
                tool_id=entry.id,
                version=entry.version,
                content_hash=entry.content_hash,
                gate_evidence_hash="fixture-gate",
            ),
        )
        original = Store.put_record

        def record(store: Store, kind: str, rid: str, value: BaseModel) -> None:
            if isinstance(value, QuantResult):
                value.tool_ids = [entry.id]
                value.tool_versions = {entry.id: entry.version}
                value.tool_hashes = {entry.id: entry.content_hash}
                value.gate_evidence_hashes = {entry.id: "fixture-gate"}
            original(store, kind, rid, value)

        monkeypatch.setattr(Store, "put_record", record)
    asyncio.run(session(first, [case.raw_thesis, "confirm"]))
    (root,) = (tmp_path / "theses").iterdir()
    manifest = json.loads((root / "manifest.json").read_bytes())
    ticket = next(a["id"] for a in manifest["artifacts"] if a["kind"] == "ticket")
    if change == "none":
        # A second independent run may be newer and have the same ticker and thesis text.
        asyncio.run(session(ThesisApp(settings, replay=case), [case.raw_thesis, "confirm"]))
    elif change == "clock":
        case.observed_at += timedelta(days=1)
    elif change == "portfolio":
        case.portfolio.equity += 1
    elif change == "fresh_quote":
        case.snapshot.underlying.ask = 101
    elif change == "research":
        case.evidence[0].item.statement = "Revised source"
    elif change == "artifact":
        (root / "context.md").write_text("untrusted summary")
    elif change == "missing":
        next((tmp_path / "snapshots/market").glob("*.validation.json")).unlink()
    elif change == "demoted":
        module.write_text(SOURCE.replace('status = "unreviewed"', 'status = "demoted"'))
    elif change == "pin_tamper":
        next((library / "versions").glob("*/tool.py")).write_text("modified")
    elif change == "replacement":
        module.write_text(SOURCE.replace("version = 1", "version = 2"))
    elif change == "policy":
        policy.write_text(policy.read_text().replace("version = 4", "version = 5"))
    reopened = ThesisApp(settings, replay=case)
    reopened.context = replace(reopened.context, quant_library=library)
    transcript = asyncio.run(session(reopened, ["resume " + root.name, "reject"]))
    if change in {"none", "replacement"}:
        assert f"Resumed {root.name} in {manifest['thread']}" in transcript
        assert reopened.context.store.latest_review(ticket) == "rejected"
    elif change in {"portfolio", "policy", "fresh_quote"}:
        assert "Reused thesis research" in transcript
        updated = json.loads((root / "manifest.json").read_bytes())
        (active_ticket,) = [
            a["id"]
            for a in updated["artifacts"]
            if a["kind"] == "ticket" and a["status"] != "superseded"
        ]
        assert updated["thread"] == manifest["thread"] and active_ticket != ticket
        assert reopened.context.store.latest_review(active_ticket) == (
            None if change == "fresh_quote" else "rejected"
        )
        assert reopened.context.store.latest_review(ticket) is None
        assert [a["id"] for a in updated["artifacts"] if a["kind"] == "evidence"] == [
            a["id"] for a in manifest["artifacts"] if a["kind"] == "evidence"
        ]
    else:
        assert "Resume blocked" in transcript
        assert reopened.context.store.latest_review(ticket) is None
