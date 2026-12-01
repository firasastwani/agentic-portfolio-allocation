"""Private per-user workspace: memory.md, journal, reports (plan sections 13, 18.1, 19)."""

from pathlib import Path

MEMORY_TEMPLATE = """\
# Investor Memory

<!-- Conversational continuity only. Never the authority for holdings, prices,
limits, approvals, orders, or credentials. -->

## Stable preferences
- Objective:
- Investment horizon:
- Preferred strategies and instruments:
- Risk and communication preferences:

## Active theses and open questions
- Thesis:
  - Status:
  - Last reviewed:
  - Linked journal entry:

## Recent decisions
- YYYY-MM-DD: Decision summary. Source: run or ticket ID.
"""

SUBDIRS = ("journal", "reports", "snapshots")


def init_workspace(root: Path) -> Path:
    """Create the workspace layout. Existing files are never overwritten."""
    root.mkdir(parents=True, exist_ok=True)
    for name in SUBDIRS:
        (root / name).mkdir(exist_ok=True)
    memory = root / "memory.md"
    if not memory.exists():
        memory.write_text(MEMORY_TEMPLATE)
    return root


def read_memory(root: Path) -> str:
    return (root / "memory.md").read_text()
