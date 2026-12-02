"""Safe LangGraph checkpoint lookup and thread forking for chat sessions.

LangGraph checkpoints are immutable snapshots keyed by both ``thread_id`` and
``checkpoint_id``.  A conversation fork therefore copies one selected snapshot
into an otherwise unused thread; it must not update the source thread in place.
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver


@dataclass(frozen=True)
class ForkedCheckpoint:
    """The exact source state used to initialize a child graph thread."""

    source_thread_id: str
    source_checkpoint_id: str
    child_thread_id: str
    child_config: RunnableConfig


class CheckpointForker:
    """Copies a saved SQLite checkpoint into a new, independent graph thread.

    This intentionally works below the compiled graph API. ``update_state``
    only updates an existing thread and cannot reproduce queued task writes
    needed to resume an interrupted graph.  Copying both the checkpoint and
    its pending writes preserves those interrupts while retaining the source
    thread unchanged.
    """

    def __init__(self, checkpointer: SqliteSaver) -> None:
        self._checkpointer = checkpointer

    def checkpoint_config(self, thread_id: str, checkpoint_id: str | None = None) -> RunnableConfig:
        configurable: dict[str, str] = {"thread_id": thread_id, "checkpoint_ns": ""}
        if checkpoint_id is not None:
            configurable["checkpoint_id"] = checkpoint_id
        return {"configurable": configurable}

    def fork(
        self,
        source_thread_id: str,
        child_thread_id: str,
        *,
        checkpoint_id: str | None = None,
    ) -> ForkedCheckpoint:
        """Copy the chosen source checkpoint to an unused child thread.

        The same checkpoint ID is valid in the child because SQLite's primary
        key also includes ``thread_id``. This preserves LangGraph's version
        bookkeeping and lets a paused interrupt resume without reconstruction.
        """
        if not source_thread_id or not child_thread_id:
            raise ValueError("source and child thread IDs are required")
        if source_thread_id == child_thread_id:
            raise ValueError("a fork must use a different child thread ID")

        source = self._checkpointer.get_tuple(
            self.checkpoint_config(source_thread_id, checkpoint_id)
        )
        if source is None:
            label = checkpoint_id or "latest"
            raise KeyError(f"No {label} checkpoint for thread {source_thread_id!r}")
        if self._checkpointer.get_tuple(self.checkpoint_config(child_thread_id)) is not None:
            raise ValueError(f"Child thread {child_thread_id!r} already has a checkpoint")

        destination = self.checkpoint_config(child_thread_id)
        checkpoint = deepcopy(source.checkpoint)
        metadata = deepcopy(source.metadata)
        child_config = self._checkpointer.put(
            destination, checkpoint, metadata, checkpoint["channel_versions"]
        )

        # CheckpointTuple exposes task id/channel/value but not task_path. The
        # empty path is sufficient for LangGraph task reconstruction; this is
        # also how SqliteSaver accepts writes from callers without a path.
        writes_by_task: dict[str, list[tuple[str, Any]]] = defaultdict(list)
        for task_id, channel, value in source.pending_writes or []:
            writes_by_task[task_id].append((channel, deepcopy(value)))
        for task_id, writes in writes_by_task.items():
            self._checkpointer.put_writes(child_config, writes, task_id)

        copied_id = str(child_config["configurable"]["checkpoint_id"])
        return ForkedCheckpoint(
            source_thread_id=source_thread_id,
            source_checkpoint_id=copied_id,
            child_thread_id=child_thread_id,
            child_config=child_config,
        )
