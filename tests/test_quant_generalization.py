from thesis_system.quant.generalization import GeneralizationTask, enqueue_after_use
from thesis_system.quant.registry import ToolEntry
from thesis_system.storage import Store


def _specialized_tool(foundation_status: str) -> ToolEntry:
    return ToolEntry(
        id="specialized_analysis",
        version=1,
        content_hash="content-hash",
        tier="specialized",
        quantity="analysis",
        inputs=[],
        outputs=[],
        assumptions=[],
        dependencies=[],
        foundation_status=foundation_status,
        scope="specific case",
        domain_behavior="defined behavior",
        boundary_behavior="defined boundary",
        known_limits=[],
        status="unreviewed",
        canonical=False,
        description="specialized tool",
        module_path="quant_tools/library/specialized/specialized_analysis.py",
    )


def test_pending_specialization_queues_follow_up_only_after_use(store: Store) -> None:
    task = enqueue_after_use(store, _specialized_tool("pending_generalization"), "specialized case")

    assert task is not None
    persisted = store.get_record("generalization_task", task.id, GeneralizationTask)
    assert persisted.specialized_tool_id == "specialized_analysis"
    assert persisted.status == "queued"
    assert (
        enqueue_after_use(store, _specialized_tool("pending_generalization"), "case again") == task
    )
    with store._connect() as conn:
        assert conn.execute(
            "SELECT count(*) FROM audit_event WHERE kind='generalization_queued'"
        ).fetchone() == (1,)


def test_general_based_specialization_does_not_queue_work(store: Store) -> None:
    assert enqueue_after_use(store, _specialized_tool("uses_general"), "case") is None
