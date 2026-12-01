"""Durable follow-up work for specialized tools that lack a reusable foundation."""

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from thesis_system.quant.registry import ToolEntry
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
