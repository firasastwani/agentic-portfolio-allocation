import sqlite3
from pathlib import Path

import pytest

from thesis_system.storage import Store
from thesis_system.workspace import init_workspace, read_memory


def test_audit_log_is_append_only(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    Store(db).audit("test", {"x": 1})
    conn = sqlite3.connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE audit_event SET kind = 'tampered'")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_event")


def test_workspace_init_preserves_user_memory(tmp_path: Path) -> None:
    init_workspace(tmp_path)
    (tmp_path / "memory.md").write_text("# Mine\n")
    init_workspace(tmp_path)
    assert read_memory(tmp_path) == "# Mine\n"
    assert (tmp_path / "journal").is_dir()
