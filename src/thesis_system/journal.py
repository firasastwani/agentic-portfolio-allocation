"""Private, local recommendation journal. Review never records a placement."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Ticket
from thesis_system.storage import Store


def write_journal(directory: Path, ticket: Ticket, store: Store, evidence_ids: list[str]) -> None:
    thesis = store.get_record("thesis", ticket.thesis_id, Thesis)
    lines = [
        "---",
        f"ticket_id: {ticket.id}",
        f"thesis_id: {thesis.id}",
        f"outcome: {ticket.decision.outcome}",
        "placed: not_placed",
        "---",
        "## Thesis and claims",
        thesis.raw_text,
    ]
    if ticket.replay_provenance:
        lines.append(f"Replay clock {ticket.created_at.isoformat()}. {ticket.replay_provenance}")
    for claim in thesis.claims:
        lines.append(f"- {claim.id} — {claim.statement}")
    lines.append("## Evidence (with sources)")
    for eid in sorted(evidence_ids):
        item = store.get_record("evidence", eid, ResearchEvidence)
        lines.append(
            f"- {eid}: {item.statement} ({item.source_reference}, "
            f"retrieved {item.retrieved_at.isoformat()})"
        )
        if citation := item.filing_citation:
            lines.append(
                f"  - {citation.origin} accession {citation.accession}, {citation.locator}, "
                f"period {citation.period}, accepted {citation.accepted_at.isoformat()}, "
                f"{citation.hash_scope} SHA-256 {citation.content_sha256}. "
                f"Quoted text: {citation.quoted_text}"
            )
    lines.extend(["## Instrument comparison", f"Snapshot: {ticket.snapshot_id or 'unavailable'}"])
    if provenance := ticket.comparison_provenance:
        lines.append(
            f"Shared loss budget: USD {provenance.max_loss_usd:g} "
            f"(risk policy v{provenance.risk_version}, "
            f"portfolio {provenance.portfolio_snapshot_id})."
        )
        lines.append(
            f"Quote source: {provenance.quote_source}, as of {provenance.quote_as_of.isoformat()}"
        )
        lines.append(
            f"Snapshot and validation SHA-256: {provenance.archive_hash}; "
            f"comparison input SHA-256: {provenance.input_hash}"
        )
    for qid in ticket.quant_result_ids:
        result = store.get_record("quant_result", qid, QuantResult)
        if ticket.comparison_provenance and not store.verified_quant_result(
            qid, result.content_hash()
        ):
            lines.append(f"- {qid}: comparison failed audit verification.")
            continue
        lines.append(f"- {qid}: {result.status}. {result.blocking_reason or result.explanation}")
        for tool_id, digest in result.gate_evidence_hashes.items():
            lines.append(
                f"  - {tool_id} v{result.tool_versions[tool_id]}, "
                f"source {result.tool_hashes[tool_id]}, gate {digest}"
            )
        lines.extend(f"  - {key}: {value}" for key, value in result.outputs.items())
    lines.append("## Critic objections and decision ledger")
    for objection in ticket.decision.objections:
        lines.append(
            f"- [{objection.severity}] {objection.target}: {objection.text} — "
            f"{objection.disposition}. {objection.rationale}"
        )
    lines.extend(
        [
            "## What would change my mind",
            ticket.decision.what_would_change_mind,
            "## Exit plan and invalidation conditions",
        ]
    )
    for claim in thesis.claims:
        lines.extend(
            f"- {c.description} ({c.source}, {c.observe_by or 'date unspecified'})"
            for c in claim.invalidate_if
        )
    lines.extend(["## Review log", store.latest_review(ticket.id) or "Awaiting review."])
    if ticket.manual_ladder:
        lines.append(ticket.manual_ladder.display())
    if ticket.structure:
        lines.append(f"Draft quantity: {ticket.quantity}; policy loss: {ticket.max_loss}.")
    directory.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8") as stream:
        stream.write("\n\n".join(lines) + "\n")
    Path(stream.name).replace(directory / f"{ticket.id}.md")
