"""Thesis-scoped projections of authoritative records and offline revalidation."""

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.macro import MacroProfile, check_current
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext
from thesis_system.market_data.pipeline import CollectedMarketData
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.quant.registry import _source_path, entries
from thesis_system.quant.versions import retain_version, version_path
from thesis_system.replay import ReplayCase


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def scoped(root: Path, relative: str) -> Path:
    path = root / relative
    if path.resolve() != root.resolve() / relative or not path.resolve().is_relative_to(
        root.resolve()
    ):
        raise ValueError("Invalid cache path")
    return path


def directory(workspace: Path, thesis_id: str) -> Path:
    if not re.fullmatch(r"thesis-[0-9a-f]{12}", thesis_id):
        raise ValueError("Invalid thesis ID")
    return scoped(workspace, f"theses/{thesis_id}")


def write(root: Path, name: str, body: str) -> None:
    path = scoped(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(body.encode())
    os.replace(temporary.name, path)


# Graph keys describe the complete set of records reachable from this checkpoint.
RECORDS = (
    ("thesis_id", "thesis", "evidence", ()),
    ("research_result_id", "evidence_collection", "evidence", ("thesis_id",)),
    ("macro_profile_id", "macro_profile", "macro", ("thesis_id",)),
    ("macro_result_id", "evidence_collection", "macro", ("thesis_id", "macro_profile_id")),
    ("evidence_ids", "evidence", "evidence", ("thesis_id",)),
    ("market_snapshot_id", "market_snapshot", "snapshots", ("thesis_id",)),
    ("portfolio_snapshot_id", "portfolio", "snapshots", ("thesis_id",)),
    ("quant_result_ids", "quant_result", "quant", ("market_snapshot_id", "portfolio_snapshot_id")),
    ("objection_ids", "objection", "decisions", ("evidence_ids", "quant_result_ids")),
    ("decision_id", "decision", "decisions", ("objection_ids", "quant_result_ids")),
    ("ticket_id", "ticket", "decisions", ("decision_id",)),
)


def ids(state: dict[str, Any], key: str) -> list[str]:
    value = state.get(key, [])
    return [value] if isinstance(value, str) else list(value)


def policy_hash(ctx: RunContext) -> str:
    policy = ctx.risk.model_dump(mode="json")
    policy["limits"]["allowed_structures"].sort()
    if ctx.market_data:
        policy["market_validation"] = ctx.market_data.validation_policy.model_dump(mode="json")
    if ctx.replay_price_reference:
        policy["manual_price_reference"] = ctx.replay_price_reference.model_dump(mode="json")
    return digest(json.dumps(policy, sort_keys=True).encode())


def checkpoint(state: dict[str, Any]) -> str:
    return digest(
        json.dumps(
            {k: v for k, v in state.items() if k != "__interrupt__"}, sort_keys=True
        ).encode()
    )


def research_digest(case: ReplayCase) -> str:
    return digest(
        case.model_dump_json(
            include={"parsed", "evidence", "frozen_filings", "provenance_note"}
        ).encode()
    )


def save(
    workspace: Path, ctx: RunContext, state: dict[str, Any], thread: str, case: ReplayCase | None
) -> None:
    thesis_id = state["thesis_id"]
    root = directory(workspace, thesis_id)
    old = ctx.store.manifest_digest(thesis_id)
    previous = load(workspace, ctx, thesis_id) if old else {}
    artifacts = []
    pins = []
    packets: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    files: dict[str, str] = {}
    for key, kind, folder, dependencies in RECORDS:
        for rid in ids(state, key):
            if not re.fullmatch(r"[\w-]+", rid):
                raise ValueError("Invalid record ID")
            if kind == "ticket":
                ticket = ctx.store.get_ticket(rid)
                if not ticket or ticket.thesis_id != thesis_id:
                    raise ValueError("Ticket scope mismatch")
                body, created = ticket.model_dump_json(), ticket.created_at.isoformat()
            else:
                body, created = ctx.store.scoped_record_body(kind, rid)
            record = json.loads(body)
            if record.get("thesis_id", thesis_id) != thesis_id:
                raise ValueError("Record scope mismatch")
            archive_hash = None
            if kind == "evidence":
                packets.setdefault(record["claim_id"], []).append((rid, record))
            as_of = record.get("retrieved_at", created)
            if kind == "market_snapshot":
                as_of = record["underlying"]["provenance"]["as_of"]
                snapshot = MarketSnapshot.model_validate_json(body)
                validation = ctx.store.get_record(
                    "market_validation", rid, MarketDataValidationReport
                )
                if not ctx.market_data:
                    raise ValueError("Market archive unavailable")
                archive_hash = ctx.market_data.verified_archive_hash(snapshot, validation)
            if kind == "quant_result":
                result = QuantResult.model_validate_json(body)
                if result.status == "complete" and result.tool_ids:
                    registry = {entry.id: entry for entry in entries(ctx.quant_library)}
                    hashes = result.tool_hashes | result.dependency_hashes
                    versions = result.tool_versions | result.dependency_versions
                    for tool_id in [*result.tool_ids, *result.dependency_hashes]:
                        entry = registry[tool_id]
                        source_hash = hashes[tool_id]
                        path = version_path(ctx.quant_library, source_hash)
                        if not path.exists():
                            retain_version(
                                ctx.quant_library,
                                source_hash,
                                _source_path(entry, ctx.quant_library).read_bytes(),
                            )
                        pins.append(
                            dict(
                                id=tool_id,
                                version=versions[tool_id],
                                producer_commit=result.producer_commit,
                                content_hash=source_hash,
                                gate=result.gate_evidence_hashes.get(tool_id)
                                or ctx.store.promotion_evidence(
                                    tool_id, versions[tool_id], source_hash
                                ),
                                library_path=str(path.relative_to(ctx.quant_library)),
                            )
                        )
            name = f"{folder}/{rid}.json"
            if not scoped(root, name).exists():
                write(root, name, body)
            elif scoped(root, name).read_text() != body:
                raise ValueError("Retained record differs from its original projection")
            live = kind == "macro_profile" or folder in {"snapshots", "quant", "decisions"}
            artifacts.append(
                dict(
                    id=rid,
                    kind=kind,
                    path=name,
                    sha256=digest(body.encode()),
                    archive_hash=archive_hash,
                    created_at=created,
                    as_of=min(v["as_of"] for v in record["observations"].values())
                    if kind == "macro_profile"
                    else as_of,
                    dependencies=[i for dep in dependencies for i in ids(state, dep)],
                    source_ids=[v["source_id"] for v in record["observations"].values()]
                    if kind == "macro_profile"
                    else [
                        str(record[k])
                        for k in ("claim_id", "source_reference", "snapshot_id")
                        if record.get(k)
                    ],
                    freshness="revalidate_on_open" if live else "source_revision",
                    invalidators=["expiry", "source_revision", "profile_change"]
                    if kind == "macro_profile"
                    else ["market", "portfolio", "policy", "tool"]
                    if live
                    else ["source_revision"],
                    status="needs_revalidation" if live else "valid",
                )
            )
    active = {a["id"] for a in artifacts}
    for prior in previous.get("artifacts", []):
        if prior["id"] not in active:
            artifacts.append({**prior, "status": "superseded"})
    derived = {}
    now = ctx.review_clock().isoformat()
    for claim, items in packets.items():
        name = f"evidence/{claim}.md"
        packet = f"# {claim}\n" + "".join(
            f"\n- {row['direction']} | {row['kind']} | {row['source_tier']} | "
            f"{row['retrieved_at']} | {row['statement'][:360]} "
            f"[{row['source_reference']}] ({rid})\n"
            for rid, row in items
        )
        write(root, name, packet)
        files[name] = digest(packet.encode())
        derived[name] = dict(
            dependencies=[rid for rid, _ in items],
            source_ids=[row["source_reference"] for _, row in items],
            created_at=previous.get("derived_files", {}).get(name, {}).get("created_at", now),
            as_of=max(row["retrieved_at"] for _, row in items),
            freshness="source_revision",
            invalidators=["source_revision"],
            status="valid",
        )
    stage = state.get("approval") or ("ticket review" if state.get("ticket_id") else "claim review")
    if state.get("closed_session"):
        stage = "analysis unavailable" if state.get("preflight_reason") else "research complete"
    context = (
        f"# {thesis_id}\n\n{state['raw_thesis']}\n\nRun {thread}\n"
        f"\nStage: {stage}\nEvidence packets: {len(packets)}\n"
        f"Ticket: {state.get('ticket_id', 'pending')}\n"
    )
    if profile_id := state.get("macro_profile_id"):
        profile = ctx.store.get_record("macro_profile", profile_id, MacroProfile)
        context += f"Macro: {profile.sector}, {profile.horizon} ({profile_id})\n"
    else:
        context += "Macro profile unavailable. Sector-specific conditions require verification.\n"
    refs = json.dumps(pins, indent=2)
    for name, record_ids in (
        ("context.md", [thesis_id, *ids(state, "ticket_id")]),
        ("quant/tool_refs.json", ids(state, "quant_result_ids")),
    ):
        derived[name] = dict(
            dependencies=record_ids,
            source_ids=record_ids,
            created_at=now,
            as_of=now,
            freshness="revalidate_on_open",
            invalidators=["checkpoint", "tool"],
            status="needs_revalidation",
        )
    manifest = dict(
        derived_files=derived,
        thesis_id=thesis_id,
        thread=thread,
        artifacts=artifacts,
        checkpoint=checkpoint(state),
        raw_thesis_hash=digest(state["raw_thesis"].encode()),
        policy=policy_hash(ctx),
        research_digest=research_digest(case) if case else None,
        files={
            **files,
            "context.md": digest(context.encode()),
            "quant/tool_refs.json": digest(refs.encode()),
        },
    )
    write(root, "context.md", context)
    write(root, "quant/tool_refs.json", refs)
    body = json.dumps(manifest, indent=2)
    write(root, "manifest.json", body)
    ctx.store.audit("thesis_manifest", {"thesis_id": thesis_id, "digest": digest(body.encode())})


def load(workspace: Path, ctx: RunContext, thesis_id: str) -> dict[str, Any]:
    root = directory(workspace, thesis_id)
    body = scoped(root, "manifest.json").read_bytes()
    if digest(body) != ctx.store.manifest_digest(thesis_id):
        raise ValueError("Manifest integrity check failed")
    manifest: dict[str, Any] = json.loads(body)
    if manifest["thesis_id"] != thesis_id:
        raise ValueError("Manifest scope mismatch")
    for name, checksum in manifest["files"].items():
        if digest(scoped(root, name).read_bytes()) != checksum:
            raise ValueError(f"Changed cache artifact: {name}")
    for artifact in manifest["artifacts"]:
        if artifact["status"] != "superseded":
            rid = artifact["id"]
            if artifact["kind"] == "ticket":
                ticket = ctx.store.get_ticket(rid)
                if not ticket:
                    raise ValueError("Ticket missing")
                record_body = ticket.model_dump_json()
            else:
                record_body, _ = ctx.store.scoped_record_body(artifact["kind"], rid)
            if digest(record_body.encode()) != artifact["sha256"]:
                raise ValueError(f"Changed authoritative record: {rid}")
        if digest(scoped(root, artifact["path"]).read_bytes()) != artifact["sha256"]:
            raise ValueError(f"Changed cache artifact: {artifact['id']}")
    return manifest


@dataclass
class ResumeDelta:
    thread: str
    policy_changed: bool
    market: CollectedMarketData | None = None
    portfolio: PortfolioContext | None = None

    @property
    def changed(self) -> bool:
        return self.policy_changed or self.market is not None or self.portfolio is not None


def validate(workspace: Path, ctx: RunContext, case: ReplayCase, thesis_id: str) -> ResumeDelta:
    root = directory(workspace, thesis_id)
    manifest = load(workspace, ctx, thesis_id)
    if digest(case.raw_thesis.encode()) != manifest["raw_thesis_hash"]:
        raise ValueError("Offline fixture scope mismatch")
    if manifest["research_digest"] != research_digest(case):
        raise ValueError("Research sources changed. Revalidate evidence before reuse.")
    delta = ResumeDelta(str(manifest["thread"]), policy_hash(ctx) != manifest["policy"])
    refs = json.loads(scoped(root, "quant/tool_refs.json").read_bytes())
    if refs:
        registry = {entry.id: entry for entry in entries(ctx.quant_library)}
        for pin in refs:
            entry = registry.get(pin["id"])
            path = version_path(ctx.quant_library, pin["content_hash"])
            if (
                not entry
                or entry.status == "demoted"
                or not pin["gate"]
                or (entry.version == pin["version"] and entry.content_hash != pin["content_hash"])
                or str(path.relative_to(ctx.quant_library)) != pin["library_path"]
                or digest(path.read_bytes()) != pin["content_hash"]
                or ctx.store.promotion_evidence(pin["id"], pin["version"], pin["content_hash"])
                != pin["gate"]
            ):
                raise ValueError("Pinned tool unavailable or invalid")
    by_kind = {a["kind"]: a for a in manifest["artifacts"] if a["status"] != "superseded"}
    macro_sources: list[str] = []
    if "macro_profile" in by_kind:
        if not ctx.macro_source:
            raise ValueError("Refresh unavailable macro observations.")
        thesis = ctx.store.get_record("thesis", thesis_id, Thesis)
        prior = ctx.store.get_record("macro_profile", by_kind["macro_profile"]["id"], MacroProfile)
        fresh_profile = ctx.macro_source(thesis)
        check_current(prior, fresh_profile, thesis, ctx.review_clock())
        macro_sources = [row.source_id for row in fresh_profile.observations.values()]
    elif ctx.macro_source and "ticket" in by_kind:
        raise ValueError("New macro profile requires a fresh assessment.")
    if "ticket" in by_kind:
        if not ctx.market_data or not ctx.portfolio_source:
            raise ValueError("Independent inputs unavailable")
        if "market_snapshot" not in by_kind or "portfolio" not in by_kind:
            raise ValueError("Fresh market and portfolio inputs are required. Restart preflight.")
        snapshot_id = by_kind["market_snapshot"]["id"]
        saved = ctx.store.get_record("market_snapshot", snapshot_id, MarketSnapshot)
        report = ctx.store.get_record("market_validation", snapshot_id, MarketDataValidationReport)
        if (
            ctx.market_data.verified_archive_hash(saved, report)
            != by_kind["market_snapshot"]["archive_hash"]
        ):
            raise ValueError("Market archive integrity check failed")
        fresh = ctx.market_data.collect(saved.ticker, purpose="pricing")
        now = ctx.review_clock()
        if (
            (bool(saved.option_chain) and not fresh.snapshot.option_chain)
            or not fresh.report.usable_for_pricing
            or not fresh.session.market_is_open
            or not set(report.usable_contract_symbols).issubset(
                ctx.market_data.pricing_symbols(fresh.snapshot, now)
            )
            or not ctx.market_data.current_for_pricing(fresh.snapshot, now)
        ):
            raise ValueError("Market inputs changed or stale")
        if saved.model_dump(exclude={"id"}) != fresh.snapshot.model_dump(exclude={"id"}):
            delta.market = fresh
        portfolio = ctx.store.get_record("portfolio", by_kind["portfolio"]["id"], PortfolioContext)
        current = ctx.portfolio_source(saved.ticker)
        age = (now - current.retrieved_at).total_seconds()
        if not 0 <= age <= ctx.risk.limits.portfolio_max_age_seconds:
            raise ValueError("Portfolio inputs stale")
        if portfolio != current:
            delta.portfolio = current
    if delta.changed and refs:
        raise ValueError("Changed inputs require a new run of the pinned tools")
    changed = [
        kind
        for kind, value in (
            ("policy", delta.policy_changed),
            ("market", delta.market),
            ("portfolio", delta.portfolio),
        )
        if value
    ]
    ctx.store.audit(
        "thesis_revalidated",
        dict(
            thesis_id=thesis_id,
            thread=delta.thread,
            checked_at=ctx.review_clock().isoformat(),
            revalidated_macro_sources=macro_sources,
            changed=changed,
            reused=[
                a["id"]
                for a in manifest["artifacts"]
                if a["status"] != "superseded"
                and (not changed or a["freshness"] == "source_revision")
            ],
            rerun=["quant", "critic", "decision", "assemble_ticket"]
            if changed and "ticket" in by_kind
            else [],
        ),
    )
    return delta


def source_excerpt(
    workspace: Path, ctx: RunContext, thesis_id: str, claim_id: str, eid: str
) -> str:
    manifest = load(workspace, ctx, thesis_id)
    packet = manifest["derived_files"].get(f"evidence/{claim_id}.md")
    if not packet or eid not in packet["dependencies"]:
        raise ValueError("Source record is outside the active thesis and claim packet.")
    row = ctx.store.get_record("evidence", eid, ResearchEvidence)
    if row.claim_id != claim_id:
        raise ValueError("Source record claim mismatch.")
    if citation := row.filing_citation:
        location = f"{citation.accession} | {citation.locator}"
        return f"{location} | {citation.quoted_text[:600]} ({row.source_reference})"
    return f"Recorded finding: {row.statement[:600]} ({row.source_reference})."
