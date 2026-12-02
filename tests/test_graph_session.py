import sqlite3
from typing import Any, NotRequired, TypedDict

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from thesis_system.graph_session import CheckpointForker


class State(TypedDict):
    value: int
    reply: NotRequired[str]


def _interrupted_graph(checkpointer: SqliteSaver) -> Any:
    def ask(_: State) -> dict[str, str]:
        return {"reply": interrupt({"question": "Continue?"})}

    graph = StateGraph(State)
    graph.add_node("ask", ask)  # type: ignore[call-overload]
    graph.add_edge(START, "ask")
    graph.add_edge("ask", END)
    return graph.compile(checkpointer=checkpointer)


def test_fork_copies_selected_interrupted_checkpoint_without_mutating_parent() -> None:
    checkpointer = SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False))
    graph = _interrupted_graph(checkpointer)
    parent: RunnableConfig = {"configurable": {"thread_id": "parent"}}
    graph.invoke({"value": 7}, parent)
    original = graph.get_state(parent)
    assert original.interrupts

    fork = CheckpointForker(checkpointer).fork("parent", "child")

    child = graph.get_state({"configurable": {"thread_id": "child"}})
    assert fork.source_checkpoint_id == child.config["configurable"]["checkpoint_id"]
    assert child.values == original.values
    assert child.next == original.next == ("ask",)
    assert child.interrupts

    assert graph.invoke(Command(resume="yes"), {"configurable": {"thread_id": "child"}}) == {
        "value": 7,
        "reply": "yes",
    }
    assert graph.get_state(parent).interrupts


def test_fork_can_select_an_older_checkpoint_and_rejects_invalid_targets() -> None:
    checkpointer = SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False))
    graph = _interrupted_graph(checkpointer)
    parent: RunnableConfig = {"configurable": {"thread_id": "parent"}}
    graph.invoke({"value": 1}, parent)
    checkpoints = list(checkpointer.list(parent))
    assert len(checkpoints) >= 2

    old_id = checkpoints[-1].config["configurable"]["checkpoint_id"]
    CheckpointForker(checkpointer).fork("parent", "child", checkpoint_id=old_id)
    # The input checkpoint contains the same input value but has not reached
    # the interrupting node; selecting it must retain that earlier execution
    # position rather than silently selecting the latest checkpoint.
    assert graph.get_state({"configurable": {"thread_id": "child"}}).next == ()

    forker = CheckpointForker(checkpointer)
    with pytest.raises(ValueError, match="already has a checkpoint"):
        forker.fork("parent", "child")
    with pytest.raises(ValueError, match="different child"):
        forker.fork("parent", "parent")
    with pytest.raises(KeyError, match="No missing checkpoint"):
        forker.fork("parent", "other", checkpoint_id="missing")
