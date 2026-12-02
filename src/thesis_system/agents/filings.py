"""Claim-scoped extraction from frozen EDGAR document responses supplied by a replay."""

import hashlib
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from xml.etree import ElementTree as ET

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError

from thesis_system.domain.evidence import EvidenceDirection, FilingCitation, ResearchEvidence
from thesis_system.domain.thesis import (
    InsiderAssertion,
    ReportedMetricAssertion,
    RevenueAssertion,
    Thesis,
)


class FrozenFiling(BaseModel):
    """Captured response metadata. No URLs or paths in this record are ever fetched."""

    origin: Literal["synthetic", "recorded"]
    ticker: str
    cik: str = Field(pattern=r"^[0-9]{10}$")
    form: Literal["8-K", "10-Q", "10-K", "4", "8-K/A", "10-Q/A", "10-K/A", "4/A"]
    accession: str = Field(pattern=r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$")
    filename: str = Field(pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9]+$")
    document_type: str
    accepted_at: AwareDatetime
    retrieved_at: AwareDatetime
    body: str | None = Field(default=None, max_length=1_000_000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    representation: Literal["document", "numeric_extract"] = Field(
        default="document", exclude_if=lambda v: v == "document"
    )

    @property
    def reference(self) -> str:
        path = f"{int(self.cik)}/{self.accession.replace('-', '')}/{self.filename}"
        if self.origin == "synthetic":
            return f"fixture:edgar/{path}"
        return f"https://www.sec.gov/Archives/edgar/data/{path}"


def _revenue(
    root: ET.Element, assertion: RevenueAssertion, filing: FrozenFiling
) -> tuple[str, str, EvidenceDirection] | None:
    bodies = root.findall("body")
    if root.tag != "html" or len(bodies) != 1 or bodies[0].attrib or root.attrib:
        return None
    if assertion.segment is None:
        if (filing.form, filing.document_type) != ("8-K", "EX-99.1"):
            return None
        subject = "Revenue"
    else:
        form = "10-Q" if assertion.duration == "quarter" else "10-K"
        if filing.form != form or filing.document_type != form:
            return None
        subject = f"{assertion.segment} segment revenue"
    prefix = f"{subject} for the {assertion.duration} ended {assertion.period_end} was USD "
    pattern = re.compile(re.escape(prefix) + r"([0-9]+(?:\.[0-9]+)?) million\.")
    matches = []
    for index, node in enumerate(root.findall("./body/p"), 1):
        if len(node) or node.attrib or not node.text:
            continue
        match = pattern.fullmatch(node.text)
        if match:
            direction: EvidenceDirection = (
                "supports" if Decimal(match[1]) >= assertion.minimum_usd_millions else "contradicts"
            )
            matches.append((f"/html/body/p[{index}]", node.text, direction))
    if assertion.segment is not None:
        header = f"{assertion.duration.title()} ended {assertion.period_end}"
        for table_index, table in enumerate(root.findall("./body/table"), 1):
            if table.attrib or _leaf(table, "caption") != "Segment revenue (USD millions)":
                continue
            rows = table.findall("tr")
            if (
                not rows
                or rows[0].attrib
                or any(c.tag != "th" or len(c) or c.attrib for c in rows[0])
                or [c.text for c in rows[0]] != ["Segment", header]
            ):
                continue
            for row_index, row in enumerate(rows[1:], 2):
                cells = list(row)
                if (
                    row.attrib
                    or len(cells) != 2
                    or any(c.tag != "td" or len(c) or c.attrib for c in cells)
                ):
                    continue
                value = cells[1].text or ""
                if cells[0].text != assertion.segment or not re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?", value
                ):
                    continue
                direction = (
                    "supports"
                    if Decimal(value) >= assertion.minimum_usd_millions
                    else "contradicts"
                )
                locator = f"/html/body/table[{table_index}]/tr[{row_index}]/td[2]"
                matches.append((locator, value, direction))
    return matches[0] if len(matches) == 1 else None


def _leaf(node: ET.Element, path: str) -> str | None:
    values = node.findall(path)
    if len(values) != 1 or len(values[0]) or values[0].attrib:
        return None
    return values[0].text


def _insider(
    root: ET.Element, assertion: InsiderAssertion, filing: FrozenFiling
) -> tuple[str, str, EvidenceDirection] | None:
    if (
        filing.form != "4"
        or filing.document_type != "4"
        or root.tag != "ownershipDocument"
        or _leaf(root, "documentType") != "4"
        or _leaf(root, "issuer/issuerTradingSymbol") != filing.ticker
        or _leaf(root, "issuer/issuerCik") != filing.cik
        or len(root.findall("reportingOwner")) != 1
        or _leaf(root, "reportingOwner/reportingOwnerId/rptOwnerCik") != assertion.owner_cik
    ):
        return None
    code, side = ("P", "A") if assertion.transaction == "purchase" else ("S", "D")
    for index, tx in enumerate(root.findall("nonDerivativeTable/nonDerivativeTransaction"), 1):
        shares = _leaf(tx, "transactionAmounts/transactionShares/value") or ""
        if (
            _leaf(tx, "transactionDate/value") == str(assertion.transaction_date)
            and _leaf(tx, "transactionCoding/transactionCode") == code
            and _leaf(tx, "transactionAmounts/transactionAcquiredDisposedCode/value") == side
            and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", shares)
            and Decimal(shares) > 0
            and tx.find(".//footnoteId") is None
        ):
            locator = f"/ownershipDocument/nonDerivativeTable/nonDerivativeTransaction[{index}]"
            return locator + "/transactionCoding/transactionCode", code, "supports"
    return None


class ExtractCell(BaseModel):
    measure: Literal["segment income", "net income", "diluted EPS"]
    segment: str | None = None
    duration: Literal["quarter", "year"]
    period_end: date
    unit: Literal["USD millions", "USD/share"]
    value: Decimal = Field(allow_inf_nan=False)
    locator: str = Field(min_length=1, max_length=300)


def _extract_evidence(filing: FrozenFiling, thesis: Thesis) -> list[ResearchEvidence]:
    if (
        filing.origin != "recorded"
        or (filing.form, filing.document_type) not in {("8-K", "EX-99.1"), ("10-K", "10-K")}
        or not filing.body
    ):
        return []
    try:
        cells = TypeAdapter(list[ExtractCell]).validate_json(filing.body)
    except ValidationError:
        return []
    rows = []
    for claim in thesis.claims:
        a = claim.filing_assertion
        if not isinstance(a, ReportedMetricAssertion) or claim.kind != "fundamental":
            continue
        unit = "USD/share" if a.measure == "diluted EPS" else "USD millions"
        selected = [
            c
            for c in cells
            if (c.measure, c.segment, c.duration, c.period_end, c.unit)
            == (a.measure, a.segment, a.duration, a.period_end, unit)
        ]
        if len(selected) != 1 or a.period_end > filing.accepted_at.date():
            continue
        cell = selected[0]
        label = " ".join(filter(None, [cell.segment, cell.measure]))
        rows.append(
            ResearchEvidence(
                id="source",
                claim_id=claim.id,
                statement=(
                    f"{label} for the {cell.duration} ended {cell.period_end}: "
                    f"{cell.value} {unit} (tested minimum {a.minimum})."
                ),
                source_reference=filing.reference,
                publisher="SEC EDGAR (issuer disclosure)",
                published_at=filing.accepted_at.date(),
                retrieved_at=filing.retrieved_at,
                source_tier="primary",
                kind="fact",
                direction="supports" if cell.value >= a.minimum else "contradicts",
                limitations=["Retrospective transcription of selected numeric cells."],
                filing_citation=FilingCitation(
                    accession=filing.accession,
                    locator=cell.locator,
                    period=cell.period_end,
                    quoted_text=str(cell.value),
                    accepted_at=filing.accepted_at,
                    origin="recorded",
                    content_sha256=filing.sha256,
                    hash_scope="numeric_extract",
                ),
            )
        )
    return rows


def filing_evidence(
    filings: Sequence[FrozenFiling], thesis: Thesis, now: datetime
) -> list[ResearchEvidence]:
    if len(thesis.tickers) != 1:
        return []
    available = [
        f
        for f in filings
        if f.ticker == thesis.tickers[0]
        and f.accepted_at <= now
        and f.accepted_at <= f.retrieved_at
        and (f.retrieved_at <= now or f.representation == "numeric_extract")
    ]
    if len({f.cik for f in available}) != 1:
        return []
    # Amendment reconciliation needs original/amended field lineage. Withhold the family.
    amended = {f.form.removesuffix("/A") for f in available if f.form.endswith("/A")}
    result: list[ResearchEvidence] = []
    seen: dict[tuple[str, str], FrozenFiling] = {}
    for f in available:
        key = (f.accession, f.filename)
        if key in seen and seen[key] != f:
            return []
        seen[key] = f
    for f in seen.values():
        if f.form in amended or not f.body or "<!" in f.body:
            continue
        if hashlib.sha256(f.body.encode()).hexdigest() != f.sha256:
            continue
        if f.representation == "numeric_extract":
            result.extend(_extract_evidence(f, thesis))
            continue
        try:
            root = ET.fromstring(f.body)
        except ET.ParseError:
            continue
        for claim in thesis.claims:
            assertion = claim.filing_assertion
            if isinstance(assertion, RevenueAssertion) and claim.kind == "fundamental":
                period = assertion.period_end
                fact = _revenue(root, assertion, f)
            elif isinstance(assertion, InsiderAssertion) and claim.kind == "flow":
                period = assertion.transaction_date
                fact = _insider(root, assertion, f)
            else:
                continue
            if not fact or period > f.accepted_at.date():
                continue
            locator, quote, direction = fact
            statement = quote
            if isinstance(assertion, RevenueAssertion) and "/table[" in locator:
                statement = (
                    f"{assertion.segment} segment revenue for the {assertion.duration} "
                    f"ended {period} was USD {quote} million."
                )
            if isinstance(assertion, InsiderAssertion):
                statement = (
                    f"Form 4 reports a {assertion.transaction} for owner "
                    f"{assertion.owner_cik} on {period} (code {quote})."
                )
            result.append(
                ResearchEvidence(
                    id="source",
                    claim_id=claim.id,
                    statement=statement,
                    source_reference=f.reference,
                    publisher="Synthetic EDGAR fixture" if f.origin == "synthetic" else "SEC EDGAR",
                    published_at=f.accepted_at.date(),
                    retrieved_at=f.retrieved_at,
                    source_tier="primary",
                    kind="fact",
                    direction=direction,
                    filing_citation=FilingCitation(
                        accession=f.accession,
                        locator=locator,
                        period=period,
                        quoted_text=quote,
                        accepted_at=f.accepted_at,
                        origin=f.origin,
                        content_sha256=f.sha256,
                    ),
                )
            )
    # Multiple matching filings may reflect restatements. Resolve only unambiguous observations.
    counts = Counter(row.claim_id for row in result)
    return [row for row in result if counts[row.claim_id] == 1]
