"""Reusable Codex-style overlays for the thesis conversation workspace.

These components deliberately have no dependency on the persistence layer.  A
session item may be a :class:`SessionPickerEntry`, a future repository summary,
or any object exposing the documented attributes.  Keeping this boundary thin
lets the main application adopt the new session model incrementally.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, ClassVar

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option


@dataclass(frozen=True)
class SessionPickerEntry:
    """Presentation data required by :class:`SessionPickerScreen`."""

    id: str
    title: str
    preview: str = ""
    status: str = "new"
    message_count: int = 0
    updated_at: datetime | str | None = None
    parent_session_id: str | None = None


@dataclass(frozen=True)
class MessageAction:
    """A selectable operation for a focused conversation cell."""

    id: str
    label: str
    description: str = ""
    enabled: bool = True


def _entry(value: Any) -> SessionPickerEntry:
    """Coerce repository summaries and legacy ``(id, title)`` rows."""

    if isinstance(value, SessionPickerEntry):
        return value
    if isinstance(value, tuple) and len(value) >= 2:
        return SessionPickerEntry(id=str(value[0]), title=str(value[1]))
    return SessionPickerEntry(
        id=str(value.id),
        title=str(value.title),
        preview=str(getattr(value, "preview", "")),
        status=str(getattr(value, "status", "new")),
        message_count=int(getattr(value, "message_count", 0)),
        updated_at=getattr(value, "updated_at", None),
        parent_session_id=getattr(value, "parent_session_id", None),
    )


def _when(value: datetime | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%b %-d, %H:%M")
    return value


class SessionPickerScreen(ModalScreen[str | None]):
    """Searchable, keyboard-first resume picker.

    Selecting an item dismisses the screen with its stable session id.  The
    owner can attach additional lifecycle controls outside this generic picker.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "dismiss", "Back"),
        Binding("ctrl+n", "new_chat", "New"),
    ]

    DEFAULT_CSS = """
    SessionPickerScreen { align: center middle; }
    SessionPickerScreen > #session-picker { width: 92%; max-width: 92; height: 82%; max-height: 32;
        border: round $accent; background: $surface; padding: 1 2; }
    SessionPickerScreen Input { margin: 1 0; }
    SessionPickerScreen OptionList { height: 1fr; }
    SessionPickerScreen #session-preview { height: 4; color: $text-muted; padding: 1 0; }
    """

    def __init__(self, sessions: Iterable[Any]) -> None:
        super().__init__()
        self.entries = [_entry(session) for session in sessions]
        self.filtered: list[SessionPickerEntry] = list(self.entries)

    def compose(self) -> ComposeResult:
        with Static(id="session-picker"):
            yield Static("Resume chat", id="session-picker-title")
            yield Input(placeholder="Search chats…", id="session-search")
            yield OptionList(id="session-options")
            yield Static("", id="session-preview")

    def on_mount(self) -> None:
        self._render_options()
        self.query_one("#session-search", Input).focus()

    def _render_options(self) -> None:
        choices = self.query_one("#session-options", OptionList)
        choices.clear_options()
        choices.add_options(
            Option(self._label(entry), id=entry.id, disabled=not bool(entry.id))
            for entry in self.filtered
        )
        if self.filtered:
            choices.highlighted = 0
            self._render_preview(self.filtered[0])
        else:
            self.query_one("#session-preview", Static).update("No matching chats.")

    @staticmethod
    def _label(entry: SessionPickerEntry) -> str:
        branch = "  ↳ branch" if entry.parent_session_id else ""
        timestamp = _when(entry.updated_at)
        details = " · ".join(
            part
            for part in (
                entry.status.replace("_", " "),
                f"{entry.message_count} messages",
                timestamp,
            )
            if part
        )
        return entry.title + branch + (f"\n  {details}" if details else "")

    def _render_preview(self, entry: SessionPickerEntry) -> None:
        preview = entry.preview.strip() or "No transcript preview available."
        self.query_one("#session-preview", Static).update(preview)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "session-search":
            return
        query = event.value.casefold().strip()
        self.filtered = [
            entry
            for entry in self.entries
            if not query
            or query in entry.title.casefold()
            or query in entry.preview.casefold()
            or query in entry.status.casefold()
        ]
        self._render_options()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in search opens the first filtered chat, like Codex resume."""

        if event.input.id == "session-search" and self.filtered:
            self.dismiss(self.filtered[0].id)

    def on_key(self, event: events.Key) -> None:
        """Let Down enter the results, while keeping type-to-filter primary."""
        if event.key != "down" or not self.filtered:
            return
        search = self.query_one("#session-search", Input)
        if not search.has_focus:
            return
        event.stop()
        options = self.query_one("#session-options", OptionList)
        options.focus()
        options.highlighted = min(1, len(self.filtered) - 1)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_index is not None and event.option_index < len(self.filtered):
            self._render_preview(self.filtered[event.option_index])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.id))

    def action_new_chat(self) -> None:
        self.dismiss("__new__")


class MessageActionScreen(ModalScreen[str | None]):
    """Small action menu for a focused durable conversation cell."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "dismiss", "Back")]

    DEFAULT_CSS = """
    MessageActionScreen { align: center middle; }
    MessageActionScreen > #message-actions { width: 88%; max-width: 58; height: auto;
        max-height: 80%; border: round $accent; background: $surface; padding: 1 2; }
    MessageActionScreen OptionList { height: auto; max-height: 16; margin-top: 1; }
    """

    def __init__(self, actions: Iterable[MessageAction], *, title: str = "Message actions") -> None:
        super().__init__()
        self.actions = list(actions)
        self.title = title

    def compose(self) -> ComposeResult:
        with Static(id="message-actions"):
            yield Static(self.title or "Message actions")
            yield OptionList(
                *(
                    Option(
                        action.label + (f"\n  {action.description}" if action.description else ""),
                        id=action.id,
                        disabled=not action.enabled,
                    )
                    for action in self.actions
                )
            )

    def on_mount(self) -> None:
        choices = self.query_one(OptionList)
        for index, action in enumerate(self.actions):
            if action.enabled:
                choices.highlighted = index
                break
        choices.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.id))
