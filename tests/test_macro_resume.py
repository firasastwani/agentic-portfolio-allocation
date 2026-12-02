import asyncio
import json
from datetime import timedelta
from pathlib import Path

from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.config import Settings
from thesis_system.domain.macro import MODULES, MacroObservation, MacroProfile, Sector
from thesis_system.replay import ReplayCase
from thesis_system.tui import ThesisApp


def test_interleaved_sector_profiles_excerpts_and_expiry(tmp_path: Path) -> None:
    config = REPO_ROOT / "config"
    settings = Settings(tmp_path, config / "risk.toml", config / "app.toml")
    fixture = REPO_ROOT / "tests/fixtures/replay/supported_shares.json"

    def case_for(ticker: str, sector: Sector, horizon: str) -> ReplayCase:
        case = ReplayCase.model_validate_json(fixture.read_text().replace("DEMO", ticker))
        case.parsed.horizon = horizon
        case.raw_thesis = f"{ticker} margins will improve over {horizon}."
        case.evidence[0].item.statement = f"Unique {ticker} finding."
        case.macro_profile = MacroProfile(
            ticker=ticker,
            sector=sector,
            geography="US",
            instrument="unspecified",
            horizon=horizon,
            observations={
                module: MacroObservation(
                    source_id=f"fixture:{ticker}:{module}",
                    finding=f"{ticker} {module} observation.",
                    as_of=case.observed_at,
                    expires_at=case.observed_at + timedelta(seconds=30),
                )
                for module in MODULES[sector]
            },
        )
        return case

    async def session(case: ReplayCase, commands: list[str]) -> str:
        app = ThesisApp(settings, replay=case)
        async with app.run_test(size=(160, 50)) as pilot:
            for command in commands:
                app.query_one(Input).value = command
                await pilot.press("enter")
                await app.workers.wait_for_complete()
                await pilot.pause()
            return "\n".join(line.text for line in app.query_one(RichLog).lines)

    bank = case_for("BANK", "financials", "one quarter")
    bio = case_for("BIOT", "biotech", "one year")
    dirs: set[Path] = set()
    sources = []
    for case in (bank, bio):
        asyncio.run(session(case, [case.raw_thesis, "confirm"]))
        (root,) = set((tmp_path / "theses").iterdir()) - dirs
        dirs.add(root)
        manifest = json.loads((root / "manifest.json").read_bytes())
        profile = next(a for a in manifest["artifacts"] if a["kind"] == "macro_profile")
        assert profile["path"].startswith("macro/")
        saved = MacroProfile.model_validate_json((root / profile["path"]).read_bytes())
        assert saved == case.macro_profile
        assert set(saved.observations) == MODULES[saved.sector]
        assert saved.horizon in (root / "context.md").read_text()
        (packet,) = (root / "evidence").glob("*.md")
        eid = manifest["derived_files"][f"evidence/{packet.name}"]["dependencies"][0]
        sources.append((root.name, packet.stem, eid))
    tid, claim, eid = sources[0]
    _, foreign_claim, foreign_eid = sources[1]
    transcript = asyncio.run(
        session(
            bank,
            ["resume " + tid, f"excerpt {claim} {eid}", f"excerpt {foreign_claim} {foreign_eid}"],
        )
    )
    assert "Resumed " in transcript and "Unique BANK finding" in transcript
    assert "Excerpt unavailable" in transcript and "Unique BIOT finding" not in transcript
    bank.observed_at += timedelta(seconds=31)
    stale = asyncio.run(session(bank, ["resume " + tid, "approve"]))
    assert "Refresh stale or future-dated macro observation" in stale
    assert "No ticket is awaiting review" in stale
