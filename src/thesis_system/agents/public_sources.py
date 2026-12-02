"""Public SEC filing index and FRED rate observations. Only tickers leave the host."""

import csv
import json
import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from io import StringIO
from urllib.request import Request, urlopen

from thesis_system.agents.filings import FrozenFiling, filing_evidence
from thesis_system.domain.evidence import EvidenceCollectionAgent, ResearchEvidence
from thesis_system.domain.thesis import Thesis


class PublicSources:
    def __init__(
        self,
        sec_user_agent: str | None = None,
        *,
        frozen_filings: Sequence[FrozenFiling] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.sec_user_agent = sec_user_agent
        self.frozen_filings = frozen_filings
        self.clock = clock

    def read(self, url: str) -> str:
        request = Request(url, headers={"User-Agent": self.sec_user_agent or "thesis-system/0.1"})
        with urlopen(request, timeout=12) as response:
            value: bytes = response.read(8_000_001)
        if len(value) > 8_000_000:
            raise ValueError("Source response exceeds size limit")
        return value.decode("utf-8")

    def __call__(self, agent: EvidenceCollectionAgent, thesis: Thesis) -> list[ResearchEvidence]:
        now = self.clock()
        if self.frozen_filings is not None:
            return filing_evidence(self.frozen_filings, thesis, now) if agent == "research" else []
        if agent == "macro":
            claims = [c for c in thesis.claims if c.kind == "macro"]
            if not claims:
                return []
            url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"
            rows = [
                r
                for r in csv.DictReader(StringIO(self.read(url)))
                if r.get("DGS10") not in {None, "", "."}
            ]
            if not rows:
                return []
            last = rows[-1]
            observed = date.fromisoformat(last["observation_date"])
            if not now.date() - timedelta(days=10) <= observed <= now.date():
                return []
            return [
                ResearchEvidence(
                    id="source",
                    claim_id=c.id,
                    statement=f"10-year Treasury rate: {float(last['DGS10']):g} percent.",
                    source_reference=url,
                    publisher="Federal Reserve Bank of St. Louis",
                    published_at=observed,
                    retrieved_at=now,
                    source_tier="primary",
                    kind="fact",
                    direction="context",
                    limitations=["Observation is context only."],
                )
                for c in claims
            ]
        if not self.sec_user_agent or len(thesis.tickers) != 1:
            return []
        ticker = thesis.tickers[0]
        directory = json.loads(self.read("https://www.sec.gov/files/company_tickers.json"))
        ids = {int(r["cik_str"]) for r in directory.values() if r["ticker"] == ticker}
        if len(ids) != 1:
            return []
        cik = ids.pop()
        recent = json.loads(self.read(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))[
            "filings"
        ]["recent"]
        found: dict[str, tuple[str, str, str]] = {}
        for form, filed, accession, document in zip(
            recent["form"],
            recent["filingDate"],
            recent["accessionNumber"],
            recent["primaryDocument"],
            strict=True,
        ):
            if (
                form in {"10-Q", "10-K", "8-K", "4"}
                and date.fromisoformat(filed) <= now.date()
                and form not in found
                and re.fullmatch(r"[0-9-]+", accession)
                and re.fullmatch(r"[A-Za-z0-9_./-]+", document)
            ):
                found[form] = (filed, accession, document)
        return [
            ResearchEvidence(
                id="source",
                claim_id=claim.id,
                statement=f"{ticker} filed Form {form} on {filed}.",
                source_reference=(
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"
                ),
                publisher="U.S. Securities and Exchange Commission",
                published_at=date.fromisoformat(filed),
                retrieved_at=now,
                source_tier="primary",
                kind="fact",
                direction="context",
                limitations=["Index confirms filing only. Contents require separate review."],
            )
            for claim in thesis.claims[:24]
            if claim.kind != "macro"
            for form, (filed, acc, doc) in found.items()
        ]
