"""Textual chat shell: submit a thesis, review the draft ticket, approve or reject."""

import argparse
import os
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import ValidationError
from textual import work
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.widgets import Footer, Header, Input, RichLog

from thesis_system import thesis_cache
from thesis_system.agents.preflight import eligibility
from thesis_system.agents.public_sources import PublicSources
from thesis_system.agents.quant import quant
from thesis_system.agents.thesis_parser import LangChainThesisParser
from thesis_system.batch_review import review_positions
from thesis_system.brokers.portfolio import WebullPortfolio
from thesis_system.brokers.webull import WebullCredentials, api_client, data_client
from thesis_system.config import Settings, load_app_config, load_app_environment, load_risk_config
from thesis_system.domain.ticket import DISCLAIMER, Ticket
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.manual_ladder import manual_preview
from thesis_system.market_data import (
    HistoricalCache,
    MarketDataPipeline,
    SnapshotArchive,
    UsEquityMarketCalendar,
    WebullMarketData,
)
from thesis_system.market_data.validation import MarketDataValidator
from thesis_system.monitor import MonitorResult, PriceObservation, check_position, due_reviews
from thesis_system.quant.generalization import work_once
from thesis_system.quant.workflow import model_author
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store
from thesis_system.workspace import init_workspace, read_memory

HELP = (
    "Type a thesis. Commands: resume <thesis-id>, memory show, review, review due, "
    "excerpt <claim-id> <evidence-id>, approve, reject. Ctrl+Q quits."
)


def render_ticket(ticket: Ticket) -> str:
    d = ticket.decision
    lines = [
        f"Ticket {ticket.id}  (thesis {ticket.thesis_id})",
        f"Outcome: {d.outcome}",
        f"Trade: {ticket.structure or 'none'} {ticket.ticker or ''}".rstrip(),
        f"Max loss: {ticket.max_loss if ticket.max_loss is not None else 'n/a'}",
        "Objections:",
        *(
            f"  [{o.severity}] {o.text} -> {o.disposition or 'no disposition'}"
            for o in d.objections
        ),
        f"What would change my mind: {d.what_would_change_mind}",
        ticket.disclaimer,
    ]
    if ticket.replay_provenance:
        lines.append(f"Replay clock {ticket.created_at.isoformat()}. {ticket.replay_provenance}")
    if ticket.manual_ladder:
        lines.append(ticket.manual_ladder.display())
    if proposal := (d.vertical_comparison or d.option_comparison or d.share_comparison):
        unit = (
            "verticals"
            if d.vertical_comparison
            else "contracts"
            if d.option_comparison
            else "shares"
        )
        lines.extend(
            [
                f"Quantity: {ticket.quantity:g} {unit} at limit {proposal.limit_price}"
                if ticket.quantity is not None
                else "Quantity unavailable",
                f"Shares: {proposal.shares}",
                f"No trade: {proposal.no_trade}",
                f"Options: {proposal.options}",
                f"Exit plan: {proposal.exit_plan}",
                f"Evidence: {', '.join(d.evidence_ids)}",
            ]
        )
        for label, level in (
            ("Target bid", proposal.target_bid),
            ("Invalidation bid", proposal.invalidation_bid),
        ):
            if level is not None:
                lines.append(f"{label}: {level}")
        if proposal.exit_rules:
            lines.append(
                f"Exit thresholds: {proposal.exit_rules.model_dump_json(exclude_none=True)}"
            )
        if vertical := d.vertical_comparison:
            lines.append(
                f"One package: buy {vertical.contract_symbol} at ask {vertical.long_ask}, "
                f"sell {vertical.short_symbol} at bid {vertical.short_bid}; "
                f"1:1 net debit limit {vertical.limit_price}, total fees {vertical.fees}."
            )
        if option := d.vertical_comparison or d.option_comparison:
            lines.append(
                f"{option.contract_symbol}, strike {option.strike}, expiry {option.expiry}, "
                f"multiplier {option.multiplier}, break-even {option.break_even}"
            )
    return "\n".join(lines)


class ThesisApp(App[None]):
    TITLE = "Thesis System"
    AUTO_FOCUS = "Input"
    BINDINGS: ClassVar[list[BindingType]] = [("ctrl+q", "quit", "Quit")]

    def __init__(
        self,
        settings: Settings,
        *,
        configure_market_data: bool = True,
        replay: ReplayCase | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        init_workspace(settings.workspace)
        app_config = load_app_config(settings.app_config_path)
        self.review_validation = app_config.market_data.validation
        market_data = None
        self.replay = replay
        if replay is not None:
            configure_market_data = False
        portfolio_source = None
        if configure_market_data:
            client = api_client(WebullCredentials.from_env(), app_config.webull, settings.workspace)
            portfolio_source = WebullPortfolio(client)
            primary_market_data = WebullMarketData(
                data_client(client),
                HistoricalCache(settings.workspace),
                SnapshotArchive(settings.workspace),
            )
            market_data = MarketDataPipeline(
                primary_market_data,
                MarketDataValidator(app_config.market_data.validation),
                SnapshotArchive(settings.workspace),
                UsEquityMarketCalendar(),
            )
        self.context = RunContext(
            store=Store(settings.state_db),
            risk=load_risk_config(settings.risk_config_path),
            market_data=market_data,
            portfolio_source=portfolio_source,
            thesis_parser=(
                LangChainThesisParser(app_config.models) if configure_market_data else None
            ),
            quant_sandbox=app_config.quant.sandbox,
            quant_author=model_author(app_config.models) if configure_market_data else None,
            journal_dir=settings.workspace / "journal",
            evidence_source=PublicSources(os.environ.get("SEC_USER_AGENT"))
            if configure_market_data
            else None,
        )
        if replay is not None:
            self.context = replay_context(
                self.context, replay, settings.workspace, app_config.market_data.validation
            )
        self._checkpoint_conn = sqlite3.connect(settings.checkpoint_db, check_same_thread=False)
        self.graph = build_graph(
            SqliteSaver(self._checkpoint_conn),
            review_claims=configure_market_data or replay is not None,
            replay=replay,
        )
        self._claim_review = False
        self._reply_available = False
        self._can_confirm = False
        self._pending_thread: str | None = None
        self._busy = False
        self._reopened: str | None = None
        self._active_thesis: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield RichLog(wrap=True, markup=False)
        yield Input(placeholder="Thesis or command")
        yield Footer()

    def on_mount(self) -> None:
        self._say(f"{DISCLAIMER}\nMode: recommend-only. {HELP}")
        if self.replay is not None:
            self._say("Offline fixture replay. Press Enter to review the recorded thesis.")
            if self.replay.provenance_note:
                self._say(self.replay.provenance_note)
            self.query_one(Input).value = self.replay.raw_thesis

    def on_unmount(self) -> None:
        self._checkpoint_conn.close()

    def _say(self, text: str) -> None:
        self.query_one(RichLog).write(text)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.clear()
        if not text:
            return
        self._say(f"> {text}")
        if self._busy:
            self._say("A run is in progress.")
        elif text.startswith("excerpt "):
            try:
                _, claim, eid = text.split()
                if not self._active_thesis:
                    raise ValueError("Open a thesis first.")
                self._say(
                    thesis_cache.source_excerpt(
                        self.settings.workspace, self.context, self._active_thesis, claim, eid
                    )
                )
            except (OSError, ValueError, KeyError) as error:
                self._say(f"Excerpt unavailable: {error}")
        elif text.startswith("resume "):
            self._active_thesis = None
            self._pending_thread = None
            self._reopened = None
            thesis_id = text.removeprefix("resume ").strip()
            try:
                if self.replay is None:
                    raise ValueError("Offline replay inputs required")
                delta = thesis_cache.validate(
                    self.settings.workspace, self.context, self.replay, thesis_id
                )
                thread = delta.thread
                config: RunnableConfig = {"configurable": {"thread_id": thread}}
                snapshot = self.graph.get_state(config)
                if snapshot.values.get("thesis_id") != thesis_id:
                    raise ValueError("Checkpoint scope mismatch")
                result = dict(snapshot.values)
                manifest = thesis_cache.load(self.settings.workspace, self.context, thesis_id)
                if manifest["checkpoint"] != thesis_cache.checkpoint(result):
                    raise ValueError("Checkpoint differs from saved thesis")
                if delta.changed and "ticket_id" in result:
                    if not snapshot.interrupts or self.context.store.latest_review(
                        result["ticket_id"]
                    ):
                        raise ValueError("Reviewed ticket inputs changed")
                    updates: RunState = {}
                    if delta.market:
                        fresh = delta.market
                        self.context.store.put_record(
                            "market_snapshot", fresh.snapshot.id, fresh.snapshot
                        )
                        self.context.store.put_record(
                            "market_validation", fresh.snapshot.id, fresh.report
                        )
                        updates["market_snapshot_id"] = fresh.snapshot.id
                    if delta.portfolio:
                        pid = new_id("portfolio")
                        self.context.store.put_record("portfolio", pid, delta.portfolio)
                        updates["portfolio_snapshot_id"] = pid
                    state = cast(RunState, result | dict(updates))
                    if result.get("preflight_reason"):
                        raise ValueError("Start a fresh run to revalidate a blocked preflight.")
                    reason = eligibility(state, self.context)
                    if reason:
                        raise ValueError(reason)
                    runtime = Runtime(context=self.context)
                    calculate = (
                        self.replay.replay_quant if self.replay.recorded_comparison else quant
                    )
                    updates.update(calculate(state, runtime))
                    self.graph.update_state(config, updates, as_node="quant")
                    self._reopened = thesis_id
                    self._say("Inputs changed. Reused thesis research and recalculated the draft.")
                    self._start(None, thread)
                    return
                if snapshot.interrupts:
                    result["__interrupt__"] = snapshot.interrupts
                self._reopened = thesis_id
                self._say(f"Resumed {thesis_id} in {thread}.")
                if "ticket_id" in result:
                    self._say("Market and portfolio revalidated. Reused the saved draft.")
                self._finish(result, thread, None)
            except (KeyError, OSError, ValueError) as error:
                self._say(f"Resume blocked: {error}")
        elif text == "memory show":
            self._say(read_memory(self.settings.workspace))
        elif text == "review":
            now = self.replay.observed_at if self.replay else datetime.now(UTC)
            review = review_positions(
                self.context.store,
                self.settings.workspace,
                self.review_validation,
                lambda: now,
                scheduled=False,
            )
            self._say(review.model_dump_json(indent=2))
        elif text == "review due":
            today = self.replay.observed_at.date() if self.replay else date.today()
            messages = due_reviews(self.context.store, self.settings.workspace / "journal", today)
            self._say("\n".join(messages) or "No new review reminders.")
        elif self._pending_thread is not None:
            if self._claim_review:
                if text == "confirm" and self._can_confirm:
                    self._start(Command(resume="confirm"), self._pending_thread)
                elif text.startswith("edit ") and text[5:].strip():
                    self._start(Command(resume={"edit": text[5:]}), self._pending_thread)
                elif self._reply_available and text != "confirm":
                    if len(text) <= 4000:
                        self._start(Command(resume={"reply": text}), self._pending_thread)
                    else:
                        self._say("Please keep each clarification under 4,001 characters.")
                else:
                    self._say(
                        "Use edit followed by the complete revised thesis, or confirm when ready."
                    )
            elif text in ("approve", "reject"):
                if self._reopened and self.replay:
                    try:
                        delta = thesis_cache.validate(
                            self.settings.workspace, self.context, self.replay, self._reopened
                        )
                        if delta.changed:
                            raise ValueError(
                                "Inputs changed. Reopen the thesis to refresh its draft."
                            )
                    except (KeyError, ValueError, OSError) as error:
                        self._pending_thread = None
                        self._say(f"Resume blocked: {error}")
                        return
                self._start(Command(resume=text), self._pending_thread)
            else:
                self._say("A ticket is awaiting review: type approve or reject.")
        elif text in ("approve", "reject"):
            self._say("No ticket is awaiting review.")
        else:
            self._active_thesis = None
            self._reopened = None
            self._start({"raw_thesis": text}, new_id("run"))

    def _start(self, payload: Any, thread_id: str) -> None:
        self._busy = True
        self._run(payload, thread_id)

    @work(thread=True)
    def _run(self, payload: Any, thread_id: str) -> None:
        try:
            result = self.graph.invoke(
                payload,
                {"configurable": {"thread_id": thread_id}},
                context=self.context,
                durability="sync",
            )
            thesis_cache.save(
                self.settings.workspace, self.context, dict(result), thread_id, self.replay
            )
        except Exception as e:
            self.call_from_thread(
                self._finish, None, thread_id, f"Run failed ({type(e).__name__})."
            )
            return
        self.call_from_thread(self._finish, result, thread_id, None)

    def _finish(self, result: dict[str, Any] | None, thread_id: str, error: str | None) -> None:
        self._busy = False
        if error is not None or result is None:
            self._pending_thread = None
            self._say(error or "Run returned no result.")
            return
        self._active_thesis = result["thesis_id"]
        self._say(f"Thesis {result['thesis_id']}")
        if "__interrupt__" in result:
            self._pending_thread = thread_id
            payload = result["__interrupt__"][0].value
            self._claim_review = payload.get("stage") == "claims"
            if self._claim_review:
                self._can_confirm = payload["ready"]
                self._reply_available = payload.get("reply_available", False)
                if draft := payload.get("draft"):
                    self._say(f"Draft thesis: {draft}")
                self._say(
                    f"Review {payload['tickers']} | {payload['direction']} | {payload['horizon']}"
                )
                for claim in payload["claims"]:
                    self._say(claim["statement"])
                    for key in ("confirm_if", "invalidate_if"):
                        for condition in claim[key]:
                            self._say(
                                f"  {key}: {condition['description']} ({condition['source']})"
                            )
                for question in payload["clarifications"]:
                    self._say(question)
                self._say(
                    ("Reply here to clarify. " if self._reply_available else "")
                    + "Type edit followed by a revised thesis."
                    + (" Or type confirm." if self._can_confirm else "")
                )
                return
            ticket = self.context.store.get_ticket(result["ticket_id"])
            self._say(render_ticket(ticket) if ticket else "Ticket missing.")
            self._say("approve or reject?")
        else:
            self._pending_thread = None
            self._say(
                f"Run finished: {result.get('approval', 'n/a')}, "
                f"placed: {result.get('placed', 'not_placed')}."
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--replay", type=Path, help="Run a frozen offline replay without credentials"
    )
    modes.add_argument(
        "--replay-ladder",
        nargs="+",
        metavar="ARG",
        help="Preview unfilled manual attempts: WORKSPACE TICKET_ID CAPTURE [CAPTURE ...]",
    )
    modes.add_argument(
        "--review-due",
        type=Path,
        metavar="WORKSPACE",
        help="Record due recommendation reviews locally and exit",
    )
    modes.add_argument(
        "--generalize-once",
        type=Path,
        metavar="WORKSPACE",
        help="Process one queued tool with the configured quant author",
    )
    modes.add_argument(
        "--monitor-price",
        nargs=2,
        type=Path,
        metavar=("WORKSPACE", "OBSERVATION"),
        help="Check a local manual-position observation and exit",
    )
    modes.add_argument(
        "--monitor-tick",
        type=Path,
        metavar="WORKSPACE",
        help="Check open positions once when a regular-session review is due",
    )
    modes.add_argument(
        "--review-open",
        type=Path,
        metavar="WORKSPACE",
        help="Review every recorded open position using local observations",
    )
    args = parser.parse_args()
    if args.replay_ladder:
        if len(args.replay_ladder) < 3:
            parser.error("Expected WORKSPACE TICKET_ID and at least one replay capture.")
        workspace, ticket_id, *captures = args.replay_ladder
        db = Path(workspace) / "state.db"
        if not db.is_file():
            parser.error("Offline workspace must already contain state.db")
        store = Store(db)
        if store.latest_review(ticket_id) == "rejected":
            parser.error("The ticket was rejected.")
        ticket = store.get_ticket(ticket_id, verify_hash=True)
        if (
            ticket is None
            or not ticket.manual_ladder
            or not ticket.manual_ladder.portfolio_deadline
        ):
            parser.error("This ticket has no eligible offline ladder.")
        preview = ticket.manual_ladder
        deadline = ticket.manual_ladder.portfolio_deadline
        config = Path("config")
        risk = load_risk_config(config / "risk.toml")
        validation = load_app_config(config / "app.toml").market_data.validation
        for path in captures:
            capture = ReplayCase.model_validate_json(Path(path).read_bytes())
            if capture.price_reference is None:
                parser.error("Missing independent offline price reference.")
            preview = manual_preview(
                ticket,
                capture.snapshot,
                capture.price_reference,
                risk.limits,
                validation,
                capture.observed_at,
                preview.policy,
                deadline,
                preview,
            )
            print(preview.display())
            if preview.reason:
                break
        return
    if args.monitor_tick or args.review_open:
        workspace = args.monitor_tick or args.review_open
        db = workspace / "state.db"
        if not db.is_file():
            parser.error("Monitor workspace must already contain state.db")
        cfg = load_app_config(Settings.from_env().app_config_path)
        review = review_positions(
            Store(db),
            workspace,
            cfg.market_data.validation,
            lambda: datetime.now(UTC),
            scheduled=bool(args.monitor_tick),
        )
        print(review.model_dump_json())
        return
    if args.monitor_price:
        workspace, path = args.monitor_price
        db = workspace / "state.db"
        if not db.is_file():
            parser.error("Monitor workspace must already contain state.db")
        store = Store(db)
        try:
            observation = PriceObservation.model_validate_json(path.read_bytes())
        except (OSError, ValidationError):
            invalid = MonitorResult(status="invalid", reasons=["unreadable_or_invalid_observation"])
            store.audit("monitor_health", invalid.model_dump(mode="json"))
            print(invalid.model_dump_json())
            return
        cfg = load_app_config(Settings.from_env().app_config_path)
        result = check_position(
            store,
            workspace / "journal",
            observation,
            datetime.now(UTC),
            cfg.market_data.validation,
        )
        print(result.model_dump_json())
        return
    if args.generalize_once:
        db = Path(args.generalize_once) / "state.db"
        if not db.is_file():
            parser.error("Generalization workspace must already contain state.db")
        cfg = load_app_config(Settings.from_env().app_config_path)
        job = work_once(Store(db), cfg.quant.sandbox, model_author(cfg.models))
        print(f"{job.id}: {job.status}" if job else "No available generalization job.")
        return
    if args.review_due:
        workspace = Path(args.review_due)
        db = workspace / "state.db"
        if not db.is_file():
            parser.error("Review workspace must already contain state.db")
        for reminder in due_reviews(Store(db), workspace / "journal", date.today()):
            print(reminder)
        return
    if args.replay:
        replay = ReplayCase.model_validate_json(args.replay.read_bytes())
        config = Path("config")
        settings = Settings(Path(".replay-workspace"), config / "risk.toml", config / "app.toml")
        ThesisApp(settings, replay=replay).run()
        return
    load_app_environment(Path.cwd())
    settings = Settings.from_env()
    load_app_config(settings.app_config_path)
    ThesisApp(settings).run()
