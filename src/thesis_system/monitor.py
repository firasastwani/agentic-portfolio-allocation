"""Local reminders for dated invalidation conditions on reviewed recommendations."""

import hashlib
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

from thesis_system.domain.thesis import Thesis
from thesis_system.storage import Store


def due_reviews(store: Store, journal: Path, today: date) -> list[str]:
    messages = []
    for ticket in store.reviewed_tickets():
        thesis = store.get_record("thesis", ticket.thesis_id, Thesis)
        for claim in thesis.claims:
            for condition in claim.invalidate_if:
                if condition.observe_by is None or condition.observe_by > today:
                    continue
                key = f"{ticket.content_hash()}|{claim.id}|{condition.model_dump_json()}"
                notice_id = hashlib.sha256(key.encode()).hexdigest()
                due = condition.observe_by.isoformat()
                message = f"{ticket.id}: review {condition.description} ({condition.source}, {due})"
                fresh = store.record_due_review(notice_id, ticket.id, due, condition.description)
                # A retry repairs a missing projection after an interrupted audit-to-file write.
                directory = journal / "reviews"
                directory.mkdir(exist_ok=True, parents=True)
                destination = directory / f"{notice_id}.md"
                if not destination.exists():
                    with NamedTemporaryFile("w", dir=directory, delete=False) as record:
                        record.write(f"# Recommendation review due\n\n{message}\n")
                    Path(record.name).replace(destination)
                if fresh:
                    messages.append(message)
    return messages
