"""Durable follow-up work for specialized tools that lack a reusable foundation."""

import fcntl
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from thesis_system.config import QuantSandboxConfig
from thesis_system.quant.construction import ConstructionRequest
from thesis_system.quant.registry import LIBRARY_ROOT, ToolEntry, entries
from thesis_system.quant.workflow import Author, build_tool
from thesis_system.storage import Store

GeneralizationStatus = Literal["queued", "running", "complete", "failed"]


class GeneralizationTask(BaseModel):
    id: str
    specialized_tool_id: str
    specialized_version: int
    specialized_content_hash: str
    query: str
    status: GeneralizationStatus = "queued"
    created_at: datetime
    attempts: int = 0
    last_error: str | None = None
    foundation_hash: str | None = None
    refactor_hash: str | None = None


def foundation_id(specialized_id: str) -> str:
    return (
        "general_"
        + specialized_id[:40]
        + "_"
        + hashlib.sha256(specialized_id.encode()).hexdigest()[:12]
    )


def work_once(
    store: Store, sandbox: QuantSandboxConfig, author: Author, *, root: Path = LIBRARY_ROOT.parent
) -> GeneralizationTask | None:
    """One job per invocation, at most three attempts. A dead worker releases its OS lock."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".generalization.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        task_id = store.next_generalization_id(3)
        if task_id is None:
            return None
        task = store.get_record("generalization_task", task_id, GeneralizationTask)
        try:
            available = {e.id: e for e in entries(root / "library")}
            special = available[task.specialized_tool_id]
            fid = foundation_id(special.id)
            foundation = available.get(fid)
            # Recover after the replacement was promoted but before completion was committed.
            done = (
                task.status == "running"
                and task.foundation_hash is not None
                and foundation
                and foundation.content_hash == task.foundation_hash
                and foundation.status != "demoted"
                and foundation.canonical
                and store.promotion_evidence(fid, foundation.version, foundation.content_hash)
                and special.version == task.specialized_version + 1
                and special.dependencies == [fid]
                and special.dependency_hashes == {fid: task.foundation_hash}
                and special.foundation_status == "uses_general"
                and special.status != "demoted"
                and store.promotion_evidence(special.id, special.version, special.content_hash)
            )
            if not done:
                if task.attempts >= 3:
                    raise ValueError("Attempt limit reached")
                task.attempts += 1
                task.status = "running"
                task.last_error = None
                store.update_generalization(
                    task.id, task, "generalization_started", {"attempt": task.attempts}
                )
                if (
                    special.version != task.specialized_version
                    or special.content_hash != task.specialized_content_hash
                ):
                    raise ValueError("Queued specialization has changed")
                foundation = build_tool(
                    ConstructionRequest(
                        tool_id=fid,
                        tier="general",
                        query=f"Generalize {special.id}: {task.query}"[:1000],
                    ),
                    author,
                    sandbox,
                    store,
                    root=root,
                    predecessor=special,
                )
                task.foundation_hash = foundation.content_hash
                store.update_generalization(
                    task.id,
                    task,
                    "generalization_foundation_ready",
                    {"foundation_id": fid, "hash": foundation.content_hash},
                )
                special = build_tool(
                    ConstructionRequest(
                        tool_id=special.id,
                        tier="specialized",
                        query=task.query,
                        dependency_ids=[fid],
                    ),
                    author,
                    sandbox,
                    store,
                    root=root,
                    replace=True,
                    predecessor=special,
                )
            task.status = "complete"
            task.refactor_hash = special.content_hash
            store.update_generalization(
                task.id,
                task,
                "generalization_completed",
                {
                    "foundation_id": fid,
                    "foundation_hash": task.foundation_hash,
                    "refactor_hash": special.content_hash,
                    "original_hash": task.specialized_content_hash,
                },
            )
        except Exception as error:
            # Persist a bounded classification; model/provider exception text can contain secrets.
            if task.status != "running":
                task.attempts += 1
            task.status = "failed"
            task.last_error = type(error).__name__
            store.update_generalization(
                task.id,
                task,
                "generalization_failed",
                {
                    "attempt": task.attempts,
                    "error": task.last_error,
                    "retryable": task.attempts < 3,
                },
            )
        return task


def enqueue_after_use(
    store: Store, specialized_tool: ToolEntry, query: str
) -> GeneralizationTask | None:
    """Persist asynchronous foundation work after a specialized tool's initial result is saved.

    The quant coordinator calls this after persisting the current request's quant result. A tool
    already based on a general dependency returns ``None`` and creates no follow-up work.
    """
    if specialized_tool.tier != "specialized":
        raise ValueError("Only specialized tools can create generalization work")
    if specialized_tool.foundation_status != "pending_generalization":
        return None
    identity = f"{specialized_tool.id}:{specialized_tool.version}:{specialized_tool.content_hash}"
    task = GeneralizationTask(
        id="generalization_" + hashlib.sha256(identity.encode()).hexdigest(),
        specialized_tool_id=specialized_tool.id,
        specialized_version=specialized_tool.version,
        specialized_content_hash=specialized_tool.content_hash,
        query=query,
        created_at=datetime.now(UTC),
    )
    store.put_record_once_with_audit(
        "generalization_task",
        task.id,
        task,
        "generalization_queued",
        {
            "task_id": task.id,
            "specialized_tool_id": task.specialized_tool_id,
            "specialized_content_hash": task.specialized_content_hash,
        },
    )
    return store.get_record("generalization_task", task.id, GeneralizationTask)
