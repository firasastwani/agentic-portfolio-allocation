"""Textual chat shell: submit a thesis, review the draft ticket, approve or reject."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import suppress
from contextvars import ContextVar
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Event
from typing import Any, ClassVar, cast
from zoneinfo import ZoneInfo

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.runtime import Runtime
from langgraph.types import Command
from pydantic import ValidationError
from rich.cells import cell_len
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen
from textual.selection import Selection
from textual.strip import Strip
from textual.widgets import Footer, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from thesis_system import thesis_cache
from thesis_system.agents.preflight import eligibility
from thesis_system.agents.public_sources import PublicSources
from thesis_system.agents.quant import quant
from thesis_system.agents.thesis_parser import LangChainThesisParser
from thesis_system.batch_review import review_positions
from thesis_system.brokers.portfolio import WebullPortfolio
from thesis_system.brokers.webull import WebullCredentials, api_client, data_client
from thesis_system.chat_session import ChatHistory, RequestUsage
from thesis_system.config import Settings, load_app_config, load_app_environment, load_risk_config
from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import DISCLAIMER, Ticket
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext, RunState
from thesis_system.graph_session import CheckpointForker
from thesis_system.ids import new_id
from thesis_system.manual_ladder import manual_preview
from thesis_system.market_data import (
    HistoricalCache,
    MarketDataPipeline,
    SnapshotArchive,
    UsEquityMarketCalendar,
    WebullMarketData,
)
from thesis_system.market_data.validation import MarketDataValidationReport, MarketDataValidator
from thesis_system.monitor import MonitorResult, PriceObservation, check_position, due_reviews
from thesis_system.quant.generalization import work_once
from thesis_system.quant.workflow import model_author
from thesis_system.replay import ReplayCase, replay_context
from thesis_system.storage import Store
from thesis_system.tui_components import SessionPickerEntry, SessionPickerScreen
from thesis_system.workspace import init_workspace, read_memory

_turn: ContextVar[tuple[str, str] | None] = ContextVar("thesis_chat_turn", default=None)

HELP = (
    "Type a thesis. Commands: resume <thesis-id>, memory show, review, review due, "
    "excerpt <claim-id> <evidence-id>, approve, reject. Ctrl+Q quits."
)


def render_closed_assessment(state: RunState, store: Store) -> str:
    lines = ["Market closed · analysis only"]
    reason = state.get("preflight_reason")
    if reason or state.get("assessment_status") == "unavailable":
        reason = reason or "Refresh the analysis records."
        if "close unavailable" in reason:
            reason += " Refresh verified regular-session closing data."
        elif reason == "Market snapshot unavailable.":
            reason += " Refresh market data."
        return "\n".join(
            [
                *lines,
                f"Assessment unavailable: {reason}",
                "No action. Refresh the missing inputs and rerun the thesis.",
            ]
        )
    try:
        report = store.get_record(
            "market_validation", state["market_snapshot_id"], MarketDataValidationReport
        )
        close = report.settled_close
        ticket = store.get_ticket(state["ticket_id"])
    except KeyError:
        close = ticket = None
    if close is None or ticket is None:
        return "\n".join(
            [*lines, "Assessment unavailable. Refresh the analysis records. No action."]
        )
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    market_close = close.session_close.astimezone(ZoneInfo("America/New_York"))
    lines.extend(
        [
            "Research assessment complete",
            f"{close.ticker} regular close: {close.price:,.2f} "
            f"on {market_close:%b %d, %Y at %I:%M %p %Z}",
            f"Source: Session close {close.session_close.isoformat()}",
            f"Source: {close.source} ({close.adjustment_basis.replace('_', ' ')}); "
            f"retrieved {close.retrieved_at.isoformat()}",
        ]
    )
    for claim in thesis.claims:
        lines.append(f"Hypothesis: {claim.statement}")
    for eid in ticket.decision.evidence_ids:
        item = store.get_record("evidence", eid, ResearchEvidence)
        lines.append(
            f"Evidence ({item.direction}, {item.kind}): {item.statement} "
            f"— {item.publisher}, {item.source_reference}"
        )
    if not ticket.decision.evidence_ids:
        lines.append("Evidence: none collected.")
    for objection in ticket.decision.objections:
        lines.append(f"Critic ({objection.severity}): {objection.text}")
    if not ticket.decision.objections:
        lines.append("Critic: no objections recorded.")
    for qid in ticket.quant_result_ids:
        quant_result = store.get_record("quant_result", qid, QuantResult)
        scenarios = quant_result.outputs.get("underlying_sensitivity")
        if isinstance(scenarios, list):
            lines.append(
                "Underlying scenarios (hypothetical): "
                + ", ".join(
                    f"{row['assumed_return']:+.0%} → {row['reference_price']:,.2f}"
                    for row in scenarios
                )
            )
    lines.extend(
        [
            f"Research verdict: {ticket.decision.what_would_change_mind}",
            "No action. Refresh quotes and risk checks during the regular session.",
        ]
    )
    account_status = state.get("portfolio_status")
    if account_status in {"unavailable", "stale"} or not state.get("portfolio_snapshot_id"):
        lines.insert(
            -1,
            "Portfolio risk and sizing unavailable. "
            "Refresh current positions to assess account exposure.",
        )
    elif account_status == "overlap":
        lines.insert(-1, "Portfolio overlap detected. Review the existing exposure.")
    return "\n".join(lines)


def closed_assessment_status(report: str) -> str:
    for line in report.splitlines():
        if line.startswith("Assessment unavailable"):
            return line
        if line.startswith(("Portfolio risk and sizing unavailable", "Portfolio overlap detected")):
            return "Public research complete · " + line
    return "Research assessment complete · No action"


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


class ThesisInput(Input):
    """Keep pasted line breaks in the draft and mark them in the single-line editor."""

    def _on_paste(self, event: events.Paste) -> None:
        event.stop()
        event.prevent_default()
        if event.text:
            self.replace(event.text.replace("\r\n", "\n").replace("\r", "\n"), *self.selection)

    def _position_to_cell(self, position: int) -> int:
        return cell_len(self._value.plain[:position].expandtabs(4))

    @property
    def _value(self) -> Text:
        return Text(self.value.replace("\n", "↵"), no_wrap=True, overflow="ignore", end="")


class TranscriptLog(RichLog):
    ALLOW_SELECT = True

    def get_selection(self, selection: Selection) -> tuple[str, str]:
        first = selection.start.y if selection.start else 0
        last = selection.end.y if selection.end else len(self.lines) - 1
        lines = [line.text for line in self.lines[first : last + 1]]
        if lines:
            if selection.end and last < len(self.lines):
                lines[-1] = lines[-1][: selection.end.x]
            if selection.start:
                lines[0] = lines[0][selection.start.x :]
        return "\n".join(lines), "\n"

    def render_line(self, y: int) -> Strip:
        x, top = self.scroll_offset
        row = top + y
        strip = super().render_line(y)
        if self.text_selection and (span := self.text_selection.get_span(row)):
            start, end = span
            left = max(0, start - x)
            right = strip.cell_length if end < 0 else max(left, end - x)
            style = self.screen.get_component_rich_style("screen--selection")
            strip = Strip.join(
                [strip.crop(0, left), strip.crop(left, right).apply_style(style), strip.crop(right)]
            )
        return strip.apply_offsets(x, row)


class DetailScreen(ModalScreen[None]):
    AUTO_FOCUS = "OptionList"
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "dismiss", "Back")]

    def __init__(self, sections: dict[str, str]) -> None:
        super().__init__()
        self.sections = sections

    def compose(self) -> ComposeResult:
        yield Static(
            "Review notebook  ·  ↑↓ select  ·  Tab to scroll  ·  F4 copy  ·  Esc back", id="legend"
        )
        yield OptionList(*(Option(Text(title)) for title in self.sections))
        yield TranscriptLog(wrap=True, min_width=1, auto_scroll=False)

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = 0

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        log = self.query_one(RichLog)
        log.clear()
        title = list(self.sections)[event.option_index]
        log.write(Text(title, style="bold cyan"))
        log.write("")
        log.write(self.sections[title])
        log.scroll_home(animate=False, immediate=True)


def claim_sections(payload: dict[str, Any]) -> dict[str, str]:
    sections: dict[str, str] = {}
    if questions := payload["clarifications"]:
        answered = payload.get("answered", 0)
        sections["Open questions"] = "\n\n".join(
            f"{answered + i}. {'Current' if i == 1 else 'Open'}  ·  {q}"
            for i, q in enumerate(questions, 1)
        )
    if assumptions := payload.get("assumptions"):
        sections["Working assumptions"] = "\n".join(f"• {item}" for item in assumptions)
    for index, claim in enumerate(payload["claims"], 1):
        rows = [claim["statement"]]
        for key, heading in (
            ("confirm_if", "Supporting signals"),
            ("invalidate_if", "Contrary signals"),
        ):
            if claim[key]:
                rows.extend(["", heading])
                rows.extend(f"• {item['description']} ({item['source']})" for item in claim[key])
        sections[f"Claim {index} · {claim['statement'][:42]}"] = "\n".join(rows)
    sections["Draft thesis"] = payload.get("draft", "")
    return sections


def assessment_sections(report: str) -> dict[str, str]:
    groups: dict[str, list[str]] = {}
    for line in report.splitlines():
        title = next(
            (
                name
                for prefix, name in (
                    ("Hypothesis:", "Claims"),
                    ("Evidence", "Evidence and sources"),
                    ("Critic", "Objections"),
                    ("Underlying scenarios", "Scenarios"),
                    ("Source:", "Price provenance"),
                )
                if line.startswith(prefix)
            ),
            "Assessment",
        )
        groups.setdefault(title, []).append(line)
    return {name: "\n\n".join(rows) for name, rows in groups.items()}


def researched_claims(store: Store, ticket: Ticket) -> dict[str, str]:
    thesis = store.get_record("thesis", ticket.thesis_id, Thesis)
    sections = claim_sections(
        {
            "claims": [claim.model_dump() for claim in thesis.claims],
            "draft": thesis.raw_text,
            "clarifications": [],
        }
    )
    evidence = [
        store.get_record("evidence", eid, ResearchEvidence) for eid in ticket.decision.evidence_ids
    ]
    for index, claim in enumerate(thesis.claims, 1):
        key = f"Claim {index} · {claim.statement[:42]}"
        for item in evidence:
            if item.claim_id != claim.id:
                continue
            lines = [
                item.direction.title() + "  ·  " + item.kind,
                item.statement,
                item.publisher + "  ·  " + item.source_reference,
                "Retrieved " + item.retrieved_at.isoformat(),
                *item.limitations,
            ]
            if citation := item.filing_citation:
                lines.extend(
                    [citation.accession + "  ·  " + citation.locator, citation.quoted_text]
                )
            sections[key] += "\n\n" + "\n".join(lines)
    return sections


class ChatPicker(ModalScreen[str | None]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "dismiss", "Back")]

    def __init__(self, sessions: list[tuple[str, str]]) -> None:
        super().__init__()
        self.sessions = sessions

    def compose(self) -> ComposeResult:
        yield Static("Saved chats · Enter to open · Esc to return")
        yield OptionList(*(Option(Text(title), id=sid) for sid, title in self.sessions))

    def on_mount(self) -> None:
        choices = self.query_one(OptionList)
        choices.highlighted = 0
        choices.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)


class ThesisApp(App[None]):
    TITLE = "Thesis System"
    AUTO_FOCUS = "Input"
    CSS = """
    Screen { background: #101820; align-horizontal: center; }
    #mast { width: 100%; height: 1; background: #20323c; color: #c4ece3; padding: 0 2;
        text-style: bold; }
    RichLog { width: 100%; height: 1fr; padding: 0 2; background: #101820; }
    #active, #usage, #action, Input { width: 100%; }
    #action { height: auto; max-height: 6; border-left: thick #77bba8;
        padding: 0 2; color: #9de5cd; text-style: bold; }
    DetailScreen OptionList { height: 22%; min-height: 3; max-height: 6; }
    #legend { height: auto; color: #9de5cd; padding: 0 1; }
    #active { height: auto; max-height: 30%; padding: 0 1; color: $accent; overflow-y: auto; }
    #usage { height: 1; padding: 0 1; color: $text-muted; }
    Input { height: 3; }
    Footer { width: 100%; }
    .compact RichLog, .compact #mast, .compact #action { padding: 0 1; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+n", "new_chat", "New", priority=True),
        Binding("ctrl+r", "switch_chat", "Chats", priority=True),
        Binding("ctrl+b", "fork_chat", "Fork", priority=True),
        ("f2", "details", "Details"),
        Binding("f4", "copy_answer", "Copy", priority=True),
        ("f3", "confirm_thesis", "Confirm thesis"),
        ("f1", "help", "Help"),
        ("escape", "cancel_draft", "Cancel draft"),
        ("ctrl+q", "quit", "Quit"),
    ]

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
        self.history = ChatHistory(settings.state_db)
        mode = ("replay:" + replay.model_dump_json()) if replay else str(configure_market_data)
        self._scope = hashlib.sha256(mode.encode()).hexdigest()[:16]
        self._showing_commands = False
        self._mode = "relaxed"
        self._choices: list[str] = []
        self._optional = False
        self._session: str | None = None
        self._working_turn: tuple[str, str] | None = None
        self._activity = ""
        self._draft_modes: dict[str, str] = {}
        self._composers: dict[str, str] = {}
        self._submission_id: str | None = None
        self._cancel = Event()
        self._streaming = False
        self._draft = ""
        self._sections: dict[str, str] = {}
        self._latest_answer = ""
        self._current_question = ""

        self._open_tickets: set[str] = set()
        self._live_text = ""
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
                LangChainThesisParser(app_config.models, self._on_delta)
                if configure_market_data
                else None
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
        self._checkpointer = SqliteSaver(self._checkpoint_conn)
        self._forker = CheckpointForker(self._checkpointer)
        self.graph = build_graph(
            self._checkpointer,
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
        yield Static("THESIS DESK   /   Recommend only", id="mast")
        yield TranscriptLog(wrap=True, markup=False, min_width=1)
        yield Static("", id="active", markup=False)
        yield Static("Relaxed · /mode · New chat · /help", id="usage", markup=False)
        yield Static("Start a thesis", id="action", markup=False)
        yield ThesisInput(placeholder="Describe your investment thesis…")
        yield Footer()

    def on_resize(self, event: events.Resize) -> None:
        self.screen_stack[0].set_class(event.size.width < 72, "compact")

    def on_mount(self) -> None:
        self._say(DISCLAIMER)
        if self.replay is not None:
            self._say("Offline fixture replay. Press Enter to review the recorded thesis.")
            if self.replay.provenance_note:
                self._say(self.replay.provenance_note)
            self.screen_stack[0].query_one(Input).value = self.replay.raw_thesis

    def on_unmount(self) -> None:
        self._checkpoint_conn.close()

    def _write_message(self, body: str) -> None:
        if body.startswith("\x1eReview notebook\n"):
            sections = json.loads(body.split("\n", 1)[1])
            if "Draft thesis" in sections:
                self._sections.clear()
            self._sections.update(sections)
            return
        log = self.screen_stack[0].query_one(RichLog)
        if self._current_question:
            log.write(Text(self._current_question, style="italic"))
            log.write("")
            self._current_question = ""
        if not body.startswith("> "):
            self._latest_answer = body
        if body.startswith("QUESTION ") and "\n" in body:
            self._current_question = body
            return
        if body.startswith("> "):
            log.write(Text("YOU", style="bold #9de5cd"))
            log.write(Text(body[2:]))
        else:
            heading, _, content = body.partition("\n")
            if heading.startswith(
                (
                    "CONFIRM THESIS",
                    "THESIS REVIEW",
                    "TICKET REVIEW",
                    "MARKET CLOSED",
                    "QUESTION ",
                    "PORTFOLIO REVIEW",
                )
            ):
                log.write(Text(heading, style="bold #9de5cd"))
                if content:
                    log.write(Text(content))
            else:
                log.write(Text(body))
        log.write("")

    def _restore_history(self, session: str) -> None:
        self._latest_answer = ""
        legacy: list[str] = []
        self._sections.clear()
        self._current_question = ""
        for body in self.history.transcript(session):
            if body.startswith("Review [") or legacy:
                legacy.append(body)
                if "Use /edit to revise the draft." in body:
                    self._sections["Saved claim review"] = "\n\n".join(legacy)
                    self._write_message("THESIS REVIEW\nSaved claim review  ·  F2 to inspect")
                    legacy.clear()
            elif body.startswith("Draft thesis: "):
                self._sections["Draft thesis"] = body.removeprefix("Draft thesis: ")
            elif body.startswith("Market closed · analysis only\n"):
                self._sections.update(assessment_sections(body))
                self._write_message("MARKET CLOSED   /   Analysis only\n" + body.splitlines()[-1])
            elif body.startswith("Ticket ") and "\nOutcome:" in body:
                self._sections["Full recommendation"] = body
                self._write_message("TICKET REVIEW\n" + "\n".join(body.splitlines()[1:4]))
            else:
                self._write_message(body)
        if legacy:
            self._sections["Saved claim review"] = "\n\n".join(legacy)
            self._write_message("THESIS REVIEW\nSaved claim review  ·  F2 to inspect")

    def action_copy_answer(self) -> None:
        value = self.screen.get_selected_text()
        if not value and isinstance(self.screen, DetailScreen):
            index = self.screen.query_one(OptionList).highlighted
            if index is not None:
                title = list(self.screen.sections)[index]
                value = title + "\n" + self.screen.sections[title]
        elif not value and self.screen is self.screen_stack[0]:
            value = self._latest_answer
        if not value:
            self.notify("No output to copy.")
            return
        if sys.platform == "darwin" and not os.environ.get("SSH_CONNECTION"):
            try:
                subprocess.run(["/usr/bin/pbcopy"], input=value.encode(), check=True, timeout=2)
                self.notify("Copied to clipboard.")
                return
            except (OSError, subprocess.SubprocessError):
                pass
        self.copy_to_clipboard(value)
        self.notify("Clipboard request sent to terminal.")

    def action_details(self) -> None:
        if self._sections:
            self.push_screen(DetailScreen(self._sections))
        else:
            self.notify("Review details appear once a thesis has been parsed.")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "confirm_thesis":
            return bool(
                self._claim_review
                and self._can_confirm
                and self._pending_thread
                and not self._busy
                and self.screen is self.screen_stack[0]
            )
        return super().check_action(action, parameters)

    async def action_confirm_thesis(self) -> None:
        if self.check_action("confirm_thesis", ()):
            composer = self.query_one(Input)
            if composer.value:
                self.notify("Clear the composer to confirm the current thesis.")
                return
            composer.value = "confirm"
            await composer.action_submit()

    def _prompt(self, action: str, placeholder: str) -> None:
        root = self.screen_stack[0]
        root.query_one("#action", Static).update(action)
        root.query_one(Input).placeholder = placeholder
        self.refresh_bindings()

    def _claim_prompt(self, payload: dict[str, Any]) -> None:
        self._mode = payload.get("intake_mode", "relaxed")
        self._refresh_status()
        question = payload.get("question") or {}
        self._choices = question.get("choices", [])
        self._optional = bool(question and not question["required"] and payload["ready"])
        questions = payload["clarifications"]
        if questions and payload.get("reply_available"):
            answered = payload.get("answered", 0)
            options = " · ".join(f"{i}. {v}" for i, v in enumerate(self._choices, 1))
            hint = "Optional · /skip to research with assumptions" if self._optional else "Required"
            self._prompt(
                f"QUESTION {answered + 1}   /   {hint}\n{questions[0]}"
                + ("\n" + options if options else ""),
                "Enter a choice or your own answer…",
            )
        elif payload["ready"]:
            self._prompt(
                "Ready for research  ·  F3 confirm thesis", "Type confirm or /edit to revise"
            )
        else:
            self._prompt(
                payload.get("blocked_reason") or "Draft needs revision",
                "Type /edit to revise the thesis",
            )

    def _say(self, text: str, *, checkpoint_id: str | None = None) -> None:
        self._write_message(text)
        if self._session:
            is_user = text.startswith("> ")
            self.history.append(
                self._session,
                text,
                self._submission_id,
                role="user" if is_user else "assistant",
                kind="user" if is_user else "assistant",
                checkpoint_id=checkpoint_id,
            )

    def action_help(self) -> None:
        self._write_message(
            "/mode toggles Relaxed or Hands-on · /skip continues optional review with assumptions\n"
            "/new · /clear · /resume or /switch · /edit · /status · /cancel · /retry · /help\n"
            "Paste with your terminal shortcut. ↵ marks a pasted newline. Enter sends.\n"
            "Drag over output and press F4 to copy. Without a selection, F4 copies the latest "
            "answer or current detail. If clipboard forwarding is disabled, use your terminal's "
            "selection override and Copy command.\n" + HELP
        )

    def action_new_chat(self) -> None:
        session = self._scope + "_" + new_id("run")
        self.history.create_session(session, scope=self._scope)
        self._select_chat(session)

    def _select_chat(self, session: str) -> None:
        composer = self.screen_stack[0].query_one(Input)
        if not self._session and composer.value:
            self._session = self._scope + "_" + new_id("run")
        if self._session:
            self._draft_modes[self._session] = self._mode
            self._composers[self._session] = composer.value
            self.history.save_draft(self._session, composer.value)
        self._session = session
        self._mode = self._draft_modes.get(session, "relaxed")
        self._latest_answer = ""
        self._sections = {}
        self._current_question = ""
        self._prompt("Start a thesis", "Describe your investment thesis…")
        self._pending_thread = self._active_thesis = self._reopened = None
        self._claim_review = self._can_confirm = self._reply_available = False
        self._draft = ""
        self.screen_stack[0].query_one(RichLog).clear()
        try:
            persisted = self.history.get_session(session).draft
        except KeyError:
            self.history.create_session(session, scope=self._scope)
            persisted = ""
        composer.value = self._composers.get(session, persisted)
        composer.cursor_position = len(composer.value)
        composer.focus()
        activity = self._activity if self._working_turn and self._working_turn[0] == session else ""
        self.screen_stack[0].query_one("#active", Static).update(activity)
        self._refresh_status()

    def action_switch_chat(self) -> None:
        # Old databases predate the scope column, so retain matching legacy
        # thread IDs during the migration window.
        sessions: list[Any] = [
            session
            for session in self.history.list_sessions(include_archived=False)
            if session.scope == self._scope or session.id.startswith(self._scope + "_")
        ]
        # Prefer durable conversations over empty drafts. This keeps resume
        # deterministic while still exposing recovered drafts immediately
        # after the saved chats, as the original Ctrl+R flow did.
        sessions.sort(
            key=lambda session: (bool(self.history.transcript(session.id)), session.updated_at),
            reverse=True,
        )
        known = {session.id for session in sessions}
        sessions.extend(
            (sid, draft[:64])
            for sid, draft in self._composers.items()
            if draft and sid not in known
        )
        if sessions:
            self.push_screen(SessionPickerScreen(sessions), self._open_session)
        else:
            self._write_message("No saved chats yet.")

    def _open_session(self, session: str | None) -> None:
        if not session:
            return
        if session == "__new__":
            self.action_new_chat()
            return
        self._select_chat(session)
        self._restore_history(session)
        if self._working_turn and self._working_turn[0] == session:
            self._prompt("Research in progress", "Wait for the current turn…")
            return
        snapshot = self.graph.get_state({"configurable": {"thread_id": session}})
        self._mode = snapshot.values.get("intake_mode", self._mode)
        self._active_thesis = snapshot.values.get("thesis_id")
        if snapshot.interrupts and session.startswith(self._scope + "_"):
            payload = snapshot.interrupts[0].value
            if payload.get("stage") == "claims":
                self._pending_thread = session
                self._claim_review = True
                self._draft = payload.get("draft", "")
                self._can_confirm = payload["ready"]
                self._sections.update(claim_sections(payload))
                self._claim_prompt(payload)
                self._reply_available = payload.get("reply_available", False)
            elif session in self._open_tickets and self.replay is None:
                self._pending_thread = session
                self._claim_review = False
                self._prompt("Ticket review", "Type approve or reject")
            elif self._active_thesis and self.replay:
                self._write_message(
                    f"To revalidate this ticket, enter resume {self._active_thesis}."
                )
            else:
                self._write_message("Historical ticket. Start a new thesis for a fresh review.")
        elif snapshot.values.get("closed_session"):
            report = render_closed_assessment(cast(RunState, snapshot.values), self.context.store)
            self._prompt(closed_assessment_status(report), "Describe your next thesis…")
        elif snapshot.next == ("parse_thesis",):
            self._prompt("Run interrupted", "Type /retry to resume an unfinished draft")
        self._refresh_status()

    def action_status(self) -> None:
        details = self.history.usage(self._session) if self._session else "New chat"
        self._write_message(details)

    def action_archive_chat(self) -> None:
        if not self._session:
            self.notify("There is no chat to archive.")
            return
        if self._busy:
            self.notify("Wait for the current run before archiving this chat.")
            return
        self.history.archive_session(self._session)
        self.action_new_chat()

    def action_delete_chat(self) -> None:
        if not self._session:
            self.notify("There is no chat to delete.")
            return
        if self._busy:
            self.notify("Wait for the current run before deleting this chat.")
            return
        deleted = self._session
        self.history.delete_session(deleted)
        self.action_new_chat()
        self.notify("Chat deleted. It remains recoverable in the local database.")

    def action_fork_chat(self) -> None:
        """Choose a saved graph state to fork, preserving the parent chat."""
        if self._busy or not self._session:
            self.notify("Wait for the current run before forking a chat.")
            return
        checkpoints = [
            message for message in self.history.messages(self._session) if message.checkpoint_id
        ]
        if not checkpoints:
            self.notify("This chat has no resumable checkpoint yet.")
            return
        entries = [
            SessionPickerEntry(
                id=str(message.id),
                title=(
                    f"State after message {message.sequence}: {message.body.splitlines()[0][:52]}"
                ),
                preview=message.body,
                status="resumable",
                message_count=message.sequence,
                updated_at=message.created_at,
            )
            for message in reversed(checkpoints)
        ]
        self.push_screen(SessionPickerScreen(entries), self._fork_from_selection)

    def _fork_from_selection(self, message_id: str | None) -> None:
        if not message_id or not self._session:
            return
        source = self._session
        try:
            selected = next(
                message
                for message in self.history.messages(source)
                if message.id == int(message_id) and message.checkpoint_id
            )
        except (StopIteration, ValueError):
            self.notify("That saved state is no longer available.")
            return
        child = self._scope + "_" + new_id("run")
        try:
            self.history.create_session(
                child,
                scope=self._scope,
                title="Branch: " + self.history.get_session(source).title,
                parent_session_id=source,
                forked_from_message_id=selected.id,
            )
            # Keep only the visible prefix that existed at the selected state.
            prefix = self.history.transcript(source)[: selected.sequence]
            for body in prefix:
                self.history.append(child, body)
            self._forker.fork(source, child, checkpoint_id=selected.checkpoint_id)
        except (KeyError, ValueError) as error:
            self.notify(f"Unable to fork chat: {error}")
            return
        self._select_chat(child)
        self._restore_history(child)
        self._say("Forked from the selected saved state. Continue the thesis from here.")

    def _refresh_status(self) -> None:
        details = self.history.usage(self._session) if self._session else "New chat"
        self.screen_stack[0].query_one("#usage", Static).update(
            ("Hands-on" if self._mode == "hands_on" else "Relaxed")
            + " · /mode · "
            + details
            + " · /help"
        )

    def _stage(self, name: str) -> None:
        self.call_from_thread(self._show_stage, _turn.get(), name)

    def _show_stage(self, origin: tuple[str, str] | None, name: str) -> None:
        if origin is None or origin != self._working_turn:
            return
        self._activity = name
        if origin[0] == self._session:
            self.screen_stack[0].query_one("#active", Static).update(name)

    def _on_delta(self, delta: str | None) -> None:
        self.call_from_thread(self._show_delta, _turn.get(), delta)

    def _show_delta(self, origin: tuple[str, str] | None, delta: str | None) -> None:
        if origin is None or origin != self._working_turn:
            return
        if self._cancel.is_set():
            raise InterruptedError("Draft cancelled")
        if delta is None:
            self._streaming = False
            self._live_text = ""
            self._show_stage(origin, "Checking claims…")
            return
        self._streaming = True
        self._live_text += delta
        self._activity = self._live_text
        if origin[0] != self._session:
            return
        active = self.screen_stack[0].query_one("#active", Static)
        active.update(self._live_text)
        active.scroll_end(animate=False, immediate=False)

    def action_cancel_draft(self) -> None:
        if self._streaming and self._working_turn and self._working_turn[0] == self._session:
            self._cancel.set()
            self.screen_stack[0].query_one("#active", Static).update("Cancelling draft…")

    def on_input_changed(self, event: Input.Changed) -> None:
        if self._session:
            self._composers[self._session] = event.value
            self.history.save_draft(self._session, event.value)
        if event.value.startswith("/"):
            commands = (
                "/new",
                "/clear",
                "/mode",
                *(("/skip",) if self._claim_review and self._optional else ()),
                "/resume",
                "/switch",
                "/edit",
                "/cancel",
                "/retry",
                "/status",
                "/details",
                "/archive",
                "/delete",
                "/rename",
                "/help",
            )
            matches = [command for command in commands if command.startswith(event.value)]
            self.screen_stack[0].query_one("#usage", Static).update(
                "  ".join(matches) or "Unknown command · /help"
            )
        elif self._showing_commands:
            self._refresh_status()
        self._showing_commands = event.value.startswith("/")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submission_id = new_id("turn")
        text = event.value
        if text.strip().startswith("/") or text.strip() in {
            "review",
            "review due",
            "memory show",
            "confirm",
            "approve",
            "reject",
        }:
            text = text.strip()
        event.input.clear()
        if not text.strip():
            return
        if text == "/mode":
            if self._busy or (self._active_thesis and not self._claim_review):
                self._write_message("Change intake mode in a new chat or during thesis review.")
                return
            mode = "hands_on" if self._mode == "relaxed" else "relaxed"
            if self._pending_thread and self._claim_review:
                self._start(Command(resume={"intake_mode": mode}), self._pending_thread)
            else:
                self._mode = mode
                self._refresh_status()
            return
        if text in ("/skip", "/continue"):
            if self._pending_thread and self._claim_review and self._optional and not self._busy:
                self._say("> " + text)
                self._start(Command(resume={"skip": True}), self._pending_thread)
            else:
                self._write_message(
                    "Continue with assumptions is available for optional questions."
                )
            return
        if text == "/edit":
            if (
                self._pending_thread
                and self._claim_review
                and (not self._working_turn or self._working_turn[0] != self._session)
            ):
                event.input.value = "edit " + self._draft
                event.input.cursor_position = len(event.input.value)
            return
        if text == "/retry":
            if self._session and not self._busy and self._session.startswith(self._scope + "_"):
                snapshot = self.graph.get_state({"configurable": {"thread_id": self._session}})
                if snapshot.next == ("parse_thesis",) and not snapshot.interrupts:
                    self._start(None, self._session)
                    return
            self._write_message("No unfinished draft to retry.")
            return
        if text.startswith("/rename "):
            if not self._session:
                self._write_message("Start a chat before naming it.")
                return
            try:
                self.history.rename_session(self._session, text.removeprefix("/rename "))
                self.notify("Chat renamed.")
            except ValueError as error:
                self.notify(str(error))
            return
        actions = {
            "/new": self.action_new_chat,
            "/clear": self.action_new_chat,
            "/switch": self.action_switch_chat,
            "/resume": self.action_switch_chat,
            "/help": self.action_help,
            "/cancel": self.action_cancel_draft,
            "/status": self.action_status,
            "/details": self.action_details,
            "/archive": self.action_archive_chat,
            "/delete": self.action_delete_chat,
        }
        if text in actions:
            actions[text]()
            return
        if text.startswith("/"):
            self.action_help()
            return
        if (
            not self._busy
            and not self._pending_thread
            and text not in {"review", "review due", "memory show", "approve", "reject"}
            and not text.startswith(("resume ", "excerpt "))
        ):
            if self._session is None:
                self._session = self._scope + "_" + new_id("run")
                self.history.create_session(self._session, scope=self._scope)
            elif self.history.transcript(self._session) and not self._active_thesis:
                self.action_new_chat()
        if self._busy:
            event.input.value = text
            self._write_message("A run is in progress.")
            return
        if text.startswith("resume "):
            self.screen_stack[0].query_one(RichLog).write(f"> {text}")
        else:
            self._say(f"> {text}")
        if text.startswith("excerpt "):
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
                self._session = thread
                self._mode = result.get("intake_mode", "relaxed")
                log = self.screen_stack[0].query_one(RichLog)
                log.clear()
                self._restore_history(thread)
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
            self._say(
                f"PORTFOLIO REVIEW  ·  {review.status.replace('_', ' ')}\n"
                + (
                    "\n".join(
                        f"{key}  ·  {row.status}  {', '.join(row.reasons)}"
                        for key, row in review.results.items()
                    )
                    or "No position results."
                )
            )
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
                        if text in [str(i) for i in range(1, len(self._choices) + 1)]:
                            text = self._choices[int(text) - 1]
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
        elif self._active_thesis:
            self._answer_follow_up(text)
        else:
            self._active_thesis = None
            self._reopened = None
            assert self._session is not None
            self._start({"raw_thesis": text, "intake_mode": self._mode}, self._session)

    def _answer_follow_up(self, question: str) -> None:
        """Keep a completed thesis conversational without mutating its approved analysis."""
        assert self._active_thesis is not None
        thesis = self.context.store.get_record("thesis", self._active_thesis, Thesis)
        state = self.graph.get_state({"configurable": {"thread_id": self._session}})
        ticket_id = state.values.get("ticket_id")
        ticket = self.context.store.get_ticket(ticket_id) if isinstance(ticket_id, str) else None
        if ticket is None:
            self._say(
                "This thesis remains open for follow-up. Its current state has no actionable "
                "ticket; use /new only when you want to start a separate thesis."
            )
            self._prompt("Thesis complete · Follow up", "Ask about this thesis, or type /new…")
            return
        self._say(
            "FOLLOW-UP CONTEXT\n"
            f"Thesis: {thesis.raw_text}\n"
            f"Current outcome: {ticket.decision.outcome}\n"
            f"What would change the assessment: {ticket.decision.what_would_change_mind}\n"
            "The question was retained in this thesis conversation. A follow-up cannot alter the "
            "saved analysis or approval; use /new for a separate thesis."
        )
        self._prompt("Thesis complete · Follow up", "Ask about this thesis, or type /new…")

    def _start(self, payload: Any, thread_id: str) -> None:
        self._cancel.clear()
        self._live_text = ""
        self.screen_stack[0].query_one("#active", Static).update("Processing thesis…")
        self._prompt("Research in progress", "Wait for the current turn…")
        self._busy = True
        self._activity = "Processing thesis…"
        self._working_turn = (thread_id, self._submission_id or new_id("turn"))
        self._run(payload, self._working_turn)

    @work(thread=True)
    def _run(self, payload: Any, origin: tuple[str, str]) -> None:
        thread_id, _ = origin
        token = _turn.set(origin)
        try:
            result = self.graph.invoke(
                payload,
                {
                    "configurable": {"thread_id": thread_id},
                    "callbacks": [
                        RequestUsage(self.history, thread_id, self._stage, turn_id=origin[1])
                    ],
                },
                context=self.context,
                durability="sync",
            )
            thesis_cache.save(
                self.settings.workspace, self.context, dict(result), thread_id, self.replay
            )
        except Exception as e:
            self.call_from_thread(
                self._complete,
                origin,
                None,
                thread_id,
                (
                    "Draft cancelled. /retry to assemble again."
                    if self._cancel.is_set()
                    else f"Run failed ({type(e).__name__}). Use /retry for an unfinished draft."
                ),
            )
            return
        finally:
            _turn.reset(token)
        self.call_from_thread(self._complete, origin, result, thread_id, None)

    def _complete(
        self,
        origin: tuple[str, str],
        result: dict[str, Any] | None,
        thread_id: str,
        error: str | None,
    ) -> None:
        if origin != self._working_turn:
            return
        self._working_turn = None
        self._busy = self._streaming = False
        self._activity = ""
        self._finish(result, thread_id, error, origin[1])

    def _finish(
        self,
        result: dict[str, Any] | None,
        thread_id: str,
        error: str | None,
        turn_id: str | None = None,
    ) -> None:
        visible = thread_id == self._session
        checkpoint_id: str | None = None
        with suppress(KeyError, TypeError):
            checkpoint_id = str(
                self.graph.get_state({"configurable": {"thread_id": thread_id}}).config[
                    "configurable"
                ]["checkpoint_id"]
            )

        def say(text: str) -> None:
            self.history.append(
                thread_id,
                text,
                turn_id,
                role="assistant",
                kind="assistant",
                checkpoint_id=checkpoint_id,
            )
            if visible:
                self._write_message(text)

        def show_ticket(ticket: Ticket) -> None:
            report = render_ticket(ticket)
            say(
                "\x1eReview notebook\n"
                + json.dumps(
                    {
                        "Full recommendation": report,
                        **researched_claims(self.context.store, ticket),
                        "Objections": "\n\n".join(
                            f"{o.severity}  ·  {o.text}\n{o.disposition or ''}"
                            for o in ticket.decision.objections
                        )
                        or "None recorded.",
                        "Evidence references": "\n".join(ticket.decision.evidence_ids)
                        or "None recorded.",
                    }
                )
            )
            summary = [
                line
                for line in report.splitlines()
                if line.startswith(
                    ("Outcome:", "Trade:", "Max loss:", "Quantity:", "What would change my mind:")
                )
            ]
            say("TICKET REVIEW\n" + "\n".join(summary) + "\nF2 · Full recommendation")

        if visible:
            self.screen_stack[0].query_one("#active", Static).update("")
            self._refresh_status()
        if error is not None or result is None:
            if visible:
                self._pending_thread = None
            if visible:
                self._prompt("Run interrupted", "Type /retry to resume an unfinished draft")
            say(error or "Run returned no result.")
            return
        if visible:
            self._active_thesis = result["thesis_id"]

        if "__interrupt__" in result:
            payload = result["__interrupt__"][0].value
            claims = payload.get("stage") == "claims"
            if visible:
                self._pending_thread = thread_id
                self._claim_review = claims
            if claims:
                if visible:
                    self._draft = payload.get("draft", "")
                    self._can_confirm = payload["ready"]
                    self._reply_available = payload.get("reply_available", False)
                say("\x1eReview notebook\n" + json.dumps(claim_sections(payload)))
                if not payload.get("answered") or payload["ready"]:
                    symbols = ", ".join(payload["tickers"]) or "Ticker pending"
                    count = len(payload["claims"])
                    title = "CONFIRM THESIS" if payload["ready"] else "THESIS REVIEW"
                    say(
                        f"{title}   {symbols}  ·  {payload['direction']}  ·  {payload['horizon']}\n"
                        f"{count} {'claim' if count == 1 else 'claims'}  ·  F2 to inspect"
                        + ("\n\n" + payload["claims"][0]["statement"] if payload["ready"] else "")
                    )
                if assumptions := payload.get("assumptions"):
                    say("Working assumptions\n" + "\n".join(f"• {v}" for v in assumptions))
                if visible:
                    self._claim_prompt(payload)
                if payload["clarifications"] and payload.get("reply_available"):
                    say(
                        f"QUESTION {payload.get('answered', 0) + 1}\n{payload['clarifications'][0]}"
                    )
                elif not payload["ready"]:
                    say("Review the open questions in F2, then use /edit to revise the draft.")
                return
            ticket = self.context.store.get_ticket(result["ticket_id"])
            if ticket is None or not ticket.reviewable:
                if visible:
                    self._pending_thread = None
                say("No priced recommendation is available for review.")
                if visible:
                    self._prompt(
                        "Thesis complete · Follow up", "Ask about this thesis, or type /new…"
                    )
                return
            self._open_tickets.add(thread_id)
            show_ticket(ticket)
            say("approve or reject?")
            if visible:
                self._prompt("Ticket review", "Type approve or reject")
        else:
            if visible:
                self._pending_thread = None
            if result.get("closed_session"):
                report = render_closed_assessment(cast(RunState, result), self.context.store)
                sections = assessment_sections(report)
                if result.get("ticket_id") and (
                    ticket := self.context.store.get_ticket(result["ticket_id"])
                ):
                    sections.update(researched_claims(self.context.store, ticket))
                say("\x1eReview notebook\n" + json.dumps(sections))
                say(
                    "MARKET CLOSED   /   Analysis only\n"
                    + "\n\n".join(
                        line
                        for marker in (
                            "Research verdict:",
                            "Assessment unavailable",
                            "Portfolio risk and sizing unavailable",
                            "Portfolio overlap detected",
                            "regular close:",
                            "No action.",
                        )
                        for line in report.splitlines()
                        if marker in line
                    )
                    + "\nF2 · Research and sources"
                )
                if visible:
                    self._prompt(
                        closed_assessment_status(report), "Ask about this thesis, or type /new…"
                    )
                return
            ticket = self.context.store.get_ticket(result["ticket_id"])
            if ticket and not ticket.reviewable:
                show_ticket(ticket)
                say("No action. Run finished, placed: not_placed.")
                if visible:
                    self._prompt(
                        "Thesis complete · Follow up", "Ask about this thesis, or type /new…"
                    )
                return
            say(
                f"Run finished: {result.get('approval', 'n/a')}, "
                f"placed: {result.get('placed', 'not_placed')}."
            )
            if visible:
                self._prompt("Thesis complete · Follow up", "Ask about this thesis, or type /new…")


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
