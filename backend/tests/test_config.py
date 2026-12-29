from __future__ import annotations

from pathlib import Path

import pytest

from dmlm.config import (
    DEFAULT_DB_PATH,
    UnsafeDbPathError,
    resolve_db_path,
    validate_db_path,
)


def test_resolve_db_path_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DMLM_DB_PATH", raising=False)
    assert resolve_db_path() == DEFAULT_DB_PATH
    monkeypatch.setenv("DMLM_DB_PATH", str(tmp_path / "env.db"))
    assert resolve_db_path() == tmp_path / "env.db"
    assert resolve_db_path(str(tmp_path / "cli.db")) == tmp_path / "cli.db"


def test_rejects_db_on_external_volume() -> None:
    with pytest.raises(UnsafeDbPathError):
        validate_db_path(Path("/Volumes/MusicLibrary/dmlm.sqlite3"))


def test_rejects_db_inside_scan_root(library: Path) -> None:
    with pytest.raises(UnsafeDbPathError):
        validate_db_path(library / "sub" / "dmlm.sqlite3", (library,))


def test_accepts_local_path(tmp_path: Path, library: Path) -> None:
    p = tmp_path / "state" / "db.sqlite3"
    assert validate_db_path(p, (library,)) == p
